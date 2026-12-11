"""/overlay, /monitor 페이지 서빙."""
from pathlib import Path

from aiohttp import web


def setup_static(app: web.Application, static_dir: Path) -> None:
    async def overlay(_):
        return web.FileResponse(static_dir / "overlay.html", headers={"Cache-Control": "no-store"})

    async def monitor(_):
        return web.FileResponse(static_dir / "monitor.html", headers={"Cache-Control": "no-store"})

    async def index(_):
        raise web.HTTPFound("/monitor")

    app.router.add_get("/", index)
    app.router.add_get("/overlay", overlay)
    app.router.add_get("/monitor", monitor)
