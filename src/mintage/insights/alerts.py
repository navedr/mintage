"""Unusual activity ("Worth a look") over recent outflows. Pure: rows in, dicts out.
Spending rules are not applied: a suspicious charge matters whatever its category."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

from mintage.insights.recurring import months_back
from mintage.money import format_cents

KINDS = ("large", "new_merchant", "duplicate", "price_increase")
WINDOW_DAYS = 30
LARGE_FACTOR = 3
LARGE_MIN_PRIOR = 3
LARGE_MIN_CENTS = 2_000
LARGE_LOOKBACK_MONTHS = 12
NEW_MERCHANT_MIN_CENTS = 5_000
DUPLICATE_DAYS = 2
DUPLICATE_MIN_CENTS = 1_000
ROUTINE_DAYS = 90
ROUTINE_MIN_COUNT = 3
LARGE_FACTOR_RANGE = (1.5, 20.0)
MIN_CENTS_RANGE = (0, 1_000_000)  # $0 to $10,000


class ThresholdsError(ValueError):
    """Thresholds outside their ranges; the message says which."""


@dataclass(frozen=True)
class AlertThresholds:
    """The owner's "unusual" settings, shared by Worth a look, unusual_activity and push."""
    large_factor: float = float(LARGE_FACTOR)
    new_merchant_min_cents: int = NEW_MERCHANT_MIN_CENTS
    duplicate_min_cents: int = DUPLICATE_MIN_CENTS


DEFAULT_THRESHOLDS = AlertThresholds()


def thresholds_from_dict(data: object,
                         base: AlertThresholds = DEFAULT_THRESHOLDS) -> AlertThresholds:
    """Validated thresholds; keys left out keep their value from `base`."""
    if not isinstance(data, dict):
        raise ThresholdsError("Send the thresholds as a JSON object.")
    factor = data.get("large_factor", base.large_factor)
    lo, hi = LARGE_FACTOR_RANGE
    if (isinstance(factor, bool) or not isinstance(factor, int | float)
            or not math.isfinite(factor) or not lo <= factor <= hi):
        raise ThresholdsError("The large-charge multiple must be between 1.5 and 20.")
    cents = {}
    for key, label in (("new_merchant_min_cents", "new-merchant minimum"),
                       ("duplicate_min_cents", "duplicate minimum")):
        value = data.get(key, getattr(base, key))
        if (isinstance(value, bool) or not isinstance(value, int)
                or not MIN_CENTS_RANGE[0] <= value <= MIN_CENTS_RANGE[1]):
            raise ThresholdsError(f"The {label} must be a whole number of cents from 0 to"
                                  " 1000000 ($0 to $10,000).")
        cents[key] = value
    return AlertThresholds(large_factor=float(factor), **cents)


def thresholds_to_dict(t: AlertThresholds) -> dict:
    return {"large_factor": t.large_factor, "new_merchant_min_cents": t.new_merchant_min_cents,
            "duplicate_min_cents": t.duplicate_min_cents}


def money(cents: int, currency: str | None) -> str:
    cur = currency or "USD"
    return f"${format_cents(cents)}" if cur == "USD" else f"{format_cents(cents)} {cur}"


def _short_date(d: date) -> str:
    return f"{d:%b} {d.day}"


def _item(kind: str, r: dict, reason: str, amount_cents: int | None = None) -> dict:
    return {"key": f"{kind}:{r['id']}", "kind": kind, "date": r["date"].isoformat(),
            "merchant": r["merchant"],
            "amount_cents": amount_cents if amount_cents is not None else r["amount_cents"],
            "currency": r["currency"] or "USD", "account_id": r["account_id"],
            "account_name": r["account_name"], "account_mask": r["account_mask"],
            "reason": reason}


def find(txns: list[dict], recurring_items: list[dict], today: date,
         charges: list[dict] | None = None,
         thresholds: AlertThresholds = DEFAULT_THRESHOLDS) -> list[dict]:
    """Alerts for non-pending outflows in the last 30 days (today included). `txns` are the
    last 25 months of non-pending transactions; `recurring_items` come from recurring.detect
    without rules (every routine pattern, for the duplicate check); `charges` from
    recurring.detect with the spending rules (price increases). Defaults to recurring_items.
    `thresholds` are the owner's settings (defaults: the constants above)."""
    window_start = today - timedelta(days=WINDOW_DAYS - 1)
    order = sorted((r for r in txns if r["merchant"]), key=lambda r: (r["date"], r["id"]))
    first_seen: dict[str, dict] = {}
    for r in order:
        first_seen.setdefault(r["merchant"], r)
    outflows: dict[tuple, list[dict]] = defaultdict(list)  # (merchant, currency) -> rows
    for r in order:
        if r["amount_cents"] > 0:
            outflows[(r["merchant"], r["currency"] or "USD")].append(r)
    weekly = {it["merchant"] for it in recurring_items
              if it["cadence"] == "weekly" and it["direction"] == "out"}

    items: list[dict] = []
    for (merchant, _currency), rows in outflows.items():
        for idx, r in enumerate(rows):
            if not window_start <= r["date"] <= today:
                continue
            amount = r["amount_cents"]
            lookback = months_back(r["date"], LARGE_LOOKBACK_MONTHS)
            prior = [p["amount_cents"] for p in rows[:idx] if lookback <= p["date"] < r["date"]]
            if len(prior) >= LARGE_MIN_PRIOR and amount >= LARGE_MIN_CENTS:
                usual = median(prior)
                if amount > thresholds.large_factor * usual:
                    items.append(_item("large", r,
                                       f"{amount / usual:.1f}× your usual at {merchant}"))
            if first_seen[merchant] is r and amount >= thresholds.new_merchant_min_cents:
                items.append(_item("new_merchant", r, "First charge from this merchant"))
            if merchant not in weekly and amount >= thresholds.duplicate_min_cents:
                same = [p for p in rows[:idx]
                        if p["amount_cents"] == amount and p["account_id"] == r["account_id"]]
                twin = next((p for p in reversed(same)
                             if (r["date"] - p["date"]).days <= DUPLICATE_DAYS), None)
                # Routine: the same charge 3+ times in the 90 days before the pair (fares,
                # the usual lunch) is not a double charge.
                routine = twin is not None and sum(
                    1 for p in same
                    if twin["date"] - timedelta(days=ROUTINE_DAYS) <= p["date"] < twin["date"]
                ) >= ROUTINE_MIN_COUNT
                if twin is not None and not routine:
                    items.append(_item("duplicate", r,
                                       f"Same amount as a charge on {_short_date(twin['date'])}"))

    by_id = {r["id"]: r for r in txns}
    for it in recurring_items if charges is None else charges:
        change = it["price_change_cents"]
        last = by_id.get(it.get("last_transaction_id"))
        if (it["status"] != "active" or it["direction"] != "out" or not change or change <= 0
                or last is None or not window_start <= last["date"] <= today):
            continue
        cur = it["currency"]
        reason = f"Up {money(change, cur)} from {money(it['previous_cents'], cur)}"
        items.append(_item("price_increase", last, reason, amount_cents=it["last_cents"]))

    items.sort(key=lambda x: x["key"])
    items.sort(key=lambda x: x["date"], reverse=True)
    return items
