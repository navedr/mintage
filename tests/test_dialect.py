import ast
from pathlib import Path

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, select
from sqlalchemy.dialects import postgresql

from mintage.store import dialect

SRC = Path(__file__).resolve().parents[1] / "src" / "mintage"
md = MetaData()
kv = Table("kv", md, Column("k", String, primary_key=True), Column("v", String),
           Column("n", Integer))


@pytest.fixture
def conn(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'd.db'}")
    md.create_all(eng)
    with eng.begin() as c:
        yield c


def test_upsert_inserts_then_updates(conn):
    dialect.upsert(conn, kv, key=["k"], rows=[{"k": "a", "v": "1", "n": 1}])
    dialect.upsert(conn, kv, key=["k"], rows=[{"k": "a", "v": "2", "n": 2},
                                              {"k": "b", "v": "3", "n": 3}])
    assert conn.execute(select(kv).order_by(kv.c.k)).all() == [("a", "2", 2), ("b", "3", 3)]


def test_upsert_update_subset_and_empty_rows(conn):
    dialect.upsert(conn, kv, key=["k"], rows=[{"k": "a", "v": "1", "n": 1}])
    dialect.upsert(conn, kv, key=["k"], rows=[{"k": "a", "v": "9", "n": 9}], update=["n"])
    dialect.upsert(conn, kv, key=["k"], rows=[])
    assert conn.execute(select(kv)).one() == ("a", "1", 9)


def test_insert_ignore(conn):
    dialect.insert_ignore(conn, kv, key=["k"], row={"k": "a", "v": "1", "n": 1})
    dialect.insert_ignore(conn, kv, key=["k"], row={"k": "a", "v": "2", "n": 2})
    assert conn.execute(select(kv.c.v)).scalar_one() == "1"


def test_postgres_statements_compile():
    stmt = dialect.upsert_statement("postgresql", kv, key=["k"], update=["v"],
                                    rows=[{"k": "a", "v": "1", "n": 1}])
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (k) DO UPDATE SET v = excluded.v" in sql


def test_unsupported_dialect():
    with pytest.raises(NotImplementedError):
        dialect.upsert_statement("mysql", kv, key=["k"], rows=[{"k": "a"}])


def test_only_dialect_module_imports_sqlalchemy_dialects():
    offenders = []
    for path in SRC.rglob("*.py"):
        if path.name == "dialect.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            mod = node.module if isinstance(node, ast.ImportFrom) else None
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if (mod or "").startswith("sqlalchemy.dialects") or any(
                    n.startswith("sqlalchemy.dialects") for n in names):
                offenders.append(str(path))
    assert offenders == []
