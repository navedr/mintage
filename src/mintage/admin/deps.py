from __future__ import annotations

import hmac
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from jinja2 import Environment, PackageLoader, select_autoescape
from sqlalchemy import Engine
from starlette.datastructures import FormData
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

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
    templates: Environment
    clock: Callable[[], datetime]


def make_templates() -> Environment:
    return Environment(loader=PackageLoader("mintage", "admin/templates"),
                       autoescape=select_autoescape(["html"]))


def render(deps: AdminDeps, name: str, status_code: int = 200, **ctx) -> HTMLResponse:
    return HTMLResponse(deps.templates.get_template(name).render(**ctx), status_code=status_code)


def current_session(deps: AdminDeps, request: Request) -> AdminSession | None:
    return deps.sessions.lookup(request.cookies.get(SESSION_COOKIE))


def csrf_ok(deps: AdminDeps, request: Request, session: AdminSession, supplied: str | None) -> bool:
    if request.headers.get("origin") != deps.settings.origin:
        return False
    return bool(supplied) and hmac.compare_digest(supplied, session.csrf_token)


async def form_guard(
    deps: AdminDeps, request: Request
) -> tuple[AdminSession, FormData] | tuple[None, None]:
    """(session, form) for a valid, CSRF-checked form POST; (None, None) otherwise."""
    session = current_session(deps, request)
    form = await request.form()
    if session is None or not csrf_ok(deps, request, session, form.get("csrf")):
        return None, None
    return session, form


def json_error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def api_guard(deps: AdminDeps, request: Request, *, mutate: bool) -> AdminSession | JSONResponse:
    """Session for an authorized API call, or the JSON error response to return."""
    session = current_session(deps, request)
    if session is None:
        # A cookie that no longer maps to a session means it timed out; the sign-in page says so.
        expired = bool(request.cookies.get(SESSION_COOKIE))
        return json_error(401, "session_expired" if expired else "unauthenticated")
    if mutate and not csrf_ok(deps, request, session, request.headers.get("x-csrf-token")):
        return json_error(403, "forbidden")
    return session
