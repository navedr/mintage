"""Serves the built React admin app at /admin, plus its PWA
manifest and service worker. Registered last, so API/login routes win."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response

DEFAULT_DIST = Path(str(files("mintage").joinpath("web_dist")))
NOT_BUILT = ("<h1>Mintage admin UI is not built</h1>"
             "<p>Run <code>npm run build</code> in <code>web/</code>.</p>")
ICONS = "/admin/assets/icons-v1"
PAPER = "#f4f7f2"  # --paper in web/src/globals.css (light theme)
MANIFEST = {
    "id": "/admin/", "name": "Mintage", "short_name": "Mintage",
    "start_url": "/admin/dashboard", "scope": "/admin/", "display": "standalone",
    "theme_color": PAPER, "background_color": PAPER,
    "icons": [
        {"src": f"{ICONS}/pwa-192x192.png", "sizes": "192x192", "type": "image/png"},
        {"src": f"{ICONS}/pwa-512x512.png", "sizes": "512x512", "type": "image/png"},
        {"src": f"{ICONS}/maskable-icon-512x512.png", "sizes": "512x512", "type": "image/png",
         "purpose": "maskable"},
    ],
}
# The manifest and worker must be re-checked on every launch, or a deploy would never reach
# the installed app. They live outside /admin/assets/, which is cached immutably for a year.
NO_CACHE = {"cache-control": "no-cache"}


def register_spa(mcp: FastMCP, dist: Path) -> None:
    dist = dist.resolve()
    assets = dist / "assets"
    index = dist / "index.html"
    worker = dist / "sw.js"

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

    async def manifest(request: Request):
        return JSONResponse(MANIFEST, media_type="application/manifest+json", headers=NO_CACHE)

    async def service_worker(request: Request):
        if not worker.is_file():
            return Response(status_code=404)
        return FileResponse(worker, media_type="text/javascript", headers=NO_CACHE)

    mcp.custom_route("/admin/manifest.webmanifest", methods=["GET"])(manifest)
    mcp.custom_route("/admin/sw.js", methods=["GET"])(service_worker)
    mcp.custom_route("/admin", methods=["GET"])(spa)
    mcp.custom_route("/admin/{path:path}", methods=["GET"])(spa)
