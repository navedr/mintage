from datetime import date

from mintage.dashboard import build_dashboard, month_window_start
from mintage.spending import SpendingRules
from mintage.store import queries, repo
from tests.factories import plaid_account, plaid_holding, plaid_security, plaid_txn, seed_item

NOW = "2026-11-29T01:00:00+00:00"


def cat(primary, detailed):
    return {"personal_finance_category": {"primary": primary, "detailed": detailed}}


def seed(engine, cipher, txns, accounts=None):
    item_id = seed_item(engine, cipher, institution_name="Chase")
    with engine.begin() as c:
        repo.apply_sync(c, item_id=item_id, accounts=accounts or [plaid_account()],
                        added=txns, modified=[], removed=[], cursor="c", now=NOW)
    return item_id


def test_month_window_start():
    assert month_window_start(date(2026, 11, 30)) == date(2025, 12, 1)
    assert month_window_start(date(2026, 1, 15)) == date(2025, 2, 1)


def test_cash_flow_categories_merchants_and_accounts(engine, cipher):
    seed(engine, cipher, [
        plaid_txn(transaction_id="a", date=date(2026, 11, 3), amount=40.0),         # groceries
        plaid_txn(transaction_id="b", date=date(2026, 10, 5), amount=10.0, merchant_name="Cafe",
                  **cat("FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE")),
        plaid_txn(transaction_id="c", date=date(2026, 11, 1), amount=-1000.0, merchant_name=None,
                  name="PAYROLL", **cat("INCOME", "INCOME_WAGES")),
        plaid_txn(transaction_id="d", date=date(2026, 11, 2), amount=500.0, merchant_name=None,
                  name="TRANSFER", **cat("TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")),
        plaid_txn(transaction_id="e", date=date(2026, 11, 4), amount=99.0, pending=True),
        plaid_txn(transaction_id="f", date=date(2026, 3, 4), amount=7.0),            # before period
    ])
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 10, 1), date(2026, 11, 30), SpendingRules())
    assert d["period"] == {"start": "2026-10-01", "end": "2026-11-30"}
    [usd] = d["currencies"]
    assert usd["currency"] == "USD"
    cf = usd["cash_flow"]
    # transfer excluded by rules, pending excluded
    assert (cf["out_cents"], cf["in_cents"], cf["net_cents"]) == (5000, 100000, 95000)
    months = {m["month"]: m for m in cf["months"]}
    assert len(cf["months"]) == 12 and cf["months"][0]["month"] == "2025-12"
    assert months["2026-11"] == {"month": "2026-11", "out_cents": 4000, "in_cents": 100000}
    assert months["2026-03"]["out_cents"] == 700
    assert months["2026-01"] == {"month": "2026-01", "out_cents": 0, "in_cents": 0}
    assert usd["categories"]["groups"][0] == {"key": "FOOD_AND_DRINK", "total_cents": 5000,
                                              "count": 2}
    assert usd["categories"]["other_cents"] == 0
    assert [m["key"] for m in usd["merchants"]] == ["Whole Foods", "Cafe"]
    # raw per-account totals include the transfer, still exclude pending
    [acct] = usd["accounts"]
    assert (acct["account_id"], acct["institution"], acct["out_cents"], acct["in_cents"],
            acct["count"]) == ("acc-1", "Chase", 55000, 100000, 4)


def test_balances_and_portfolio(engine, cipher):
    accts = [
        plaid_account(),  # depository 1200.50
        plaid_account(account_id="acc-cc", name="Card", type="credit", subtype="credit card",
                      balances={"current": 200.0, "available": None, "limit": 5000,
                                "iso_currency_code": "USD", "unofficial_currency_code": None}),
        plaid_account(account_id="acc-inv", name="Brokerage", type="investment",
                      subtype="brokerage",
                      balances={"current": 3589.0, "available": None, "limit": None,
                                "iso_currency_code": "USD", "unofficial_currency_code": None}),
        plaid_account(account_id="acc-cad", name="CAD", balances={
            "current": 10.0, "available": None, "limit": None, "iso_currency_code": "CAD",
            "unofficial_currency_code": None}),
    ]
    item_id = seed(engine, cipher, [], accounts=accts)
    with engine.begin() as c:
        repo.apply_investments(c, item_id=item_id, accounts=accts,
                               securities=[plaid_security(),
                                           plaid_security(security_id="sec-cash", name="Cash",
                                                          ticker_symbol=None, type="cash")],
                               holdings=[plaid_holding(),
                                         plaid_holding(security_id="sec-cash",
                                                       institution_value=100.0)],
                               transactions=[], window_start=date(2026, 1, 1),
                               window_end=date(2026, 11, 29), now=NOW)
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 11, 1), date(2026, 11, 30), SpendingRules())
    b = d["balances"]
    assert (b["currency"], b["other_currencies"]) == ("USD", ["CAD"])
    assert (b["assets_cents"], b["liabilities_cents"], b["net_worth_cents"]) == (
        120050 + 358900, 20000, 120050 + 358900 - 20000)
    assert [(g["type"], g["kind"], g["total_cents"]) for g in b["groups"]] == [
        ("depository", "asset", 120050), ("investment", "asset", 358900),
        ("credit", "liability", 20000)]
    assert b["as_of"] == NOW
    assert all(a["as_of"] == NOW for g in b["groups"] for a in g["accounts"])
    p = d["portfolio"]
    assert (p["currency"], p["value_cents"], p["other_cents"]) == ("USD", 368900, 0)
    assert [(h["ticker"], h["value_cents"]) for h in p["holdings"]] == [("VTI", 358900),
                                                                         (None, 10000)]
    assert p["by_type"] == [{"type": "etf", "value_cents": 358900},
                            {"type": "cash", "value_cents": 10000}]
    assert p["as_of"] == "2026-11-27"


def test_empty_database(engine):
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 11, 1), date(2026, 11, 30), SpendingRules())
    assert d["currencies"] == []
    assert d["balances"]["groups"] == [] and d["balances"]["net_worth_cents"] == 0
    assert d["portfolio"]["holdings"] == [] and d["portfolio"]["value_cents"] == 0


def test_hidden_accounts_are_left_out(engine, cipher):
    seed(engine, cipher, [plaid_txn(date=date(2026, 11, 3))])
    with engine.begin() as c:
        repo.set_account_hidden(c, "acc-1", True)
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 11, 1), date(2026, 11, 30), SpendingRules())
        assert queries.account_flows(c, date(2026, 11, 1), date(2026, 11, 30)) == []
    assert d["currencies"] == [] and d["balances"]["groups"] == []


def test_missing_currency_counts_as_usd(engine, cipher):
    seed(engine, cipher, [plaid_txn(date=date(2026, 11, 3), iso_currency_code=None)])
    with engine.connect() as c:
        d = build_dashboard(c, date(2026, 11, 1), date(2026, 11, 30), SpendingRules())
    assert [s["currency"] for s in d["currencies"]] == ["USD"]
    assert d["currencies"][0]["accounts"][0]["out_cents"] == 4210
