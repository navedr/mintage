"""Admin browser sessions. Only SHA-256 hashes of session IDs are stored."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, delete, select, update

from mintage.clock import iso, parse_iso, utcnow
from mintage.store.schema import admin_sessions

SESSION_COOKIE = "__Host-mintage_admin"
LOGIN_COOKIE = "__Host-mintage_login"
ABSOLUTE_TTL = timedelta(hours=8)
IDLE_TTL = timedelta(minutes=30)


@dataclass(frozen=True)
class AdminSession:
    id_hash: str
    csrf_token: str


def hash_session_id(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class SessionStore:
    def __init__(self, engine: Engine, clock: Callable[[], datetime] = utcnow) -> None:
        self._engine = engine
        self._clock = clock

    def create(self) -> tuple[str, AdminSession]:
        raw = secrets.token_urlsafe(32)
        session = AdminSession(hash_session_id(raw), secrets.token_urlsafe(32))
        now = self._clock()
        with self._engine.begin() as conn:
            conn.execute(admin_sessions.insert().values(
                id_hash=session.id_hash, csrf_token=session.csrf_token, created_at=iso(now),
                last_seen_at=iso(now), expires_at=iso(now + ABSOLUTE_TTL)))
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
            if now >= parse_iso(row.expires_at) or now - parse_iso(row.last_seen_at) >= IDLE_TTL:
                conn.execute(delete(admin_sessions).where(admin_sessions.c.id_hash == id_hash))
                return None
            conn.execute(update(admin_sessions).where(admin_sessions.c.id_hash == id_hash)
                         .values(last_seen_at=iso(now)))
            return AdminSession(row.id_hash, row.csrf_token)

    def destroy(self, raw: str | None) -> None:
        if raw:
            with self._engine.begin() as conn:
                conn.execute(delete(admin_sessions)
                             .where(admin_sessions.c.id_hash == hash_session_id(raw)))
