"""TRAY CAPTION Server (방송 PC)

- /agent   : 강단 PC 에이전트 WebSocket (slide_update / heartbeat 수신)
- /client  : overlay.html / monitor.html WebSocket (상태 브로드캐스트)
- /overlay, /monitor : 정적 페이지
- POST /override/text | /override/hide | /override/reconnect : 수동 조작
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import logging.handlers
import sys
from pathlib import Path

from aiohttp import WSMsgType, web

from routes_static import setup_static
from server_settings import app_dir, load_config, resource_dir
from state import CaptionState

log = logging.getLogger("tray-caption-server")


def setup_logging(level: str) -> None:
    logs = app_dir() / "logs"
    logs.mkdir(exist_ok=True)
    handlers = [logging.handlers.RotatingFileHandler(
        logs / "server.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)


def is_local(request: web.Request) -> bool:
    return request.remote in ("127.0.0.1", "::1", "localhost")


class Hub:
    """상태 + 브라우저 클라이언트 + 에이전트 연결을 묶어 관리."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.state = CaptionState(cfg["heartbeat_timeout_sec"])
        self.clients: set[web.WebSocketResponse] = set()
        self.agents: set[web.WebSocketResponse] = set()

    async def broadcast(self) -> None:
        payload = json.dumps(self.state.snapshot(), ensure_ascii=False)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_str(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


async def agent_ws(request: web.Request) -> web.WebSocketResponse:
    hub: Hub = request.app["hub"]
    token = hub.cfg.get("auth_token")
    if token and request.query.get("token") != token:
        raise web.HTTPUnauthorized(text="bad token")
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1_000_000)
    await ws.prepare(request)
    hub.agents.add(ws)
    hub.state.mark_agent_alive()
    log.info("agent connected from %s", request.remote)
    await hub.broadcast()
    try:
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                continue
            try:
                msg = json.loads(m.data)
            except json.JSONDecodeError:
                log.warning("invalid json from agent")
                continue
            hub.state.mark_agent_alive()
            kind = msg.get("type")
            if kind == "slide_update":
                hub.state.apply_slide_update(msg)
                log.info("slide_update #%s %r", msg.get("slide_index"), str(msg.get("current", ""))[:40])
                await hub.broadcast()
            elif kind == "heartbeat":
                # 지속 연결 확인용. 끊겼다가 복귀한 경우만 상태가 바뀌므로 필요 시 브로드캐스트.
                pass
    finally:
        hub.agents.discard(ws)
        if not hub.agents:
            hub.state.mark_agent_gone()   # freeze: 텍스트는 유지
            log.warning("agent disconnected (text frozen)")
            await hub.broadcast()
    return ws


async def client_ws(request: web.Request) -> web.WebSocketResponse:
    hub: Hub = request.app["hub"]
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    hub.clients.add(ws)
    await ws.send_str(json.dumps(hub.state.snapshot(), ensure_ascii=False))
    try:
        async for _ in ws:
            pass
    finally:
        hub.clients.discard(ws)
    return ws


def guard(request: web.Request) -> None:
    hub: Hub = request.app["hub"]
    if not hub.cfg.get("allow_remote_override") and not is_local(request):
        raise web.HTTPForbidden(text="override is allowed from localhost only")


async def override_text(request: web.Request) -> web.Response:
    guard(request)
    hub: Hub = request.app["hub"]
    try:
        body = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text="json body required")
    text = body.get("text")
    if not isinstance(text, str):
        raise web.HTTPBadRequest(text="'text' (string) required")
    if text.strip() == "":
        hub.state.override_text = None      # 빈 문자열 = 수동 교체 해제(에이전트 값으로 복귀)
    else:
        hub.state.override_text = text
    log.info("override/text %r", text[:40])
    await hub.broadcast()
    return web.json_response({"ok": True, "overridden": hub.state.override_text is not None})


async def override_hide(request: web.Request) -> web.Response:
    guard(request)
    hub: Hub = request.app["hub"]
    try:
        body = await request.json() if request.can_read_body else {}
    except Exception:
        body = {}
    hub.state.hidden = bool(body["hidden"]) if "hidden" in body else not hub.state.hidden
    log.info("override/hide -> %s", hub.state.hidden)
    await hub.broadcast()
    return web.json_response({"ok": True, "hidden": hub.state.hidden})


async def override_reconnect(request: web.Request) -> web.Response:
    guard(request)
    hub: Hub = request.app["hub"]
    n = 0
    for ws in list(hub.agents):          # 에이전트에게 재연결 + 현재 상태 재전송 요청
        try:
            await ws.send_str(json.dumps({"type": "reconnect"}))
            n += 1
        except Exception:
            pass
    for ws in list(hub.clients):          # 브라우저 페이지에도 새로고침 신호
        try:
            await ws.send_str(json.dumps({"type": "reload_ws"}))
        except Exception:
            pass
    log.info("override/reconnect agents=%d", n)
    return web.json_response({"ok": True, "agents_notified": n})


async def get_state(request: web.Request) -> web.Response:
    return web.json_response(request.app["hub"].state.snapshot())


async def watchdog(app: web.Application) -> None:
    hub: Hub = app["hub"]
    period = max(0.1, min(1.0, hub.state.heartbeat_timeout / 3))   # 타임아웃보다 충분히 촘촘하게
    try:
        while True:
            await asyncio.sleep(period)
            changed = hub.state.check_timeout()
            if changed:
                log.warning("agent heartbeat timeout (text frozen)")
            # 연결 상태 변화 또는 수신율 갱신을 위해 주기적으로 브로드캐스트
            if hub.clients:
                await hub.broadcast()
    except asyncio.CancelledError:
        pass


async def on_startup(app: web.Application) -> None:
    app["watchdog"] = asyncio.create_task(watchdog(app))


async def on_shutdown(app: web.Application) -> None:
    app["watchdog"].cancel()
    for ws in list(app["hub"].clients | app["hub"].agents):
        await ws.close()


def create_app(cfg: dict | None = None) -> web.Application:
    cfg = cfg or load_config()
    app = web.Application()
    app["hub"] = Hub(cfg)
    app.router.add_get("/agent", agent_ws)
    app.router.add_get("/client", client_ws)
    app.router.add_get("/state", get_state)
    app.router.add_post("/override/text", override_text)
    app.router.add_post("/override/hide", override_hide)
    app.router.add_post("/override/reconnect", override_reconnect)
    setup_static(app, resource_dir() / "static")
    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    return app


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-tray", action="store_true", help="트레이 아이콘 없이 콘솔로 실행")
    ap.add_argument("--port", type=int)
    args = ap.parse_args()
    cfg = load_config()
    if args.port:
        cfg["port"] = args.port
    setup_logging(cfg["log_level"])
    app = create_app(cfg)
    url = f"http://localhost:{cfg['port']}"
    log.info("TRAY CAPTION Server  %s/overlay  %s/monitor", url, url)

    if args.no_tray or not sys.platform.startswith("win"):
        web.run_app(app, host=cfg["host"], port=cfg["port"], print=None, handle_signals=True)
        return

    import threading
    from tray import run_tray

    def serve():
        asyncio.set_event_loop(asyncio.new_event_loop())
        web.run_app(app, host=cfg["host"], port=cfg["port"], print=None, handle_signals=False)

    threading.Thread(target=serve, daemon=True).start()
    run_tray(app, url)


if __name__ == "__main__":
    main()
