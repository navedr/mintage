from datetime import date, timedelta

import pytest

from mintage.insights.alerts import (
    DEFAULT_THRESHOLDS,
    AlertThresholds,
    ThresholdsError,
    find,
    thresholds_from_dict,
    thresholds_to_dict,
)
from mintage.insights.recurring import detect
from mintage.store import repo

TODAY = date(2026, 11, 29)
_ids = iter(range(1, 1_000_000))


def txn(day: date, cents: int, merchant="Shell", account="acc-1", currency="USD", id_=None):
    return {"id": id_ or f"t{next(_ids)}", "date": day, "amount_cents": cents,
            "currency": currency, "merchant": merchant, "category_primary": None,
            "category_detailed": None, "account_id": account, "account_name": "Card",
            "account_mask": "4242"}


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def kinds(items):
    return [(i["kind"], i["merchant"], i["amount_cents"]) for i in items]


def history(merchant="Shell", cents=4000, n=3, start=100):
    return [txn(ago(start + 7 * k), cents, merchant) for k in range(n)]


# ---- large -------------------------------------------------------------------

def test_large_for_this_merchant():
    t = txn(ago(2), 12_001, id_="big")
    items = find(history() + [t], [], TODAY)
    assert kinds(items) == [("large", "Shell", 12_001)]
    item = items[0]
    assert item == {"key": "large:big", "kind": "large", "date": ago(2).isoformat(),
                    "merchant": "Shell", "amount_cents": 12_001, "currency": "USD",
                    "account_id": "acc-1", "account_name": "Card", "account_mask": "4242",
                    "reason": "3.0× your usual at Shell"}


def test_large_boundaries():
    assert find(history() + [txn(ago(2), 12_000)], [], TODAY) == []  # exactly 3x
    assert find(history(n=2) + [txn(ago(2), 50_000)], [], TODAY) == []  # only 2 prior
    small = history(cents=600)
    assert find(small + [txn(ago(2), 1_999)], [], TODAY) == []  # under $20
    assert kinds(find(small + [txn(ago(2), 2_000)], [], TODAY)) == [("large", "Shell", 2_000)]


def test_large_uses_only_the_prior_twelve_months():
    old = [txn(ago(400 + k), 4000) for k in range(3)]
    assert find(old + [txn(ago(2), 50_000)], [], TODAY) == []


def test_large_ignores_refunds_and_older_than_thirty_days():
    assert find(history() + [txn(ago(2), -50_000)], [], TODAY) == []
    assert find(history(start=200) + [txn(ago(30), 50_000)], [], TODAY) == []
    assert find(history(start=200) + [txn(ago(29), 50_000)], [], TODAY)


# ---- new merchant ------------------------------------------------------------

def test_new_merchant():
    items = find([txn(ago(3), 5_000, "Acme Tools", id_="new")], [], TODAY)
    assert [(i["key"], i["reason"]) for i in items] == [
        ("new_merchant:new", "First charge from this merchant")]
    assert find([txn(ago(3), 4_999, "Acme Tools")], [], TODAY) == []


def test_new_merchant_needs_no_earlier_transaction_in_any_direction():
    assert find([txn(ago(40), -1_000, "Acme Tools"), txn(ago(3), 9_000, "Acme Tools")],
                [], TODAY) == []
    # Two charges on the first day: only the first one is new.
    two = [txn(ago(3), 9_000, "Acme Tools", id_="a"), txn(ago(3), 8_000, "Acme Tools", id_="b")]
    assert [i["key"] for i in find(two, [], TODAY)] == ["new_merchant:a"]


# ---- duplicates --------------------------------------------------------------

def test_possible_duplicate_flags_the_later_charge():
    base = history("Cafe", 1_250, start=100)
    items = find(base + [txn(date(2026, 11, 12), 1_250, "Cafe", id_="first"),
                         txn(date(2026, 11, 14), 1_250, "Cafe", id_="second")], [], TODAY)
    assert [(i["key"], i["reason"]) for i in items] == [
        ("duplicate:second", "Same amount as a charge on Nov 12")]


def test_duplicate_boundaries():
    base = history("Cafe", 1_250, start=100)
    three_days = [txn(date(2026, 11, 12), 1_250, "Cafe"), txn(date(2026, 11, 15), 1_250, "Cafe")]
    assert find(base + three_days, [], TODAY) == []
    other_amount = [txn(ago(5), 1_250, "Cafe"), txn(ago(4), 1_251, "Cafe")]
    assert find(base + other_amount, [], TODAY) == []
    other_account = [txn(ago(5), 1_250, "Cafe"), txn(ago(4), 1_250, "Cafe", account="acc-2")]
    assert find(base + other_account, [], TODAY) == []


def test_one_off_double_charge_is_flagged():
    pair = [txn(ago(6), 4_999, "Gadget Shop", id_="g1"), txn(ago(5), 4_999, "Gadget Shop",
                                                              id_="g2")]
    assert [i["key"] for i in find(pair, [], TODAY) if i["kind"] == "duplicate"] == [
        "duplicate:g2"]


def test_small_double_charge_is_not_flagged():
    pair = [txn(ago(6), 800, "Cafe"), txn(ago(5), 800, "Cafe")]
    assert [i for i in find(pair, [], TODAY) if i["kind"] == "duplicate"] == []
    edge = [txn(ago(6), 1_000, "Cafe", id_="e1"), txn(ago(5), 1_000, "Cafe", id_="e2")]
    assert [i["key"] for i in find(edge, [], TODAY)] == ["duplicate:e2"]


def test_twice_daily_fares_are_not_flagged():
    fares = [txn(ago(d), 275, "Metro", id_=f"f{d}{k}") for d in range(60) for k in range(2)]
    assert find(fares, [], TODAY) == []


def test_routine_same_amount_charges_are_not_duplicates():
    # Lunch at the same price 3+ times in the 90 days before: routine, not a double charge.
    routine = [txn(ago(80 - 20 * k), 1_250, "Deli") for k in range(3)]
    pair = [txn(ago(6), 1_250, "Deli"), txn(ago(5), 1_250, "Deli")]
    assert [i for i in find(routine + pair, [], TODAY) if i["kind"] == "duplicate"] == []
    # Only twice before: still flagged.
    flagged = find(routine[1:] + pair, [], TODAY)
    assert [i["kind"] for i in flagged] == ["duplicate"]


def test_duplicates_skip_weekly_recurring_merchants():
    weekly = [txn(ago(7 * k), 1_500, "Laundry") for k in range(8)]
    extra = txn(ago(1), 1_500, "Laundry")
    recurring = detect(weekly + [extra], TODAY)
    assert recurring and recurring[0]["cadence"] == "weekly"
    assert find(weekly + [extra], recurring, TODAY) == []


# ---- price increase ------------------------------------------------------------

def _monthly(last_cents, last_day=5):
    rows = [txn(date(2026, m, 5), 1_399, "Netflix") for m in range(1, 11)]
    return rows + [txn(date(2026, 11, last_day), last_cents, "Netflix", id_="nov")]


def test_price_increase_from_recurring():
    txns = _monthly(1_599)
    items = find(txns, detect(txns, TODAY), TODAY)
    assert [(i["key"], i["reason"], i["amount_cents"]) for i in items] == [
        ("price_increase:nov", "Up $2.00 from $13.99", 1_599)]


def test_price_increase_follows_spending_rules():
    from mintage.spending import SpendingRules
    txns = _monthly(1_599)
    for r in txns:
        r["category_primary"] = "TRANSFER_OUT"
        r["category_detailed"] = "TRANSFER_OUT_ACCOUNT_TRANSFER"
    # Every detected pattern still guards duplicates, but only charges raise price alerts.
    assert find(txns, detect(txns, TODAY), TODAY, detect(txns, TODAY, SpendingRules())) == []
    for r in txns:
        r["category_primary"] = "ENTERTAINMENT"
        r["category_detailed"] = "ENTERTAINMENT_TV_AND_MOVIES"
    items = find(txns, detect(txns, TODAY), TODAY, detect(txns, TODAY, SpendingRules()))
    assert [i["key"] for i in items] == ["price_increase:nov"]


def test_price_decrease_or_old_change_is_not_flagged():
    txns = _monthly(1_199)
    assert find(txns, detect(txns, TODAY), TODAY) == []
    old = [txn(date(2026, m, 5), 1_399, "Netflix") for m in range(1, 10)]
    old.append(txn(date(2026, 10, 20), 1_599, "Netflix"))
    old_items = detect(old, TODAY)
    assert old_items and old_items[0]["price_change_cents"] == 200
    assert find(old, old_items, TODAY) == []  # latest charge is more than 30 days ago


def test_other_currency_reason_uses_the_code():
    txns = [dict(r, currency="EUR") for r in _monthly(1_599)]
    items = find(txns, detect(txns, TODAY), TODAY)
    assert items[0]["reason"] == "Up 2.00 EUR from 13.99 EUR"


def test_newest_first():
    txns = [txn(ago(9), 6_000, "A shop"), txn(ago(2), 6_000, "B shop")]
    assert [i["merchant"] for i in find(txns, [], TODAY)] == ["B shop", "A shop"]


# ---- dismissal store -------------------------------------------------------------

def test_dismiss_is_idempotent(engine):
    with engine.begin() as c:
        repo.dismiss_alert(c, "large:t1", "2026-11-29T00:00:00+00:00")
        repo.dismiss_alert(c, "large:t1", "2026-11-30T00:00:00+00:00")
    with engine.connect() as c:
        assert repo.dismissed_keys(c) == {"large:t1"}


def test_amounts_are_positive():
    assert find([txn(ago(1), 5_000, "Zed")], [], TODAY)[0]["amount_cents"] == 5_000


# ---- thresholds ----------------------------------------------------------------

def test_default_thresholds_are_the_old_constants():
    assert DEFAULT_THRESHOLDS == AlertThresholds(3.0, 5_000, 1_000)


def test_thresholds_change_what_is_flagged():
    big = history() + [txn(ago(2), 9_000)]  # 2.25x the usual 40.00
    assert find(big, [], TODAY) == []
    loose = AlertThresholds(large_factor=2.0)
    assert kinds(find(big, [], TODAY, thresholds=loose)) == [("large", "Shell", 9_000)]

    first = [txn(ago(2), 3_000, merchant="Lamp Co")]
    assert find(first, [], TODAY) == []
    low = AlertThresholds(new_merchant_min_cents=2_500)
    assert kinds(find(first, [], TODAY, thresholds=low)) == [("new_merchant", "Lamp Co", 3_000)]

    pair = [txn(ago(3), 900, merchant="Cafe"), txn(ago(2), 900, merchant="Cafe")]
    assert find(pair, [], TODAY) == []
    small = AlertThresholds(duplicate_min_cents=500)
    assert kinds(find(pair, [], TODAY, thresholds=small)) == [("duplicate", "Cafe", 900)]


@pytest.mark.parametrize("data,message", [
    ({"large_factor": 1.4}, "between 1.5 and 20"),
    ({"large_factor": 21}, "between 1.5 and 20"),
    ({"large_factor": True}, "between 1.5 and 20"),
    ({"large_factor": "3"}, "between 1.5 and 20"),
    ({"large_factor": float("nan")}, "between 1.5 and 20"),
    ({"new_merchant_min_cents": -1}, "new-merchant minimum"),
    ({"new_merchant_min_cents": 1_000_001}, "new-merchant minimum"),
    ({"duplicate_min_cents": 10.5}, "duplicate minimum"),
    ("nope", "JSON object"),
])
def test_thresholds_are_validated(data, message):
    with pytest.raises(ThresholdsError, match=message):
        thresholds_from_dict(data)


def test_thresholds_round_trip_and_partial_updates():
    t = thresholds_from_dict({"large_factor": 2.5, "new_merchant_min_cents": 0,
                              "duplicate_min_cents": 1_000_000})
    assert thresholds_to_dict(t) == {"large_factor": 2.5, "new_merchant_min_cents": 0,
                                     "duplicate_min_cents": 1_000_000}
    assert thresholds_from_dict({}) == DEFAULT_THRESHOLDS
    assert thresholds_from_dict({"large_factor": 20}, base=t).new_merchant_min_cents == 0
