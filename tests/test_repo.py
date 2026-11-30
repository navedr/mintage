from datetime import date

from sqlalchemy import select

from mintage.store import repo
from mintage.store.schema import accounts, balance_snapshots, items, meta, transactions
from tests.factories import plaid_account, plaid_txn, seed_item

NOW = "2026-11-29T01:00:00+00:00"


def _apply(engine, item_id, **kw):
    args = {
        "accounts": [plaid_account()], "added": [], "modified": [], "removed": [], "cursor": "c1",
    }
    args.update(kw)
    with engine.begin() as conn:
        repo.apply_sync(conn, item_id=item_id, now=NOW, **args)


def test_create_and_get_item(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.connect() as conn:
        row = repo.get_item(conn, item_id)
        assert row.institution_name == "Test Bank"
        assert row.status == "ok"
        assert row.cursor is None
        assert cipher.decrypt(row.access_token_enc) == "access-sandbox-1"
        assert repo.get_item_by_plaid_id(conn, "item-1").id == item_id


def test_apply_sync_inserts_converts_and_saves_cursor(engine, cipher):
    item_id = seed_item(engine, cipher)
    _apply(engine, item_id, added=[plaid_txn()])
    with engine.connect() as conn:
        acct = conn.execute(select(accounts)).mappings().one()
        assert acct["balance_current_cents"] == 120050
        assert acct["currency"] == "USD"
        txn = conn.execute(select(transactions)).mappings().one()
        assert txn["amount_cents"] == 4210
        assert txn["date"] == "2026-11-20"
        assert txn["category_primary"] == "FOOD_AND_DRINK"
        item = repo.get_item(conn, item_id)
        assert item.cursor == "c1"
        assert item.last_success_at == NOW


def test_modified_updates_and_removed_deletes(engine, cipher):
    item_id = seed_item(engine, cipher)
    _apply(engine, item_id, added=[plaid_txn(), plaid_txn(transaction_id="txn-2")])
    _apply(engine, item_id, modified=[plaid_txn(amount=50.0)],
           removed=[{"transaction_id": "txn-2"}], cursor="c2")
    with engine.connect() as conn:
        rows = conn.execute(select(transactions)).mappings().all()
        assert [(r["plaid_transaction_id"], r["amount_cents"]) for r in rows] == [("txn-1", 5000)]


def test_hidden_flag_survives_resync(engine, cipher):
    item_id = seed_item(engine, cipher)
    _apply(engine, item_id)
    with engine.begin() as conn:
        assert repo.set_account_hidden(conn, "acc-1", True) is True
    _apply(engine, item_id, cursor="c2")
    with engine.connect() as conn:
        assert conn.execute(select(accounts.c.hidden)).scalar_one() is True


def test_sync_success_clears_error_status(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as conn:
        repo.set_item_status(conn, item_id, "login_required", "ITEM_LOGIN_REQUIRED")
    _apply(engine, item_id)
    with engine.connect() as conn:
        row = repo.get_item(conn, item_id)
        assert (row.status, row.error_code) == ("ok", None)


def test_trial_counter_is_monotonic(engine, cipher):
    with engine.begin() as conn:
        assert repo.get_trial_items(conn) == 0
        assert repo.increment_trial_items(conn) == 1
        assert repo.increment_trial_items(conn) == 2
    item_id = seed_item(engine, cipher)
    with engine.begin() as conn:
        repo.mark_item_removed(conn, item_id, NOW)
        assert repo.get_trial_items(conn) == 2
        version = conn.execute(
            select(meta.c.value).where(meta.c.key == "schema_version")
        ).scalar_one()
        assert version == "1"


def test_mark_removed_hides_item_and_drops_token(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as conn:
        repo.mark_item_removed(conn, item_id, NOW)
    with engine.connect() as conn:
        assert repo.list_items(conn) == []
        assert len(repo.list_items(conn, include_removed=True)) == 1
        assert conn.execute(select(items.c.access_token_enc)).scalar_one() == ""


def test_sync_runs_recorded(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as conn:
        repo.record_sync_run(conn, item_id=item_id, trigger="manual", started_at=NOW,
                             finished_at=NOW, added=3)
    with engine.connect() as conn:
        run = repo.recent_sync_runs(conn)[0]
        assert (run["trigger"], run["added"], run["institution_name"]) == ("manual", 3, "Test Bank")


def test_sync_success_keeps_pending_expiration_until_repaired(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as conn:
        repo.set_item_status(conn, item_id, "pending_expiration", None)
    _apply(engine, item_id)
    with engine.connect() as conn:
        assert repo.get_item(conn, item_id).status == "pending_expiration"
    with engine.begin() as conn:
        repo.set_item_status(conn, item_id, "ok", None)
    _apply(engine, item_id, cursor="c2")
    with engine.connect() as conn:
        assert repo.get_item(conn, item_id).status == "ok"


def _snapshots(engine):
    with engine.connect() as c:
        return c.execute(select(balance_snapshots).order_by(
            balance_snapshots.c.account_id, balance_snapshots.c.date)).mappings().all()


def test_apply_sync_records_one_snapshot_per_account_per_day(engine, cipher):
    item_id = seed_item(engine, cipher)
    acct2 = plaid_account(account_id="acc-2", type="credit", subtype="credit card",
                          balances={"current": 50.25, "available": None, "limit": 1000,
                                    "iso_currency_code": "USD", "unofficial_currency_code": None})
    for now, current in [("2026-11-29T01:00:00+00:00", 1200.50),
                         ("2026-11-29T09:00:00+00:00", 1300.00),   # same day: overwrite
                         ("2026-11-30T01:00:00+00:00", 1400.00)]:  # next day: new row
        acct1 = plaid_account(balances={"current": current, "available": 1.0, "limit": None,
                                        "iso_currency_code": "USD",
                                        "unofficial_currency_code": None})
        with engine.begin() as c:
            repo.apply_sync(c, item_id=item_id, accounts=[acct1, acct2], added=[], modified=[],
                            removed=[], cursor="c", now=now)
    rows = _snapshots(engine)
    assert [(r["account_id"], r["date"], r["current_cents"]) for r in rows] == [
        ("acc-1", "2026-11-29", 130000), ("acc-1", "2026-11-30", 140000),
        ("acc-2", "2026-11-29", 5025), ("acc-2", "2026-11-30", 5025)]
    assert rows[0]["available_cents"] == 100 and rows[2]["limit_cents"] == 100000
    assert rows[0]["currency"] == "USD"
    assert rows[1]["captured_at"] == "2026-11-30T01:00:00+00:00"


def test_apply_sync_without_accounts_records_nothing(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[], added=[], modified=[], removed=[],
                        cursor="c", now="2026-11-29T01:00:00+00:00")
    assert _snapshots(engine) == []


def test_quiet_sync_still_snapshots_stored_balances(engine, cipher):
    # /transactions/sync omits accounts when nothing changed; the stored balance is snapshotted.
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[plaid_account()], added=[], modified=[],
                        removed=[], cursor="c", now="2026-11-29T01:00:00+00:00")
        repo.apply_sync(c, item_id=item_id, accounts=[], added=[], modified=[], removed=[],
                        cursor="d", now="2026-11-30T01:00:00+00:00")
    assert [(r["date"], r["current_cents"]) for r in _snapshots(engine)] == [
        ("2026-11-29", 120050), ("2026-11-30", 120050)]


def test_investments_sync_snapshots_balances(engine, cipher):
    item_id = seed_item(engine, cipher)
    acct = plaid_account(account_id="acc-inv", type="investment", subtype="brokerage")
    with engine.begin() as c:
        repo.apply_investments(c, item_id=item_id, accounts=[acct], securities=[], holdings=[],
                               transactions=[], window_start=date(2026, 1, 1),
                               window_end=date(2026, 11, 29), now="2026-11-29T02:00:00+00:00")
    assert [(r["account_id"], r["date"]) for r in _snapshots(engine)] == [
        ("acc-inv", "2026-11-29")]
