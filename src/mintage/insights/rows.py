"""Row fetching for the insights modules (SQLAlchemy Core; SQLite and PostgreSQL), plus the small
loaders that hand those rows to the pure analytics functions. Hidden accounts and removed banks
never appear; pending transactions are always excluded."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import Connection, func, select

from mintage.insights import alerts, investments, merchants, networth, recurring, spending
from mintage.spending import SpendingRules
from mintage.store import queries, repo
from mintage.store import settings as store_settings
from mintage.store.queries import MERCHANT_KEY, SummaryFilter, _visible_account_conds
from mintage.store.schema import accounts as a
from mintage.store.schema import balance_snapshots as bs
from mintage.store.schema import investment_transactions as x
from mintage.store.schema import items as i
from mintage.store.schema import transactions as t

_ACCTS = a.join(i, a.c.item_id == i.c.id)
_TXNS = t.join(a, t.c.account_id == a.c.plaid_account_id).join(i, a.c.item_id == i.c.id)
_SNAPS = bs.join(a, bs.c.account_id == a.c.plaid_account_id).join(i, a.c.item_id == i.c.id)


def _txn_conds(since: date | None = None) -> list:
    conds = _visible_account_conds(()) + [t.c.pending.is_(False)]
    if since is not None:
        conds.append(t.c.date >= since.isoformat())
    return conds


def visible_accounts_rows(conn: Connection) -> list[dict]:
    rows = conn.execute(
        select(a.c.plaid_account_id, a.c.type, a.c.currency, a.c.balance_current_cents)
        .select_from(_ACCTS).where(*_visible_account_conds(()))
    ).all()
    return [{"account_id": r.plaid_account_id, "type": r.type, "currency": r.currency,
             "balance_current_cents": r.balance_current_cents} for r in rows]


def snapshot_rows(conn: Connection, since: date) -> list[dict]:
    rows = conn.execute(
        select(bs.c.account_id, bs.c.date, bs.c.current_cents, bs.c.currency)
        .select_from(_SNAPS)
        .where(*_visible_account_conds(()), bs.c.date >= since.isoformat())
    ).all()
    return [{"account_id": r.account_id, "date": date.fromisoformat(r.date),
             "current_cents": r.current_cents, "currency": r.currency} for r in rows]


def daily_flows(conn: Connection, since: date) -> list[dict]:
    total = func.sum(t.c.amount_cents)
    rows = conn.execute(
        select(t.c.account_id, t.c.date, total.label("total"))
        .select_from(_TXNS).where(*_txn_conds(since)).group_by(t.c.account_id, t.c.date)
    ).all()
    return [{"account_id": r.account_id, "date": date.fromisoformat(r.date),
             "amount_cents": int(r.total)} for r in rows]


def oldest_txn_dates(conn: Connection) -> dict[str, date]:
    rows = conn.execute(
        select(t.c.account_id, func.min(t.c.date).label("oldest"))
        .select_from(_TXNS).where(*_txn_conds()).group_by(t.c.account_id)
    ).all()
    return {r.account_id: date.fromisoformat(r.oldest) for r in rows}


# ---- loaders ----------------------------------------------------------------

def net_worth(conn: Connection, today: date, range_key: str) -> dict:
    range_days = networth.RANGES[range_key]
    start = today - timedelta(days=range_days - 1)
    # Every snapshot: an account's first one (the estimate's anchor) can predate the window.
    return networth.build_net_worth(
        visible_accounts_rows(conn), snapshot_rows(conn, date.min), daily_flows(conn, start),
        oldest_txn_dates(conn), today, range_days)


def txn_rows(conn: Connection, since: date | None, merchant: str | None = None) -> list[dict]:
    conds = _txn_conds(since)
    if merchant is not None:
        conds.append(MERCHANT_KEY == merchant)
    rows = conn.execute(
        select(t.c.plaid_transaction_id, t.c.date, t.c.amount_cents, t.c.currency,
               MERCHANT_KEY.label("merchant"), t.c.name,
               t.c.category_primary, t.c.category_detailed, t.c.account_id,
               a.c.name.label("account_name"), a.c.mask.label("account_mask"))
        .select_from(_TXNS).where(*conds)
        .order_by(t.c.date, t.c.plaid_transaction_id)
    ).all()
    return [{"id": r.plaid_transaction_id, "date": date.fromisoformat(r.date),
             "amount_cents": int(r.amount_cents), "currency": r.currency,
             "merchant": r.merchant, "name": r.name, "category_primary": r.category_primary,
             "category_detailed": r.category_detailed, "account_id": r.account_id,
             "account_name": r.account_name, "account_mask": r.account_mask} for r in rows]


def _recurring_txns(conn: Connection, today: date) -> list[dict]:
    return txn_rows(conn, recurring.months_back(today, recurring.WINDOW_MONTHS))


def recurring_summary(conn: Connection, today: date) -> dict:
    """Recurring charges and income as the owner's spending rules define them."""
    txns = _recurring_txns(conn, today)
    items = recurring.detect(txns, today, store_settings.load_rules(conn))
    return recurring.summarize(items, txns)


def alert_list(conn: Connection, today: date, include_dismissed: bool,
               thresholds: alerts.AlertThresholds) -> dict:
    txns = _recurring_txns(conn, today)
    patterns = recurring.detect(txns, today)
    charges = recurring.detect(txns, today, store_settings.load_rules(conn))
    found = alerts.find(txns, patterns, today, charges, thresholds)
    dismissed = repo.dismissed_keys(conn)
    for it in found:
        it["dismissed"] = it["key"] in dismissed
    return {"items": [it for it in found if include_dismissed or not it["dismissed"]],
            "dismissed_count": sum(1 for it in found if it["dismissed"])}


# ---- spending and merchants --------------------------------------------------

ALL = 100_000  # top_n large enough to return every group
_EMPTY = {"total_cents": 0, "count": 0, "groups": []}


def _summ(conn: Connection, rules: SpendingRules, start: date, end: date, group_by: str,
          category: str | None = None) -> list[dict]:
    return queries.summarize(conn, SummaryFilter(
        start=start, end=end, group_by=group_by, direction="out", top_n=ALL,
        category_exact=category), rules)


def _in(results: list[dict], currency: str) -> dict:
    return spending.by_currency(results).get(currency, _EMPTY)


def _monthly(group: dict) -> dict[str, int]:
    return {g["key"]: g["total_cents"] for g in group["groups"]}


def spending_page(conn: Connection, start: date, end: date) -> dict:
    rules = store_settings.load_rules(conn)
    raw = _summ(conn, rules, start, end, "category")
    currency, others = spending.pick_currency(raw)
    period = _in(raw, currency)
    full = spending.full_months(start, end)
    full_groups, usual_groups, n_full = [], [], 0
    if full is not None:
        full_start, full_end, n_full = full
        full_groups = _in(_summ(conn, rules, full_start, full_end, "category"), currency)["groups"]
        usual_groups = _in(_summ(conn, rules, *spending.usual_window(full_start), "category"),
                           currency)["groups"]

    t_start = spending.add_months(spending.month_start(end), -(spending.TREND_MONTHS - 1))
    months = spending.month_keys(t_start, spending.TREND_MONTHS)
    t_cats = _in(_summ(conn, rules, t_start, end, "category"), currency)["groups"]
    top = [g["key"] for g in t_cats[:spending.TREND_TOP]]
    totals = _monthly(_in(_summ(conn, rules, t_start, end, "month"), currency))
    series = [(k, _monthly(_in(_summ(conn, rules, t_start, end, "month", k), currency)))
              for k in top]

    def total(span: tuple[date, date]) -> int:
        return _in(_summ(conn, rules, *span, "category"), currency)["total_cents"]

    return {
        "currency": currency, "other_currencies": others,
        "total_cents": period["total_cents"],
        "categories": spending.category_rows(period["groups"], period["total_cents"],
                                             full_groups, n_full, usual_groups),
        "trend": spending.trend(months, totals, series,
                                has_rest=len(t_cats) > spending.TREND_TOP),
        "yoy": {name: {"current_cents": total(cur), "last_year_cents": total(ly)}
                for name, (cur, ly) in spending.yoy_spans(end).items()},
    }


def category_detail(conn: Connection, category: str, start: date, end: date) -> dict:
    rules = store_settings.load_rules(conn)
    currency, others = spending.pick_currency(_summ(conn, rules, start, end, "category"))
    c_start = spending.add_months(spending.month_start(end), -(spending.DETAIL_MONTHS - 1))
    by_month = _monthly(_in(_summ(conn, rules, c_start, end, "month", category), currency))
    subs = _in(_summ(conn, rules, start, end, "detailed", category), currency)["groups"]
    shops = _in(_summ(conn, rules, start, end, "merchant", category), currency)["groups"]
    return {
        "category": category, "currency": currency, "other_currencies": others,
        "months": [{"month": m, "cents": by_month.get(m, 0)}
                   for m in spending.month_keys(c_start, spending.DETAIL_MONTHS)],
        "subcategories": subs, "merchants": shops[:10],
    }


def merchant(conn: Connection, key: str, today: date) -> dict | None:
    return merchants.build_merchant(key, txn_rows(conn, None, merchant=key), today)


# ---- investments --------------------------------------------------------------

def inv_txn_rows(conn: Connection, start: date, end: date) -> list[dict]:
    joined = x.join(a, x.c.account_id == a.c.plaid_account_id).join(i, a.c.item_id == i.c.id)
    rows = conn.execute(
        select(x.c.date, x.c.type, x.c.subtype, x.c.amount_cents, x.c.fees_cents, x.c.currency)
        .select_from(joined)
        .where(*_visible_account_conds(()), x.c.date >= start.isoformat(),
               x.c.date <= end.isoformat())
    ).all()
    return [{"date": date.fromisoformat(r.date), "type": r.type, "subtype": r.subtype,
             "amount_cents": r.amount_cents, "fees_cents": r.fees_cents,
             "currency": r.currency} for r in rows]


def investment_performance(conn: Connection, start: date, end: date) -> dict:
    holdings = [dict(r) for r in queries.holding_rows(conn)]
    return investments.build_investments(holdings, inv_txn_rows(conn, start, end), start, end)
