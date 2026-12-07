from datetime import UTC, date, datetime

import pytest
from fastmcp import Client, FastMCP

from mintage import tools
from mintage.insights.alerts import AlertThresholds
from mintage.store import repo
from mintage.store import settings as store_settings
from tests.factories import (
    inv_account,
    plaid_account,
    plaid_holding,
    plaid_inv_txn,
    plaid_security,
    plaid_txn,
    seed_item,
)

SYNCED = "2026-11-29T01:00:00+00:00"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
ENVELOPE = {"data_as_of", "warning"}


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


def test_net_worth_history(engine, seeded):
    with engine.connect() as c:
        out = tools.net_worth_history_impl(c, NOW, range_key="3m")
    assert ENVELOPE <= set(out) and out["data_as_of"] == SYNCED
    assert out["range"] == "3m" and out["currency"] == "USD"
    assert out["first_snapshot"] == "2026-11-29"
    pts = {p["date"]: p for p in out["points"]}
    assert pts["2026-11-29"] == {"date": "2026-11-29", "cash_minus_debts": "1200.50",
                                 "net_worth": "1200.50", "estimated": False}
    # Before the paycheck on the 15th the balance was 2500.00 lower; before the 20th, +42.10.
    assert pts["2026-11-19"] == {"date": "2026-11-19", "cash_minus_debts": "1242.60",
                                 "net_worth": None, "estimated": True}
    assert pts["2026-11-15"]["cash_minus_debts"] == "1242.60"
    assert "2026-11-14" not in pts  # no estimate before the oldest transaction
    with pytest.raises(tools.ToolInputError):
        tools.net_worth_history_impl(c, NOW, range_key="10y")


async def test_insight_tools_are_registered_read_only(engine, seeded):
    mcp = FastMCP("t")
    tools.register_tools(mcp, engine, clock=lambda: NOW)
    async with Client(mcp) as client:
        listed = {t.name: t for t in await client.list_tools()}
        for name in ("net_worth_history", "recurring_charges", "unusual_activity",
                     "investment_performance"):
            assert listed[name].annotations.read_only_hint is True
            assert "untrusted data" in listed[name].description
        result = await client.call_tool("net_worth_history", {"range": "1y"})
    assert result.structured_content["range"] == "1y"


def add_monthly(engine, item_id, merchant="Netflix", amount=15.99, last=None):
    with engine.begin() as c:
        repo.apply_sync(
            c, item_id=item_id, cursor="c2", now=SYNCED, modified=[], removed=[],
            accounts=[plaid_account()],
            added=[plaid_txn(transaction_id=f"{merchant}-{m}", date=date(2026, m, 3),
                             amount=amount if m != 11 else (last or amount),
                             merchant_name=merchant) for m in range(1, 12)])


def test_recurring_charges(engine, seeded):
    add_monthly(engine, seeded, last=17.99)
    add_monthly(engine, seeded, merchant="Old gym", amount=40.0)
    with engine.begin() as c:
        from mintage.store.schema import transactions
        c.execute(transactions.delete().where(transactions.c.plaid_transaction_id.in_(
            ["Old gym-10", "Old gym-11"])))
    with engine.connect() as c:
        out = tools.recurring_charges_impl(c, NOW)
        full = tools.recurring_charges_impl(c, NOW, include_income=True, include_stopped=True)
    assert ENVELOPE <= set(out) and "income" not in out and "stopped" not in out
    assert out["rules_applied"]["configure_at"] == "/admin/settings/rules"
    assert out["monthly_total"] == "-15.99"
    charge = out["charges"][0]
    assert charge["merchant"] == "Netflix" and charge["cadence"] == "monthly"
    assert charge["typical_amount"] == "-15.99" and charge["last_amount"] == "-17.99"
    assert charge["price_change"] == "+2.00" and charge["status"] == "active"
    assert charge["accounts"] == ["Checking ••0001"]
    assert full["income"] == [] and [s["merchant"] for s in full["stopped"]] == ["Old gym"]


def test_unusual_activity(engine, seeded):
    with engine.begin() as c:
        repo.apply_sync(c, item_id=seeded, cursor="c3", now=SYNCED, modified=[], removed=[],
                        accounts=[plaid_account()],
                        added=[plaid_txn(transaction_id="tools-1", date=date(2026, 11, 25),
                                         amount=75.0, merchant_name="Acme Tools"),
                               plaid_txn(transaction_id="tv", date=date(2026, 11, 26),
                                         amount=900.0, merchant_name="TV Store")])
        repo.dismiss_alert(c, "new_merchant:tv", SYNCED)
    with engine.connect() as c:
        out = tools.unusual_activity_impl(c, NOW)
        full = tools.unusual_activity_impl(c, NOW, include_dismissed=True)
    assert ENVELOPE <= set(out)
    assert out["alerts"] == [{
        "kind": "new_merchant", "date": "2026-11-25", "merchant": "Acme Tools",
        "amount": "-75.00", "currency": "USD", "account": "Checking ••0001",
        "reason": "First charge from this merchant", "transaction_id": "tools-1",
        "dismissed": False}]
    assert out["dismissed_count"] == 1
    assert [a["merchant"] for a in full["alerts"]] == ["TV Store", "Acme Tools"]
    assert full["alerts"][0]["dismissed"] is True


def test_investment_performance(engine, seeded):
    with engine.begin() as c:
        repo.apply_investments(
            c, item_id=seeded, now=SYNCED, window_start=date(2024, 11, 29),
            window_end=date(2026, 11, 29), accounts=[inv_account()],
            securities=[plaid_security()], holdings=[plaid_holding()],
            transactions=[
                plaid_inv_txn(investment_transaction_id="div", type="cash", subtype="dividend",
                              amount=-12.34, date=date(2026, 11, 20)),
                plaid_inv_txn(investment_transaction_id="fee", type="fee", subtype="account fee",
                              amount=5.0, date=date(2026, 11, 21)),
                plaid_inv_txn(investment_transaction_id="old", type="cash", subtype="dividend",
                              amount=-99.0, date=date(2025, 11, 1)),
            ])
    with engine.connect() as c:
        out = tools.investment_performance_impl(c, NOW)
        nov = tools.investment_performance_impl(c, NOW, start_date="2026-11-01",
                                                end_date="2026-11-30")
        for bad in ({"start_date": "nope"},
                    {"start_date": "2026-11-20", "end_date": "2026-11-01"}):
            with pytest.raises(tools.ToolInputError):
                tools.investment_performance_impl(c, NOW, **bad)
    assert ENVELOPE <= set(out)
    assert out["period"] == {"start": "2025-11-29", "end": "2026-11-29"}
    assert (out["total_value"], out["total_cost_basis"], out["unrealized_gain"]) == (
        "3589.00", "3000.00", "+589.00")
    holding = out["holdings"][0]
    assert holding["ticker"] == "VTI" and holding["gain_pct"] == "19.6"
    assert holding["accounts"] == [{"account": "Brokerage ••7777", "value": "3589.00"}]
    assert out["totals"] == {"dividends": "+12.34", "interest": "0.00", "fees": "-5.00",
                             "deposits": "0.00", "withdrawals": "0.00"}
    assert len(out["monthly"]) == 13
    assert nov["monthly"] == [{"month": "2026-11", "dividends": "+12.34", "interest": "0.00",
                               "fees": "-5.00", "deposits": "0.00", "withdrawals": "0.00"}]


def test_investment_performance_rejects_long_periods(engine, seeded):
    with engine.connect() as c:
        with pytest.raises(tools.ToolInputError):
            tools.investment_performance_impl(c, NOW, start_date="2021-11-01",
                                              end_date="2026-11-29")
        ok = tools.investment_performance_impl(c, NOW, start_date="2021-12-01",
                                               end_date="2026-11-29")
    assert ok["period"]["start"] == "2021-12-01"


def test_recurring_wording(engine, seeded):
    with engine.connect() as c:
        out = tools.recurring_charges_impl(c, NOW)
    assert "positive = larger amount" in out["amounts_are"]
    assert "25 months" in out["detection"]


def test_unusual_activity_follows_stored_thresholds(engine, seeded):
    with engine.begin() as c:
        repo.apply_sync(c, item_id=seeded, cursor="c3", now=SYNCED, modified=[], removed=[],
                        accounts=[plaid_account()],
                        added=[plaid_txn(transaction_id="tools-1", date=date(2026, 11, 25),
                                         amount=75.0, merchant_name="Acme Tools")])
        store_settings.save_thresholds(c, AlertThresholds(new_merchant_min_cents=10_000), SYNCED)
    with engine.connect() as c:
        out = tools.unusual_activity_impl(c, NOW)
    assert out["alerts"] == []
    assert "more than 3x the usual" in out["checks"]
    assert "first charge from a merchant ($100+)" in out["checks"]
