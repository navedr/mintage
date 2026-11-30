"""Investment performance: holdings with gain/loss, allocation, and monthly income, costs and
contributions. Pure: rows in, dict out. Holdings are point-in-time; the period only applies to
the monthly figures."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from mintage.dashboard import main_currency
from mintage.insights.spending import add_months, month_start

DIVIDEND_SUBTYPES = {"dividend", "qualified dividend", "non-qualified dividend"}
DEPOSIT_SUBTYPES = {"deposit", "contribution"}
WITHDRAWAL_SUBTYPES = {"withdrawal", "distribution"}
FIELDS = ("dividends_cents", "interest_cents", "fees_cents", "deposits_cents",
          "withdrawals_cents")


def _months(start: date, end: date) -> list[str]:
    out, cur = [], month_start(start)
    while cur <= end:
        out.append(cur.strftime("%Y-%m"))
        cur = add_months(cur, 1)
    return out


def _classify(x: dict) -> dict[str, int]:
    """Positive magnitudes this investment transaction adds to each monthly field."""
    amount = abs(x["amount_cents"] or 0)
    type_, subtype = x["type"], x["subtype"]
    out: dict[str, int] = defaultdict(int)
    if type_ == "fee":
        out["fees_cents"] += amount
    elif x["fees_cents"]:
        out["fees_cents"] += abs(x["fees_cents"])
    if type_ == "cash" and subtype in DIVIDEND_SUBTYPES:
        out["dividends_cents"] += amount
    elif subtype == "interest":
        out["interest_cents"] += amount
    elif subtype in DEPOSIT_SUBTYPES:
        out["deposits_cents"] += amount
    elif subtype in WITHDRAWAL_SUBTYPES:
        out["withdrawals_cents"] += amount
    return out


def _holdings(rows: list[dict], total: int) -> list[dict]:
    by_sec: dict[str, dict] = {}
    for r in rows:
        s = by_sec.setdefault(r["security_id"], {
            "security_id": r["security_id"], "name": r["security_name"] or r["ticker"] or "",
            "ticker": r["ticker"], "type": r["security_type"] or "other", "value_cents": 0,
            "cost_basis_cents": 0, "cost_known": True, "accounts": []})
        value = int(r["value_cents"])
        s["value_cents"] += value
        if r["cost_basis_cents"] is None:
            s["cost_known"] = False
        else:
            s["cost_basis_cents"] += int(r["cost_basis_cents"])
        s["accounts"].append({"account_id": r["account_id"], "name": r["account_name"],
                              "mask": r["account_mask"], "value_cents": value})
    out = []
    for s in sorted(by_sec.values(), key=lambda s: (-s["value_cents"], s["name"])):
        cost = s["cost_basis_cents"] if s.pop("cost_known") else None
        gain = s["value_cents"] - cost if cost is not None else None
        s["accounts"].sort(key=lambda a: (-a["value_cents"], a["name"]))
        out.append({
            "security_id": s["security_id"], "name": s["name"], "ticker": s["ticker"],
            "type": s["type"], "value_cents": s["value_cents"], "cost_basis_cents": cost,
            "gain_cents": gain, "gain_pct": round(gain / cost, 4) if cost else None,
            "share": round(s["value_cents"] / total, 4) if total else 0.0,
            "accounts": s["accounts"],
        })
    return out


def build_investments(holdings: list[dict], inv_txns: list[dict], start: date,
                      end: date) -> dict:
    valued = [r for r in holdings if r["value_cents"] is not None]
    pool = [r["currency"] for r in valued] or [x["currency"] for x in inv_txns]
    currency, _ = main_currency(pool)
    others = sorted(({r["currency"] or "USD" for r in valued}
                     | {x["currency"] or "USD" for x in inv_txns}) - {currency})
    rows = [r for r in valued if (r["currency"] or "USD") == currency]
    total = sum(int(r["value_cents"]) for r in rows)
    items = _holdings(rows, total)

    known = [h for h in items if h["cost_basis_cents"] is not None]
    cost = sum(h["cost_basis_cents"] for h in known) if known else None
    gain = sum(h["value_cents"] for h in known) - cost if known else None

    by_account: dict[str, dict] = {}
    by_type: dict[str, int] = defaultdict(int)
    for r in rows:
        acc = by_account.setdefault(r["account_id"], {
            "account_id": r["account_id"], "name": r["account_name"], "mask": r["account_mask"],
            "institution": r["institution"], "value_cents": 0})
        acc["value_cents"] += int(r["value_cents"])
        by_type[r["security_type"] or "other"] += int(r["value_cents"])

    months = {m: dict.fromkeys(FIELDS, 0) for m in _months(start, end)}
    for x in inv_txns:
        if (x["currency"] or "USD") != currency or not start <= x["date"] <= end:
            continue
        bucket = months[x["date"].strftime("%Y-%m")]
        for field, cents in _classify(x).items():
            bucket[field] += cents
    totals = {f: sum(m[f] for m in months.values()) for f in FIELDS}

    as_of = max((r["price_as_of"] for r in rows if r["price_as_of"]), default=None)
    return {
        "currency": currency, "other_currencies": others, "as_of": as_of,
        "value_cents": total, "cost_basis_cents": cost, "gain_cents": gain,
        "holdings": items,
        "by_account": sorted(by_account.values(), key=lambda a: (-a["value_cents"], a["name"])),
        "by_type": [{"type": t, "value_cents": v}
                    for t, v in sorted(by_type.items(), key=lambda kv: (-kv[1], kv[0]))],
        "months": [{"month": m, **v} for m, v in months.items()],
        "totals": totals,
    }
