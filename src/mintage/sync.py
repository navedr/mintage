"""Pulls /transactions/sync into SQLite. One sync at a time, process-wide."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import Engine

from mintage import branding
from mintage.clock import iso, utcnow
from mintage.crypto import TokenCipher
from mintage.plaid_gateway import PlaidError
from mintage.store import repo

log = logging.getLogger("mintage.sync")

MUTATION_ERROR = "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"
MAX_RESTARTS = 3
INVESTMENT_HISTORY_DAYS = 730
INVESTMENT_OVERLAP_DAYS = 30
NO_INVESTMENTS_CODES = frozenset({
    "PRODUCTS_NOT_SUPPORTED", "NO_INVESTMENT_ACCOUNTS", "NO_INVESTMENT_AUTH", "INVALID_PRODUCT",
    "PRODUCT_NOT_ENABLED", "ADDITIONAL_CONSENT_REQUIRED",
})
ERROR_STATUS = {"ITEM_LOGIN_REQUIRED": "login_required", "PENDING_EXPIRATION": "pending_expiration"}


@dataclass
class SyncResult:
    item_id: int
    ok: bool
    added: int = 0
    modified: int = 0
    removed: int = 0
    error_code: str | None = None


@dataclass
class _Pages:
    added: list = field(default_factory=list)
    modified: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    accounts: list = field(default_factory=list)
    cursor: str | None = None


class SyncEngine:
    def __init__(self, engine: Engine, gateway, cipher: TokenCipher,
                 clock: Callable[[], datetime] = utcnow, branding_executor=None) -> None:
        self._engine = engine
        self._gateway = gateway
        self._cipher = cipher
        self._clock = clock
        self._lock = threading.Lock()
        # Branding contacts the bank's own website, which can be slow in ways no timeout fully
        # bounds (DNS, headers trickling in). It gets its own worker so it never holds the sync
        # lock or the sync executor: a slow site only delays that bank's logo.
        self._branding = branding_executor or ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="mintage-branding")
        self._branding_pending: set[int] = set()
        self._branding_lock = threading.Lock()
        self.on_finished: Callable[[], None] | None = None  # set by the app when push is on

    def sync_all(self, trigger: str) -> list[SyncResult]:
        with self._engine.connect() as conn:
            ids = [row.id for row in repo.list_items(conn)]
        return [self.sync_item(i, trigger) for i in ids]

    def sync_item(self, item_id: int, trigger: str) -> SyncResult:
        with self._lock:
            try:
                result = self._sync_locked(item_id, trigger)
            except Exception as exc:  # never let a sync crash the scheduler/webhook
                code = type(exc).__name__
                log.warning("sync failed", extra={"event": "sync", "item_id": item_id,
                                                  "trigger": trigger, "error_code": code})
                self._record_failure(item_id, trigger, iso(self._clock()), code)
                result = SyncResult(item_id, ok=False, error_code=code)
        self._finished()
        return result

    def _finished(self) -> None:
        """Tells the notifier a sync ended (it only queues a check; it never blocks here)."""
        if self.on_finished is None:
            return
        try:
            self.on_finished()
        except Exception as exc:
            log.warning("notification hook failed",
                        extra={"event": "notify", "error_code": type(exc).__name__})

    def _sync_locked(self, item_id: int, trigger: str) -> SyncResult:
        started = iso(self._clock())
        with self._engine.connect() as conn:
            item = repo.get_item(conn, item_id)
        if item is None or item.removed_at is not None:
            return SyncResult(item_id, ok=False, error_code="ITEM_NOT_FOUND")
        token = self._cipher.decrypt(item.access_token_enc)

        restarts = 0
        while True:
            try:
                pages = self._fetch_all(token, item.cursor)
                break
            except PlaidError as exc:
                if exc.error_code == MUTATION_ERROR and restarts < MAX_RESTARTS:
                    restarts += 1
                    continue
                log.info("sync plaid error",
                         extra={"event": "sync", "item_id": item_id,
                                "trigger": trigger, "error_code": exc.error_code})
                self._record_failure(item_id, trigger, started, exc.error_code)
                return SyncResult(item_id, ok=False, error_code=exc.error_code)

        finished = iso(self._clock())
        with self._engine.begin() as conn:
            repo.apply_sync(conn, item_id=item_id, accounts=pages.accounts, added=pages.added,
                            modified=pages.modified, removed=pages.removed,
                            cursor=pages.cursor, now=finished)
            repo.record_sync_run(conn, item_id=item_id, trigger=trigger, started_at=started,
                                 finished_at=finished, added=len(pages.added),
                                 modified=len(pages.modified), removed=len(pages.removed))
        log.info("sync ok", extra={"event": "sync", "item_id": item_id, "trigger": trigger,
                                   "count": len(pages.added) + len(pages.modified)})
        self._refresh_balances(item_id, token)
        self._sync_investments(item, token)
        self._schedule_branding(item_id)
        return SyncResult(item_id, ok=True, added=len(pages.added),
                          modified=len(pages.modified), removed=len(pages.removed))

    def _schedule_branding(self, item_id: int) -> None:
        with self._branding_lock:
            if item_id in self._branding_pending:
                return  # already queued or running for this bank
            self._branding_pending.add(item_id)
        self._branding.submit(self._refresh_branding, item_id)

    def _refresh_branding(self, item_id: int) -> None:
        try:
            branding.refresh_branding(self._engine, self._gateway, item_id, self._clock())
        except Exception as exc:  # branding is cosmetic; never fail anything over it
            log.warning("branding refresh failed", extra={"event": "branding", "item_id": item_id,
                                                          "error_code": type(exc).__name__})
        finally:
            with self._branding_lock:
                self._branding_pending.discard(item_id)

    def _refresh_balances(self, item_id: int, token: str) -> None:
        """Best-effort daily balances: /transactions/sync only returns accounts that had new
        transactions, so ask /accounts/get (free; Plaid's cached balances) every sync."""
        try:
            accounts = self._gateway.get_accounts(token)
            with self._engine.begin() as conn:
                repo.refresh_balances(conn, item_id=item_id, accounts=accounts,
                                      now=iso(self._clock()))
        except Exception as exc:  # balances are a refresh; never fail the sync over them
            code = exc.error_code if isinstance(exc, PlaidError) else type(exc).__name__
            log.warning("balance refresh failed",
                        extra={"event": "balances", "item_id": item_id, "error_code": code})

    def _sync_investments(self, item, token: str) -> None:
        """Best-effort: nothing in here may ever escape and affect the transactions result."""
        try:
            self._sync_investments_unsafe(item, token)
        except Exception as exc:
            log.warning("investments sync failed",
                        extra={"event": "investments", "item_id": item.id,
                               "error_code": type(exc).__name__})

    def _sync_investments_unsafe(self, item, token: str) -> None:
        if item.investments == "no":
            return
        today = self._clock().date()
        floor = today - timedelta(days=INVESTMENT_HISTORY_DAYS)
        if item.inv_synced_through:
            start = max(date.fromisoformat(item.inv_synced_through)
                        - timedelta(days=INVESTMENT_OVERLAP_DAYS), floor)
        else:
            start = floor
        try:
            h = self._gateway.get_holdings(token)
            txns, offset, total = [], 0, 0
            secs, accts = list(h.get("securities") or []), list(h.get("accounts") or [])
            while True:
                page = self._gateway.get_investment_transactions(token, start, today, offset)
                batch = page.get("investment_transactions") or []
                total = page.get("total_investment_transactions") or 0
                txns += batch
                secs += page.get("securities") or []
                accts += page.get("accounts") or []
                offset += len(batch)
                if not batch or offset >= total:
                    break
        except PlaidError as exc:
            if exc.error_code in NO_INVESTMENTS_CODES:
                with self._engine.begin() as conn:
                    repo.set_item_investments(conn, item.id, "no")
            log.info("investments unavailable", extra={"event": "investments", "item_id": item.id,
                                                       "error_code": exc.error_code})
            return
        if offset < total:  # partial fetch: applying would delete rows we simply didn't get
            log.warning("investments incomplete", extra={"event": "investments",
                                                         "item_id": item.id,
                                                         "reason": "incomplete_fetch"})
            return
        with self._engine.begin() as conn:
            repo.apply_investments(conn, item_id=item.id, accounts=accts, securities=secs,
                                   holdings=h.get("holdings") or [], transactions=txns,
                                   window_start=start, window_end=today,
                                   now=iso(self._clock()))

    def _fetch_all(self, token: str, cursor: str | None) -> _Pages:
        pages = _Pages(cursor=cursor)
        while True:
            resp = self._gateway.transactions_sync(token, pages.cursor)
            pages.added += resp.get("added") or []
            pages.modified += resp.get("modified") or []
            pages.removed += resp.get("removed") or []
            pages.accounts = resp.get("accounts") or pages.accounts
            pages.cursor = resp["next_cursor"]
            if not resp.get("has_more"):
                return pages

    def _record_failure(self, item_id: int, trigger: str, started: str, code: str) -> None:
        now = iso(self._clock())
        try:
            with self._engine.begin() as conn:
                if repo.get_item(conn, item_id) is None:
                    return
                repo.set_item_status(conn, item_id, ERROR_STATUS.get(code, "error"), code,
                                     last_sync_at=now)
                repo.record_sync_run(conn, item_id=item_id, trigger=trigger, started_at=started,
                                     finished_at=now, error_code=code)
        except Exception as exc:
            log.error("could not record sync failure",
                      extra={"event": "sync", "item_id": item_id, "error_code": type(exc).__name__})
