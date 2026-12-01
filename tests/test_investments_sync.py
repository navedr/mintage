from datetime import UTC, date, datetime

import pytest
from sqlalchemy import func, select

from mintage.plaid_gateway import PlaidError
from mintage.store import repo
from mintage.store.schema import holdings, investment_transactions, securities
from mintage.sync import SyncEngine
from tests.factories import inv_account, plaid_holding, plaid_inv_txn, plaid_security, seed_item
from tests.fakes import FakeGateway, InlineExecutor, sync_page

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


def holdings_resp(hs=None, secs=None):
    return {"holdings": hs if hs is not None else [plaid_holding()],
            "securities": secs if secs is not None else [plaid_security()],
            "accounts": [inv_account()]}


def txn_resp(txns, total=None, secs=None):
    return {"investment_transactions": txns, "total_investment_transactions":
            len(txns) if total is None else total,
            "securities": secs if secs is not None else [plaid_security()],
            "accounts": [inv_account()]}


@pytest.fixture
def setup(engine, cipher):
    gateway = FakeGateway()
    item_id = seed_item(engine, cipher)
    eng = SyncEngine(engine, gateway, cipher, clock=lambda: NOW,
                     branding_executor=InlineExecutor())
    return gateway, item_id, eng


def count(engine, table):
    with engine.connect() as c:
        return c.execute(select(func.count()).select_from(table)).scalar_one()


def test_first_sync_pulls_24_months_and_stores_everything(engine, setup):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page(accounts=[inv_account()])]
    gateway.holdings_script = [holdings_resp()]
    gateway.inv_txn_script = [txn_resp([plaid_inv_txn()])]
    assert eng.sync_item(item_id, "manual").ok
    call = next(c for c in gateway.calls if c[0] == "get_investment_transactions")
    assert call[2:] == (date(2024, 11, 29), date(2026, 11, 29), 0)
    with engine.connect() as c:
        h = c.execute(select(holdings)).mappings().one()
        t = c.execute(select(investment_transactions)).mappings().one()
        s = c.execute(select(securities)).mappings().one()
        item = repo.get_item(c, item_id)
    assert (h["quantity"], h["institution_price"], h["institution_value_cents"],
            h["cost_basis_cents"]) == ("12.5", "287.12", 358900, 300000)
    assert (t["amount_cents"], t["quantity"], t["price"], t["type"]) == (56100, "2", "280.5", "buy")
    assert (s["ticker_symbol"], s["close_price"]) == ("VTI", "287.12")
    assert (item.investments, item.inv_synced_through) == ("yes", "2026-11-29")


def test_paginates_investment_transactions(engine, setup):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page(accounts=[inv_account()])]
    gateway.holdings_script = [holdings_resp()]
    gateway.inv_txn_script = [txn_resp([plaid_inv_txn()], total=2),
                              txn_resp([plaid_inv_txn(investment_transaction_id="inv-2")], total=2)]
    eng.sync_item(item_id, "manual")
    offsets = [c[4] for c in gateway.calls if c[0] == "get_investment_transactions"]
    assert offsets == [0, 1]
    assert count(engine, investment_transactions) == 2


def test_later_sync_uses_30_day_overlap_replaces_holdings_and_drops_vanished(engine, setup):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page(accounts=[inv_account()]), sync_page(next_cursor="c2",
                                                                       accounts=[inv_account()])]
    gateway.holdings_script = [
        holdings_resp([plaid_holding(), plaid_holding(security_id="sec-bnd")],
                      [plaid_security(),
                       plaid_security(security_id="sec-bnd", ticker_symbol="BND")]),
        holdings_resp([plaid_holding(quantity=13)]),
    ]
    gateway.inv_txn_script = [
        txn_resp([plaid_inv_txn(), plaid_inv_txn(investment_transaction_id="old",
                                                 date=date(2025, 1, 5))]),
        txn_resp([]),  # inv-1 (inside window) vanished; "old" (outside window) must stay
    ]
    eng.sync_item(item_id, "manual")
    eng.sync_item(item_id, "schedule")
    second = [c for c in gateway.calls if c[0] == "get_investment_transactions"][1]
    assert second[2:4] == (date(2026, 10, 30), date(2026, 11, 29))
    with engine.connect() as c:
        hs = c.execute(select(holdings.c.security_id, holdings.c.quantity)).all()
        ids = c.execute(select(investment_transactions.c.investment_transaction_id)).scalars().all()
    assert hs == [("sec-vti", "13")]
    assert ids == ["old"]


@pytest.mark.parametrize("code", ["NO_INVESTMENT_ACCOUNTS", "PRODUCTS_NOT_SUPPORTED",
                                  "ADDITIONAL_CONSENT_REQUIRED"])
def test_unsupported_marks_no_and_stops_asking(engine, setup, code):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page(), sync_page(next_cursor="c2")]
    gateway.holdings_script = [PlaidError(code)]
    assert eng.sync_item(item_id, "manual").ok
    assert eng.sync_item(item_id, "manual").ok
    assert [c[0] for c in gateway.calls].count("get_holdings") == 1
    with engine.connect() as c:
        assert repo.get_item(c, item_id).investments == "no"


@pytest.mark.parametrize("err", [PlaidError("PRODUCT_NOT_READY"),
                                 PlaidError("INTERNAL_SERVER_ERROR"), RuntimeError("boom")])
def test_transient_errors_leave_unknown_and_never_fail_sync(engine, setup, err):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page()]
    gateway.holdings_script = [err]
    result = eng.sync_item(item_id, "manual")
    assert result.ok is True and result.error_code is None
    with engine.connect() as c:
        assert repo.get_item(c, item_id).investments is None


def test_investments_never_sync_when_transactions_sync_fails(engine, setup):
    gateway, item_id, eng = setup
    gateway.sync_script = [PlaidError("ITEM_LOGIN_REQUIRED")]
    eng.sync_item(item_id, "manual")
    assert not [c for c in gateway.calls if c[0] == "get_holdings"]


def test_incomplete_fetch_applies_nothing(engine, setup):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page(accounts=[inv_account()]), sync_page(next_cursor="c2")]
    gateway.holdings_script = [holdings_resp(), holdings_resp()]
    gateway.inv_txn_script = [txn_resp([plaid_inv_txn()]),
                              txn_resp([plaid_inv_txn()], total=3), txn_resp([], total=3)]
    eng.sync_item(item_id, "manual")
    eng.sync_item(item_id, "manual")
    with engine.connect() as c:
        ids = c.execute(select(investment_transactions.c.investment_transaction_id)).scalars().all()
        assert repo.get_item(c, item_id).inv_synced_through == "2026-11-29"
    assert ids == ["inv-1"]


def test_incomplete_first_fetch_leaves_state_unchanged(engine, setup):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page(accounts=[inv_account()])]
    gateway.holdings_script = [holdings_resp()]
    gateway.inv_txn_script = [txn_resp([plaid_inv_txn()], total=3), txn_resp([], total=3)]
    assert eng.sync_item(item_id, "manual").ok
    assert count(engine, investment_transactions) == 0
    with engine.connect() as c:
        assert repo.get_item(c, item_id).inv_synced_through is None


def test_bookkeeping_failure_cannot_flip_sync_result(engine, setup, monkeypatch):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page()]
    gateway.holdings_script = [PlaidError("NO_INVESTMENT_ACCOUNTS")]

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(repo, "set_item_investments", boom)
    result = eng.sync_item(item_id, "manual")
    assert result.ok is True and result.error_code is None
    assert any(c[0] == "get_institution" for c in gateway.calls)  # branding still ran


def test_accounts_only_in_transactions_page_are_stored(engine, setup):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page()]
    gateway.holdings_script = [{"holdings": [], "securities": [], "accounts": []}]
    closed = inv_account(account_id="acc-old", name="Closed IRA")
    resp = txn_resp([plaid_inv_txn(account_id="acc-old")])
    resp["accounts"] = [closed]
    gateway.inv_txn_script = [resp]
    eng.sync_item(item_id, "manual")
    assert count(engine, investment_transactions) == 1


def test_window_start_is_clamped_to_24_months(engine, setup):
    gateway, item_id, eng = setup
    gateway.sync_script = [sync_page(accounts=[inv_account()]), sync_page(next_cursor="c2")]
    gateway.holdings_script = [holdings_resp(), holdings_resp()]
    gateway.inv_txn_script = [txn_resp([]), txn_resp([])]
    eng.sync_item(item_id, "manual")
    with engine.begin() as c:
        repo.set_item_investments(c, item_id, "yes")
        from sqlalchemy import update

        from mintage.store.schema import items
        c.execute(update(items).where(items.c.id == item_id)
                  .values(inv_synced_through="2020-01-01"))
    eng.sync_item(item_id, "manual")
    second = [c for c in gateway.calls if c[0] == "get_investment_transactions"][1]
    assert second[2] == date(2024, 11, 29)
