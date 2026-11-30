from datetime import date

from mintage.insights.investments import build_investments

START, END = date(2026, 9, 1), date(2026, 11, 30)


def h(security_id, account_id, value, cost, *, type_="etf", currency="USD", ticker=None,
      as_of="2026-11-27"):
    return {"account_id": account_id, "account_name": account_id.title(), "account_mask": "77",
            "institution": "Broker", "security_id": security_id,
            "security_name": f"{security_id} fund", "ticker": ticker or security_id.upper(),
            "security_type": type_, "value_cents": value, "cost_basis_cents": cost,
            "currency": currency, "price_as_of": as_of}


def x(day, type_, subtype, amount, fees=None, currency="USD"):
    return {"date": day, "type": type_, "subtype": subtype, "amount_cents": amount,
            "fees_cents": fees, "currency": currency}


HOLDINGS = [
    h("vti", "brokerage", 300_000, 250_000),
    h("vti", "ira", 100_000, 50_000),
    h("bnd", "brokerage", 100_000, None, type_="fixed income"),
    h("eur", "brokerage", 999_999, 1, currency="EUR"),
    h("gone", "brokerage", None, 10),
]


def test_holdings_aggregate_across_accounts_with_gain():
    out = build_investments(HOLDINGS, [], START, END)
    assert out["currency"] == "USD" and out["other_currencies"] == ["EUR"]
    assert out["value_cents"] == 500_000 and out["as_of"] == "2026-11-27"
    vti, bnd = out["holdings"]
    assert vti == {
        "security_id": "vti", "name": "vti fund", "ticker": "VTI", "type": "etf",
        "value_cents": 400_000, "cost_basis_cents": 300_000, "gain_cents": 100_000,
        "gain_pct": 0.3333, "share": 0.8,
        "accounts": [{"account_id": "brokerage", "name": "Brokerage", "mask": "77",
                      "value_cents": 300_000},
                     {"account_id": "ira", "name": "Ira", "mask": "77", "value_cents": 100_000}]}
    assert (bnd["cost_basis_cents"], bnd["gain_cents"], bnd["gain_pct"]) == (None, None, None)
    assert abs(sum(x["share"] for x in out["holdings"]) - 1) < 0.001
    # Totals for gain only cover holdings that have a cost basis.
    assert (out["cost_basis_cents"], out["gain_cents"]) == (300_000, 100_000)
    assert out["by_account"] == [
        {"account_id": "brokerage", "name": "Brokerage", "mask": "77", "institution": "Broker",
         "value_cents": 400_000},
        {"account_id": "ira", "name": "Ira", "mask": "77", "institution": "Broker",
         "value_cents": 100_000}]
    assert out["by_type"] == [{"type": "etf", "value_cents": 400_000},
                              {"type": "fixed income", "value_cents": 100_000}]


def test_cost_basis_missing_everywhere():
    out = build_investments([h("bnd", "brokerage", 100_000, None)], [], START, END)
    assert out["cost_basis_cents"] is None and out["gain_cents"] is None


def test_partial_cost_basis_for_one_security_counts_as_unknown():
    out = build_investments([h("vti", "a", 100, 50), h("vti", "b", 100, None)], [], START, END)
    assert out["holdings"][0]["cost_basis_cents"] is None
    assert out["cost_basis_cents"] is None


def test_monthly_buckets_by_subtype():
    txns = [
        x(date(2026, 9, 3), "cash", "dividend", -1_000),
        x(date(2026, 9, 4), "cash", "qualified dividend", -500),
        x(date(2026, 10, 5), "cash", "non-qualified dividend", -250),
        x(date(2026, 10, 6), "cash", "interest", -75),
        x(date(2026, 10, 7), "fee", "account fee", 300),
        x(date(2026, 10, 8), "buy", "buy", 50_000, fees=495),
        x(date(2026, 11, 1), "cash", "deposit", -100_000),
        x(date(2026, 11, 2), "cash", "contribution", -20_000),
        x(date(2026, 11, 3), "cash", "withdrawal", 5_000),
        x(date(2026, 11, 4), "cash", "distribution", 7_000),
        x(date(2026, 11, 5), "cash", "dividend", -9_999, currency="EUR"),
        x(date(2026, 11, 6), "transfer", "transfer", -1),
    ]
    out = build_investments(HOLDINGS, txns, START, END)
    zero = {"dividends_cents": 0, "interest_cents": 0, "fees_cents": 0, "deposits_cents": 0,
            "withdrawals_cents": 0}
    assert out["months"] == [
        {"month": "2026-09", **zero, "dividends_cents": 1_500},
        {"month": "2026-10", **zero, "dividends_cents": 250, "interest_cents": 75,
         "fees_cents": 795},
        {"month": "2026-11", **zero, "deposits_cents": 120_000, "withdrawals_cents": 12_000},
    ]
    assert out["totals"] == {"dividends_cents": 1_750, "interest_cents": 75, "fees_cents": 795,
                             "deposits_cents": 120_000, "withdrawals_cents": 12_000}


def test_empty():
    out = build_investments([], [], START, END)
    assert out["currency"] == "USD" and out["holdings"] == [] and out["value_cents"] == 0
    assert out["cost_basis_cents"] is None and out["as_of"] is None
    assert len(out["months"]) == 3
