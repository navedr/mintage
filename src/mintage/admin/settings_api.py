"""Spending-rules JSON API for the React settings page."""

from __future__ import annotations

import logging

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.clock import iso
from mintage.insights.alerts import (
    DEFAULT_THRESHOLDS,
    AlertThresholds,
    ThresholdsError,
    thresholds_from_dict,
    thresholds_to_dict,
)
from mintage.spending import CATEGORY_RE, RulesError, SpendingRules, build_rules
from mintage.store import queries
from mintage.store import settings as store_settings

log = logging.getLogger("mintage.admin")
MAX_CATEGORIES = 500


def parse_rules_payload(body: dict, existing: SpendingRules) -> SpendingRules:
    categories = body.get("categories", [])
    if not isinstance(categories, list) or len(categories) > MAX_CATEGORIES:
        raise RulesError("categories must be a list of at most 500 entries")
    spending = dict(existing.spending)
    income = dict(existing.income)
    for entry in categories:
        if not isinstance(entry, dict):
            raise RulesError("each category must be an object")
        primary, detailed = entry.get("primary"), entry.get("detailed")
        if not isinstance(detailed, str) or not CATEGORY_RE.fullmatch(detailed):
            raise RulesError(f"invalid category: {detailed!r}")
        if primary is not None and (
                not isinstance(primary, str) or not CATEGORY_RE.fullmatch(primary)):
            raise RulesError(f"invalid category group: {primary!r}")
        want_spend, want_income = entry.get("spending"), entry.get("income")
        if not isinstance(want_spend, bool) or not isinstance(want_income, bool):
            raise RulesError(f"{detailed}: spending and income must be true/false")
        spending.pop(detailed, None)
        income.pop(detailed, None)
        if want_spend != SpendingRules.default_spending(primary, detailed):
            spending[detailed] = want_spend
        if want_income != SpendingRules.default_income(primary, detailed):
            income[detailed] = want_income
    return build_rules(spending=spending, income=income,
                       net_refunds=body.get("net_refunds", False),
                       never_count=body.get("never_count", []),
                       always_count=body.get("always_count", []))


def thresholds_payload(t: AlertThresholds) -> dict:
    return {**thresholds_to_dict(t), "defaults": thresholds_to_dict(DEFAULT_THRESHOLDS)}


def register_settings_api(mcp: FastMCP, deps: AdminDeps) -> None:
    def payload() -> dict:
        with deps.engine.connect() as conn:
            rules = store_settings.load_rules(conn)
            catalog = queries.category_catalog(conn)
        return {
            "categories": [{
                **c,
                "spending": rules.counts_as_spending(c["primary"], c["detailed"]),
                "income": rules.counts_as_income(c["primary"], c["detailed"]),
                "default_spending": SpendingRules.default_spending(c["primary"], c["detailed"]),
                "default_income": SpendingRules.default_income(c["primary"], c["detailed"]),
            } for c in catalog],
            "net_refunds": rules.net_refunds,
            "never_count": list(rules.never_count),
            "always_count": list(rules.always_count),
        }

    @mcp.custom_route("/admin/api/settings", methods=["GET"])
    async def get_settings(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        return JSONResponse(payload())

    @mcp.custom_route("/admin/api/settings", methods=["PUT"])
    async def put_settings(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        try:
            body = await request.json()
        except ValueError:
            return json_error(400, "body must be JSON")
        if not isinstance(body, dict):
            return json_error(400, "body must be an object")
        with deps.engine.connect() as conn:
            existing = store_settings.load_rules(conn)
        try:
            rules = parse_rules_payload(body, existing)
        except RulesError as exc:
            return json_error(400, str(exc))
        with deps.engine.begin() as conn:
            store_settings.save_rules(conn, rules, iso(deps.clock()))
        log.info("spending rules saved", extra={"event": "settings"})
        return JSONResponse(payload())

    @mcp.custom_route("/admin/api/settings/reset", methods=["POST"])
    async def reset_settings(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        with deps.engine.begin() as conn:
            store_settings.reset_rules(conn)
        log.info("spending rules reset", extra={"event": "settings"})
        return JSONResponse(payload())

    @mcp.custom_route("/admin/api/alert-thresholds", methods=["GET"])
    async def get_thresholds(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        with deps.engine.connect() as conn:
            return JSONResponse(thresholds_payload(store_settings.load_thresholds(conn)))

    @mcp.custom_route("/admin/api/alert-thresholds", methods=["PUT"])
    async def put_thresholds(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        try:
            body = await request.json()
        except ValueError:
            return json_error(400, "body must be JSON")
        with deps.engine.connect() as conn:
            current = store_settings.load_thresholds(conn)
        try:
            t = thresholds_from_dict(body, base=current)
        except ThresholdsError as exc:
            return json_error(400, str(exc))
        with deps.engine.begin() as conn:
            store_settings.save_thresholds(conn, t, iso(deps.clock()))
        log.info("alert thresholds saved", extra={"event": "settings"})
        return JSONResponse(thresholds_payload(t))
