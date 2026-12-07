import pytest
from sqlalchemy import func, select

from mintage.plaid_gateway import PlaidError
from mintage.store import repo
from mintage.store.schema import sync_runs, transactions
from mintage.sync import MUTATION_ERROR, SyncEngine
from tests.factories import plaid_txn, seed_item
from tests.fakes import FakeGateway, InlineExecutor, sync_page


@pytest.fixture
def gateway():
    return FakeGateway()


@pytest.fixture
def sync(engine, gateway, cipher):
    return SyncEngine(engine, gateway, cipher, branding_executor=InlineExecutor())


def _txn_count(engine):
    with engine.connect() as c:
        return c.execute(select(func.count()).select_from(transactions)).scalar_one()


def test_paginates_and_saves_final_cursor(engine, gateway, sync, cipher):
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [
        sync_page(added=[plaid_txn()], next_cursor="c1", has_more=True),
        sync_page(added=[plaid_txn(transaction_id="txn-2")], next_cursor="c2"),
    ]
    result = sync.sync_item(item_id, "manual")
    assert (result.ok, result.added) == (True, 2)
    assert [c[2] for c in gateway.calls if c[0] == "transactions_sync"] == [None, "c1"]
    assert gateway.calls[0][1] == "access-sandbox-1"
    with engine.connect() as c:
        assert repo.get_item(c, item_id).cursor == "c2"
    assert _txn_count(engine) == 2


def test_resumes_from_saved_cursor(engine, gateway, sync, cipher):
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [sync_page(next_cursor="c1"), sync_page(next_cursor="c2")]
    sync.sync_item(item_id, "manual")
    sync.sync_item(item_id, "schedule")
    assert [c[2] for c in gateway.calls if c[0] == "transactions_sync"] == [None, "c1"]


def test_mutation_during_pagination_restarts_from_saved_cursor(engine, gateway, sync, cipher):
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [
        sync_page(added=[plaid_txn()], next_cursor="c1", has_more=True),
        PlaidError(MUTATION_ERROR),
        sync_page(added=[plaid_txn(transaction_id="txn-9")], next_cursor="c9"),
    ]
    result = sync.sync_item(item_id, "manual")
    assert result.ok and result.added == 1  # first page discarded
    assert [c[2] for c in gateway.calls if c[0] == "transactions_sync"] == [None, "c1", None]
    assert _txn_count(engine) == 1


def test_login_required_sets_status_and_keeps_data(engine, gateway, sync, cipher):
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [sync_page(added=[plaid_txn()], next_cursor="c1"),
                           PlaidError("ITEM_LOGIN_REQUIRED")]
    sync.sync_item(item_id, "manual")
    result = sync.sync_item(item_id, "schedule")
    assert (result.ok, result.error_code) == (False, "ITEM_LOGIN_REQUIRED")
    with engine.connect() as c:
        item = repo.get_item(c, item_id)
        assert (item.status, item.error_code, item.cursor) == (
            "login_required", "ITEM_LOGIN_REQUIRED", "c1")
        runs = c.execute(select(sync_runs.c.error_code).order_by(sync_runs.c.id)).scalars().all()
        assert runs == [None, "ITEM_LOGIN_REQUIRED"]
    assert _txn_count(engine) == 1


def test_unexpected_exception_is_recorded_not_raised(engine, gateway, sync, cipher):
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [ConnectionError("network down")]
    result = sync.sync_item(item_id, "schedule")
    assert (result.ok, result.error_code) == (False, "ConnectionError")
    with engine.connect() as c:
        assert repo.get_item(c, item_id).status == "error"


def test_apply_is_atomic(engine, gateway, sync, cipher, monkeypatch):
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [sync_page(added=[plaid_txn()], next_cursor="c1")]

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(repo, "record_sync_run", boom)
    result = sync.sync_item(item_id, "manual")
    assert result.ok is False
    assert _txn_count(engine) == 0
    with engine.connect() as c:
        assert repo.get_item(c, item_id).cursor is None


def test_sync_all_skips_removed_items(engine, gateway, sync, cipher):
    a = seed_item(engine, cipher, plaid_item_id="item-a")
    b = seed_item(engine, cipher, plaid_item_id="item-b")
    with engine.begin() as c:
        repo.mark_item_removed(c, b, "2026-11-29T00:00:00+00:00")
    gateway.sync_script = [sync_page()]
    results = sync.sync_all("schedule")
    assert [r.item_id for r in results] == [a]


def test_unknown_item_returns_not_ok(sync):
    assert sync.sync_item(999, "manual").error_code == "ITEM_NOT_FOUND"


def _balance(engine, account_id="acc-1"):
    from mintage.store.schema import accounts
    with engine.connect() as c:
        return c.execute(select(accounts.c.balance_current_cents)
                         .where(accounts.c.plaid_account_id == account_id)).scalar_one()


def test_quiet_sync_refreshes_balances_from_accounts_get(engine, gateway, sync, cipher):
    from tests.factories import plaid_account
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [sync_page(accounts=[plaid_account()], next_cursor="c1"),
                           sync_page(next_cursor="c2")]  # second sync: nothing new, no accounts
    sync.sync_item(item_id, "schedule")
    gateway.accounts_result = [plaid_account(balances={
        "current": 999.99, "available": 900.0, "limit": None, "iso_currency_code": "USD",
        "unofficial_currency_code": None})]
    result = sync.sync_item(item_id, "schedule")
    assert result.ok
    assert _balance(engine) == 99999
    assert [c[0] for c in gateway.calls].count("get_accounts") == 2


def test_accounts_get_failure_never_fails_the_sync(engine, gateway, sync, cipher):
    from tests.factories import plaid_account
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [sync_page(added=[plaid_txn()], accounts=[plaid_account()])]
    gateway.accounts_result = PlaidError("INTERNAL_SERVER_ERROR")
    result = sync.sync_item(item_id, "manual")
    assert (result.ok, result.added) == (True, 1)
    assert _balance(engine) == 120050  # balance from the sync response is kept


class HeldExecutor:
    """Queues work without running it, like a branding worker stuck on a slow website."""

    def __init__(self):
        self.queued: list[tuple] = []

    def submit(self, fn, *args):
        self.queued.append((fn, args))


def test_slow_branding_never_holds_up_syncs(engine, gateway, cipher):
    held = HeldExecutor()
    sync = SyncEngine(engine, gateway, cipher, branding_executor=held)
    item_id = seed_item(engine, cipher)
    gateway.sync_script = [sync_page(added=[plaid_txn()], next_cursor="c1"),
                           sync_page(next_cursor="c2")]
    assert sync.sync_item(item_id, "manual").ok
    assert sync._lock.acquire(blocking=False)  # branding is queued, the sync lock is free
    sync._lock.release()
    assert sync.sync_item(item_id, "manual").ok  # the next sync runs while branding hangs
    assert len(held.queued) == 1  # and doesn't queue a second branding job for the same bank

    fn, args = held.queued.pop()
    fn(*args)  # the slow fetch finally finishes
    gateway.sync_script = [sync_page(next_cursor="c3")]
    sync.sync_item(item_id, "manual")
    assert len(held.queued) == 1  # once it's done, the next sync may queue branding again


def test_on_finished_runs_after_every_sync_and_never_breaks_one(engine, gateway, sync, cipher):
    item_id = seed_item(engine, cipher)
    calls = []
    sync.on_finished = lambda: calls.append("done")
    gateway.sync_script = [sync_page(), PlaidError("ITEM_LOGIN_REQUIRED")]
    assert sync.sync_item(item_id, "manual").ok is True
    assert sync.sync_item(item_id, "manual").ok is False
    assert calls == ["done", "done"]
    sync.on_finished = lambda: 1 / 0
    gateway.sync_script = [sync_page(next_cursor="c2")]
    assert sync.sync_item(item_id, "manual").ok is True
