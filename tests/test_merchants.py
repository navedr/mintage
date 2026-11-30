from datetime import date

from mintage.insights.merchants import build_merchant

TODAY = date(2026, 11, 29)


def txn(day, cents, id_, account="acc-1", currency="USD", category="FOOD_AND_DRINK"):
    return {"id": id_, "date": day, "amount_cents": cents, "currency": currency,
            "merchant": "Cafe", "category_primary": category, "category_detailed": None,
            "account_id": account, "account_name": "Card" if account == "acc-2" else "Checking",
            "account_mask": "4242" if account == "acc-2" else "0001"}


def test_no_transactions():
    assert build_merchant("Cafe", [], TODAY) is None


def test_merchant_stats():
    txns = [
        txn(date(2024, 10, 1), 1_000, "a"),          # older than the 24-month chart
        txn(date(2025, 11, 29), 500, "b"),           # exactly 12 months ago: not in the 12m total
        txn(date(2026, 3, 10), 2_000, "c", category="GENERAL_MERCHANDISE"),
        txn(date(2026, 3, 20), -300, "d"),           # a refund
        txn(date(2026, 11, 1), 1_200, "e", account="acc-2"),
        txn(date(2026, 11, 2), 9_999, "f", currency="EUR"),
    ]
    out = build_merchant("Cafe", txns, TODAY)
    assert out["merchant"] == "Cafe" and out["currency"] == "USD"
    assert out["other_currencies"] == ["EUR"]
    assert out["total_cents"] == 1_000 + 500 + 2_000 - 300 + 1_200
    assert out["total_12m_cents"] == 2_000 - 300 + 1_200
    assert out["count"] == 5
    assert out["average_cents"] == round(4_400 / 5)
    # gaps between distinct dates: 424, 101, 10, 226 -> median 163.5 -> 164
    assert out["median_gap_days"] == 164
    assert (out["first_date"], out["last_date"]) == ("2024-10-01", "2026-11-01")
    assert len(out["months"]) == 24
    assert out["months"][0] == {"month": "2024-12", "out_cents": 0, "in_cents": 0}
    assert out["months"][-1] == {"month": "2026-11", "out_cents": 1_200, "in_cents": 0}
    march = next(m for m in out["months"] if m["month"] == "2026-03")
    assert march == {"month": "2026-03", "out_cents": 2_000, "in_cents": 300}
    assert out["accounts"] == [{"account_id": "acc-2", "name": "Card", "mask": "4242"},
                               {"account_id": "acc-1", "name": "Checking", "mask": "0001"}]
    assert out["category"] == "FOOD_AND_DRINK"


def test_single_date_has_no_gap():
    out = build_merchant("Cafe", [txn(date(2026, 11, 1), 100, "a"),
                                  txn(date(2026, 11, 1), 100, "b")], TODAY)
    assert out["median_gap_days"] is None and out["count"] == 2
