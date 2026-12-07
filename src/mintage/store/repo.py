"""Write-side and admin queries. Callers own the transaction (engine.begin())."""

from datetime import date, datetime

from sqlalchemy import Connection, Row, RowMapping, case, delete, select, update

from mintage.money import to_cents, to_decimal_str
from mintage.store import dialect
from mintage.store.schema import accounts as accounts_t
from mintage.store.schema import (
    balance_snapshots,
    dismissed_alerts,
    items,
    meta,
    sync_runs,
    transactions,
)
from mintage.store.schema import holdings as holdings_t
from mintage.store.schema import investment_transactions as inv_txns_t
from mintage.store.schema import securities as securities_t

TRIAL_KEY = "trial_items_created"


def _s(value) -> str | None:
    """Plaid enums may arrive as model objects or plain strings."""
    if value is None:
        return None
    return str(getattr(value, "value", value))


def _d(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime | date):
        return value.isoformat()[:10]
    return str(value)[:10]


# ---- items -----------------------------------------------------------------

def create_item(conn: Connection, *, plaid_item_id: str, institution_id: str | None,
                institution_name: str, access_token_enc: str, now: str) -> int:
    result = conn.execute(items.insert().values(
        plaid_item_id=plaid_item_id, institution_id=institution_id,
        institution_name=institution_name, access_token_enc=access_token_enc,
        status="ok", created_at=now,
    ))
    return int(result.inserted_primary_key[0])


def get_item(conn: Connection, item_id: int) -> Row | None:
    return conn.execute(select(items).where(items.c.id == item_id)).first()


def set_item_branding(conn: Connection, item_id: int, *, logo_png_b64: str | None,
                      brand_color: str | None, institution_url: str | None,
                      checked_at: str) -> None:
    conn.execute(update(items).where(items.c.id == item_id).values(
        logo_png_b64=logo_png_b64, brand_color=brand_color, institution_url=institution_url,
        branding_checked_at=checked_at))


def stamp_branding_checked(conn: Connection, item_id: int, checked_at: str) -> None:
    conn.execute(update(items).where(items.c.id == item_id).values(
        branding_checked_at=checked_at))


def item_branding(conn: Connection) -> dict[int, dict]:
    rows = conn.execute(select(items.c.id, items.c.logo_png_b64, items.c.brand_color)
                        .where(items.c.removed_at.is_(None))).all()
    return {r.id: {"logo_png_b64": r.logo_png_b64, "brand_color": r.brand_color} for r in rows}


def item_investments(conn: Connection) -> dict[int, str | None]:
    rows = conn.execute(select(items.c.id, items.c.investments)
                        .where(items.c.removed_at.is_(None))).all()
    return {r.id: r.investments for r in rows}


def get_item_by_plaid_id(conn: Connection, plaid_item_id: str) -> Row | None:
    return conn.execute(select(items).where(items.c.plaid_item_id == plaid_item_id)).first()


def list_items(conn: Connection, *, include_removed: bool = False) -> list[Row]:
    stmt = select(items).order_by(items.c.id)
    if not include_removed:
        stmt = stmt.where(items.c.removed_at.is_(None))
    return list(conn.execute(stmt).all())


def set_item_status(conn: Connection, item_id: int, status: str, error_code: str | None, *,
                    last_sync_at: str | None = None) -> None:
    values = {"status": status, "error_code": error_code}
    if last_sync_at is not None:
        values["last_sync_at"] = last_sync_at
    conn.execute(update(items).where(items.c.id == item_id).values(**values))


def reset_investments(conn: Connection, item_id: int) -> None:
    conn.execute(update(items).where(items.c.id == item_id).values(investments=None))


def mark_item_removed(conn: Connection, item_id: int, now: str) -> None:
    conn.execute(update(items).where(items.c.id == item_id).values(
        removed_at=now, access_token_enc="", cursor=None,
    ))


# ---- sync application ------------------------------------------------------

def _account_row(item_id: int, a: dict, now: str) -> dict:
    b = a.get("balances") or {}
    return {
        "plaid_account_id": a["account_id"],
        "item_id": item_id,
        "name": a.get("name") or "Account",
        "official_name": a.get("official_name"),
        "mask": a.get("mask"),
        "type": _s(a.get("type")),
        "subtype": _s(a.get("subtype")),
        "currency": b.get("iso_currency_code") or b.get("unofficial_currency_code"),
        "balance_current_cents": to_cents(b.get("current")),
        "balance_available_cents": to_cents(b.get("available")),
        "balance_limit_cents": to_cents(b.get("limit")),
        "balances_as_of": now,
    }


def record_balance_snapshots(conn: Connection, item_id: int, now: str) -> None:
    """Snapshot every stored balance of the item for today's UTC date (later syncs that day
    overwrite). Reads the accounts table, not the Plaid response: /transactions/sync only
    returns accounts that had new transactions, so a quiet day would otherwise record nothing."""
    rows = conn.execute(select(accounts_t).where(accounts_t.c.item_id == item_id)).mappings()
    dialect.upsert(conn, balance_snapshots, key=["account_id", "date"], rows=[{
        "account_id": r["plaid_account_id"], "date": now[:10],
        "current_cents": r["balance_current_cents"],
        "available_cents": r["balance_available_cents"],
        "limit_cents": r["balance_limit_cents"], "currency": r["currency"], "captured_at": now,
    } for r in rows])


def _txn_row(t: dict) -> dict:
    pfc = t.get("personal_finance_category") or {}
    return {
        "plaid_transaction_id": t["transaction_id"],
        "account_id": t["account_id"],
        "date": _d(t["date"]),
        "authorized_date": _d(t.get("authorized_date")),
        "amount_cents": to_cents(t["amount"]),
        "currency": t.get("iso_currency_code") or t.get("unofficial_currency_code"),
        "name": t.get("name"),
        "merchant_name": t.get("merchant_name"),
        "category_primary": _s(pfc.get("primary")),
        "category_detailed": _s(pfc.get("detailed")),
        "pending": bool(t.get("pending")),
        "pending_transaction_id": t.get("pending_transaction_id"),
        "payment_channel": _s(t.get("payment_channel")),
    }


def _upsert(conn: Connection, table, pk: str, rows: list[dict]) -> None:
    dialect.upsert(conn, table, key=[pk], rows=rows)


def _security_row(s: dict, now: str) -> dict:
    return {
        "security_id": s["security_id"], "name": s.get("name"),
        "ticker_symbol": s.get("ticker_symbol"), "type": _s(s.get("type")),
        "subtype": _s(s.get("subtype")), "is_cash_equivalent": s.get("is_cash_equivalent"),
        "close_price": to_decimal_str(s.get("close_price")),
        "close_price_as_of": _d(s.get("close_price_as_of")),
        "currency": s.get("iso_currency_code") or s.get("unofficial_currency_code"),
        "updated_at": now,
    }


def _holding_row(h: dict, now: str) -> dict:
    return {
        "account_id": h["account_id"], "security_id": h["security_id"],
        "quantity": to_decimal_str(h.get("quantity")) or "0",
        "institution_price": to_decimal_str(h.get("institution_price")),
        "institution_price_as_of": _d(h.get("institution_price_as_of")),
        "institution_value_cents": to_cents(h.get("institution_value")),
        "cost_basis_cents": to_cents(h.get("cost_basis")),
        "currency": h.get("iso_currency_code") or h.get("unofficial_currency_code"),
        "as_of": now,
    }


def _inv_txn_row(t: dict) -> dict:
    return {
        "investment_transaction_id": t["investment_transaction_id"],
        "account_id": t["account_id"], "security_id": t.get("security_id"),
        "date": _d(t["date"]), "name": t.get("name"), "type": _s(t.get("type")),
        "subtype": _s(t.get("subtype")), "quantity": to_decimal_str(t.get("quantity")),
        "price": to_decimal_str(t.get("price")), "amount_cents": to_cents(t["amount"]),
        "fees_cents": to_cents(t.get("fees")),
        "currency": t.get("iso_currency_code") or t.get("unofficial_currency_code"),
        "cancel_transaction_id": t.get("cancel_transaction_id"),
    }


def set_item_investments(conn: Connection, item_id: int, value: str | None) -> None:
    conn.execute(update(items).where(items.c.id == item_id).values(investments=value))


def apply_investments(conn: Connection, *, item_id: int, accounts: list[dict],
                      securities: list[dict], holdings: list[dict], transactions: list[dict],
                      window_start: date, window_end: date, now: str) -> None:
    unique_accts = {a["account_id"]: a for a in accounts}.values()
    _upsert(conn, accounts_t, "plaid_account_id",
            [_account_row(item_id, a, now) for a in unique_accts])
    record_balance_snapshots(conn, item_id, now)  # investments refresh balances too
    unique_secs = {s["security_id"]: s for s in securities}.values()
    _upsert(conn, securities_t, "security_id", [_security_row(s, now) for s in unique_secs])
    item_accounts = select(accounts_t.c.plaid_account_id).where(accounts_t.c.item_id == item_id)
    conn.execute(delete(holdings_t).where(holdings_t.c.account_id.in_(item_accounts)))
    # Plaid can rarely list a holding twice; keep the last occurrence per primary key.
    unique_holdings = {(h["account_id"], h["security_id"]): h for h in holdings}.values()
    if unique_holdings:
        conn.execute(holdings_t.insert(), [_holding_row(h, now) for h in unique_holdings])
    keep = [t["investment_transaction_id"] for t in transactions]
    conn.execute(delete(inv_txns_t).where(
        inv_txns_t.c.account_id.in_(item_accounts),
        inv_txns_t.c.date >= window_start.isoformat(),
        inv_txns_t.c.date <= window_end.isoformat(),
        inv_txns_t.c.investment_transaction_id.not_in(keep)))
    _upsert(conn, inv_txns_t, "investment_transaction_id", [_inv_txn_row(t) for t in transactions])
    conn.execute(update(items).where(items.c.id == item_id).values(
        investments="yes", inv_synced_through=window_end.isoformat()))


def refresh_balances(conn: Connection, *, item_id: int, accounts: list[dict], now: str) -> None:
    """Store fresh balances from /accounts/get (free, cached by Plaid) and snapshot them."""
    _upsert(conn, accounts_t, "plaid_account_id",
            [_account_row(item_id, a, now) for a in accounts])
    record_balance_snapshots(conn, item_id, now)


def apply_sync(conn: Connection, *, item_id: int, accounts: list[dict], added: list[dict],
               modified: list[dict], removed: list[dict], cursor: str, now: str) -> None:
    account_rows = [_account_row(item_id, a, now) for a in accounts]
    # `hidden` is not in the row dicts, so the upsert preserves it.
    _upsert(conn, accounts_t, "plaid_account_id", account_rows)
    record_balance_snapshots(conn, item_id, now)
    _upsert(conn, transactions, "plaid_transaction_id", [_txn_row(t) for t in added + modified])
    removed_ids = [r["transaction_id"] for r in removed]
    if removed_ids:
        conn.execute(delete(transactions).where(transactions.c.plaid_transaction_id.in_(removed_ids)))
    conn.execute(update(items).where(items.c.id == item_id).values(
        cursor=cursor,
        # pending_expiration is cleared only by LOGIN_REPAIRED / the admin "repaired" action.
        status=case((items.c.status == "pending_expiration", items.c.status), else_="ok"),
        error_code=case((items.c.status == "pending_expiration", items.c.error_code),
                        else_=None),
        last_sync_at=now, last_success_at=now,
    ))


# ---- sync runs -------------------------------------------------------------

def record_sync_run(conn: Connection, *, item_id: int, trigger: str, started_at: str,
                    finished_at: str, added: int = 0, modified: int = 0, removed: int = 0,
                    error_code: str | None = None) -> None:
    conn.execute(sync_runs.insert().values(
        item_id=item_id, trigger=trigger, started_at=started_at, finished_at=finished_at,
        added=added, modified=modified, removed=removed, error_code=error_code,
    ))


def recent_sync_runs(conn: Connection, limit: int = 20) -> list[RowMapping]:
    stmt = (
        select(sync_runs, items.c.institution_name)
        .join(items, sync_runs.c.item_id == items.c.id)
        .order_by(sync_runs.c.id.desc())
        .limit(limit)
    )
    return list(conn.execute(stmt).mappings().all())


def last_sync_runs(conn: Connection, item_id: int, limit: int) -> list[Row]:
    """The item's most recent sync runs, newest first."""
    return list(conn.execute(
        select(sync_runs.c.error_code, sync_runs.c.finished_at)
        .where(sync_runs.c.item_id == item_id).order_by(sync_runs.c.id.desc()).limit(limit)
    ).all())


# ---- meta / trial counter --------------------------------------------------

def get_trial_items(conn: Connection) -> int:
    value = conn.execute(select(meta.c.value).where(meta.c.key == TRIAL_KEY)).scalar()
    return int(value) if value is not None else 0


def increment_trial_items(conn: Connection) -> int:
    new = get_trial_items(conn) + 1
    dialect.upsert(conn, meta, key=["key"], rows=[{"key": TRIAL_KEY, "value": str(new)}])
    return new


# ---- accounts (admin) ------------------------------------------------------

def set_account_hidden(conn: Connection, account_id: str, hidden: bool) -> bool:
    result = conn.execute(
        update(accounts_t).where(accounts_t.c.plaid_account_id == account_id).values(hidden=hidden)
    )
    return result.rowcount == 1


def list_accounts_for_admin(conn: Connection) -> list[RowMapping]:
    stmt = (
        select(accounts_t, items.c.institution_name)
        .join(items, accounts_t.c.item_id == items.c.id)
        .where(items.c.removed_at.is_(None))
        .order_by(items.c.institution_name, accounts_t.c.name)
    )
    return list(conn.execute(stmt).mappings().all())


# ---- dismissed alerts --------------------------------------------------------

def dismiss_alert(conn: Connection, key: str, now: str) -> None:
    dialect.insert_ignore(conn, dismissed_alerts, key=["alert_key"],
                          row={"alert_key": key, "dismissed_at": now})


def dismissed_keys(conn: Connection) -> set[str]:
    return set(conn.execute(select(dismissed_alerts.c.alert_key)).scalars())
