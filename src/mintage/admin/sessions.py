"""Admin browser sessions. Only SHA-256 hashes of session IDs are stored.

Ordinary sessions last 30 minutes idle / 8 hours. A "remembered" session (signing in from the
installed app with "Remember this device") lasts 30 days idle / 90 days."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import Connection, Engine, Integer, String, cast, delete, select, update

from mintage.clock import iso, parse_iso, utcnow
from mintage.store import dialect
from mintage.store.schema import admin_sessions, meta, push_devices

SESSION_COOKIE = "__Host-mintage_admin"
LOGIN_COOKIE = "__Host-mintage_login"
ABSOLUTE_TTL = timedelta(hours=8)
IDLE_TTL = timedelta(minutes=30)
REMEMBER_ABSOLUTE_TTL = timedelta(days=90)
REMEMBER_IDLE_TTL = timedelta(days=30)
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
    remembered: bool = False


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


def _ttls(remembered: bool) -> tuple[timedelta, timedelta]:
    return ((REMEMBER_IDLE_TTL, REMEMBER_ABSOLUTE_TTL) if remembered
            else (IDLE_TTL, ABSOLUTE_TTL))


def _expired(row, now: datetime) -> bool:
    idle, _ = _ttls(bool(row.remembered))
    return now >= parse_iso(row.expires_at) or now - parse_iso(row.last_seen_at) >= idle


def _next_session_id(conn: Connection) -> int:
    """Bumps the counter with this transaction's first write, so concurrent sign-ins
    serialize on SQLite's write lock and no id is ever handed out twice."""
    dialect.insert_ignore(conn, meta, key=["key"], row={"key": SESSION_ID_KEY, "value": "0"})
    conn.execute(update(meta).where(meta.c.key == SESSION_ID_KEY)
                 .values(value=cast(cast(meta.c.value, Integer) + 1, String)))
    return int(conn.execute(select(meta.c.value).where(meta.c.key == SESSION_ID_KEY)).scalar_one())


def _delete_sessions(conn: Connection, where) -> int:
    """Deletes sessions and the push devices they subscribed (a device lives as long as its
    session)."""
    ids = [i for i in conn.execute(select(admin_sessions.c.id).where(where)).scalars()
           if i is not None]
    gone = conn.execute(delete(admin_sessions).where(where)).rowcount
    if ids:
        conn.execute(delete(push_devices).where(push_devices.c.session_id.in_(ids)))
    return gone


class SessionStore:
    def __init__(self, engine: Engine, clock: Callable[[], datetime] = utcnow) -> None:
        self._engine = engine
        self._clock = clock

    def create(self, *, remember: bool = False,
               device: str | None = None) -> tuple[str, AdminSession]:
        raw = secrets.token_urlsafe(32)
        now = self._clock()
        _, absolute = _ttls(remember)
        with self._engine.begin() as conn:
            session = AdminSession(hash_session_id(raw), secrets.token_urlsafe(32),
                                   _next_session_id(conn), remember)
            conn.execute(admin_sessions.insert().values(
                id_hash=session.id_hash, csrf_token=session.csrf_token, created_at=iso(now),
                last_seen_at=iso(now), expires_at=iso(now + absolute), id=session.id,
                remembered=remember, device_name=device))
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
            if _expired(row, now):
                _delete_sessions(conn, admin_sessions.c.id_hash == id_hash)
                return None
            conn.execute(update(admin_sessions).where(admin_sessions.c.id_hash == id_hash)
                         .values(last_seen_at=iso(now)))
            return AdminSession(row.id_hash, row.csrf_token, row.id, bool(row.remembered))

    def remember(self, raw: str | None) -> Literal["upgraded", "already"] | Literal[False]:
        """Upgrades a live session to a remembered one (the installed app does this after sign-in,
        since the flag does not survive iOS's GitHub round trip). Expiry is measured from
        created_at. Returns "upgraded" when it changed the row, "already" when it was remembered,
        and False for a missing or expired session, which is never revived."""
        if not raw:
            return False
        id_hash = hash_session_id(raw)
        now = self._clock()
        with self._engine.begin() as conn:
            row = conn.execute(
                select(admin_sessions).where(admin_sessions.c.id_hash == id_hash)).first()
            if row is None:
                return False
            if _expired(row, now):
                _delete_sessions(conn, admin_sessions.c.id_hash == id_hash)
                return False
            if row.remembered:
                return "already"
            conn.execute(update(admin_sessions).where(admin_sessions.c.id_hash == id_hash)
                         .values(remembered=True, last_seen_at=iso(now),
                                 expires_at=iso(parse_iso(row.created_at)
                                                + REMEMBER_ABSOLUTE_TTL)))
        return "upgraded"

    def remembered_sessions(self) -> list[dict]:
        """Live remembered sessions, most recently used first."""
        now = self._clock()
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(admin_sessions).where(admin_sessions.c.remembered.is_(True),
                                             admin_sessions.c.id.is_not(None))
                .order_by(admin_sessions.c.last_seen_at.desc(), admin_sessions.c.id.desc())
            ).all()
        return [{"id": r.id, "name": r.device_name or "Unknown device",
                 "created_at": r.created_at, "last_used_at": r.last_seen_at}
                for r in rows
                if now < parse_iso(r.expires_at)
                and now - parse_iso(r.last_seen_at) < REMEMBER_IDLE_TTL]

    def destroy_by_id(self, session_id: int) -> bool:
        """Signs a device out: deletes the session and every push device it subscribed."""
        with self._engine.begin() as conn:
            return _delete_sessions(conn, admin_sessions.c.id == session_id) > 0

    def destroy(self, raw: str | None) -> None:
        """Logout: the session and its push devices go."""
        if raw:
            with self._engine.begin() as conn:
                _delete_sessions(conn, admin_sessions.c.id_hash == hash_session_id(raw))

    def sweep_expired(self) -> int:
        """Deletes sessions that expired without being looked up again, and push devices whose
        session no longer exists. Returns how many sessions went. Run hourly by the clock loop."""
        now = self._clock()
        with self._engine.begin() as conn:
            rows = conn.execute(select(admin_sessions)).all()
            stale = [r.id_hash for r in rows if _expired(r, now)]
            gone = _delete_sessions(conn, admin_sessions.c.id_hash.in_(stale)) if stale else 0
            live = select(admin_sessions.c.id).where(admin_sessions.c.id.is_not(None))
            conn.execute(delete(push_devices).where(
                (push_devices.c.session_id.is_(None)) | push_devices.c.session_id.not_in(live)))
        return gone
