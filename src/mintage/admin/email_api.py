"""Connect, list, hide and remove Gmail accounts. Owner-only; mutations are CSRF-checked."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import threading
import time

from cryptography.fernet import InvalidToken
from fastmcp import FastMCP
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from mintage.admin.deps import AdminDeps, api_guard, current_session, json_error
from mintage.clock import iso
from mintage.gmail.gateway import GRANTED_OK, READONLY_SCOPE, GoogleError
from mintage.store import email_repo

log = logging.getLogger("mintage.admin")
EMAIL_PAGE = "/admin/settings/email"
PENDING_TTL_SECONDS = 600
MAX_PENDING = 20
OK = {"ok": True}


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def register_email_api(mcp: FastMCP, deps: AdminDeps) -> None:
    enabled = deps.settings.email_enabled and deps.google is not None

    def accounts_payload() -> dict:
        if not enabled:
            return {"enabled": False, "accounts": []}
        with deps.engine.connect() as conn:
            rows = email_repo.active_accounts(conn)
        return {"enabled": True, "accounts": [
            {"id": r["id"], "address": r["address"], "status": r["status"],
             "error_code": r["error_code"], "hidden": bool(r["hidden"]),
             "created_at": r["created_at"]} for r in rows]}

    @mcp.custom_route("/admin/api/email", methods=["GET"])
    async def list_email(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        return JSONResponse(accounts_payload())

    if not enabled:
        return

    redirect_uri = deps.settings.google_redirect_uri
    pending: dict[str, tuple[str, str, float]] = {}  # state -> (session hash, verifier, expiry)
    lock = threading.Lock()

    def prune(now: float) -> None:
        for key in [k for k, v in pending.items() if v[2] <= now]:
            del pending[key]

    def done(result: str) -> RedirectResponse:
        return RedirectResponse(f"{EMAIL_PAGE}?{result}", status_code=303)

    @mcp.custom_route("/admin/api/email/connect", methods=["POST"])
    async def connect(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        now = time.monotonic()
        with lock:
            prune(now)
            if len(pending) >= MAX_PENDING:
                return json_error(429, "too_many_pending")
            pending[state] = (guard.id_hash, verifier, now + PENDING_TTL_SECONDS)
        return JSONResponse({"url": deps.google.authorize_url(
            state=state, code_challenge=_challenge(verifier), redirect_uri=redirect_uri)})

    async def revoke_refused(refresh_token: str) -> None:
        """Hand back a grant Mintage won't keep. If Google doesn't confirm, say so in the log:
        the grant stays listed under the Google account's third-party access until removed."""
        if not await run_in_threadpool(deps.google.revoke, refresh_token):
            log.warning("gmail revoke failed", extra={"event": "gmail_connect",
                                                      "reason": "revoke_failed"})

    @mcp.custom_route("/admin/google/callback", methods=["GET"])
    async def callback(request: Request):
        def fail(reason: str, shown: str = "failed") -> RedirectResponse:
            log.warning("gmail connect failed", extra={"event": "gmail_connect",
                                                       "reason": reason})
            return done(f"error={shown}")

        session = current_session(deps, request)
        if session is None or not session.is_owner:
            return RedirectResponse("/admin/login", status_code=303)
        params = request.query_params
        with lock:
            prune(time.monotonic())
            entry = pending.pop(params.get("state", ""), None)
        if entry is None or not hmac.compare_digest(entry[0], session.id_hash):
            return fail("state_mismatch")
        if params.get("error"):
            return fail("google_error", "cancelled" if params["error"] == "access_denied"
                        else "failed")
        code = params.get("code")
        if not code:
            return fail("missing_code")
        try:
            tokens = await run_in_threadpool(deps.google.exchange_code, code=code,
                                             code_verifier=entry[1], redirect_uri=redirect_uri)
        except GoogleError:
            return fail("exchange_failed")
        granted = set(str(tokens.get("scope", "")).split())
        if READONLY_SCOPE not in granted or not granted <= GRANTED_OK:
            await revoke_refused(tokens["refresh_token"])
            return fail("scope", "scope")
        try:
            address = await run_in_threadpool(deps.google.userinfo_email, tokens["access_token"])
        except GoogleError:
            await revoke_refused(tokens["refresh_token"])
            return fail("userinfo_failed")
        # An existing address gets the new token. The old one is NOT revoked: revoking any
        # token of a Google grant revokes the whole grant, including the new token.
        with deps.engine.begin() as conn:
            account_id = email_repo.upsert_account(
                conn, address=address, refresh_token_enc=deps.cipher.encrypt(
                    tokens["refresh_token"]), now=iso(deps.clock()))
        log.info("gmail connected", extra={"event": "gmail_connect",
                                           "email_account_id": account_id})
        return done("connected=1")

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @mcp.custom_route("/admin/api/email/{account_id:int}/hidden", methods=["POST"])
    async def set_hidden(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        hidden = (await _body(request)).get("hidden")
        if not isinstance(hidden, bool):
            return json_error(400, "bad_hidden")
        with deps.engine.begin() as conn:
            found = email_repo.set_hidden(conn, request.path_params["account_id"], hidden)
        return JSONResponse(OK) if found else json_error(404, "unknown_email_account")

    @mcp.custom_route("/admin/api/email/{account_id:int}/remove", methods=["POST"])
    async def remove(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        account_id = request.path_params["account_id"]
        with deps.engine.connect() as conn:
            row = email_repo.get_active(conn, account_id)
        if row is None:
            return json_error(404, "unknown_email_account")
        if row["refresh_token_enc"]:
            try:
                token = deps.cipher.decrypt(row["refresh_token_enc"])
            except InvalidToken:
                token = None
                log.warning("gmail token unreadable", extra={
                    "event": "gmail_remove", "email_account_id": account_id,
                    "error_code": "token_unreadable"})
            if token is not None:
                revoked = await run_in_threadpool(deps.google.revoke, token)
                if not revoked:
                    log.warning("gmail revoke failed", extra={"event": "gmail_remove",
                                                              "email_account_id": account_id})
        with deps.engine.begin() as conn:
            email_repo.mark_removed(conn, account_id, iso(deps.clock()))
        log.info("gmail removed", extra={"event": "gmail_remove", "email_account_id": account_id})
        return JSONResponse(OK)
