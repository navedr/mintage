from datetime import date

from mintage.insights import spending as sp


def test_month_helpers():
    assert sp.add_months(date(2026, 11, 1), -11) == date(2025, 12, 1)
    assert sp.add_months(date(2026, 1, 1), 1) == date(2026, 2, 1)
    assert sp.month_keys(date(2025, 12, 1), 3) == ["2025-12", "2026-01", "2026-02"]


def test_usual_window_is_the_six_full_months_before_the_start():
    assert sp.usual_window(date(2026, 9, 1)) == (date(2026, 3, 1), date(2026, 8, 31))
    assert sp.usual_window(date(2026, 9, 15)) == (date(2026, 3, 1), date(2026, 8, 31))
    assert sp.usual_window(date(2026, 2, 10)) == (date(2025, 8, 1), date(2026, 1, 31))


def test_full_months_inside_the_period():
    assert sp.full_months(date(2026, 9, 1), date(2026, 11, 30)) == (
        date(2026, 9, 1), date(2026, 11, 30), 3)
    # A trailing partial month (end = today) and a leading partial month are left out.
    assert sp.full_months(date(2026, 8, 15), date(2026, 11, 2)) == (
        date(2026, 9, 1), date(2026, 10, 31), 2)
    assert sp.full_months(date(2026, 11, 1), date(2026, 11, 29)) is None  # "This month"
    assert sp.full_months(date(2026, 2, 1), date(2026, 2, 28)) == (
        date(2026, 2, 1), date(2026, 2, 28), 1)


def test_categories_vs_usual():
    full = [{"key": "FOOD", "total_cents": 36_000}, {"key": "TRAVEL", "total_cents": 4_000}]
    out = sp.category_rows(
        [{"key": "FOOD", "total_cents": 40_000}, {"key": "TRAVEL", "total_cents": 4_000},
         {"key": "NEW", "total_cents": 0}],
        44_000, full, 3,
        [{"key": "FOOD", "total_cents": 60_000}, {"key": "TRAVEL", "total_cents": 9_600}])
    assert out == [
        # 12,000/month in the full months vs 10,000/month usually
        {"key": "FOOD", "total_cents": 40_000, "share": 0.9091, "usual_monthly_cents": 10_000,
         "vs_usual": 0.2},
        # 1,333.33/month now vs 1,600 usually
        {"key": "TRAVEL", "total_cents": 4_000, "share": 0.0909, "usual_monthly_cents": 1_600,
         "vs_usual": -0.1667},
        {"key": "NEW", "total_cents": 0, "share": 0.0, "usual_monthly_cents": None,
         "vs_usual": None},
    ]
    assert sp.category_rows([{"key": "X", "total_cents": 0}], 0, [], 0, [])[0]["share"] == 0.0


def test_no_complete_month_means_no_vs_usual():
    out = sp.category_rows([{"key": "FOOD", "total_cents": 5_000}], 5_000, [], 0,
                           [{"key": "FOOD", "total_cents": 60_000}])
    assert out[0]["usual_monthly_cents"] is None and out[0]["vs_usual"] is None


def test_trend_top_six_plus_everything_else():
    months = ["2026-10", "2026-11"]
    totals = {"2026-10": 1_000, "2026-11": 2_000}
    top = [(f"C{n}", {"2026-10": 100, "2026-11": 200}) for n in range(6)]
    out = sp.trend(months, totals, top, has_rest=True)
    assert out["months"] == months
    assert [s["key"] for s in out["series"]] == [*[f"C{n}" for n in range(6)], "Everything else"]
    assert out["series"][0]["cents"] == [100, 200]
    assert out["series"][-1]["cents"] == [400, 800]
    assert [s["key"] for s in sp.trend(months, totals, top[:2], has_rest=False)["series"]] == [
        "C0", "C1"]


def test_yoy_spans_including_leap_day():
    assert sp.yoy_spans(date(2026, 11, 29)) == {
        "month": ((date(2026, 11, 1), date(2026, 11, 29)), (date(2025, 11, 1), date(2025, 11, 29))),
        "ytd": ((date(2026, 1, 1), date(2026, 11, 29)), (date(2025, 1, 1), date(2025, 11, 29))),
    }
    leap = sp.yoy_spans(date(2028, 2, 29))
    assert leap["month"][1] == (date(2027, 2, 1), date(2027, 2, 28))
    assert leap["ytd"][1] == (date(2027, 1, 1), date(2027, 2, 28))


def test_pick_currency_by_transaction_count():
    assert sp.pick_currency([{"currency": "EUR", "count": 2}, {"currency": "USD", "count": 5},
                             {"currency": None, "count": 1}]) == ("USD", ["EUR"])
    assert sp.pick_currency([]) == ("USD", [])
