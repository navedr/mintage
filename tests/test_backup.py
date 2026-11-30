import sqlite3
import stat
from datetime import UTC, date, datetime, time
from types import SimpleNamespace

import pytest

from mintage.backup import make_backup, prune, seconds_until
from mintage.config import ConfigError, load_settings
from mintage.store import repo
from tests.factories import plaid_account, plaid_txn, seed_item


def _seed(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[plaid_account()],
                        added=[plaid_txn(), plaid_txn(transaction_id="txn-2")], modified=[],
                        removed=[], cursor="c", now="2026-11-29T01:00:00+00:00")


def test_writes_a_consistent_private_copy(engine, cipher, tmp_path):
    _seed(engine, cipher)
    dest = tmp_path / "backups"
    made = make_backup(engine, dest, date(2026, 11, 30), keep=7)
    assert made == dest / "mintage-2026-11-30.db"
    assert stat.S_IMODE(dest.stat().st_mode) == 0o700
    assert stat.S_IMODE(made.stat().st_mode) == 0o600
    with sqlite3.connect(made) as c:
        assert c.execute("select count(*) from transactions").fetchone()[0] == 2
        assert c.execute("pragma journal_mode").fetchone()[0] == "delete"
        assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
    assert list(dest.glob("*.tmp")) == []


def test_existing_copy_is_kept_and_old_ones_pruned(engine, tmp_path):
    dest = tmp_path / "backups"
    dest.mkdir()
    for d in range(20, 30):
        (dest / f"mintage-2026-11-{d}.db").write_text("old")
    (dest / "notes.txt").write_text("not ours")
    assert make_backup(engine, dest, date(2026, 11, 29), keep=3) is None  # already there
    assert sorted(p.name for p in dest.iterdir()) == [
        "mintage-2026-11-27.db", "mintage-2026-11-28.db", "mintage-2026-11-29.db", "notes.txt"]


def test_prune_with_fewer_files_than_keep(tmp_path):
    (tmp_path / "mintage-2026-11-01.db").write_text("x")
    prune(tmp_path, 7)
    assert (tmp_path / "mintage-2026-11-01.db").exists()


def test_postgres_is_skipped(tmp_path):
    fake = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    assert make_backup(fake, tmp_path / "b", date(2026, 11, 30), keep=7) is None
    assert not (tmp_path / "b").exists()


@pytest.mark.parametrize("now,expected", [
    (datetime(2026, 11, 30, 9, 0, tzinfo=UTC), 45 * 60),
    (datetime(2026, 11, 30, 9, 45, tzinfo=UTC), 24 * 3600),
    (datetime(2026, 11, 30, 10, 0, tzinfo=UTC), 23 * 3600 + 45 * 60),
])
def test_seconds_until(now, expected):
    assert seconds_until(now, time(9, 45)) == expected


def test_backup_settings(env):
    s = load_settings(env)
    assert (s.backup_time_utc, s.backup_keep) == (time(9, 45), 7)
    assert load_settings({**env, "BACKUP_TIME_UTC": "", "BACKUP_KEEP": "3"}).backup_time_utc is None
    assert load_settings({**env, "BACKUP_TIME_UTC": "02:30"}).backup_time_utc == time(2, 30)
    with pytest.raises(ConfigError):
        load_settings({**env, "BACKUP_TIME_UTC": "9am"})
    with pytest.raises(ConfigError):
        load_settings({**env, "BACKUP_KEEP": "0"})
