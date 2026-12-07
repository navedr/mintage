"""Admin JSON API for the React app. Owner-only; every mutation is CSRF + Origin checked."""

from __future__ import annotations

import logging

from fastmcp import FastMCP
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.admin.sessions import REMEMBER_ABSOLUTE_TTL, SESSION_COOKIE
from mintage.clock import iso
from mintage.plaid_gateway import PlaidError
from mintage.store import queries, repo

log = logging.getLogger("mintage.admin")
LINK_USER_ID = "mintage-owner"
OK = {"ok": True}


async def _body(request: Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def register_admin_api(mcp: FastMCP, deps: AdminDeps) -> None:
    def active_item(item_id: int):
        with deps.engine.connect() as conn:
            item = repo.get_item(conn, item_id)
        return item if item is not None and item.removed_at is None else None

    @mcp.custom_route("/admin/api/session", methods=["GET"])
    async def session_info(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        return JSONResponse({"csrf": guard.csrf_token, "remembered": guard.remembered})

    @mcp.custom_route("/admin/api/session/remember", methods=["POST"])
    async def remember_session(request: Request):
        """The installed app upgrades its own session after sign-in (the remember flag does not
        survive iOS's in-app GitHub browser)."""
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        raw = request.cookies.get(SESSION_COOKIE)
        outcome = deps.sessions.remember(raw)
        if not outcome:
            return json_error(401, "session_expired")
        resp = JSONResponse({"remembered": True})
        resp.set_cookie(SESSION_COOKIE, raw, max_age=int(REMEMBER_ABSOLUTE_TTL.total_seconds()),
                        secure=True, httponly=True, samesite="lax", path="/")
        if outcome == "upgraded":
            log.info("admin login", extra={"event": "admin_login", "reason": "remembered_upgrade"})
        return resp

    @mcp.custom_route("/admin/api/overview", methods=["GET"])
    async def overview(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        with deps.engine.connect() as conn:
            health = queries.item_health(conn)
            accts = repo.list_accounts_for_admin(conn)
            runs = repo.recent_sync_runs(conn, 20)
            used = repo.get_trial_items(conn)
            brand = repo.item_branding(conn)
            invest = repo.item_investments(conn)
        return JSONResponse({
            "plaid_env": deps.settings.plaid_env,
            "slots_used": used,
            "slots_cap": deps.settings.plaid_item_cap,
            "items": [{"id": h.item_id, "institution": h.institution, "status": h.status,
                       "error_code": h.error_code, "last_success_at": h.last_success_at,
                       "account_count": h.account_count,
                       "logo": (f"data:image/png;base64,{brand[h.item_id]['logo_png_b64']}"
                                if brand.get(h.item_id, {}).get("logo_png_b64") else None),
                       "brand_color": brand.get(h.item_id, {}).get("brand_color"),
                       "investments": invest.get(h.item_id)}
                      for h in health],
            "accounts": [{"id": a["plaid_account_id"], "institution": a["institution_name"],
                          "name": a["name"], "mask": a["mask"], "type": a["type"],
                          "subtype": a["subtype"], "hidden": bool(a["hidden"])} for a in accts],
            "runs": [{"finished_at": r["finished_at"], "institution": r["institution_name"],
                      "trigger": r["trigger"], "added": r["added"], "modified": r["modified"],
                      "removed": r["removed"], "error_code": r["error_code"]} for r in runs],
        })

    @mcp.custom_route("/admin/api/link-token", methods=["POST"])
    async def link_token(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        body = await _body(request)
        mode = body.get("mode")
        access_token = None
        if mode == "update":
            item_id = body.get("item_id")
            item = active_item(item_id) if isinstance(item_id, int) else None
            if item is None:
                return json_error(404, "unknown_item")
            access_token = deps.cipher.decrypt(item.access_token_enc)
        elif mode == "add":
            with deps.engine.connect() as conn:
                if repo.get_trial_items(conn) >= deps.settings.plaid_item_cap:
                    return json_error(409, "item_cap_reached")
        else:
            return json_error(400, "bad_mode")
        try:
            token = await run_in_threadpool(
                deps.gateway.create_link_token, user_id=LINK_USER_ID,
                webhook_url=deps.settings.webhook_url, access_token=access_token)
        except PlaidError as exc:
            return json_error(502, exc.error_code)
        return JSONResponse({"link_token": token})

    @mcp.custom_route("/admin/api/exchange", methods=["POST"])
    async def exchange(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        body = await _body(request)
        public_token = body.get("public_token")
        if not isinstance(public_token, str) or not public_token:
            return json_error(400, "missing_public_token")
        try:
            access_token, plaid_item_id = await run_in_threadpool(
                deps.gateway.exchange_public_token, public_token)
        except PlaidError as exc:
            return json_error(502, exc.error_code)
        name = body.get("institution_name")
        inst_id = body.get("institution_id")
        with deps.engine.begin() as conn:
            item_id = repo.create_item(
                conn, plaid_item_id=plaid_item_id,
                institution_id=inst_id if isinstance(inst_id, str) else None,
                institution_name=(name if isinstance(name, str) and name else
                                  "Unknown institution")[:200],
                access_token_enc=deps.cipher.encrypt(access_token), now=iso(deps.clock()))
            repo.increment_trial_items(conn)
        log.info("item linked", extra={"event": "link", "item_id": item_id})
        deps.executor.submit(deps.sync.sync_item, item_id, "link")
        return JSONResponse({"ok": True, "item_id": item_id})

    @mcp.custom_route("/admin/api/items/{item_id:int}/repaired", methods=["POST"])
    async def repaired(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        item_id = request.path_params["item_id"]
        if active_item(item_id) is None:
            return json_error(404, "unknown_item")
        with deps.engine.begin() as conn:
            repo.set_item_status(conn, item_id, "ok", None)
            # update-mode repair may have added consent: retry investments next sync
            repo.reset_investments(conn, item_id)
        deps.executor.submit(deps.sync.sync_item, item_id, "manual")
        return JSONResponse(OK)

    @mcp.custom_route("/admin/api/items/{item_id:int}/sync", methods=["POST"])
    async def sync_now(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        item_id = request.path_params["item_id"]
        if active_item(item_id) is None:
            return json_error(404, "unknown_item")
        deps.executor.submit(deps.sync.sync_item, item_id, "manual")
        return JSONResponse(OK)

    @mcp.custom_route("/admin/api/items/{item_id:int}/remove", methods=["POST"])
    async def remove(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        item = active_item(request.path_params["item_id"])
        if item is None:
            return json_error(404, "unknown_item")
        body = await _body(request)
        if body.get("confirm_name") != item.institution_name:
            return json_error(400, "name_mismatch")
        try:
            await run_in_threadpool(
                deps.gateway.remove_item, deps.cipher.decrypt(item.access_token_enc))
        except PlaidError as exc:
            if exc.error_code != "ITEM_NOT_FOUND":
                return json_error(502, exc.error_code)
        with deps.engine.begin() as conn:
            repo.mark_item_removed(conn, item.id, iso(deps.clock()))
        log.info("item removed", extra={"event": "remove", "item_id": item.id})
        return JSONResponse(OK)

    @mcp.custom_route("/admin/api/accounts/{account_id}/hidden", methods=["POST"])
    async def toggle_hidden(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        hidden = (await _body(request)).get("hidden")
        if not isinstance(hidden, bool):
            return json_error(400, "bad_hidden")
        with deps.engine.begin() as conn:
            found = repo.set_account_hidden(conn, request.path_params["account_id"], hidden)
        return JSONResponse(OK) if found else json_error(404, "unknown_account")

    @mcp.custom_route("/admin/api/logout", methods=["POST"])
    async def logout(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        deps.sessions.destroy(request.cookies.get(SESSION_COOKIE))
        resp = JSONResponse(OK)
        resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return resp
