"""Row fetching for the insights modules (SQLAlchemy Core; SQLite and PostgreSQL), plus the small
loaders that hand those rows to the pure analytics functions. Hidden accounts and removed banks
never appear; pending transactions are always excluded."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import Connection, func, select

from mintage.insights import alerts, networth, recurring
from mintage.store import repo
from mintage.store.queries import _visible_account_conds
from mintage.store.schema import accounts as a
from mintage.store.schema import balance_snapshots as bs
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


def txn_rows(conn: Connection, since: date) -> list[dict]:
    rows = conn.execute(
        select(t.c.plaid_transaction_id, t.c.date, t.c.amount_cents, t.c.currency,
               func.coalesce(t.c.merchant_name, t.c.name).label("merchant"),
               t.c.category_primary, t.c.category_detailed, t.c.account_id,
               a.c.name.label("account_name"), a.c.mask.label("account_mask"))
        .select_from(_TXNS).where(*_txn_conds(since))
        .order_by(t.c.date, t.c.plaid_transaction_id)
    ).all()
    return [{"id": r.plaid_transaction_id, "date": date.fromisoformat(r.date),
             "amount_cents": int(r.amount_cents), "currency": r.currency,
             "merchant": r.merchant, "category_primary": r.category_primary,
             "category_detailed": r.category_detailed, "account_id": r.account_id,
             "account_name": r.account_name, "account_mask": r.account_mask} for r in rows]


def recurring_items(conn: Connection, today: date) -> tuple[list[dict], list[dict]]:
    """(detected items, the 13 months of transactions they came from)."""
    txns = txn_rows(conn, recurring.months_back(today, recurring.WINDOW_MONTHS))
    return recurring.detect(txns, today), txns


def recurring_summary(conn: Connection, today: date) -> dict:
    items, txns = recurring_items(conn, today)
    return recurring.summarize(items, txns)


def alert_list(conn: Connection, today: date, include_dismissed: bool) -> dict:
    items, txns = recurring_items(conn, today)
    found = alerts.find(txns, items, today)
    dismissed = repo.dismissed_keys(conn)
    for it in found:
        it["dismissed"] = it["key"] in dismissed
    return {"items": [it for it in found if include_dismissed or not it["dismissed"]],
            "dismissed_count": sum(1 for it in found if it["dismissed"])}
