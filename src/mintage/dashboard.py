"""Aggregates for the admin Overview page. Read-only; no Plaid calls."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import Connection

from mintage.spending import SpendingRules
from mintage.store import queries
from mintage.store.queries import SummaryFilter

ALL = 100_000  # top_n large enough to return every group
ASSET_ORDER = ["depository", "investment", "credit", "loan", "other"]
LIABILITY_TYPES = {"credit", "loan"}


def month_window_start(end: date) -> date:
    months = end.year * 12 + end.month - 1 - 11
    return date(months // 12, months % 12 + 1, 1)


def _months(start: date, end: date) -> list[str]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _by_currency(rows: list[dict]) -> dict:
    # A transaction without a currency code is treated as USD, matching balances and portfolio.
    return {r["currency"] or "USD": r for r in rows}


def _main_currency(currencies: list[str | None]) -> tuple[str, list[str]]:
    counts = Counter(c or "USD" for c in currencies)
    if not counts:
        return "USD", []
    main = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return main, sorted(c for c in counts if c != main)


def _summ(conn, rules, start, end, *, group_by, direction, top_n=ALL):
    return _by_currency(queries.summarize(conn, SummaryFilter(
        start=start, end=end, group_by=group_by, direction=direction, top_n=top_n), rules))


def _currency_sections(conn: Connection, start: date, end: date,
                       rules: SpendingRules) -> list[dict]:
    window = month_window_start(end)
    out_cat = _summ(conn, rules, start, end, group_by="category", direction="out", top_n=8)
    in_cat = _summ(conn, rules, start, end, group_by="category", direction="in", top_n=1)
    merchants = _summ(conn, rules, start, end, group_by="merchant", direction="out", top_n=10)
    out_m = _summ(conn, rules, window, end, group_by="month", direction="out")
    in_m = _summ(conn, rules, window, end, group_by="month", direction="in")
    flows: dict = defaultdict(list)
    for f in queries.account_flows(conn, start, end):
        flows[f.pop("currency") or "USD"].append(f)
    counts = Counter()
    for cur, fs in flows.items():
        counts[cur] += sum(f["count"] for f in fs)
    currencies = set(out_cat) | set(in_cat) | set(out_m) | set(in_m) | set(flows)

    sections = []
    for cur in currencies:
        oc, ic = out_cat.get(cur), in_cat.get(cur)
        out_cents = oc["total_cents"] if oc else 0
        in_cents = ic["total_cents"] if ic else 0
        om = {g["key"]: g["total_cents"] for g in (out_m.get(cur) or {}).get("groups", [])}
        im = {g["key"]: g["total_cents"] for g in (in_m.get(cur) or {}).get("groups", [])}
        groups = oc["groups"] if oc else []
        sections.append({
            "currency": cur,
            "count": counts.get(cur, 0),
            "cash_flow": {
                "out_cents": out_cents, "in_cents": in_cents, "net_cents": in_cents - out_cents,
                "months": [{"month": m, "out_cents": om.get(m, 0), "in_cents": im.get(m, 0)}
                           for m in _months(window, end)],
            },
            "categories": {"groups": groups,
                           "other_cents": out_cents - sum(g["total_cents"] for g in groups)},
            "merchants": (merchants.get(cur) or {}).get("groups", []),
            "accounts": flows.get(cur, []),
        })
    sections.sort(key=lambda s: (-s["count"], s["currency"] or ""))
    return sections


def _balances(conn: Connection) -> dict:
    accts = [r for r in queries.visible_accounts(conn) if r["balance_current_cents"] is not None]
    main, others = _main_currency([r["currency"] for r in accts])
    accts = [r for r in accts if (r["currency"] or "USD") == main]
    groups: dict[str, list] = defaultdict(list)
    for r in accts:
        t = r["type"] if r["type"] in ASSET_ORDER else "other"
        groups[t].append({"account_id": r["plaid_account_id"], "name": r["name"],
                          "mask": r["mask"], "institution": r["institution_name"],
                          "balance_cents": int(r["balance_current_cents"]),
                          "as_of": r["balances_as_of"]})
    out_groups, assets, liabilities = [], 0, 0
    for t in ASSET_ORDER:
        if not groups.get(t):
            continue
        total = sum(x["balance_cents"] for x in groups[t])
        kind = "liability" if t in LIABILITY_TYPES else "asset"
        if kind == "liability":
            liabilities += total
        else:
            assets += total
        out_groups.append({"type": t, "kind": kind, "total_cents": total, "accounts": groups[t]})
    as_of = max((r["balances_as_of"] for r in accts if r["balances_as_of"]), default=None)
    return {"currency": main, "other_currencies": others, "as_of": as_of,
            "assets_cents": assets, "liabilities_cents": liabilities,
            "net_worth_cents": assets - liabilities, "groups": out_groups}


def _portfolio(conn: Connection) -> dict:
    rows = [r for r in queries.holding_rows(conn) if r["value_cents"] is not None]
    main, others = _main_currency([r["currency"] for r in rows])
    rows = [r for r in rows if (r["currency"] or "USD") == main]
    by_sec: dict[str, dict] = {}
    by_type: Counter = Counter()
    for r in rows:
        s = by_sec.setdefault(r["security_id"], {
            "security_id": r["security_id"], "name": r["security_name"] or r["ticker"] or "",
            "ticker": r["ticker"], "value_cents": 0})
        s["value_cents"] += int(r["value_cents"])
        by_type[r["security_type"] or "other"] += int(r["value_cents"])
    ranked = sorted(by_sec.values(), key=lambda s: (-s["value_cents"], s["name"]))
    total = sum(s["value_cents"] for s in ranked)
    top = ranked[:10]
    as_of = max((r["price_as_of"] for r in rows if r["price_as_of"]), default=None)
    return {"currency": main, "other_currencies": others, "as_of": as_of, "value_cents": total,
            "holdings": top, "other_cents": total - sum(s["value_cents"] for s in top),
            "by_type": [{"type": t, "value_cents": v}
                        for t, v in sorted(by_type.items(), key=lambda kv: (-kv[1], kv[0]))]}


def build_dashboard(conn: Connection, start: date, end: date, rules: SpendingRules) -> dict:
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "currencies": _currency_sections(conn, start, end, rules),
        "balances": _balances(conn),
        "portfolio": _portfolio(conn),
    }
