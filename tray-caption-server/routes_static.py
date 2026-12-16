"""/overlay, /monitor, /settings 페이지와 /static/* 서빙: ETag 재검증(304) + 응답 압축 + 메모리 캐시."""
import mimetypes
from pathlib import Path

from aiohttp import web

PAGES = {"/overlay": "overlay.html", "/monitor": "monitor.html", "/settings": "settings.html",
         "/deck": "deck.html", "/remote": "remote.html"}
TYPES = {".html": "text/html", ".css": "text/css", ".js": "application/javascript", ".json": "application/json",
         ".svg": "image/svg+xml"}


def setup_static(app: web.Application, static_dir: Path) -> None:
    root = static_dir.resolve()
    cache: dict[Path, tuple[tuple, bytes, str]] = {}      # 경로 -> (mtime/size 키, 본문, etag)

    def load(f: Path):
        st = f.stat()
        key = (st.st_mtime_ns, st.st_size)
        hit = cache.get(f)
        if hit and hit[0] == key:
            return hit
        body = f.read_bytes()
        hit = (key, body, f'"{st.st_mtime_ns:x}-{st.st_size:x}"')
        cache[f] = hit
        return hit

    def serve(request: web.Request, f: Path) -> web.Response:
        _, body, etag = load(f)
        headers = {"ETag": etag, "Cache-Control": "no-cache"}      # 항상 재검증하되 바뀌지 않았으면 304 (본문 전송 없음)
        if request.headers.get("If-None-Match") == etag:
            return web.Response(status=304, headers=headers)
        ctype = TYPES.get(f.suffix) or mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        resp = web.Response(body=body, headers=headers, content_type=ctype.split(";")[0], charset="utf-8" if ctype.startswith(("text", "application/j")) else None)
        if len(body) > 1024:
            resp.enable_compression()
        return resp

    def page_handler(fname: str):
        async def handler(request):
            return serve(request, root / fname)
        return handler

    async def asset(request: web.Request):
        f = (root / request.match_info["path"]).resolve()
        if root not in f.parents or not f.is_file():
            raise web.HTTPNotFound()
        return serve(request, f)

    async def index(_):
        raise web.HTTPFound("/monitor")

    app.router.add_get("/", index)
    for path, fname in PAGES.items():
        app.router.add_get(path, page_handler(fname))
    app.router.add_get("/static/{path:.+}", asset)
