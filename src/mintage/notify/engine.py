"""Decides what to notify and when. All of it runs on PushService's single thread: hooks and
the clock loop only submit work there, so notifications_sent has one writer."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Connection, Engine

from mintage.clock import iso, utcnow
from mintage.notify import content, triggers
from mintage.notify.push import Message, PushService
from mintage.notify.settings import NotifySettings, load_notify_settings
from mintage.notify.triggers import Candidate
from mintage.store import notify_repo
from mintage.store import settings as store_settings

log = logging.getLogger("mintage.notify")
SUMMARY_OVER = 3  # more than this many new messages of one type at once: one summary instead


class Notifier:
    def __init__(self, engine: Engine, push: PushService,
                 clock: Callable[[], datetime] = utcnow) -> None:
        self._engine = engine
        self._push = push
        self._clock = clock
        self._lock = threading.Lock()
        self._evaluation_queued = False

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
                 now: datetime) -> tuple[list[Candidate], list[Candidate]]:
        today = now.astimezone(s.zone()).date()
        thresholds = store_settings.load_thresholds(conn)
        return (triggers.alert_candidates(conn, today, s, thresholds),
                triggers.connection_candidates(conn, now, s.zone()))

    def evaluate(self) -> None:
        """Unusual charges, over-limit charges and connection problems."""
        now = self._clock()
        with self._engine.connect() as conn:
            if notify_repo.count_devices(conn) == 0:
                return
            s = load_notify_settings(conn)
            alerts, problems = self._current(conn, s, now)
            stored = notify_repo.sent_keys(conn, "conn:")
        resolved = stored - {c.key for c in problems}
        if resolved:  # fixed since: a later breakage notifies again
            with self._engine.begin() as conn:
                notify_repo.forget(conn, resolved)
        self._dispatch("alerts", alerts, s, now)
        self._dispatch("connection", problems, s, now)

    def baseline(self, conn: Connection) -> None:
        """Runs inside the transaction that adds the first device: everything that qualifies
        now is recorded as handled, so the new device gets only what happens next."""
        now = self._clock()
        s = load_notify_settings(conn)
        alerts, problems = self._current(conn, s, now)
        found = alerts + problems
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
        if loud:
            self._send(type_, [c.message for c in loud])

    def _send(self, type_: str, messages: list[Message]) -> None:
        if type_ in content.SUMMARY_TYPES and len(messages) > SUMMARY_OVER:
            messages = [content.summary(type_, len(messages))]
        for msg in messages:
            self._push.deliver(msg)
