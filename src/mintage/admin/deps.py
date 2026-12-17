from __future__ import annotations

import hmac
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.sessions import SESSION_COOKIE, AdminSession, SessionStore
from mintage.config import Settings
from mintage.crypto import TokenCipher


@dataclass
class AdminDeps:
    settings: Settings
    engine: Engine
    sessions: SessionStore
    github: object
    gateway: object
    sync: object
    cipher: TokenCipher
    executor: object
    clock: Callable[[], datetime]
    google: object = None
    push: object = None
    notifier: object = None


def current_session(deps: AdminDeps, request: Request) -> AdminSession | None:
    return deps.sessions.lookup(request.cookies.get(SESSION_COOKIE))


def csrf_ok(deps: AdminDeps, request: Request, session: AdminSession, supplied: str | None) -> bool:
    if request.headers.get("origin") != deps.settings.origin:
        return False
    return bool(supplied) and hmac.compare_digest(supplied, session.csrf_token)


def json_error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def api_guard(deps: AdminDeps, request: Request, *, mutate: bool,
              viewer: bool = False) -> AdminSession | JSONResponse:
    """Session for an authorized API call, or the JSON error response to return. Owner only,
    unless the route opts in with viewer=True."""
    session = current_session(deps, request)
    if session is None:
        # A cookie that no longer maps to a session means it timed out; the sign-in page says so.
        expired = bool(request.cookies.get(SESSION_COOKIE))
        return json_error(401, "session_expired" if expired else "unauthenticated")
    if not (session.is_owner or viewer):
        return json_error(403, "owner_only")
    if mutate and not csrf_ok(deps, request, session, request.headers.get("x-csrf-token")):
        return json_error(403, "forbidden")
    return session
