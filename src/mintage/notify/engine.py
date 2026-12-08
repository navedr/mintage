"""Decides what to notify and when. All of it runs on PushService's single thread: hooks and
the clock loop only submit work there, so notifications_sent has one writer."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import asdict
from datetime import date, datetime, timedelta

from sqlalchemy import Connection, Engine

from mintage.clock import iso, utcnow
from mintage.notify import content, schedule, triggers
from mintage.notify.push import Message, PushService
from mintage.notify.settings import NotifySettings, load_notify_settings
from mintage.notify.triggers import Candidate
from mintage.store import notify_repo
from mintage.store import settings as store_settings

log = logging.getLogger("mintage.notify")
SUMMARY_OVER = 3  # more than this many new messages of one type at once: one summary instead
QUIET_TYPES = ("alerts", "connection", "refunds")  # bills and the digest are scheduled
TICK_SECONDS = 60
SWEEP_EVERY = timedelta(hours=1)


class Notifier:
    def __init__(self, engine: Engine, push: PushService,
                 clock: Callable[[], datetime] = utcnow, sessions=None) -> None:
        self._engine = engine
        self._push = push
        self._clock = clock
        self._lock = threading.Lock()
        self._evaluation_queued = False
        self._sessions = sessions  # a SessionStore, for the hourly sweep
        # In-memory "already ran today"; after a restart the once-only keys stop repeats.
        self._bills_day: date | None = None
        self._digest_day: date | None = None
        self._swept_at: datetime | None = None

    # ---- from any thread -------------------------------------------------------

    def request_evaluation(self) -> None:
        """Called after syncs, webhook status changes and Gmail reconnect marks. Requests made
        before the check runs collapse into one."""
        with self._lock:
            if self._evaluation_queued:
                return
            self._evaluation_queued = True
        self._push.submit(self._evaluate_safely)

    def _evaluate_safely(self) -> None:
        with self._lock:
            self._evaluation_queued = False
        try:
            self.evaluate()
        except Exception as exc:  # a broken check must never take the push thread down
            log.error("notification check failed",
                      extra={"event": "notify", "error_code": type(exc).__name__})

    # ---- on the push thread ------------------------------------------------------

    def _current(self, conn: Connection, s: NotifySettings,
                 now: datetime) -> tuple[list[Candidate], list[Candidate], list[Candidate]]:
        today = now.astimezone(s.zone()).date()
        thresholds = store_settings.load_thresholds(conn)
        return (triggers.alert_candidates(conn, today, s, thresholds),
                triggers.connection_candidates(conn, now, s.zone()),
                triggers.refund_candidates(conn, today, s))

    def evaluate(self) -> None:
        """Unusual charges, over-limit charges, connection problems and refunds."""
        now = self._clock()
        with self._engine.connect() as conn:
            if notify_repo.count_devices(conn) == 0:
                return
            s = load_notify_settings(conn)
            alerts, problems, refunds = self._current(conn, s, now)
            stored = notify_repo.sent_keys(conn, "conn:")
        resolved = stored - {c.key for c in problems}
        if resolved:  # fixed since: a later breakage notifies again
            with self._engine.begin() as conn:
                notify_repo.forget(conn, resolved)
        self._dispatch("alerts", alerts, s, now)
        self._dispatch("connection", problems, s, now)
        self._dispatch("refunds", refunds, s, now)

    def baseline(self, conn: Connection) -> None:
        """Runs inside the transaction that adds the first device: everything that qualifies
        now is recorded as handled, and anything still held from earlier devices is dropped,
        so the new device gets only what happens next."""
        now = self._clock()
        notify_repo.clear_queue(conn)
        s = load_notify_settings(conn)
        alerts, problems, refunds = self._current(conn, s, now)
        today = now.astimezone(s.zone()).date()
        found = alerts + problems + refunds + triggers.bill_candidates(conn, today, s)
        for c in found:
            notify_repo.record_sent(conn, key=c.key, type_=c.message.type, now=iso(now),
                                    delivered=False)
        log.info("notification baseline", extra={"event": "notify", "count": len(found)})

    def _dispatch(self, type_: str, candidates: list[Candidate], s: NotifySettings,
                  now: datetime) -> None:
        if not candidates:
            return
        with self._engine.connect() as conn:
            done = notify_repo.existing_keys(conn, [c.key for c in candidates])
        fresh = [c for c in candidates if c.key not in done]
        if not fresh:
            return
        # Muted or switched-off types are recorded too, so turning them back on never
        # pushes old items.
        loud = [c for c in fresh if not c.muted and type_ in s.types]
        stamp = iso(now)
        with self._engine.begin() as conn:
            for c in fresh:
                notify_repo.record_sent(conn, key=c.key, type_=type_, now=stamp,
                                        delivered=c in loud)
        if not loud:
            return
        local = now.astimezone(s.zone())
        if type_ in QUIET_TYPES and schedule.is_quiet(s, local):
            due_at = iso(schedule.quiet_ends_at(s, local))
            with self._engine.begin() as conn:
                for c in loud:
                    notify_repo.enqueue(
                        conn, key=c.key, type_=type_, due_at=due_at,
                        payload={"message": asdict(c.message), "account_id": c.account_id,
                                 "merchant": c.merchant})
            return
        self._send(type_, [c.message for c in loud])

    def submit_tick(self):
        return self._push.submit(self._tick_safely)

    def _tick_safely(self) -> None:
        try:
            self.tick()
        except Exception as exc:
            log.error("notification clock failed",
                      extra={"event": "notify", "error_code": type(exc).__name__})

    def tick(self) -> None:
        """Every minute: hourly, sweep expired sessions (and their push devices); flush held
        messages once quiet hours are over; bills from the bill hour and the digest from its
        time on its day (each checked once a day)."""
        now = self._clock()
        if self._sessions is not None and (self._swept_at is None
                                           or now - self._swept_at >= SWEEP_EVERY):
            self._swept_at = now
            gone = self._sessions.sweep_expired()
            if gone:
                log.info("expired sessions swept", extra={"event": "notify", "count": gone})
        with self._engine.connect() as conn:
            if notify_repo.count_devices(conn) == 0:
                return
            s = load_notify_settings(conn)
        local = now.astimezone(s.zone())
        today = local.date()
        if not schedule.is_quiet(s, local):
            self._flush(s, now)
        if self._bills_day != today and schedule.due(local, s.bill_time):
            with self._engine.connect() as conn:
                bills = triggers.bill_candidates(conn, today, s)
            self._dispatch("bills", bills, s, now)
            self._bills_day = today  # only once it ran, so a failure retries on the next tick
        if (self._digest_day != today and local.weekday() == s.digest_day
                and schedule.due(local, s.digest_time)):
            with self._engine.connect() as conn:
                digest = triggers.digest_candidate(conn, today,
                                                   store_settings.load_thresholds(conn))
            self._dispatch("digest", [digest], s, now)
            self._digest_day = today

    def _flush(self, s: NotifySettings, now: datetime) -> None:
        """Sends what quiet hours held: connection problems that resolved meanwhile are
        dropped; more than 3 messages in all become one summary."""
        with self._engine.connect() as conn:
            waiting = notify_repo.queued(conn)
            if not waiting:
                return
            still_broken = {c.key for c in triggers.connection_candidates(conn, now, s.zone())}
        with self._engine.begin() as conn:
            notify_repo.delete_queued(conn, [r["id"] for r in waiting])
        messages: list[Message] = []
        for r in waiting:
            if r["type"] == "connection" and r["key"] not in still_broken:
                continue
            try:
                data = json.loads(r["payload"])
                msg = Message(**data["message"])
                account_id, merchant = data.get("account_id"), data.get("merchant")
            except (TypeError, ValueError, KeyError, AttributeError):
                log.error("queued notification unreadable",
                          extra={"event": "notify", "error_code": "bad_queue_payload"})
                continue
            # Settings may have changed overnight: switched-off types and muted subjects are
            # dropped (their keys stay recorded, so they are never pushed later).
            if msg.type not in s.types or s.is_muted(account_id, merchant):
                continue
            messages.append(msg)
        if len(messages) > SUMMARY_OVER:
            counts: dict[str, int] = {}
            for m in messages:
                counts[m.type] = counts.get(m.type, 0) + 1
            self._push.deliver(content.away_summary(counts), types=frozenset(counts))
            return
        for msg in messages:
            self._push.deliver(msg)

    def _send(self, type_: str, messages: list[Message]) -> None:
        if type_ in content.SUMMARY_TYPES and len(messages) > SUMMARY_OVER:
            messages = [content.summary(type_, len(messages))]
        for msg in messages:
            self._push.deliver(msg)


async def notify_loop(notifier: Notifier, interval: float = TICK_SECONDS) -> None:
    """Started in the app lifespan, like the backup loop. The work runs on the push thread."""
    while True:
        pending = notifier.submit_tick()
        if isinstance(pending, Future):
            with contextlib.suppress(Exception):  # _tick_safely logs its own failures
                await asyncio.wrap_future(pending)
        await asyncio.sleep(interval)
