from datetime import UTC, date, datetime

import pytest
from fastmcp import Client, FastMCP

from mintage import tools
from mintage.store import repo
from tests.factories import (
    inv_account,
    plaid_account,
    plaid_holding,
    plaid_inv_txn,
    plaid_security,
    seed_item,
)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
SYNCED = "2026-11-29T01:00:00+00:00"


@pytest.fixture
def seeded(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[plaid_account()], added=[], modified=[],
                        removed=[], cursor="c", now=SYNCED)
        repo.apply_investments(
            c, item_id=item_id, now=SYNCED, window_start=date(2024, 11, 29),
            window_end=date(2026, 11, 29),
            accounts=[inv_account(), inv_account(account_id="acc-ira", name="IRA", mask="8888")],
            securities=[plaid_security(),
                        plaid_security(security_id="sec-bnd", ticker_symbol="BND", name="Bond ETF",
                                       type="etf", close_price=72.0),
                        plaid_security(security_id="sec-cash", ticker_symbol=None,
                                       name="Cash", type="cash", close_price=1.0)],
            holdings=[
                plaid_holding(),  # VTI 12.5 @ 287.12 = 3589.00, cost 3000.00 (brokerage)
                plaid_holding(account_id="acc-ira", quantity=10, institution_value=2871.2,
                              cost_basis=2500.0),  # VTI in IRA
                plaid_holding(security_id="sec-bnd", quantity=20, institution_price=None,
                              institution_value=1440.0, cost_basis=None),  # BND, price from close
            ],
            transactions=[
                plaid_inv_txn(),  # buy VTI 561.00 on 2026-11-10
                plaid_inv_txn(investment_transaction_id="div", type="cash", subtype="dividend",
                              name="DIVIDEND VTI", quantity=0, price=0, amount=-12.34,
                              date=date(2026, 11, 20)),
                plaid_inv_txn(investment_transaction_id="old", date=date(2026, 6, 1)),
            ],
        )
    return item_id


def test_holdings_by_security(engine, seeded):
    with engine.connect() as c:
        out = tools.portfolio_holdings_impl(c, NOW)
    usd = out["currencies"][0]
    assert usd["currency"] == "USD"
    assert usd["total_value"] == "7900.20"
    assert usd["total_cost_basis"] is None and usd["unrealized_gain"] is None  # BND lacks basis
    vti, bnd = usd["positions"]
    assert vti == {"key": "VTI", "name": "Vanguard Total Stock Market ETF", "ticker": "VTI",
                   "quantity": "22.5", "price": "287.12", "value": "6460.20",
                   "cost_basis": "5500.00", "unrealized_gain": "960.20", "weight_pct": "81.8"}
    assert bnd["price"] == "72" and bnd["cost_basis"] is None and bnd["weight_pct"] == "18.2"
    assert out["as_of"] == "2026-11-27"


def test_holdings_by_account_and_filter(engine, seeded):
    with engine.connect() as c:
        by_acct = tools.portfolio_holdings_impl(c, NOW, group_by="account")
        ira = tools.portfolio_holdings_impl(c, NOW, account_ids=["acc-ira"])
    keys = [p["key"] for p in by_acct["currencies"][0]["positions"]]
    assert keys == ["Brokerage ••7777", "IRA ••8888"]
    assert ira["currencies"][0]["total_value"] == "2871.20"
    assert ira["currencies"][0]["unrealized_gain"] == "371.20"


def test_holdings_validation_and_hidden_accounts(engine, seeded):
    with engine.connect() as c:
        with pytest.raises(tools.ToolInputError):
            tools.portfolio_holdings_impl(c, NOW, group_by="sector")
    with engine.begin() as c:
        repo.set_account_hidden(c, "acc-ira", True)
    with engine.connect() as c:
        out = tools.portfolio_holdings_impl(c, NOW)
    assert out["currencies"][0]["total_value"] == "5029.00"


def test_investment_activity(engine, seeded):
    with engine.connect() as c:
        out = tools.investment_activity_impl(c, NOW)
        divs = tools.investment_activity_impl(c, NOW, type="cash", ticker="vti")
        everything = tools.investment_activity_impl(c, NOW, start_date="2026-01-01")
    assert [r["id"] for r in out["activity"]] == ["div", "inv-1"]  # 90-day default excludes "old"
    buy = out["activity"][1]
    assert (buy["amount"], buy["quantity"], buy["price"], buy["ticker"], buy["type"]) == \
        ("-561.00", "2", "280.5", "VTI", "buy")
    assert divs["activity"][0]["amount"] == "+12.34"
    assert everything["total_count"] == 3
    with engine.connect() as c:
        for bad in ({"type": "dividend"}, {"limit": 0}, {"start_date": "nope"}):
            with pytest.raises(tools.ToolInputError):
                tools.investment_activity_impl(c, NOW, **bad)


async def test_tools_registered(engine, seeded):
    mcp = FastMCP("t")
    tools.register_tools(mcp, engine, clock=lambda: NOW)
    async with Client(mcp) as client:
        names = {t.name for t in await client.list_tools()}
        assert {"portfolio_holdings", "investment_activity"} <= names
        res = await client.call_tool("portfolio_holdings", {"group_by": "type"})
        assert res.structured_content["currencies"][0]["positions"][0]["key"] == "etf"


def _two_account_vti(engine, cipher, ira_price):
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=[plaid_account()], added=[], modified=[],
                        removed=[], cursor="c", now=SYNCED)
        repo.apply_investments(
            c, item_id=item_id, now=SYNCED, window_start=date(2024, 11, 29),
            window_end=date(2026, 11, 29),
            accounts=[inv_account(), inv_account(account_id="acc-ira", name="IRA", mask="8888")],
            securities=[plaid_security()],
            holdings=[plaid_holding(),
                      plaid_holding(account_id="acc-ira", institution_price=ira_price)],
            transactions=[])


def test_grouped_price_null_when_accounts_disagree(engine, cipher):
    _two_account_vti(engine, cipher, ira_price=290.0)
    with engine.connect() as c:
        out = tools.portfolio_holdings_impl(c, NOW)
    assert out["currencies"][0]["positions"][0]["price"] is None


def test_grouped_price_kept_when_accounts_agree(engine, cipher):
    _two_account_vti(engine, cipher, ira_price=287.12)
    with engine.connect() as c:
        out = tools.portfolio_holdings_impl(c, NOW)
    assert out["currencies"][0]["positions"][0]["price"] == "287.12"
