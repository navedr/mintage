"""The only place that knows about database dialects. Supports SQLite (default) and PostgreSQL;
both share SQLAlchemy's INSERT ... ON CONFLICT API."""

from __future__ import annotations

from sqlalchemy import Connection, Table
from sqlalchemy.dialects import postgresql, sqlite

_INSERTS = {"sqlite": sqlite.insert, "postgresql": postgresql.insert}


def _insert(dialect_name: str):
    try:
        return _INSERTS[dialect_name]
    except KeyError:
        raise NotImplementedError("Mintage supports SQLite and PostgreSQL") from None


def upsert_statement(dialect_name: str, table: Table, *, key: list[str], rows: list[dict],
                     update: list[str] | None = None):
    stmt = _insert(dialect_name)(table)
    cols = update if update is not None else [c for c in rows[0] if c not in key]
    return stmt.on_conflict_do_update(index_elements=key,
                                      set_={c: stmt.excluded[c] for c in cols})


def upsert(conn: Connection, table: Table, *, key: list[str], rows: list[dict],
           update: list[str] | None = None) -> None:
    if not rows:
        return
    conn.execute(upsert_statement(conn.dialect.name, table, key=key, rows=rows, update=update),
                 rows)


def insert_ignore(conn: Connection, table: Table, *, key: list[str], row: dict) -> None:
    stmt = _insert(conn.dialect.name)(table).values(**row)
    conn.execute(stmt.on_conflict_do_nothing(index_elements=key))
