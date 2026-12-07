"""Remembered devices (Settings → Notifications → Devices): list them and sign one out."""

from __future__ import annotations

import logging

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from mintage.admin.deps import AdminDeps, api_guard, json_error
from mintage.admin.sessions import SESSION_COOKIE

log = logging.getLogger("mintage.admin")


def register_devices_api(mcp: FastMCP, deps: AdminDeps) -> None:
    @mcp.custom_route("/admin/api/devices", methods=["GET"])
    async def list_devices(request: Request):
        guard = api_guard(deps, request, mutate=False)
        if isinstance(guard, JSONResponse):
            return guard
        devices = deps.sessions.remembered_sessions()
        return JSONResponse({"devices": [{**d, "current": d["id"] == guard.id}
                                         for d in devices]})

    @mcp.custom_route("/admin/api/devices/{session_id:int}/sign-out", methods=["POST"])
    async def sign_out(request: Request):
        guard = api_guard(deps, request, mutate=True)
        if isinstance(guard, JSONResponse):
            return guard
        session_id = request.path_params["session_id"]
        if not deps.sessions.destroy_by_id(session_id):
            return json_error(404, "unknown_device")
        log.info("device signed out", extra={"event": "admin_device"})
        current = session_id == guard.id
        resp = JSONResponse({"ok": True, "signed_out_current": current})
        if current:
            resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True,
                               samesite="lax")
        return resp
