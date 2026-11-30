"""Net worth over time from balance snapshots, with a backwards estimate for cash and debts.
Pure: takes row lists, returns plain dicts."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from mintage.dashboard import main_currency

RANGES = {"3m": 91, "1y": 365, "2y": 730}
THIN_AFTER_DAYS = 183
CASH, CREDIT, LOAN = "depository", "credit", "loan"
DEBTS = {CREDIT, LOAN}
ESTIMABLE = {CASH, CREDIT}


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _account_values(a: dict, snaps: dict[date, int], flows: dict[date, int],
                    oldest: date | None, days: list[date], today: date,
                    first_snapshot: date | None) -> dict[date, int]:
    """Value of one account at the end of each day it can be known or estimated."""
    kind = a["type"]
    current = int(a["balance_current_cents"])
    values: dict[date, int] = {}
    snap_dates = sorted(snaps)
    first_own = snap_dates[0] if snap_dates else None

    # Known stretch: on/after the account's first snapshot, carry the latest one forward.
    if first_own is not None:
        idx, latest = 0, None
        for d in days:
            while idx < len(snap_dates) and snap_dates[idx] <= d:
                latest = snaps[snap_dates[idx]]
                idx += 1
            if latest is not None:
                values[d] = latest

    anchor_date = first_own or today
    anchor = snaps[first_own] if first_own is not None else current
    earlier = [d for d in days if d < anchor_date]
    if kind in ESTIMABLE:
        if first_own is None and days and days[-1] >= today:
            values[today] = current
        if oldest is not None and earlier:
            bal, cur = anchor, anchor_date
            while cur > earlier[0]:
                f = flows.get(cur, 0)
                bal = bal + f if kind == CASH else bal - f
                cur -= timedelta(days=1)
                if cur < oldest:
                    break
                values[cur] = bal
    elif kind == LOAN:
        if first_own is None and days and days[-1] >= today:
            values[today] = current
        for d in earlier:
            values[d] = anchor
    else:
        # Investments and other assets have no estimate; before their own first snapshot they
        # count at their current balance, and only on days the net worth series exists.
        if first_snapshot is not None:
            for d in days:
                if d not in values and d >= first_snapshot:
                    values[d] = current
    return values


def build_net_worth(accounts: list[dict], snapshots: list[dict], flows: list[dict],
                    oldest: dict[str, date], today: date, range_days: int) -> dict:
    accts = [a for a in accounts if a["balance_current_cents"] is not None]
    currency, others = main_currency([a["currency"] for a in accts])
    accts = [a for a in accts if (a["currency"] or "USD") == currency]
    ids = {a["account_id"] for a in accts}

    snaps: dict[str, dict[date, int]] = defaultdict(dict)
    for s in snapshots:
        if s["account_id"] in ids and s["current_cents"] is not None:
            snaps[s["account_id"]][s["date"]] = int(s["current_cents"])
    by_flow: dict[str, dict[date, int]] = defaultdict(dict)
    for f in flows:
        if f["account_id"] in ids:
            by_flow[f["account_id"]][f["date"]] = int(f["amount_cents"])
    first_snapshot = min((d for s in snaps.values() for d in s), default=None)

    days = _days(today - timedelta(days=range_days - 1), today)
    cash: dict[date, int] = defaultdict(int)
    invest: dict[date, int] = defaultdict(int)
    known: set[date] = set()
    for a in accts:
        values = _account_values(a, snaps.get(a["account_id"], {}),
                                 by_flow.get(a["account_id"], {}), oldest.get(a["account_id"]),
                                 days, today, first_snapshot)
        for d, v in values.items():
            known.add(d)
            if a["type"] == CASH:
                cash[d] += v
            elif a["type"] in DEBTS:
                cash[d] -= v
            else:
                invest[d] += v

    points = []
    for d in days:
        has_net_worth = first_snapshot is not None and d >= first_snapshot
        if d not in known:
            continue  # nothing is known about any account this far back
        if range_days > THIN_AFTER_DAYS and d.isoweekday() != 7 and d != today:
            continue
        points.append({
            "date": d.isoformat(),
            "cash_minus_debts_cents": cash[d],
            "net_worth_cents": cash[d] + invest[d] if has_net_worth else None,
            "estimated": first_snapshot is None or d < first_snapshot,
        })
    return {"currency": currency, "other_currencies": others,
            "first_snapshot": first_snapshot.isoformat() if first_snapshot else None,
            "points": points}
