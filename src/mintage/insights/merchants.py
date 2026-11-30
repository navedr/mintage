"""Merchant page figures from one merchant's transactions. Pure: rows in, dict out.
Totals are net money out (Plaid sign: refunds and money in subtract)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from statistics import median

from mintage.dashboard import main_currency
from mintage.insights.recurring import months_back
from mintage.insights.spending import DETAIL_MONTHS, add_months, month_keys, month_start


def build_merchant(key: str, txns: list[dict], today: date) -> dict | None:
    if not txns:
        return None
    currency, others = main_currency([r["currency"] for r in txns])
    txns = sorted((r for r in txns if (r["currency"] or "USD") == currency),
                  key=lambda r: (r["date"], r["id"]))
    since_12m = months_back(today, 12)
    total = sum(r["amount_cents"] for r in txns)
    dates = sorted({r["date"] for r in txns})
    gaps = [(b - a).days for a, b in zip(dates, dates[1:], strict=False)]

    months = month_keys(add_months(month_start(today), -(DETAIL_MONTHS - 1)), DETAIL_MONTHS)
    out_by: dict[str, int] = defaultdict(int)
    in_by: dict[str, int] = defaultdict(int)
    for r in txns:
        m = r["date"].strftime("%Y-%m")
        if r["amount_cents"] > 0:
            out_by[m] += r["amount_cents"]
        else:
            in_by[m] -= r["amount_cents"]
    accounts: dict[str, dict] = {}
    for r in reversed(txns):  # most recently used first
        accounts.setdefault(r["account_id"], {"account_id": r["account_id"],
                                              "name": r["account_name"],
                                              "mask": r["account_mask"]})
    categories = Counter(r["category_primary"] for r in txns if r["category_primary"])
    return {
        "merchant": key, "currency": currency, "other_currencies": others,
        "total_cents": total,
        "total_12m_cents": sum(r["amount_cents"] for r in txns if r["date"] > since_12m),
        "count": len(txns), "average_cents": round(total / len(txns)),
        "median_gap_days": round(median(gaps)) if gaps else None,
        "first_date": dates[0].isoformat(), "last_date": dates[-1].isoformat(),
        "months": [{"month": m, "out_cents": out_by.get(m, 0), "in_cents": in_by.get(m, 0)}
                   for m in months],
        "accounts": list(accounts.values()),
        "category": categories.most_common(1)[0][0] if categories else None,
    }
