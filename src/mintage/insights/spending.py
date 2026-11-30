"""Spending page arithmetic: category shares, "vs usual", monthly trend and year over year.
Pure: takes summary rows (from queries.summarize), returns plain dicts."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

TREND_TOP = 6
TREND_MONTHS = 12
DETAIL_MONTHS = 24
USUAL_MONTHS = 6
REST = "Everything else"


def month_start(d: date) -> date:
    return d.replace(day=1)


def add_months(first: date, n: int) -> date:
    total = first.year * 12 + first.month - 1 + n
    return date(total // 12, total % 12 + 1, 1)


def month_keys(first: date, n: int) -> list[str]:
    return [add_months(first, k).strftime("%Y-%m") for k in range(n)]


def usual_window(start: date) -> tuple[date, date]:
    """The 6 full calendar months before the month `start` falls in."""
    first = month_start(start)
    return add_months(first, -USUAL_MONTHS), first - timedelta(days=1)


def full_months(start: date, end: date) -> tuple[date, date, int] | None:
    """(first day, last day, count) of the complete calendar months inside [start, end];
    None when there are none (a partial first or last month is left out)."""
    first = start if start.day == 1 else add_months(month_start(start), 1)
    after = add_months(month_start(end), 1)
    last_month = after if end == after - timedelta(days=1) else month_start(end)
    count = (last_month.year - first.year) * 12 + last_month.month - first.month
    if count <= 0:
        return None
    return first, last_month - timedelta(days=1), count


def same_day_last_year(d: date) -> date:
    if d.month == 2 and d.day == 29:
        return date(d.year - 1, 2, 28)
    return d.replace(year=d.year - 1)


def yoy_spans(end: date) -> dict:
    ly = same_day_last_year(end)
    return {
        "month": ((month_start(end), end), (month_start(ly), ly)),
        "ytd": ((date(end.year, 1, 1), end), (date(ly.year, 1, 1), ly)),
    }


def by_currency(results: list[dict]) -> dict[str, dict]:
    """queries.summarize output keyed by currency (missing = USD), merging the two if both."""
    out: dict[str, dict] = {}
    for r in results:
        cur = r["currency"] or "USD"
        m = out.setdefault(cur, {"total_cents": 0, "count": 0, "groups": {}})
        m["total_cents"] += r["total_cents"]
        m["count"] += r["count"]
        for g in r["groups"]:
            prev = m["groups"].get(g["key"], {"key": g["key"], "total_cents": 0, "count": 0})
            m["groups"][g["key"]] = {"key": g["key"],
                                     "total_cents": prev["total_cents"] + g["total_cents"],
                                     "count": prev["count"] + g["count"]}
    for m in out.values():
        m["groups"] = sorted(m["groups"].values(), key=lambda g: (-g["total_cents"], g["key"]))
    return out


def pick_currency(results: list[dict]) -> tuple[str, list[str]]:
    """Main currency = the one with the most transactions (ties by code); others listed."""
    counts: Counter = Counter()
    for r in results:
        counts[r["currency"] or "USD"] += r["count"]
    if not counts:
        return "USD", []
    main = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return main, sorted(c for c in counts if c != main)


def category_rows(groups: list[dict], total: int, full_groups: list[dict], n_full: int,
                  usual_groups: list[dict]) -> list[dict]:
    """`groups`/`total` cover the whole period; "vs usual" compares only its `n_full` complete
    months (`full_groups`) with the 6 full months before them (`usual_groups`)."""
    usual = {g["key"]: g["total_cents"] / USUAL_MONTHS for g in usual_groups}
    full = {g["key"]: g["total_cents"] for g in full_groups}
    rows = []
    for g in groups:
        u = usual.get(g["key"], 0) if n_full else 0
        avg = full.get(g["key"], 0) / n_full if n_full else 0
        rows.append({
            "key": g["key"], "total_cents": g["total_cents"],
            "share": round(g["total_cents"] / total, 4) if total else 0.0,
            "usual_monthly_cents": round(u) if u else None,
            "vs_usual": round((avg - u) / u, 4) if u else None,
        })
    return rows


def trend(months: list[str], total_by_month: dict[str, int],
          top: list[tuple[str, dict[str, int]]], *, has_rest: bool) -> dict:
    series = [{"key": k, "cents": [by.get(m, 0) for m in months]} for k, by in top]
    if has_rest:
        series.append({"key": REST, "cents": [
            total_by_month.get(m, 0) - sum(by.get(m, 0) for _, by in top) for m in months]})
    return {"months": months, "series": series}
