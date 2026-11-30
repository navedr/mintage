from datetime import date, timedelta

from mintage.insights.networth import build_net_worth

TODAY = date(2026, 11, 29)  # a Sunday


def d(day: int, month: int = 11) -> date:
    return date(2026, month, day)


def acct(account_id, type_, current, currency="USD"):
    return {"account_id": account_id, "type": type_, "currency": currency,
            "balance_current_cents": current}


def snap(account_id, day, cents, currency="USD"):
    return {"account_id": account_id, "date": d(day), "current_cents": cents,
            "currency": currency}


def flow(account_id, day, cents):
    return {"account_id": account_id, "date": d(day), "amount_cents": cents}


def by_date(out):
    return {p["date"]: p for p in out["points"]}


def test_empty_input():
    assert build_net_worth([], [], [], {}, TODAY, 365) == {
        "currency": "USD", "other_currencies": [], "first_snapshot": None, "points": []}


def test_depository_steps_back_and_carries_forward():
    out = build_net_worth(
        [acct("a", "depository", 100_000)],
        [snap("a", 27, 50_000), snap("a", 29, 60_000)],
        [flow("a", 27, 10_000), flow("a", 26, -5_000), flow("a", 25, 2_000),
         flow("a", 24, 999)],
        {"a": d(24)}, TODAY, 8)
    assert out["first_snapshot"] == "2026-11-27"
    pts = by_date(out)
    # Days before the oldest transaction (23rd, 22nd) contribute nothing and are left out.
    assert list(pts) == [f"2026-11-{n}" for n in range(24, 30)]
    assert {k: v["cash_minus_debts_cents"] for k, v in pts.items()} == {
        "2026-11-24": 57_000, "2026-11-25": 55_000, "2026-11-26": 60_000,
        "2026-11-27": 50_000, "2026-11-28": 50_000, "2026-11-29": 60_000}
    assert [pts[f"2026-11-{n}"]["estimated"] for n in range(24, 30)] == [
        True, True, True, False, False, False]
    assert pts["2026-11-26"]["net_worth_cents"] is None
    assert pts["2026-11-27"]["net_worth_cents"] == 50_000


def test_credit_steps_back_with_the_opposite_sign():
    out = build_net_worth(
        [acct("c", "credit", 40_000)],
        [snap("c", 27, 30_000)],
        [flow("c", 27, 5_000), flow("c", 26, -10_000)],
        {"c": d(20)}, TODAY, 5)
    pts = by_date(out)
    assert pts["2026-11-27"]["cash_minus_debts_cents"] == -30_000
    assert pts["2026-11-26"]["cash_minus_debts_cents"] == -25_000
    assert pts["2026-11-25"]["cash_minus_debts_cents"] == -35_000
    assert pts["2026-11-29"]["cash_minus_debts_cents"] == -30_000  # carried forward


def test_loan_is_held_at_its_earliest_known_balance():
    out = build_net_worth(
        [acct("l", "loan", 99_000)], [snap("l", 27, 100_000)], [], {}, TODAY, 5)
    assert [p["cash_minus_debts_cents"] for p in out["points"]] == [-100_000] * 5


def test_cut_off_at_oldest_transaction_and_no_transactions_means_no_estimate():
    out = build_net_worth(
        [acct("a", "depository", 1_000), acct("b", "depository", 5_000)],
        [snap("a", 29, 1_000), snap("b", 29, 5_000)],
        [flow("a", 29, 100), flow("a", 28, 100)], {"a": d(28)}, TODAY, 5)
    pts = by_date(out)
    assert list(pts) == ["2026-11-28", "2026-11-29"]
    assert pts["2026-11-28"]["cash_minus_debts_cents"] == 1_100  # b has no transactions
    assert pts["2026-11-29"]["cash_minus_debts_cents"] == 6_000


def test_investments_only_count_in_net_worth_from_the_first_snapshot():
    out = build_net_worth(
        [acct("a", "depository", 10_000), acct("i", "investment", 210_000),
         acct("o", "other", 1_000)],
        [snap("a", 27, 10_000), snap("i", 28, 200_000)],
        [], {"a": d(1)}, TODAY, 5)
    pts = by_date(out)
    assert pts["2026-11-26"]["net_worth_cents"] is None
    assert all(p["cash_minus_debts_cents"] == 10_000 for p in out["points"])
    # On the 27th the investment account has no snapshot of its own yet: current balance.
    assert pts["2026-11-27"]["net_worth_cents"] == 10_000 + 210_000 + 1_000
    assert pts["2026-11-28"]["net_worth_cents"] == 10_000 + 200_000 + 1_000
    assert pts["2026-11-29"]["net_worth_cents"] == 10_000 + 200_000 + 1_000


def test_no_snapshots_estimates_from_current_balance():
    out = build_net_worth(
        [acct("a", "depository", 1_000)], [], [flow("a", 29, 300)], {"a": d(1)}, TODAY, 3)
    assert out["first_snapshot"] is None
    assert [(p["cash_minus_debts_cents"], p["estimated"], p["net_worth_cents"])
            for p in out["points"]] == [(1_300, True, None), (1_300, True, None),
                                        (1_000, True, None)]


def test_other_currency_is_excluded_and_listed():
    out = build_net_worth(
        [acct("a", "depository", 1_000), acct("b", "depository", 2_000),
         acct("x", "depository", 9_999, currency="CAD"), acct("n", "depository", None)],
        [snap("a", 29, 1_000), snap("b", 29, 2_000), snap("x", 29, 9_999, "CAD")],
        [], {}, TODAY, 1)
    assert out["currency"] == "USD" and out["other_currencies"] == ["CAD"]
    assert out["points"] == [{"date": "2026-11-29", "cash_minus_debts_cents": 3_000,
                              "net_worth_cents": 3_000, "estimated": False}]


def test_missing_currency_counts_as_usd():
    out = build_net_worth([acct("a", "depository", 1_000, currency=None)],
                          [snap("a", 29, 1_000, None)], [], {}, TODAY, 1)
    assert out["currency"] == "USD" and out["points"][0]["cash_minus_debts_cents"] == 1_000


def test_long_ranges_keep_week_ends_and_today():
    monday = TODAY + timedelta(days=1)
    out = build_net_worth([acct("a", "depository", 1_000)], [], [], {"a": date(2020, 1, 1)},
                          monday, 365)
    dates = [date.fromisoformat(p["date"]) for p in out["points"]]
    assert dates[-1] == monday and dates[-2] == TODAY
    assert all(x.isoweekday() == 7 for x in dates[:-1])
    assert len(dates) == 53
    short = build_net_worth([acct("a", "depository", 1_000)], [], [], {"a": date(2020, 1, 1)},
                            monday, 91)
    assert len(short["points"]) == 91
