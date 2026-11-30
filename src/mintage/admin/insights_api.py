"""Read-only admin JSON for the Overview, Transactions and insights pages. No Plaid calls."""

from __future__ import annotations

from datetime import date, timedelta

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.dashboard import build_dashboard
from mintage.insights import networth, rows
from mintage.store import queries
from mintage.store import settings as store_settings
from mintage.store.queries import TxnFilter

PAGE_SIZE = 50
MAX_RANGE = timedelta(days=366 * 5)
MAX_OFFSET = 100_000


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
        guard = api_guard(deps, request, mutate=False)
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
        guard = api_guard(deps, request, mutate=False)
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
        f = TxnFilter(start=period[0], end=period[1],
                      account_ids=(account_id,) if account_id else (),
                      text=text, include_pending=True, limit=PAGE_SIZE, offset=offset)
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
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        range_key = request.query_params.get("range") or "1y"
        if range_key not in networth.RANGES:
            return json_error(400, "Choose a range of 3m, 1y or 2y.")
        with deps.engine.connect() as conn:
            return JSONResponse(rows.net_worth(conn, deps.clock().date(), range_key))

    @mcp.custom_route("/admin/api/recurring", methods=["GET"])
    async def recurring_charges(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        with deps.engine.connect() as conn:
            return JSONResponse(rows.recurring_summary(conn, deps.clock().date()))
