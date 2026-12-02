"""Reads and writes for connected Gmail accounts. Callers own the transaction."""

from __future__ import annotations

from sqlalchemy import Connection, RowMapping, select, update

from mintage.store.schema import email_accounts as t


def _active():
    return select(t).where(t.c.removed_at.is_(None))


def upsert_account(conn: Connection, *, address: str, refresh_token_enc: str, now: str) -> int:
    """Insert a new account, or give an existing (not removed) one a new token and status ok."""
    address = address.strip().lower()
    row = conn.execute(select(t.c.id).where(t.c.address == address,
                                            t.c.removed_at.is_(None))).first()
    if row is not None:
        conn.execute(update(t).where(t.c.id == row.id).values(
            refresh_token_enc=refresh_token_enc, status="ok", error_code=None))
        return int(row.id)
    result = conn.execute(t.insert().values(
        address=address, refresh_token_enc=refresh_token_enc, status="ok", hidden=False,
        created_at=now))
    return int(result.inserted_primary_key[0])


def active_accounts(conn: Connection) -> list[RowMapping]:
    return list(conn.execute(_active().order_by(t.c.id)).mappings())


def visible_accounts(conn: Connection) -> list[RowMapping]:
    return list(conn.execute(_active().where(t.c.hidden.is_(False)).order_by(t.c.id)).mappings())


def get_active(conn: Connection, account_id: int) -> RowMapping | None:
    return conn.execute(_active().where(t.c.id == account_id)).mappings().first()


def set_hidden(conn: Connection, account_id: int, hidden: bool) -> bool:
    result = conn.execute(update(t).where(t.c.id == account_id, t.c.removed_at.is_(None))
                          .values(hidden=hidden))
    return result.rowcount > 0


def set_status(conn: Connection, account_id: int, status: str, error_code: str | None) -> None:
    conn.execute(update(t).where(t.c.id == account_id).values(status=status,
                                                              error_code=error_code))


def mark_removed(conn: Connection, account_id: int, now: str) -> None:
    conn.execute(update(t).where(t.c.id == account_id).values(removed_at=now,
                                                              refresh_token_enc=None))
