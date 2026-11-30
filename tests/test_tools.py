from datetime import UTC, date, datetime

import pytest
from fastmcp import Client, FastMCP

from mintage import tools
from mintage.spending import SpendingRules
from mintage.store import repo
from mintage.store import settings as store_settings
from tests.factories import plaid_account, plaid_txn, seed_item

SYNCED = "2026-11-29T01:00:00+00:00"
NOW = datetime(2026, 11, 29, 2, 0, tzinfo=UTC)


@pytest.fixture
def seeded(engine, cipher):
    item_id = seed_item(engine, cipher)
    with engine.begin() as c:
        repo.apply_sync(
            c, item_id=item_id, cursor="c1", now=SYNCED, modified=[], removed=[],
            accounts=[plaid_account()],
            added=[plaid_txn(transaction_id="g1", amount=42.10, date=date(2026, 11, 20)),
                   plaid_txn(transaction_id="pay", amount=-2500, merchant_name=None,
                             name="ACME PAYROLL", date=date(2026, 11, 15),
                             personal_finance_category={
                                 "primary": "INCOME", "detailed": "INCOME_WAGES"})],
        )
    return item_id


def test_list_accounts(engine, seeded):
    with engine.connect() as c:
        out = tools.list_accounts_impl(c, NOW)
    assert out["accounts"][0] == {
        "id": "acc-1", "institution": "Test Bank", "name": "Checking", "mask": "0001",
        "type": "depository", "subtype": "checking", "currency": "USD",
        "current": "1200.50", "available": "1100.00", "limit": None, "as_of": SYNCED,
    }
    assert out["data_as_of"] == SYNCED and out["warning"] is None


def test_search_signs_and_defaults(engine, seeded):
    with engine.connect() as c:
        out = tools.search_transactions_impl(c, NOW)
    by_id = {r["id"]: r for r in out["transactions"]}
    assert by_id["g1"]["amount"] == "-42.10"
    assert by_id["pay"]["amount"] == "+2500.00"
    assert by_id["g1"]["account"] == "Checking ••0001"
    assert out["total_count"] == 2 and out["next_offset"] is None
    assert out["period"] == {"start": "2026-10-30", "end": "2026-11-29"}


def test_search_pagination_and_validation(engine, seeded):
    with engine.connect() as c:
        out = tools.search_transactions_impl(c, NOW, limit=1)
        assert out["next_offset"] == 1
        for bad in ({"limit": 0}, {"limit": 501}, {"offset": -1}, {"direction": "sideways"},
                    {"start_date": "2026-13-01"},
                    {"start_date": "2026-11-20", "end_date": "2026-11-01"},
                    {"min_amount": "-5"}):
            with pytest.raises(tools.ToolInputError):
                tools.search_transactions_impl(c, NOW, **bad)


def test_search_amount_filter_uses_magnitude(engine, seeded):
    with engine.connect() as c:
        out = tools.search_transactions_impl(c, NOW, min_amount="100")
    assert [r["id"] for r in out["transactions"]] == ["pay"]


def test_spending_summary_uses_saved_rules(engine, seeded):
    nov = {"start_date": "2026-11-01", "end_date": "2026-11-30"}
    with engine.connect() as c:
        out = tools.spending_summary_impl(c, NOW, **nov)
        income = tools.spending_summary_impl(c, NOW, direction="in", **nov)
    usd = out["currencies"][0]
    assert usd == {"currency": "USD", "total": "42.10", "count": 1, "truncated": False,
                   "groups": [{"key": "FOOD_AND_DRINK", "total": "42.10", "count": 1}]}
    assert out["amounts_are"] == "positive amounts of spending"
    assert out["rules_applied"]["net_refunds"] is False
    assert out["rules_applied"]["configure_at"] == "/admin/settings/rules"
    assert income["currencies"][0]["total"] == "2500.00"
    assert income["amounts_are"] == "positive amounts of money in"

    with engine.begin() as c:
        store_settings.save_rules(
            c, SpendingRules(never_count=("whole",), net_refunds=True), SYNCED)
    with engine.connect() as c:
        filtered = tools.spending_summary_impl(c, NOW, **nov)
        raw = tools.spending_summary_impl(c, NOW, ignore_spending_rules=True, **nov)
    assert filtered["currencies"] == []
    assert filtered["rules_applied"]["never_count"] == ["whole"]
    assert "refunds subtracted" in filtered["amounts_are"]
    assert raw["currencies"][0]["total"] == "42.10" and raw["rules_applied"] is None


def test_staleness_and_broken_connection_warnings(engine, seeded):
    with engine.begin() as c:
        repo.set_item_status(c, seeded, "login_required", "ITEM_LOGIN_REQUIRED")
    later = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
    with engine.connect() as c:
        out = tools.connection_status_impl(c, later)
    assert out["items"][0]["status"] == "login_required"
    assert "Fix connection" in out["items"][0]["action"]
    assert out["items"][0]["age_hours"] == 50
    assert "50 hours old" in out["warning"] and "Test Bank" in out["warning"]


def test_never_synced_item_makes_data_as_of_none(engine, cipher, seeded):
    seed_item(engine, cipher, plaid_item_id="item-2", institution_name="Other Bank",
              token="access-sandbox-2")
    with engine.connect() as c:
        out = tools.list_accounts_impl(c, NOW)
    assert out["data_as_of"] is None
    assert "Other Bank" in out["warning"]
    assert "no successful sync yet" in out["warning"]
    assert "Test Bank" not in out["warning"]


def test_no_banks_warning(engine):
    with engine.connect() as c:
        out = tools.list_accounts_impl(c, NOW)
    assert out["accounts"] == [] and "No banks" in out["warning"]


async def test_registered_tools_are_read_only(engine, seeded):
    mcp = FastMCP("t")
    tools.register_tools(mcp, engine, clock=lambda: NOW)
    async with Client(mcp) as client:
        listed = await client.list_tools()
        assert {t.name for t in listed} == {"list_accounts", "search_transactions",
                                            "spending_summary", "connection_status",
                                            "portfolio_holdings", "investment_activity",
                                            "net_worth_history", "recurring_charges",
                                            "unusual_activity", "investment_performance"}
        assert all(t.annotations and t.annotations.read_only_hint for t in listed)
        assert all("untrusted" in (t.description or "") for t in listed)
        result = await client.call_tool("search_transactions", {"merchant": "whole"})
        assert result.structured_content["transactions"][0]["id"] == "g1"
