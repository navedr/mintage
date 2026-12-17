from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from datetime import timedelta

import jwt
from fastmcp import FastMCP
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from mintage.admin.deps import AdminDeps
from mintage.admin.github import GitHubAuthError
from mintage.admin.sessions import (
    ABSOLUTE_TTL,
    LOGIN_COOKIE,
    SESSION_COOKIE,
    device_name,
)
from mintage.gmail.gateway import GoogleError

log = logging.getLogger("mintage.admin")
LOGIN_TTL = timedelta(minutes=10)


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def register_auth_routes(mcp: FastMCP, deps: AdminDeps) -> None:
    """The owner signs in with GitHub; allowlisted viewers sign in with Google."""
    github_uri = f"{deps.settings.base_url}/admin/callback"
    google_uri = deps.settings.google_login_redirect_uri
    google_on = bool(deps.settings.viewer_emails) and deps.google is not None
    key = deps.settings.jwt_signing_key

    def start(provider: str, authorize_url, redirect_uri: str) -> RedirectResponse:
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        # exp uses real time: PyJWT validates it against the real clock, not deps.clock.
        cookie = jwt.encode({"state": state, "verifier": verifier, "via": provider,
                             "exp": int(time.time() + LOGIN_TTL.total_seconds())},
                            key, algorithm="HS256")
        resp = RedirectResponse(authorize_url(
            state=state, code_challenge=_challenge(verifier), redirect_uri=redirect_uri),
            status_code=303)
        # Lax: must survive the top-level cross-site redirect back from the provider.
        resp.set_cookie(LOGIN_COOKIE, cookie, max_age=int(LOGIN_TTL.total_seconds()),
                        secure=True, httponly=True, samesite="lax", path="/")
        return resp

    def fail(status: int, reason: str) -> RedirectResponse:
        # status is kept for the log only: the browser goes back to the sign-in page, which
        # shows one plain sentence for "not_allowed", "cancelled" or "failed".
        log.warning("admin login failed",
                    extra={"event": "admin_login", "reason": reason, "status": status})
        shown = {"user_not_allowed": "not_allowed", "cancelled": "cancelled"}.get(reason, "failed")
        resp = RedirectResponse(f"/admin/login?error={shown}", status_code=303)
        resp.delete_cookie(LOGIN_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return resp

    def returned(request: Request, provider: str) -> tuple[str, str] | RedirectResponse:
        """(code, verifier) when this browser started this sign-in, or the failure response."""
        if request.query_params.get("error") == "access_denied":  # Cancel on the provider's page
            return fail(400, "cancelled")
        raw = request.cookies.get(LOGIN_COOKIE)
        code, state = request.query_params.get("code"), request.query_params.get("state")
        if not raw or not code or not state:
            return fail(400, "missing_params")
        try:
            data = jwt.decode(raw, key, algorithms=["HS256"])
        except jwt.PyJWTError:
            return fail(400, "bad_login_cookie")
        if data.get("via") != provider or not hmac.compare_digest(
                state.encode(), data.get("state", "").encode()):
            return fail(400, "state_mismatch")
        return code, data["verifier"]

    def signed_in(request: Request, viewer: str | None = None) -> RedirectResponse:
        raw_session, session = deps.sessions.create(
            device=device_name(request.headers.get("user-agent")), viewer=viewer)
        resp = RedirectResponse("/admin", status_code=303)
        resp.set_cookie(SESSION_COOKIE, raw_session, max_age=int(ABSOLUTE_TTL.total_seconds()),
                        secure=True, httponly=True, samesite="lax", path="/")
        resp.delete_cookie(LOGIN_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        log.info("admin login", extra={"event": "admin_login", "reason": session.role})
        return resp

    # /admin/login itself is the React sign-in page (served by the SPA); its buttons come here.
    @mcp.custom_route("/admin/login/github", methods=["GET"])
    async def github_login(request: Request):
        return start("github", deps.github.authorize_url, github_uri)

    @mcp.custom_route("/admin/callback", methods=["GET"])
    async def github_callback(request: Request):
        back = returned(request, "github")
        if isinstance(back, RedirectResponse):
            return back
        code, verifier = back
        try:
            token = await deps.github.exchange_code(code=code, code_verifier=verifier,
                                                    redirect_uri=github_uri)
            user_id = await deps.github.fetch_user_id(token)
        except GitHubAuthError:
            return fail(400, "github_error")
        if user_id != deps.settings.allowed_github_user_id:
            return fail(403, "user_not_allowed")
        return signed_in(request)

    # Public: the sign-in page asks which buttons to show.
    @mcp.custom_route("/admin/api/sign-in", methods=["GET"])
    async def sign_in_options(request: Request):
        return JSONResponse({"google": google_on})

    if not google_on:
        return

    @mcp.custom_route("/admin/login/google", methods=["GET"])
    async def google_login(request: Request):
        return start("google", deps.google.login_url, google_uri)

    @mcp.custom_route("/admin/login/google/callback", methods=["GET"])
    async def google_callback(request: Request):
        back = returned(request, "google")
        if isinstance(back, RedirectResponse):
            return back
        code, verifier = back
        try:
            email = await run_in_threadpool(deps.google.login_email, code=code,
                                            code_verifier=verifier, redirect_uri=google_uri)
        except GoogleError:
            return fail(400, "google_error")
        if email not in deps.settings.viewer_emails:
            return fail(403, "user_not_allowed")
        return signed_in(request, viewer=email)
