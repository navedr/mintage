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
from starlette.requests import Request
from starlette.responses import RedirectResponse

from mintage.admin.deps import AdminDeps, csrf_ok, current_session, render
from mintage.admin.github import GitHubAuthError
from mintage.admin.sessions import ABSOLUTE_TTL, LOGIN_COOKIE, SESSION_COOKIE

log = logging.getLogger("mintage.admin")
LOGIN_TTL = timedelta(minutes=10)


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def register_auth_routes(mcp: FastMCP, deps: AdminDeps) -> None:
    redirect_uri = f"{deps.settings.base_url}/admin/callback"
    key = deps.settings.jwt_signing_key

    # /admin/login itself is the React sign-in page (served by the SPA); its button comes here.
    @mcp.custom_route("/admin/login/github", methods=["GET"])
    async def login(request: Request):
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        # exp uses real time: PyJWT validates it against the real clock, not deps.clock.
        cookie = jwt.encode({"state": state, "verifier": verifier,
                             "exp": int(time.time() + LOGIN_TTL.total_seconds())},
                            key, algorithm="HS256")
        resp = RedirectResponse(deps.github.authorize_url(
            state=state, code_challenge=_challenge(verifier), redirect_uri=redirect_uri),
            status_code=303)
        # Lax: must survive the top-level cross-site redirect back from github.com.
        resp.set_cookie(LOGIN_COOKIE, cookie, max_age=int(LOGIN_TTL.total_seconds()),
                        secure=True, httponly=True, samesite="lax", path="/")
        return resp

    @mcp.custom_route("/admin/callback", methods=["GET"])
    async def callback(request: Request):
        def fail(status: int, reason: str):
            # status is kept for the log only: the browser goes back to the sign-in page, which
            # shows one plain sentence for "not_allowed", "cancelled" or "failed".
            log.warning("admin login failed",
                        extra={"event": "admin_login", "reason": reason, "status": status})
            shown = {"user_not_allowed": "not_allowed", "cancelled": "cancelled"}.get(reason,
                                                                                     "failed")
            resp = RedirectResponse(f"/admin/login?error={shown}", status_code=303)
            resp.delete_cookie(LOGIN_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
            return resp

        if request.query_params.get("error") == "access_denied":  # Cancel on GitHub's page
            return fail(400, "cancelled")
        raw = request.cookies.get(LOGIN_COOKIE)
        code, state = request.query_params.get("code"), request.query_params.get("state")
        if not raw or not code or not state:
            return fail(400, "missing_params")
        try:
            data = jwt.decode(raw, key, algorithms=["HS256"])
        except jwt.PyJWTError:
            return fail(400, "bad_login_cookie")
        if not hmac.compare_digest(state, data.get("state", "")):
            return fail(400, "state_mismatch")
        try:
            token = await deps.github.exchange_code(code=code, code_verifier=data["verifier"],
                                                    redirect_uri=redirect_uri)
            user_id = await deps.github.fetch_user_id(token)
        except GitHubAuthError:
            return fail(400, "github_error")
        if user_id != deps.settings.allowed_github_user_id:
            return fail(403, "user_not_allowed")

        raw_session, _ = deps.sessions.create()
        resp = RedirectResponse("/admin", status_code=303)
        resp.set_cookie(SESSION_COOKIE, raw_session, max_age=int(ABSOLUTE_TTL.total_seconds()),
                        secure=True, httponly=True, samesite="lax", path="/")
        resp.delete_cookie(LOGIN_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        log.info("admin login", extra={"event": "admin_login"})
        return resp

    @mcp.custom_route("/admin/logout", methods=["POST"])
    async def logout(request: Request):
        session = current_session(deps, request)
        form = await request.form()
        if session is None or not csrf_ok(deps, request, session, form.get("csrf")):
            return render(deps, "message.html", status_code=403, title="Forbidden",
                          message="Invalid or expired request.")
        deps.sessions.destroy(request.cookies.get(SESSION_COOKIE))
        resp = RedirectResponse("/admin/login?signed_out=1", status_code=303)
        resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return resp
