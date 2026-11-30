"""A consistent daily copy of the SQLite database, for file-level backups (e.g. Kopia).

Copying a live SQLite database file (plus its -wal/-shm journals) can capture a mismatched set.
SQLite's online backup API produces one self-contained file from a single consistent moment,
while the app keeps running. Copies land in <DATA_DIR>/backups/mintage-YYYY-MM-DD.db.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path

from sqlalchemy import Engine

log = logging.getLogger("mintage.backup")
PATTERN = "mintage-????-??-??.db"


def backup_dir(data_dir: Path) -> Path:
    return data_dir / "backups"


def make_backup(engine: Engine, dest_dir: Path, day: date, keep: int) -> Path | None:
    """Write the day's copy if missing, then keep the newest `keep`. Returns the new file."""
    if engine.dialect.name != "sqlite":
        return None  # Postgres: use pg_dump instead
    dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(dest_dir, 0o700)
    target = dest_dir / f"mintage-{day.isoformat()}.db"
    created = None
    if not target.exists():
        tmp = dest_dir / f".{target.name}.tmp"
        tmp.unlink(missing_ok=True)
        raw = engine.raw_connection()
        try:
            dst = sqlite3.connect(tmp)
            try:
                raw.driver_connection.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal
            finally:
                dst.close()
        finally:
            raw.close()
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)  # atomic: a half-written copy is never visible under its name
        created = target
    prune(dest_dir, keep)
    return created


def prune(dest_dir: Path, keep: int) -> None:
    for old in sorted(dest_dir.glob(PATTERN))[:-keep]:
        old.unlink(missing_ok=True)


def seconds_until(now: datetime, at: time) -> float:
    """Seconds from `now` (aware, UTC) to the next `at` (UTC), today or tomorrow."""
    target = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def _run(engine: Engine, dest_dir: Path, day: date, keep: int) -> None:
    try:
        made = make_backup(engine, dest_dir, day, keep)
        if made:
            log.info("database backup written", extra={"event": "backup"})
    except Exception as exc:  # never take the app down over a backup
        log.error("database backup failed", extra={"event": "backup",
                                                   "error_code": type(exc).__name__})


async def backup_loop(engine: Engine, data_dir: Path, at: time, keep: int,
                      clock: Callable[[], datetime]) -> None:
    dest = backup_dir(data_dir)
    # At startup, make today's copy if it's missing (e.g. first run after a deploy).
    await asyncio.to_thread(_run, engine, dest, clock().date(), keep)
    while True:
        await asyncio.sleep(seconds_until(clock(), at))
        await asyncio.to_thread(_run, engine, dest, clock().date(), keep)
