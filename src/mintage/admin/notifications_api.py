"""Push notification API: status, this owner's devices and test sends. Everything except
GET /admin/api/notifications is registered only when push is enabled (VAPID_* set).
A push device belongs to the session that subscribed it and is deleted with that session."""

from __future__ import annotations

import logging
from dataclasses import replace

from fastmcp import FastMCP
from sqlalchemy import Connection, select
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.admin.sessions import device_name
from mintage.clock import iso
from mintage.notify.push import TEST_MESSAGE, PushError, parse_subscription
from mintage.notify.settings import (
    ZONE_ERROR,
    NotifySettingsError,
    is_zone,
    load_notify_settings,
    parse_settings,
    save_notify_settings,
    to_dict,
)
from mintage.store import notify_repo
from mintage.store.queries import MERCHANT_KEY
from mintage.store.schema import accounts as accounts_table
from mintage.store.schema import transactions as transactions_table

log = logging.getLogger("mintage.admin")
TYPES_ERROR = "Choose notification types from alerts, connection, bills and digest."


async def _json(request: Request) -> object:
    try:
        return await request.json()
    except ValueError:
        return None


def _types(value: object) -> list[str] | None:
    """A valid list of types, or None when it isn't one."""
    if not isinstance(value, list) or any(t not in notify_repo.TYPES for t in value):
        return None
    return [t for t in notify_repo.TYPES if t in value]


# The browser's own push subscription endpoint, so the page can tell which device is this one.
# Sent as a header, not a query parameter, so it stays out of access logs.
ENDPOINT_HEADER = "x-push-endpoint"


def device_json(row, endpoint: str | None) -> dict:
    """`current`: this browser's subscription. Matched by endpoint, which survives signing in
    again, where the sign-in that turned the device on does not."""
    return {"id": row["id"], "name": row["name"], "types": notify_repo.device_types(row),
            "created_at": row["created_at"], "last_success_at": row["last_success_at"],
            "failures": row["failures"], "disabled_reason": row["disabled_reason"],
            "current": bool(endpoint) and row["endpoint"] == endpoint}


def _account_exists(conn: Connection, account_id: str) -> bool:
    return conn.execute(select(accounts_table.c.plaid_account_id)
                        .where(accounts_table.c.plaid_account_id == account_id)).first() is not None


def _merchant_exists(conn: Connection, merchant: str) -> bool:
    """A mute key must be a merchant as Mintage shows it (merchant name, else description)."""
    return conn.execute(select(transactions_table.c.plaid_transaction_id)
                        .where(MERCHANT_KEY == merchant).limit(1)).first() is not None


def register_notifications_api(mcp: FastMCP, deps: AdminDeps) -> None:
    @mcp.custom_route("/admin/api/notifications", methods=["GET"])
    async def status(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        if deps.push is None:
            return JSONResponse({"enabled": False})
        with deps.engine.connect() as conn:
            endpoint = request.headers.get(ENDPOINT_HEADER)
            devices = [device_json(r, endpoint) for r in notify_repo.list_devices(conn)]
        return JSONResponse({"enabled": True, "public_key": deps.settings.vapid_public_key,
                             "devices": devices})

    if deps.push is None:
        return

    def known(device_id: int) -> bool:
        with deps.engine.connect() as conn:
            return notify_repo.get_device(conn, device_id) is not None

    @mcp.custom_route("/admin/api/notifications/devices", methods=["POST"])
    async def subscribe(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        if guard.id is None:  # a session from before ids existed: a device must belong to one
            return json_error(400, "Sign in again to turn on notifications on this device.")
        body = await _json(request)
        try:
            sub = parse_subscription(body)
        except PushError as exc:
            return json_error(400, str(exc))
        types = None
        if "types" in body:
            types = _types(body["types"])
            if types is None:
                return json_error(400, TYPES_ERROR)
        zone = body.get("timezone")  # this phone's zone, used only while none is stored
        if zone is not None and not is_zone(zone):
            return json_error(400, ZONE_ERROR)
        name = device_name(request.headers.get("user-agent"))

        def save() -> int:
            # With pysqlite the baseline's SELECTs run before SQLite's deferred BEGIN; its
            # writes and the device row commit together, so an evaluation sees both or neither.
            # Its writes are insert_ignore, so racing the push thread only drops a duplicate.
            with deps.engine.begin() as conn:
                if zone is not None:
                    stored = load_notify_settings(conn)
                    if stored.timezone is None:  # before the baseline, which uses local dates
                        save_notify_settings(conn, replace(stored, timezone=zone),
                                             iso(deps.clock()))
                if deps.notifier is not None and notify_repo.count_devices(conn) == 0:
                    deps.notifier.baseline(conn)
                return notify_repo.upsert_device(
                    conn, endpoint=sub.endpoint, keys_enc=deps.push.encrypt_keys(sub), name=name,
                    session_id=guard.id, now=iso(deps.clock()), types=types)

        device_id = await run_in_threadpool(save)
        log.info("push device saved", extra={"event": "push", "push_device_id": device_id})
        return JSONResponse({"id": device_id}, status_code=201)

    @mcp.custom_route("/admin/api/notifications/devices/{device_id:int}", methods=["POST"])
    async def set_types(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        body = await _json(request)
        types = _types(body.get("types")) if isinstance(body, dict) else None
        if types is None:
            return json_error(400, TYPES_ERROR)
        with deps.engine.begin() as conn:
            found = notify_repo.set_types(conn, request.path_params["device_id"], types)
        return JSONResponse({"ok": True}) if found else json_error(404, "unknown_push_device")

    @mcp.custom_route("/admin/api/notifications/devices/{device_id:int}", methods=["DELETE"])
    async def remove(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        device_id = request.path_params["device_id"]
        with deps.engine.begin() as conn:
            found = notify_repo.delete_device(conn, device_id)
        if not found:
            return json_error(404, "unknown_push_device")
        log.info("push device removed", extra={"event": "push", "push_device_id": device_id})
        return JSONResponse({"ok": True})

    @mcp.custom_route("/admin/api/notifications/devices/{device_id:int}/test", methods=["POST"])
    async def test_send(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        device_id = request.path_params["device_id"]
        if not known(device_id):
            return json_error(404, "unknown_push_device")
        deps.push.submit(deps.push.deliver_to, device_id, TEST_MESSAGE)  # never on this request
        return JSONResponse({"queued": True}, status_code=202)

    @mcp.custom_route("/admin/api/notifications/settings", methods=["GET"])
    async def get_settings(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        with deps.engine.connect() as conn:
            return JSONResponse(to_dict(load_notify_settings(conn)))

    @mcp.custom_route("/admin/api/notifications/settings", methods=["PUT"])
    async def put_settings(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        body = await _json(request)
        with deps.engine.connect() as conn:
            try:
                s = parse_settings(body, account_exists=lambda a: _account_exists(conn, a),
                                   merchant_exists=lambda m: _merchant_exists(conn, m))
            except NotifySettingsError as exc:
                return json_error(400, str(exc))
        with deps.engine.begin() as conn:
            save_notify_settings(conn, s, iso(deps.clock()))
        log.info("notification settings saved", extra={"event": "settings"})
        return JSONResponse(to_dict(s))
