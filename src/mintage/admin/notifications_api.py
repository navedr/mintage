"""Push notification API: status, this owner's devices and test sends. Everything except
GET /admin/api/notifications is registered only when push is enabled (VAPID_* set).
A push device belongs to the session that subscribed it and is deleted with that session."""

from __future__ import annotations

import logging

from fastmcp import FastMCP
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.admin.sessions import device_name
from mintage.clock import iso
from mintage.notify.push import TEST_MESSAGE, PushError, parse_subscription
from mintage.store import notify_repo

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


def device_json(row) -> dict:
    return {"id": row["id"], "name": row["name"], "types": notify_repo.device_types(row),
            "created_at": row["created_at"], "last_success_at": row["last_success_at"],
            "failures": row["failures"], "disabled_reason": row["disabled_reason"]}


def register_notifications_api(mcp: FastMCP, deps: AdminDeps) -> None:
    @mcp.custom_route("/admin/api/notifications", methods=["GET"])
    async def status(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        if deps.push is None:
            return JSONResponse({"enabled": False})
        with deps.engine.connect() as conn:
            devices = [device_json(r) for r in notify_repo.list_devices(conn)]
        return JSONResponse({"enabled": True, "public_key": deps.settings.vapid_public_key,
                             "this_session_remembered": guard.remembered, "devices": devices})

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
        name = device_name(request.headers.get("user-agent"))

        def save() -> int:
            # With pysqlite the baseline's SELECTs run before SQLite's deferred BEGIN; its
            # writes and the device row commit together, so an evaluation sees both or neither.
            # Its writes are insert_ignore, so racing the push thread only drops a duplicate.
            with deps.engine.begin() as conn:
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
