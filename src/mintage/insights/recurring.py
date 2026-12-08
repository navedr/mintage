"""Recurring charges and income detected from transaction history. Pure: rows in, dicts out."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median

from mintage.dashboard import main_currency
from mintage.spending import SpendingRules

# cadence -> (nominal days, tolerance in days). biweekly and twice_monthly share the
# mid-month band and are told apart in _mid_month().
CADENCES = {
    "weekly": (7, 2), "biweekly": (14, 1), "twice_monthly": (15, 0), "monthly": (30, 5),
    "quarterly": (91, 10), "yearly": (365, 20),
}
MID_MONTH = (11, 19)          # median gaps here are biweekly, twice-monthly or neither
BIWEEKLY_GAPS = (13, 15)
TWICE_MONTHLY_GAPS = (12, 19)
MONTHLY_FACTOR = {"weekly": 52 / 12, "biweekly": 26 / 12, "twice_monthly": 2.0,
                  "monthly": 1.0, "quarterly": 1 / 3, "yearly": 1 / 12}
MIN_OCCURRENCES = 3
MIN_GAP_FIT = 0.7
AMOUNT_TOLERANCE = 0.2
ACTIVE_FACTOR = 1.5
STOPPED_GRACE_DAYS = 90
PRICE_CHANGE_PCT = 0.05
PRICE_CHANGE_MIN_CENTS = 100
WINDOW_MONTHS = 25
TYPICAL_OF_LAST = 3           # the typical amount is the median of the latest charges


def months_back(today: date, months: int) -> date:
    """The same day `months` calendar months earlier (clamped to the month's last day)."""
    total = today.year * 12 + today.month - 1 - months
    y, m = divmod(total, 12)
    m += 1
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date(y, m, min(today.day, (nxt - timedelta(days=1)).day))


def _fit(gaps: list[int], lo: int, hi: int) -> float:
    return sum(1 for g in gaps if lo <= g <= hi) / len(gaps)


def _mid_month(gaps: list[int], mid: float) -> str | None:
    # Every 14 days: consistently 13-15 day gaps around a 14-day median. Pay on fixed days of
    # the month (15th and last day) also has mostly 13-16 day gaps but a 15-day median.
    if abs(mid - 14) <= 0.5 and _fit(gaps, *BIWEEKLY_GAPS) >= MIN_GAP_FIT:
        return "biweekly"
    if _fit(gaps, *TWICE_MONTHLY_GAPS) >= MIN_GAP_FIT:
        return "twice_monthly"
    return None


def _cadence(gaps: list[int]) -> str | None:
    mid = median(gaps)
    if MID_MONTH[0] <= mid <= MID_MONTH[1]:
        return _mid_month(gaps, mid)
    for name, (nominal, tol) in CADENCES.items():
        if name in ("biweekly", "twice_monthly"):
            continue
        if abs(mid - nominal) <= tol:
            fit = sum(1 for g in gaps if abs(g - nominal) <= tol)
            return name if fit / len(gaps) >= MIN_GAP_FIT else None
    return None


def _item(key: tuple, txns: list[dict], today: date) -> dict | None:
    merchant, direction, currency = key
    txns = sorted(txns, key=lambda r: (r["date"], r["id"]))
    dates = sorted({r["date"] for r in txns})
    if len(dates) < MIN_OCCURRENCES:
        return None
    gaps = [(b - a).days for a, b in zip(dates, dates[1:], strict=False)]
    cadence = _cadence(gaps)
    if cadence is None:
        return None
    amounts = [abs(r["amount_cents"]) for r in txns]
    overall = median(amounts)
    if any(abs(x - overall) > AMOUNT_TOLERANCE * overall for x in amounts):
        return None
    typical = median(amounts[-TYPICAL_OF_LAST:])  # the current price, not the lifetime one

    nominal = CADENCES[cadence][0]
    last_date = dates[-1]
    next_date = last_date + timedelta(days=nominal)
    since_last = (today - last_date).days
    if since_last <= ACTIVE_FACTOR * nominal:
        status = "active"
    elif today <= next_date + timedelta(days=STOPPED_GRACE_DAYS):
        status = "stopped"
    else:
        return None

    last, previous = txns[-1], txns[-2]
    last_cents, prev_cents = abs(last["amount_cents"]), abs(previous["amount_cents"])
    delta = last_cents - prev_cents
    change = (delta if abs(delta) >= PRICE_CHANGE_PCT * prev_cents
              and abs(delta) >= PRICE_CHANGE_MIN_CENTS else None)
    categories = Counter(r["category_primary"] for r in txns if r["category_primary"])
    accounts: dict[str, dict] = {}
    for r in reversed(txns):  # most recently used first
        accounts.setdefault(r["account_id"], {"account_id": r["account_id"],
                                              "name": r["account_name"],
                                              "mask": r["account_mask"]})
    typical_cents = round(typical)
    return {
        "merchant": merchant, "direction": direction, "currency": currency,
        "category": categories.most_common(1)[0][0] if categories else None,
        "cadence": cadence, "typical_cents": typical_cents,
        "monthly_cents": round(typical_cents * MONTHLY_FACTOR[cadence]),
        "last_date": last_date.isoformat(), "last_cents": last_cents,
        "previous_cents": prev_cents, "next_date": next_date.isoformat(), "status": status,
        "price_change_cents": change, "accounts": list(accounts.values()),
        "count": len(txns), "last_transaction_id": last["id"],
    }


def counts_by_rules(rules: SpendingRules, r: dict, direction: str) -> bool:
    """Whether a transaction counts as spending (out) or income (in) under the owner's rules,
    including the description phrases (matched against the description and merchant)."""
    counts = rules.counts_as_spending if direction == "out" else rules.counts_as_income
    ok = counts(r["category_primary"], r["category_detailed"])
    text = f"{r.get('name') or ''}\n{r['merchant'] or ''}".lower()
    if any(k.lower() in text for k in rules.always_count):
        ok = True
    if any(k.lower() in text for k in rules.never_count):
        ok = False
    return ok


def detect(txns: list[dict], today: date, rules: SpendingRules | None = None) -> list[dict]:
    """Recurring outflows and inflows among non-pending transactions (callers pass the last
    25 months). A missing currency is treated as USD. With `rules`, only outflows that count
    as spending become charges and only inflows that count as income become income; without,
    every repeating pattern is returned (used to recognise routine payments)."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in txns:
        if not r["merchant"] or r["amount_cents"] == 0:
            continue
        direction = "out" if r["amount_cents"] > 0 else "in"
        if rules is not None and not counts_by_rules(rules, r, direction):
            continue
        groups[(r["merchant"], direction, r["currency"] or "USD")].append(r)
    items = [it for key, rows in groups.items() if (it := _item(key, rows, today))]
    items.sort(key=lambda it: (-it["monthly_cents"], it["merchant"], it["direction"]))
    return items


def summarize(items: list[dict], txns: list[dict]) -> dict:
    """The Recurring page: main currency only, lists sorted by monthly cost."""
    currency, _ = main_currency([r["currency"] for r in txns])
    others = sorted({it["currency"] for it in items} - {currency})
    mine = [it for it in items if it["currency"] == currency]
    out = [it for it in mine if it["status"] == "active" and it["direction"] == "out"]
    income = [it for it in mine if it["status"] == "active" and it["direction"] == "in"]
    stopped = [it for it in mine if it["status"] == "stopped"]
    return {"currency": currency, "other_currencies": others,
            "monthly_out_cents": sum(it["monthly_cents"] for it in out),
            "out": out, "income": income, "stopped": stopped}
