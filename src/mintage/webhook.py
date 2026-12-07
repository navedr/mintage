"""Plaid webhooks: ES256 JWT in the Plaid-Verification header, body SHA-256 bound, 5-min window."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable

import jwt
from fastmcp import FastMCP
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.plaid_gateway import PlaidError
from mintage.store import repo

log = logging.getLogger("mintage.webhook")
MAX_AGE_SECONDS = 300
MAX_BODY_BYTES = 64 * 1024
KEY_TTL_SECONDS = 3600
NEGATIVE_TTL_SECONDS = 300
MAX_NEGATIVE_ENTRIES = 1024
# Plaid lookups for keys we don't hold, across all kids. Anyone can send a webhook with a
# made-up kid, so without a shared budget each one costs a Plaid call and a worker thread.
# Plaid rotates keys rarely: real traffic needs a lookup or two an hour.
MAX_LOOKUPS_PER_WINDOW = 10
LOOKUP_WINDOW_SECONDS = 300
MAX_STALE_KEY_SECONDS = 24 * 3600
SYNC_EVENTS = frozenset({
    ("TRANSACTIONS", "SYNC_UPDATES_AVAILABLE"),
    ("HOLDINGS", "DEFAULT_UPDATE"),
    ("INVESTMENTS_TRANSACTIONS", "DEFAULT_UPDATE"),
})
ITEM_STATUS = {
    "PENDING_EXPIRATION": "pending_expiration",
    "PENDING_DISCONNECT": "pending_expiration",
    "LOGIN_REPAIRED": "ok",
}


class WebhookVerifier:
    def __init__(self, gateway, clock: Callable[[], float] = time.time) -> None:
        self._gateway = gateway
        self._clock = clock
        self._keys: dict[str, tuple[float, dict]] = {}
        self._failed: dict[str, float] = {}
        self._lookups: deque[float] = deque()  # start times of recent Plaid key lookups
        self._lock = threading.Lock()

    def _key(self, kid: str) -> dict | None:
        now = self._clock()
        with self._lock:
            cached = self._keys.get(kid)
            if cached is not None and now - cached[0] < KEY_TTL_SECONDS:
                return cached[1]
            failed_at = self._failed.get(kid)
            if failed_at is not None and now - failed_at < NEGATIVE_TTL_SECONDS:
                return None
            while self._lookups and now - self._lookups[0] >= LOOKUP_WINDOW_SECONDS:
                self._lookups.popleft()
            if len(self._lookups) >= MAX_LOOKUPS_PER_WINDOW:
                # Out of budget (likely forged kids): fail closed for unknown kids, but keep
                # accepting a key we already verified so real webhooks aren't starved, for
                # at most MAX_STALE_KEY_SECONDS so a key Plaid has retired can't live on.
                if cached is not None and now - cached[0] < MAX_STALE_KEY_SECONDS:
                    return cached[1]
                return None
            self._lookups.append(now)
        try:
            key = self._gateway.get_webhook_key(kid)
        except (PlaidError, KeyError):
            with self._lock:
                self._keys.pop(kid, None)
                self._remember_failure(kid, now)
            return None
        with self._lock:
            self._failed.pop(kid, None)
            self._keys[kid] = (now, key)
        return key

    def _remember_failure(self, kid: str, now: float) -> None:
        """Caller holds the lock. Keeps the negative cache at or below MAX_NEGATIVE_ENTRIES."""
        if kid not in self._failed and len(self._failed) >= MAX_NEGATIVE_ENTRIES:
            for k in [k for k, t in self._failed.items() if now - t >= NEGATIVE_TTL_SECONDS]:
                del self._failed[k]
            while len(self._failed) >= MAX_NEGATIVE_ENTRIES:
                del self._failed[next(iter(self._failed))]  # oldest insertion
        self._failed.pop(kid, None)
        self._failed[kid] = now

    def verify(self, body: bytes, token: str | None) -> bool:
        if not token:
            return False
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "ES256" or not header.get("kid"):
                return False
            jwk = self._key(header["kid"])
            if jwk is None or jwk.get("expired_at"):
                return False
            claims = jwt.decode(token, jwt.PyJWK(jwk, algorithm="ES256").key,
                                algorithms=["ES256"], options={"require": ["iat"],
                                                               "verify_aud": False})
        except jwt.PyJWTError:
            return False
        if self._clock() - claims["iat"] > MAX_AGE_SECONDS:
            return False
        expected = hashlib.sha256(body).hexdigest()
        return hmac.compare_digest(str(claims.get("request_body_sha256", "")), expected)


def _notify(on_status: Callable[[], None] | None) -> None:
    if on_status is None:
        return
    try:
        on_status()
    except Exception as exc:
        log.warning("notification hook failed",
                    extra={"event": "notify", "error_code": type(exc).__name__})


def handle_event(payload: dict, *, engine: Engine, sync, executor,
                 on_status: Callable[[], None] | None = None) -> str:
    kind, code = payload.get("webhook_type"), payload.get("webhook_code")
    with engine.connect() as conn:
        item = repo.get_item_by_plaid_id(conn, payload.get("item_id") or "")
    if item is None or item.removed_at is not None:
        return "unknown_item"

    if (kind, code) in SYNC_EVENTS:
        executor.submit(sync.sync_item, item.id, "webhook")
        return "sync"
    if kind == "ITEM" and code == "ERROR":
        err = (payload.get("error") or {}).get("error_code") or "ITEM_ERROR"
        status = "login_required" if err == "ITEM_LOGIN_REQUIRED" else "error"
        with engine.begin() as conn:
            repo.set_item_status(conn, item.id, status, err)
        _notify(on_status)
        return "status"
    if kind == "ITEM" and code in ITEM_STATUS:
        status = ITEM_STATUS[code]
        with engine.begin() as conn:
            repo.set_item_status(conn, item.id, status, None if status == "ok" else code)
        if status != "ok":
            # A repair is judged after its sync (SyncEngine.on_finished), on fresh data: now the
            # old failed runs would read as a new "isn't syncing" problem.
            _notify(on_status)
        if code == "LOGIN_REPAIRED":
            executor.submit(sync.sync_item, item.id, "webhook")
        return "status"
    return "ignored"


def register_webhook_route(mcp: FastMCP, *, verifier: WebhookVerifier, engine: Engine, sync,
                           executor, on_status: Callable[[], None] | None = None) -> None:
    @mcp.custom_route("/plaid/webhook", methods=["POST"])
    async def plaid_webhook(request: Request):
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY_BYTES):
            return JSONResponse({"error": "too_large"}, status_code=413)
        chunks: list[bytes] = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                return JSONResponse({"error": "too_large"}, status_code=413)
            chunks.append(chunk)
        body = b"".join(chunks)
        if not await run_in_threadpool(
            verifier.verify, body, request.headers.get("plaid-verification")
        ):
            log.warning("webhook rejected", extra={"event": "webhook", "reason": "bad_signature"})
            return JSONResponse({"error": "invalid_signature"}, status_code=401)
        try:
            payload = json.loads(body)
        except ValueError:
            return JSONResponse({"error": "bad_json"}, status_code=400)
        action = handle_event(payload, engine=engine, sync=sync, executor=executor,
                              on_status=on_status)
        log.info("webhook", extra={"event": "webhook", "reason": action,
                                   "status": payload.get("webhook_code")})
        return JSONResponse({"ok": True})
