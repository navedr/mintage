"""Admin browser sessions. Only SHA-256 hashes of session IDs are stored.

Every session lasts 30 minutes idle / 8 hours, the installed app's too. Push notifications do
not depend on a session: they keep arriving after it ends (see notify_repo).

A session belongs to the owner or to a viewer, who may only look at the finance pages (see
api_guard). A session works only while the settings still let its account in (role_for)."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Connection, Engine, Integer, String, cast, delete, select, update

from mintage.clock import iso, parse_iso, utcnow
from mintage.store import dialect
from mintage.store.schema import admin_sessions, meta

SESSION_COOKIE = "__Host-mintage_admin"
LOGIN_COOKIE = "__Host-mintage_login"
ABSOLUTE_TTL = timedelta(hours=8)
IDLE_TTL = timedelta(minutes=30)
OWNER = "owner"
VIEWER = "viewer"
SESSION_ID_KEY = "admin_session_id"  # monotonic counter in `meta`; ids are never reused

# First match wins. Android before Linux (Android user agents also say Linux).
_PLATFORMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
              ("Macintosh", "Mac"), ("Windows", "Windows"), ("Linux", "Linux"))
# Edge and Chrome before Safari: their user agents also say Safari.
_BROWSERS = (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"),
             ("CriOS/", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))


@dataclass(frozen=True)
class AdminSession:
    id_hash: str
    csrf_token: str
    id: int | None = None
    role: str = VIEWER  # the lesser role unless stated

    @property
    def is_owner(self) -> bool:
        return self.role == OWNER


def hash_session_id(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def device_name(user_agent: str | None) -> str:
    """A short label like "iPhone · Safari". Only fixed words come out, never UA text."""
    ua = user_agent or ""
    platform = next((name for token, name in _PLATFORMS if token in ua), "Device")
    browser = next((name for token, name in _BROWSERS if token in ua), None)
    if browser is None:  # the installed iOS app's user agent has no browser token
        browser = "Safari" if platform in ("iPhone", "iPad") else "Browser"
    return f"{platform} · {browser}"


def _expired(row, now: datetime) -> bool:
    # created_at + ABSOLUTE_TTL as well as expires_at: sessions from when "Remember this device"
    # existed carry a 90-day expires_at, and must end like any other.
    return (now >= parse_iso(row.expires_at)
            or now >= parse_iso(row.created_at) + ABSOLUTE_TTL
            or now - parse_iso(row.last_seen_at) >= IDLE_TTL)


def _next_session_id(conn: Connection) -> int:
    """Bumps the counter with this transaction's first write, so concurrent sign-ins
    serialize on SQLite's write lock and no id is ever handed out twice."""
    dialect.insert_ignore(conn, meta, key=["key"], row={"key": SESSION_ID_KEY, "value": "0"})
    conn.execute(update(meta).where(meta.c.key == SESSION_ID_KEY)
                 .values(value=cast(cast(meta.c.value, Integer) + 1, String)))
    return int(conn.execute(select(meta.c.value).where(meta.c.key == SESSION_ID_KEY)).scalar_one())


def _delete_sessions(conn: Connection, where) -> int:
    return conn.execute(delete(admin_sessions).where(where)).rowcount


class SessionStore:
    def __init__(self, engine: Engine, clock: Callable[[], datetime] = utcnow,
                 viewers: frozenset[str] = frozenset(), owner_email: str = "") -> None:
        self._engine = engine
        self._clock = clock
        self._viewers = viewers
        self._owner_email = owner_email

    def role_for(self, google_email: str | None) -> str | None:
        """What this Google account (None: the owner's GitHub account) may be, or None. The
        owner uses one or the other: GitHub only while no owner address is set."""
        if google_email is None:
            return None if self._owner_email else OWNER
        if google_email and google_email == self._owner_email:
            return OWNER
        return VIEWER if google_email in self._viewers else None

    def create(self, *, device: str | None = None,
               google_email: str | None = None) -> tuple[str, AdminSession]:
        """A session for an account role_for lets in; None means the owner's GitHub account."""
        role = self.role_for(google_email)
        if role is None:
            raise ValueError("this account may not sign in")
        raw = secrets.token_urlsafe(32)
        now = self._clock()
        with self._engine.begin() as conn:
            session = AdminSession(hash_session_id(raw), secrets.token_urlsafe(32),
                                   _next_session_id(conn), role)
            conn.execute(admin_sessions.insert().values(
                id_hash=session.id_hash, csrf_token=session.csrf_token, created_at=iso(now),
                last_seen_at=iso(now), expires_at=iso(now + ABSOLUTE_TTL), id=session.id,
                remembered=False, device_name=device, role=role,
                google_email=google_email))
        return raw, session

    def lookup(self, raw: str | None) -> AdminSession | None:
        if not raw:
            return None
        id_hash = hash_session_id(raw)
        now = self._clock()
        with self._engine.begin() as conn:
            row = conn.execute(
                select(admin_sessions).where(admin_sessions.c.id_hash == id_hash)).first()
            if row is None:
                return None
            if _expired(row, now) or not self._allowed(row):
                _delete_sessions(conn, admin_sessions.c.id_hash == id_hash)
                return None
            conn.execute(update(admin_sessions).where(admin_sessions.c.id_hash == id_hash)
                         .values(last_seen_at=iso(now)))
            return AdminSession(row.id_hash, row.csrf_token, row.id, row.role)

    def _allowed(self, row) -> bool:
        return row.role is not None and row.role == self.role_for(row.google_email)

    def destroy(self, raw: str | None) -> None:
        """Logout. Push devices stay: notifications are turned off in Settings → Notifications."""
        if raw:
            with self._engine.begin() as conn:
                _delete_sessions(conn, admin_sessions.c.id_hash == hash_session_id(raw))

    def sweep_expired(self) -> int:
        """Deletes sessions that expired without being looked up again. Returns how many went.
        Run hourly by the clock loop."""
        now = self._clock()
        with self._engine.begin() as conn:
            rows = conn.execute(select(admin_sessions)).all()
            stale = [r.id_hash for r in rows if _expired(r, now)]
            return _delete_sessions(conn, admin_sessions.c.id_hash.in_(stale)) if stale else 0
