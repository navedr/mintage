"""Reads and writes for push devices, sent-notification keys and the quiet-hours queue.
Callers own the transaction."""

from __future__ import annotations

import json
from collections.abc import Iterable

from sqlalchemy import Connection, RowMapping, delete, func, select, update

from mintage.store import dialect
from mintage.store.schema import notification_queue as q
from mintage.store.schema import notifications_sent as s
from mintage.store.schema import push_devices as d

TYPES = ("alerts", "connection", "bills", "digest", "refunds")
_CHUNK = 500  # keys per IN (...) query


def count_devices(conn: Connection) -> int:
    return int(conn.execute(select(func.count()).select_from(d)).scalar_one())


def upsert_device(conn: Connection, *, endpoint: str, keys_enc: str, name: str,
                  session_id: int | None, now: str, types: list[str] | None = None) -> int:
    """A new device, or the same endpoint subscribing again: new keys, failures cleared."""
    values = {"keys_enc": keys_enc, "name": name, "session_id": session_id, "failures": 0,
              "disabled_reason": None}
    if types is not None:
        values["types"] = json.dumps([t for t in TYPES if t in types])
    row = conn.execute(select(d.c.id).where(d.c.endpoint == endpoint)).first()
    if row is not None:
        conn.execute(update(d).where(d.c.id == row.id).values(**values))
        return int(row.id)
    values.setdefault("types", json.dumps(list(TYPES)))
    result = conn.execute(d.insert().values(endpoint=endpoint, created_at=now, **values))
    return int(result.inserted_primary_key[0])


def device_types(row: RowMapping) -> list[str]:
    try:
        value = json.loads(row["types"])
    except (TypeError, ValueError):
        return list(TYPES)
    return [t for t in TYPES if t in value] if isinstance(value, list) else list(TYPES)


def list_devices(conn: Connection) -> list[RowMapping]:
    return list(conn.execute(select(d).order_by(d.c.id)).mappings())


def get_device(conn: Connection, device_id: int) -> RowMapping | None:
    return conn.execute(select(d).where(d.c.id == device_id)).mappings().first()


def active_devices(conn: Connection) -> list[RowMapping]:
    return list(conn.execute(select(d).where(d.c.disabled_reason.is_(None))
                             .order_by(d.c.id)).mappings())


def set_types(conn: Connection, device_id: int, types: list[str]) -> bool:
    result = conn.execute(update(d).where(d.c.id == device_id).values(
        types=json.dumps([t for t in TYPES if t in types])))
    return result.rowcount > 0


def delete_device(conn: Connection, device_id: int) -> bool:
    return conn.execute(delete(d).where(d.c.id == device_id)).rowcount > 0


def record_success(conn: Connection, device_id: int, now: str) -> None:
    conn.execute(update(d).where(d.c.id == device_id).values(last_success_at=now, failures=0))


def record_failure(conn: Connection, device_id: int, *, reason: str, limit: int) -> int:
    """Counts a failed send; at `limit` the device is disabled with `reason`."""
    row = conn.execute(select(d.c.failures).where(d.c.id == device_id)).first()
    if row is None:
        return 0
    failures = int(row.failures or 0) + 1
    values: dict = {"failures": failures}
    if failures >= limit:
        values["disabled_reason"] = reason
    conn.execute(update(d).where(d.c.id == device_id).values(**values))
    return failures


def disable(conn: Connection, device_id: int, reason: str) -> None:
    conn.execute(update(d).where(d.c.id == device_id).values(disabled_reason=reason))


# ---- sent keys ---------------------------------------------------------------

def existing_keys(conn: Connection, keys: Iterable[str]) -> set[str]:
    keys = list(keys)
    found: set[str] = set()
    for i in range(0, len(keys), _CHUNK):
        found |= set(conn.execute(select(s.c.key).where(s.c.key.in_(keys[i:i + _CHUNK])))
                     .scalars())
    return found


def sent_keys(conn: Connection, prefix: str) -> set[str]:
    return set(conn.execute(select(s.c.key).where(s.c.key.startswith(prefix, autoescape=True)))
               .scalars())


def record_sent(conn: Connection, *, key: str, type_: str, now: str, delivered: bool) -> None:
    dialect.insert_ignore(conn, s, key=["key"], row={"key": key, "type": type_, "sent_at": now,
                                                     "delivered": delivered})


def forget(conn: Connection, keys: Iterable[str]) -> int:
    keys = list(keys)
    gone = 0
    for i in range(0, len(keys), _CHUNK):
        gone += conn.execute(delete(s).where(s.c.key.in_(keys[i:i + _CHUNK]))).rowcount
    return gone


# ---- quiet-hours queue ---------------------------------------------------------

def enqueue(conn: Connection, *, key: str, type_: str, payload: dict, due_at: str) -> None:
    conn.execute(q.insert().values(key=key, type=type_, payload=json.dumps(payload),
                                   due_at=due_at))


def queued(conn: Connection) -> list[RowMapping]:
    return list(conn.execute(select(q).order_by(q.c.id)).mappings())


def clear_queue(conn: Connection) -> None:
    conn.execute(delete(q))


def delete_queued(conn: Connection, ids: list[int]) -> None:
    if ids:
        conn.execute(delete(q).where(q.c.id.in_(ids)))
