"""Serves the built React admin app at /admin. Registered last, so API/login routes win."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response

DEFAULT_DIST = Path(str(files("mintage").joinpath("web_dist")))
NOT_BUILT = ("<h1>Mintage admin UI is not built</h1>"
             "<p>Run <code>npm run build</code> in <code>web/</code>.</p>")


def register_spa(mcp: FastMCP, dist: Path) -> None:
    dist = dist.resolve()
    assets = dist / "assets"
    index = dist / "index.html"

    async def spa(request: Request):
        path = request.path_params.get("path", "")
        if path.startswith("api/"):
            return JSONResponse({"error": "not_found"}, status_code=404)
        if path.startswith("assets/"):
            target = (dist / path).resolve()
            if not target.is_relative_to(assets) or not target.is_file():
                return Response(status_code=404)
            return FileResponse(target, headers={
                "cache-control": "public, max-age=31536000, immutable"})
        if not index.is_file():
            return HTMLResponse(NOT_BUILT, status_code=503)
        return FileResponse(index, headers={"cache-control": "no-store"})

    mcp.custom_route("/admin", methods=["GET"])(spa)
    mcp.custom_route("/admin/{path:path}", methods=["GET"])(spa)
