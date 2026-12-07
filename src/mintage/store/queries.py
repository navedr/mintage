"""Read-only queries used by MCP tools and the settings page.
Hidden accounts and removed items are never visible to tools."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import Connection, RowMapping, and_, case, func, literal, not_, or_, select

from mintage.spending import SpendingRules
from mintage.store.schema import (
    accounts,
    holdings,
    investment_transactions,
    items,
    securities,
    transactions,
)

t, a, i = transactions, accounts, items
_JOINED = t.join(a, t.c.account_id == a.c.plaid_account_id).join(i, a.c.item_id == i.c.id)


@dataclass(frozen=True)
class TxnFilter:
    start: date
    end: date
    account_ids: tuple[str, ...] = ()
    text: str | None = None
    merchant: str | None = None
    category: str | None = None
    min_cents: int | None = None
    max_cents: int | None = None
    direction: str = "any"
    include_pending: bool = True
    limit: int = 50
    offset: int = 0
    merchant_exact: str | None = None  # exact coalesce(merchant_name, name)
    category_exact: str | None = None  # exact category_primary ("UNCATEGORIZED" = none)
    transaction_id: str | None = None


@dataclass(frozen=True)
class SummaryFilter:
    start: date
    end: date
    group_by: str = "category"
    direction: str = "out"
    account_ids: tuple[str, ...] = ()
    apply_rules: bool = True
    include_pending: bool = False
    top_n: int = 20
    category_exact: str | None = None


@dataclass(frozen=True)
class ItemHealth:
    item_id: int
    institution: str
    status: str
    error_code: str | None
    last_success_at: str | None
    account_count: int


def _base(start: date, end: date, account_ids, include_pending: bool) -> list:
    conds = [
        t.c.date >= start.isoformat(),
        t.c.date <= end.isoformat(),
        i.c.removed_at.is_(None),
        a.c.hidden.is_(False),
    ]
    if account_ids:
        conds.append(t.c.account_id.in_(list(account_ids)))
    if not include_pending:
        conds.append(t.c.pending.is_(False))
    return conds


def _direction(direction: str):
    # Plaid sign: positive = money out.
    return {"out": t.c.amount_cents > 0, "in": t.c.amount_cents < 0}.get(direction)


MERCHANT_KEY = func.coalesce(t.c.merchant_name, t.c.name)
CATEGORY_KEY = func.coalesce(t.c.category_primary, literal("UNCATEGORIZED"))


def _contains(column, needle: str):
    # coalesce: a NULL merchant must not turn a NOT(...) rule into NULL (= excluded)
    return func.lower(func.coalesce(column, literal(""))).contains(needle.lower(), autoescape=True)


def _keyword(k: str):
    return or_(_contains(t.c.name, k), _contains(t.c.merchant_name, k))


def search_transactions(conn: Connection, f: TxnFilter) -> tuple[list[RowMapping], int]:
    conds = _base(f.start, f.end, f.account_ids, f.include_pending)
    if (d := _direction(f.direction)) is not None:
        conds.append(d)
    if f.text:
        conds.append(_keyword(f.text))
    if f.merchant:
        conds.append(_contains(func.coalesce(t.c.merchant_name, t.c.name), f.merchant))
    if f.category:
        conds.append(or_(func.upper(t.c.category_primary) == f.category.upper(),
                         _contains(t.c.category_detailed, f.category)))
    if f.merchant_exact is not None:
        conds.append(MERCHANT_KEY == f.merchant_exact)
    if f.category_exact is not None:
        conds.append(CATEGORY_KEY == f.category_exact)
    if f.transaction_id is not None:
        conds.append(t.c.plaid_transaction_id == f.transaction_id)
    if f.min_cents is not None:
        conds.append(func.abs(t.c.amount_cents) >= f.min_cents)
    if f.max_cents is not None:
        conds.append(func.abs(t.c.amount_cents) <= f.max_cents)

    total = conn.execute(select(func.count()).select_from(_JOINED).where(*conds)).scalar_one()
    stmt = (
        select(t.c.plaid_transaction_id, t.c.date, t.c.amount_cents, t.c.currency, t.c.name,
               t.c.merchant_name, t.c.category_primary, t.c.category_detailed, t.c.pending,
               t.c.account_id, a.c.name.label("account_name"), a.c.mask.label("account_mask"),
               i.c.institution_name.label("institution"))
        .select_from(_JOINED).where(*conds)
        .order_by(t.c.date.desc(), t.c.plaid_transaction_id)
        .limit(f.limit).offset(f.offset)
    )
    return list(conn.execute(stmt).mappings().all()), int(total)


def account_flows(conn: Connection, start: date, end: date) -> list[dict]:
    """Raw money out / in per visible account (no spending rules), non-pending only."""
    out_ = func.sum(case((t.c.amount_cents > 0, t.c.amount_cents), else_=0))
    in_ = func.sum(case((t.c.amount_cents < 0, -t.c.amount_cents), else_=0))
    rows = conn.execute(
        select(t.c.currency, a.c.plaid_account_id, a.c.name, a.c.mask,
               i.c.institution_name, out_.label("out_cents"), in_.label("in_cents"),
               func.count().label("n"))
        .select_from(_JOINED).where(*_base(start, end, (), include_pending=False))
        .group_by(t.c.currency, a.c.plaid_account_id, a.c.name, a.c.mask, i.c.institution_name)
    ).all()
    result = [{"currency": r.currency, "account_id": r.plaid_account_id, "name": r.name,
               "mask": r.mask, "institution": r.institution_name,
               "out_cents": int(r.out_cents), "in_cents": int(r.in_cents), "count": int(r.n)}
              for r in rows]
    result.sort(key=lambda x: (-(x["out_cents"] + x["in_cents"]), x["name"]))
    return result


def _rules_condition(conn: Connection, rules: SpendingRules, direction: str):
    counts = rules.counts_as_spending if direction == "out" else rules.counts_as_income
    pairs = conn.execute(select(t.c.category_primary, t.c.category_detailed).distinct()).all()
    allowed_detailed = [d for p, d in pairs if d is not None and counts(p, d)]
    allowed_null = [p for p, d in pairs if d is None and p is not None and counts(p, None)]
    parts = [
        t.c.category_detailed.in_(allowed_detailed),
        and_(t.c.category_detailed.is_(None), t.c.category_primary.in_(allowed_null)),
    ]
    if counts(None, None):
        parts.append(and_(t.c.category_detailed.is_(None), t.c.category_primary.is_(None)))
    cond = or_(*parts)
    if rules.always_count:
        cond = or_(cond, *[_keyword(k) for k in rules.always_count])
    if rules.never_count:
        cond = and_(cond, not_(or_(*[_keyword(k) for k in rules.never_count])))
    return cond


def _group_key(group_by: str):
    return {
        "category": CATEGORY_KEY,
        "detailed": func.coalesce(t.c.category_detailed, t.c.category_primary,
                                  literal("UNCATEGORIZED")),
        "merchant": func.coalesce(t.c.merchant_name, t.c.name, literal("UNKNOWN")),
        "month": func.substr(t.c.date, 1, 7),
        "account": a.c.name + literal(" ••") + func.coalesce(a.c.mask, literal("")),
    }[group_by]


def summarize(conn: Connection, f: SummaryFilter, rules: SpendingRules) -> list[dict]:
    conds = _base(f.start, f.end, f.account_ids, f.include_pending)
    if f.category_exact is not None:
        conds.append(CATEGORY_KEY == f.category_exact)
    net = False
    if f.apply_rules:
        conds.append(_rules_condition(conn, rules, f.direction))
        net = rules.net_refunds and f.direction == "out"
    if not net:
        conds.append(_direction(f.direction))
    sign = 1 if f.direction == "out" else -1
    total = func.sum(t.c.amount_cents * sign)
    key = _group_key(f.group_by).label("key")
    rows = conn.execute(
        select(t.c.currency, key, total.label("total"), func.count().label("n"))
        .select_from(_JOINED).where(*conds)
        .group_by(t.c.currency, key).order_by(t.c.currency, total.desc(), key)
    ).all()

    result: list[dict] = []
    for currency in dict.fromkeys(r.currency for r in rows):
        groups = [r for r in rows if r.currency == currency]
        result.append({
            "currency": currency,
            "total_cents": int(sum(g.total for g in groups)),
            "count": int(sum(g.n for g in groups)),
            "groups": [{"key": g.key, "total_cents": int(g.total), "count": int(g.n)}
                       for g in groups[: f.top_n]],
            "truncated": len(groups) > f.top_n,
        })
    return result


def category_catalog(conn: Connection) -> list[dict]:
    rows = conn.execute(
        select(t.c.category_primary, t.c.category_detailed, func.count().label("n"),
               func.max(func.coalesce(t.c.merchant_name, t.c.name)).label("example"))
        .select_from(_JOINED)
        .where(i.c.removed_at.is_(None), t.c.category_detailed.is_not(None))
        .group_by(t.c.category_primary, t.c.category_detailed)
        .order_by(t.c.category_primary, t.c.category_detailed)
    ).all()
    return [{"primary": r.category_primary, "detailed": r.category_detailed,
             "count": int(r.n), "example": r.example} for r in rows]


def visible_accounts(conn: Connection) -> list[RowMapping]:
    stmt = (
        select(a, i.c.institution_name)
        .join(i, a.c.item_id == i.c.id)
        .where(i.c.removed_at.is_(None), a.c.hidden.is_(False))
        .order_by(i.c.institution_name, a.c.name)
    )
    return list(conn.execute(stmt).mappings().all())


def item_health(conn: Connection, *, visible_only: bool = False) -> list[ItemHealth]:
    """Health per linked bank. The admin view (default) counts every account.

    visible_only (for MCP tools) counts only visible accounts and leaves out a bank whose
    accounts are all hidden. A bank with no accounts yet (linked, not synced) stays in, so
    Claude can still say its first sync hasn't happened.
    """
    def accounts_of_item(*conds):
        return (select(func.count()).select_from(a).where(a.c.item_id == i.c.id, *conds)
                .scalar_subquery())

    total = accounts_of_item()
    count = accounts_of_item(a.c.hidden.is_(False)) if visible_only else total
    conds = [i.c.removed_at.is_(None)]
    if visible_only:
        conds.append(or_(count > 0, total == 0))
    rows = conn.execute(
        select(i.c.id, i.c.institution_name, i.c.status, i.c.error_code, i.c.last_success_at,
               count.label("n"))
        .where(*conds).order_by(i.c.id)
    ).all()
    return [ItemHealth(r.id, r.institution_name, r.status, r.error_code,
                       r.last_success_at, int(r.n))
            for r in rows]


@dataclass(frozen=True)
class InvTxnFilter:
    start: date
    end: date
    account_ids: tuple[str, ...] = ()
    type: str | None = None
    ticker: str | None = None
    limit: int = 50
    offset: int = 0


def _visible_account_conds(account_ids) -> list:
    conds = [i.c.removed_at.is_(None), a.c.hidden.is_(False)]
    if account_ids:
        conds.append(a.c.plaid_account_id.in_(list(account_ids)))
    return conds


def holding_rows(conn: Connection, account_ids: tuple[str, ...] = ()) -> list[RowMapping]:
    h, s = holdings, securities
    joined = h.join(a, h.c.account_id == a.c.plaid_account_id).join(
        i, a.c.item_id == i.c.id).join(s, h.c.security_id == s.c.security_id)
    stmt = select(
        h.c.account_id, a.c.name.label("account_name"), a.c.mask.label("account_mask"),
        i.c.institution_name.label("institution"), h.c.security_id,
        s.c.name.label("security_name"), s.c.ticker_symbol.label("ticker"),
        s.c.type.label("security_type"), h.c.quantity,
        func.coalesce(h.c.institution_price, s.c.close_price).label("price"),
        func.coalesce(h.c.institution_price_as_of, s.c.close_price_as_of).label("price_as_of"),
        h.c.institution_value_cents.label("value_cents"), h.c.cost_basis_cents,
        func.coalesce(h.c.currency, s.c.currency).label("currency"),
    ).select_from(joined).where(*_visible_account_conds(account_ids)).order_by(
        h.c.security_id, h.c.account_id)
    return list(conn.execute(stmt).mappings().all())


def search_investment_transactions(conn: Connection, f: InvTxnFilter):
    x, s = investment_transactions, securities
    joined = x.join(a, x.c.account_id == a.c.plaid_account_id).join(
        i, a.c.item_id == i.c.id).outerjoin(s, x.c.security_id == s.c.security_id)
    conds = _visible_account_conds(f.account_ids) + [
        x.c.date >= f.start.isoformat(), x.c.date <= f.end.isoformat()]
    if f.type:
        conds.append(x.c.type == f.type)
    if f.ticker:
        conds.append(func.upper(s.c.ticker_symbol) == f.ticker.upper())
    total = conn.execute(select(func.count()).select_from(joined).where(*conds)).scalar_one()
    rows = conn.execute(
        select(x.c.investment_transaction_id, x.c.date, a.c.name.label("account_name"),
               a.c.mask.label("account_mask"), x.c.type, x.c.subtype,
               s.c.ticker_symbol.label("ticker"), s.c.name.label("security_name"), x.c.name,
               x.c.quantity, x.c.price, x.c.amount_cents, x.c.fees_cents, x.c.currency)
        .select_from(joined).where(*conds)
        .order_by(x.c.date.desc(), x.c.investment_transaction_id)
        .limit(f.limit).offset(f.offset)
    ).mappings().all()
    return list(rows), int(total)
