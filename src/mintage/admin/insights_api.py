"""Read-only admin JSON for the Overview, Transactions and insights pages. No Plaid calls.

These reads are what a viewer may see. All of them leave out hidden accounts."""

from __future__ import annotations

import re
from datetime import date, timedelta

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.clock import iso
from mintage.dashboard import build_dashboard
from mintage.insights import networth, rows
from mintage.store import queries, repo
from mintage.store import settings as store_settings
from mintage.store.queries import TxnFilter

PAGE_SIZE = 50
MAX_RANGE = timedelta(days=366 * 5)
MAX_OFFSET = 100_000
ALERT_KEY_RE = re.compile(r"^(large|new_merchant|duplicate|price_increase):[A-Za-z0-9_-]{1,128}$")
CATEGORY_RE = re.compile(r"^[A-Z_]{1,64}$")
TXN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
MAX_MERCHANT = 200
FLAGS = {"": False, "0": False, "false": False, "1": True, "true": True}


def parse_period(request: Request) -> tuple[date, date] | JSONResponse:
    try:
        start = date.fromisoformat(request.query_params.get("start", ""))
        end = date.fromisoformat(request.query_params.get("end", ""))
    except ValueError:
        return json_error(400, "Choose a start and end date (YYYY-MM-DD).")
    if start > end:
        return json_error(400, "The start date must be on or before the end date.")
    if end - start > MAX_RANGE:
        return json_error(400, "Choose a period of at most 5 years.")
    return start, end


def register_insights_api(mcp: FastMCP, deps: AdminDeps) -> None:
    @mcp.custom_route("/admin/api/dashboard", methods=["GET"])
    async def dashboard(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        period = parse_period(request)
        if isinstance(period, JSONResponse):
            return period
        with deps.engine.connect() as conn:
            rules = store_settings.load_rules(conn)
            return JSONResponse(build_dashboard(conn, *period, rules))

    @mcp.custom_route("/admin/api/transactions", methods=["GET"])
    async def transactions(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        period = parse_period(request)
        if isinstance(period, JSONResponse):
            return period
        qp = request.query_params
        try:
            offset = int(qp.get("offset", "0"))
        except ValueError:
            offset = -1
        if not 0 <= offset <= MAX_OFFSET:
            return json_error(400, "That page of transactions doesn't exist.")
        account_id = qp.get("account_id") or None
        text = (qp.get("q") or "").strip()[:100] or None
        merchant = qp.get("merchant") or None
        if merchant is not None and len(merchant) > MAX_MERCHANT:
            return json_error(400, "That merchant name is too long.")
        category = qp.get("category") or None
        if category is not None and not CATEGORY_RE.fullmatch(category):
            return json_error(400, "That isn't a spending category.")
        txn = qp.get("txn") or None
        if txn is not None and not TXN_ID_RE.fullmatch(txn):
            return json_error(400, "That isn't a transaction id.")
        f = TxnFilter(start=period[0], end=period[1],
                      account_ids=(account_id,) if account_id else (),
                      text=text, include_pending=True, limit=PAGE_SIZE, offset=offset,
                      merchant_exact=merchant, category_exact=category,
                      transaction_id=txn)
        with deps.engine.connect() as conn:
            rows, total = queries.search_transactions(conn, f)
        return JSONResponse({"total": total, "rows": [{
            "id": r["plaid_transaction_id"], "date": r["date"],
            "amount_cents": r["amount_cents"], "currency": r["currency"], "name": r["name"],
            "merchant_name": r["merchant_name"], "category_primary": r["category_primary"],
            "category_detailed": r["category_detailed"], "pending": bool(r["pending"]),
            "account_id": r["account_id"], "account_name": r["account_name"],
            "account_mask": r["account_mask"], "institution": r["institution"],
        } for r in rows]})

    @mcp.custom_route("/admin/api/net-worth", methods=["GET"])
    async def net_worth(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        range_key = request.query_params.get("range") or "1y"
        if range_key not in networth.RANGES:
            return json_error(400, "Choose a range of 3m, 1y or 2y.")
        with deps.engine.connect() as conn:
            return JSONResponse(rows.net_worth(conn, deps.clock().date(), range_key))

    @mcp.custom_route("/admin/api/recurring", methods=["GET"])
    async def recurring_charges(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        with deps.engine.connect() as conn:
            return JSONResponse(rows.recurring_summary(conn, deps.clock().date()))

    @mcp.custom_route("/admin/api/alerts", methods=["GET"])
    async def alert_list(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        include = FLAGS.get(request.query_params.get("include_dismissed", ""))
        if include is None:
            return json_error(400, "include_dismissed must be 0 or 1.")
        with deps.engine.connect() as conn:
            thresholds = store_settings.load_thresholds(conn)
            return JSONResponse(rows.alert_list(conn, deps.clock().date(), include, thresholds))

    @mcp.custom_route("/admin/api/alerts/{key}/dismiss", methods=["POST"])
    async def dismiss_alert(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        key = request.path_params["key"]
        if not ALERT_KEY_RE.fullmatch(key):
            return json_error(400, "That isn't an alert that can be dismissed.")
        with deps.engine.begin() as conn:
            repo.dismiss_alert(conn, key, iso(deps.clock()))
        return JSONResponse({"ok": True})

    @mcp.custom_route("/admin/api/spending", methods=["GET"])
    async def spending_page(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        period = parse_period(request)
        if isinstance(period, JSONResponse):
            return period
        with deps.engine.connect() as conn:
            return JSONResponse(rows.spending_page(conn, *period))

    @mcp.custom_route("/admin/api/spending/{category}", methods=["GET"])
    async def spending_category(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        category = request.path_params["category"]
        if not CATEGORY_RE.fullmatch(category):
            return json_error(400, "That isn't a spending category.")
        period = parse_period(request)
        if isinstance(period, JSONResponse):
            return period
        with deps.engine.connect() as conn:
            return JSONResponse(rows.category_detail(conn, category, *period))

    @mcp.custom_route("/admin/api/merchants/{key:path}", methods=["GET"])
    async def merchant(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        key = request.path_params["key"]
        if not 1 <= len(key) <= MAX_MERCHANT:
            return json_error(400, "Choose a merchant name of at most 200 characters.")
        with deps.engine.connect() as conn:
            body = rows.merchant(conn, key, deps.clock().date())
        return JSONResponse(body) if body else json_error(404, "unknown_merchant")

    @mcp.custom_route("/admin/api/investments", methods=["GET"])
    async def investment_performance(request: Request):
        guard = api_guard(deps, request, mutate=False, viewer=True)
        if isinstance(guard, JSONResponse):
            return guard
        period = parse_period(request)
        if isinstance(period, JSONResponse):
            return period
        with deps.engine.connect() as conn:
            return JSONResponse(rows.investment_performance(conn, *period))
