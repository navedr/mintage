from datetime import date, timedelta

import pytest

from mintage.insights.recurring import detect
from mintage.spending import SpendingRules

TODAY = date(2026, 11, 29)


def txn(day: date, cents: int, merchant="Netflix", currency="USD", account="acc-1",
        id_=None, category="ENTERTAINMENT", detailed=None):
    return {"id": id_ or f"{merchant}-{day.isoformat()}-{cents}", "date": day,
            "amount_cents": cents, "currency": currency, "merchant": merchant,
            "category_primary": category, "category_detailed": detailed, "account_id": account,
            "account_name": "Checking", "account_mask": "0001"}


def series(last: date, gaps: list[int], amounts, **kw) -> list[dict]:
    """Transactions ending on `last`, with the given gaps (oldest first) between them."""
    dates = [last]
    for g in reversed(gaps):
        dates.insert(0, dates[0] - timedelta(days=g))
    if isinstance(amounts, int):
        amounts = [amounts] * len(dates)
    return [txn(d, a, **kw) for d, a in zip(dates, amounts, strict=True)]


def only(items):
    assert len(items) == 1, items
    return items[0]


@pytest.mark.parametrize("cadence,gap,monthly", [
    ("weekly", 7, 4333), ("biweekly", 14, 2167), ("monthly", 30, 1000),
    ("quarterly", 91, 333), ("yearly", 365, 83),
])
def test_each_cadence(cadence, gap, monthly):
    item = only(detect(series(TODAY - timedelta(days=1), [gap] * 3, 1000), TODAY))
    assert item["cadence"] == cadence and item["monthly_cents"] == monthly
    assert item["typical_cents"] == 1000 and item["direction"] == "out"
    assert item["next_date"] == (TODAY - timedelta(days=1) + timedelta(days={
        "weekly": 7, "biweekly": 14, "monthly": 30, "quarterly": 91, "yearly": 365}[cadence])
                                 ).isoformat()
    assert item["status"] == "active" and item["count"] == 4


def test_calendar_monthly_bill():
    days = [date(2026, m, 15) for m in range(1, 12)]
    item = only(detect([txn(d, 1599) for d in days], TODAY))
    assert item == {
        "merchant": "Netflix", "direction": "out", "currency": "USD",
        "category": "ENTERTAINMENT", "cadence": "monthly", "typical_cents": 1599,
        "monthly_cents": 1599, "last_date": "2026-11-15", "last_cents": 1599,
        "previous_cents": 1599, "next_date": "2026-12-15", "status": "active",
        "price_change_cents": None,
        "accounts": [{"account_id": "acc-1", "name": "Checking", "mask": "0001"}],
        "count": 11, "last_transaction_id": "Netflix-2026-11-15-1599",
    }


def test_gap_fit_needs_seventy_percent():
    assert detect(series(TODAY, [7] * 7 + [12] * 3, 1000), TODAY)  # 7/10
    assert detect(series(TODAY, [7] * 9 + [12] * 4, 1000), TODAY) == []  # 9/13 = 69%


def test_amounts_within_twenty_percent_of_median():
    assert detect(series(TODAY, [30] * 3, [1000, 1000, 1000, 1200]), TODAY)
    assert detect(series(TODAY, [30] * 3, [1000, 1000, 1000, 1201]), TODAY) == []
    assert detect(series(TODAY, [30] * 3, [1000, 1000, 1000, 799]), TODAY) == []


def test_fewer_than_three_is_not_recurring():
    assert detect(series(TODAY, [30], 1000), TODAY) == []
    # Two charges on one day do not make a third occurrence.
    same_day = series(TODAY, [30], 1000) + [txn(TODAY, 1000, id_="dup")]
    assert detect(same_day, TODAY) == []


def test_irregular_gaps_are_not_recurring():
    assert detect(series(TODAY, [20, 50, 3, 60], 1000), TODAY) == []


def test_active_stopped_and_dropped():
    active = only(detect(series(TODAY - timedelta(days=45), [30] * 3, 1000), TODAY))
    assert active["status"] == "active"
    stopped = only(detect(series(TODAY - timedelta(days=46), [30] * 3, 1000), TODAY))
    assert stopped["status"] == "stopped"
    # Still listed 90 days after the expected date, then dropped.
    last = TODAY - timedelta(days=120)
    assert only(detect(series(last, [30] * 3, 1000), TODAY))["status"] == "stopped"
    assert detect(series(last - timedelta(days=1), [30] * 3, 1000), TODAY) == []


@pytest.mark.parametrize("previous,last,change", [
    (1399, 1599, 200),
    (1000, 1060, None),    # 6% but under $1
    (10000, 10400, None),  # $4 but under 5%
    (10000, 10500, 500),
    (1599, 1399, -200),
])
def test_price_change(previous, last, change):
    item = only(detect(series(TODAY, [30] * 3, [previous, previous, previous, last]), TODAY))
    assert item["price_change_cents"] == change
    assert (item["previous_cents"], item["last_cents"]) == (previous, last)


def test_income_is_separate_from_spending_and_positive():
    txns = (series(TODAY, [14] * 4, -250_000, merchant="ACME PAYROLL", category="INCOME")
            + series(TODAY, [30] * 3, 1000, merchant="ACME PAYROLL"))
    items = detect(txns, TODAY)
    assert {(i["direction"], i["typical_cents"]) for i in items} == {
        ("in", 250_000), ("out", 1000)}


def test_currencies_are_grouped_separately():
    txns = series(TODAY, [30] * 3, 1000) + series(TODAY, [30] * 3, 1500, currency="CAD")
    assert sorted((i["currency"], i["typical_cents"]) for i in detect(txns, TODAY)) == [
        ("CAD", 1500), ("USD", 1000)]


def test_accounts_listed_most_recent_first():
    txns = series(TODAY, [30] * 3, 1000)
    txns[-1] = {**txns[-1], "account_id": "acc-2", "account_name": "Card",
                "account_mask": "4242"}
    assert [a["account_id"] for a in only(detect(txns, TODAY))["accounts"]] == [
        "acc-2", "acc-1"]


def test_months_back_clamps_to_month_end():
    from mintage.insights.recurring import months_back
    assert months_back(date(2026, 11, 29), 13) == date(2025, 10, 29)
    assert months_back(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert months_back(date(2025, 1, 31), 13) == date(2023, 12, 31)


def test_summarize_keeps_the_main_currency_and_splits_lists():
    from mintage.insights.recurring import summarize
    txns = (series(TODAY, [30] * 3, 1000) + series(TODAY, [30] * 3, 3000, merchant="Gym")
            + series(TODAY - timedelta(days=60), [30] * 3, 500, merchant="Old")
            + series(TODAY, [14] * 3, -90_000, merchant="Payroll")
            + series(TODAY, [30] * 3, 700, merchant="Spotify", currency="EUR"))
    out = summarize(detect(txns, TODAY), txns)
    assert out["currency"] == "USD" and out["other_currencies"] == ["EUR"]
    assert [i["merchant"] for i in out["out"]] == ["Gym", "Netflix"]
    assert out["monthly_out_cents"] == 4000
    assert [i["merchant"] for i in out["income"]] == ["Payroll"]
    assert [i["merchant"] for i in out["stopped"]] == ["Old"]


def test_pay_on_the_15th_and_last_day_is_twice_monthly():
    import calendar
    days = []
    for m in range(1, 12):
        days += [date(2026, m, 15), date(2026, m, calendar.monthrange(2026, m)[1])]
    days = [d for d in days if d <= TODAY]
    item = only(detect([txn(d, -300_000, merchant="Payroll") for d in days], TODAY))
    assert item["cadence"] == "twice_monthly" and item["direction"] == "in"
    assert item["monthly_cents"] == 600_000
    assert item["next_date"] == (days[-1] + timedelta(days=15)).isoformat()


def test_every_fourteen_days_is_biweekly():
    item = only(detect(series(TODAY, [14, 14, 13, 15, 14, 14, 14], -300_000), TODAY))
    assert item["cadence"] == "biweekly"
    assert item["monthly_cents"] == round(300_000 * 26 / 12)


def test_scattered_mid_month_gaps_are_not_recurring():
    assert detect(series(TODAY, [11, 17, 11, 17, 25, 11], 1000), TODAY) == []


def test_yearly_needs_the_25_month_window():
    from mintage.insights.recurring import WINDOW_MONTHS, months_back
    assert WINDOW_MONTHS == 25
    yearly = series(date(2026, 11, 1), [365, 365], 9_900, merchant="Domain")
    assert all(r["date"] >= months_back(TODAY, WINDOW_MONTHS) for r in yearly)
    assert only(detect(yearly, TODAY))["cadence"] == "yearly"


def test_typical_is_the_median_of_the_last_three():
    txns = series(TODAY, [30] * 23, [1549] * 18 + [1799] * 6)
    item = only(detect(txns, TODAY))
    assert item["typical_cents"] == 1799 and item["monthly_cents"] == 1799


def _rules_fixture():
    return (
        series(TODAY, [30] * 5, 120_000, merchant="Chase Card", category="LOAN_PAYMENTS",
               detailed="LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
        + series(TODAY, [30] * 5, 50_000, merchant="To savings", category="TRANSFER_OUT",
                 detailed="TRANSFER_OUT_ACCOUNT_TRANSFER")
        + series(TODAY, [30] * 5, 200_000, merchant="Landlord", category="RENT_AND_UTILITIES",
                 detailed="RENT_AND_UTILITIES_RENT")
        + series(TODAY, [14] * 6, -250_000, merchant="ACME PAYROLL", category="INCOME",
                 detailed="INCOME_WAGES")
        + series(TODAY, [30] * 5, -50_000, merchant="From savings", category="TRANSFER_IN",
                 detailed="TRANSFER_IN_ACCOUNT_TRANSFER")
    )


def test_spending_rules_decide_what_is_a_charge_or_income():
    items = detect(_rules_fixture(), TODAY, SpendingRules())
    assert {(i["merchant"], i["direction"]) for i in items} == {
        ("Landlord", "out"), ("ACME PAYROLL", "in")}


def test_a_changed_rule_changes_the_result():
    rules = SpendingRules(spending={"LOAN_PAYMENTS_CREDIT_CARD_PAYMENT": True,
                                    "RENT_AND_UTILITIES_RENT": False},
                          income={"TRANSFER_IN_ACCOUNT_TRANSFER": True})
    items = detect(_rules_fixture(), TODAY, rules)
    assert {(i["merchant"], i["direction"]) for i in items} == {
        ("Chase Card", "out"), ("ACME PAYROLL", "in"), ("From savings", "in")}


def test_description_phrases_apply():
    rules = SpendingRules(never_count=("landlord",), always_count=("savings",))
    items = detect(_rules_fixture(), TODAY, rules)
    assert {(i["merchant"], i["direction"]) for i in items} == {
        ("To savings", "out"), ("ACME PAYROLL", "in"), ("From savings", "in")}
