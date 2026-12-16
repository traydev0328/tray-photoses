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

import api
import mobile_api
from routes_static import setup_static
from server_settings import app_dir, load_config, resource_dir
from review import ReviewStore, text_hash
from state import CaptionState
from styles import StyleStore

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


def same_origin(request: web.Request) -> bool:
    """브라우저가 다른 사이트에서 보낸 요청(CSRF)을 거른다. Origin 이 없으면(스크립트/CLI) 통과."""
    origin = request.headers.get("Origin")
    if not origin:
        return True
    from urllib.parse import urlparse
    return urlparse(origin).netloc == request.host


class Hub:
    """상태 + 브라우저 클라이언트 + 에이전트 연결을 묶어 관리."""

    def __init__(self, cfg: dict, style_path=None, review_path=None):
        self.cfg = cfg
        self.state = CaptionState(cfg["heartbeat_timeout_sec"])
        self.styles = StyleStore(style_path)
        self.clients: set[web.WebSocketResponse] = set()   # 모니터 등 전체 상태 구독자
        self.lite: set[web.WebSocketResponse] = set()      # 오버레이: 자막이 바뀔 때만 받는 경량 구독자
        self.agents: set[web.WebSocketResponse] = set()
        self.reviews = ReviewStore(app_dir() / "review.json" if review_path is None else review_path)
        self.deck: dict = {"name": "", "slides": [], "flags": []}
        self.deck_payload: str | None = None               # 에이전트가 보낸 PPT 전체 가사 (오버레이 사전 렌더링용)
        self._last_lite: str | None = self.lite_payload()   # 접속 직후 이미 받은 값과 같으면 재전송하지 않는다

    @property
    def review_mode(self) -> str:
        return self.cfg.get("review_mode", "warn")

    def apply_review(self, flags: list[str]) -> None:
        """현재 슬라이드에 1단(자동 의심 사유) + 2단(승인/수정 기록)을 적용한다."""
        s = self.state
        j = self.reviews.judge(s.raw_current, flags, self.review_mode)
        s.current = j["text"] if j["status"] == "corrected" else s.raw_current
        s.review = {"status": j["status"], "hash": j["hash"], "flags": flags, "held": j["held"]}

    def deck_review(self) -> list[dict]:
        """컨트롤 덱 검수 목록: 슬라이드별 상태."""
        out = []
        for i, t in enumerate(self.deck["slides"]):
            fl = self.deck["flags"][i] if i < len(self.deck["flags"]) else []
            j = self.reviews.judge(t, fl, self.review_mode if self.review_mode != "off" else "warn")
            out.append({"index": i + 1, "text": j["text"], "original": t, "hash": j["hash"], "status": j["status"],
                        "flags": fl})
        return out

    def build_deck_payload(self) -> None:
        slides = [r["text"] for r in self.deck_review()]
        self.deck_payload = json.dumps({"type": "deck", "slides": slides}, ensure_ascii=False, separators=(",", ":"))

    def lite_payload(self) -> str:
        s = self.state
        return json.dumps({"type": "state", "current": s.displayed, "next": s.next, "hidden": s.hidden},
                          ensure_ascii=False, separators=(",", ":"))

    async def _send_one(self, targets, ws, payload: str) -> None:
        try:
            await asyncio.wait_for(ws.send_str(payload), 1.0)     # 느린/멈춘 클라이언트가 다른 화면을 붙잡지 못하게
        except Exception:
            targets.discard(ws)

    async def _send_all(self, targets, payload: str) -> None:
        ws_list = list(targets)
        if len(ws_list) == 1:
            await self._send_one(targets, ws_list[0], payload)
        elif ws_list:
            await asyncio.gather(*(self._send_one(targets, ws, payload) for ws in ws_list))

    async def broadcast(self) -> None:
        """오버레이(방송 화면)를 가장 먼저, 모든 구독자에게 동시에 보낸다."""
        lite = self.lite_payload()
        jobs = []
        if lite != self._last_lite:                    # 변하지 않았으면 오버레이로는 보내지 않는다
            self._last_lite = lite
            jobs.append(self._send_all(self.lite, lite))
        if self.clients:
            jobs.append(self._send_all(self.clients, json.dumps(self.state.snapshot(), ensure_ascii=False)))
        if jobs:
            await asyncio.gather(*jobs)

    async def broadcast_style(self) -> None:
        msg = json.dumps({"type": "style", "style": self.styles.active}, ensure_ascii=False, separators=(",", ":"))
        await self._send_all(self.lite | self.clients, msg)


async def agent_ws(request: web.Request) -> web.WebSocketResponse:
    hub: Hub = request.app["hub"]
    token = hub.cfg.get("auth_token")
    if token and request.query.get("token") != token:
        raise web.HTTPUnauthorized(text="bad token")
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1_000_000, compress=False)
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
                rv = msg.get("review") if isinstance(msg.get("review"), dict) else {}
                hub.apply_review([str(x)[:40] for x in rv.get("flags", [])][:6] if isinstance(rv.get("flags"), list) else [])
                bridge = request.app.get("mobile")
                if bridge is not None:
                    bridge.note_slide(msg)          # 원문(raw)·AI 정보가 실려 오면 교정 로그로 남긴다
                log.info("slide_update #%s %r", msg.get("slide_index"), str(msg.get("current", ""))[:40])
                await hub.broadcast()
            elif kind == "ai_status":
                bridge = request.app.get("mobile")
                if bridge is not None:
                    bridge.update_ai({k: v for k, v in msg.items() if k != "type"})
            elif kind == "ai_log":
                bridge = request.app.get("mobile")
                if bridge is not None:
                    items = msg.get("items") if isinstance(msg.get("items"), list) else [msg]
                    for it in items[:10]:
                        if isinstance(it, dict):
                            bridge.add_log(str(it.get("original", "")), str(it.get("corrected", "")),
                                           str(it.get("provider", "")), str(it.get("model", "")),
                                           it.get("ms"), str(it.get("source", "ai")))
            elif kind == "deck":
                slides = msg.get("slides")
                if isinstance(slides, list) and len(slides) <= 2000:
                    flags = msg.get("flags") if isinstance(msg.get("flags"), list) else []
                    hub.deck = {"name": str(msg.get("name", ""))[:80], "slides": [str(t)[:2000] for t in slides],
                                "flags": [[str(x)[:40] for x in f][:6] if isinstance(f, list) else [] for f in flags]}
                    hub.apply_review(hub.state.review.get("flags", []))   # 목록이 바뀌었으니 현재 슬라이드 판정도 갱신
                    hub.build_deck_payload()
                    await hub.broadcast()
                    log.info("deck %d장 수신 (%s)", len(slides), str(msg.get("name", ""))[:40])
                    await hub._send_all(hub.lite, hub.deck_payload)
            elif kind == "ctl":
                # 강단 PC 에이전트의 전역 단축키(자막 끄기 등)를 서버가 대신 실행
                import deck_api
                if msg.get("action") in deck_api.AGENT_ALLOWED:
                    await deck_api.do_action(hub, msg["action"])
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
    ws = web.WebSocketResponse(heartbeat=20, compress=False)
    await ws.prepare(request)
    lite = request.query.get("lite") == "1"
    target = hub.lite if lite else hub.clients
    target.add(ws)
    await ws.send_str(json.dumps({"type": "style", "style": hub.styles.active}, ensure_ascii=False))
    await ws.send_str(hub.lite_payload() if lite else json.dumps(hub.state.snapshot(), ensure_ascii=False))
    if lite and hub.deck_payload:
        await ws.send_str(hub.deck_payload)
    try:
        async for _ in ws:
            pass
    finally:
        target.discard(ws)
    return ws


def guard(request: web.Request) -> None:
    hub: Hub = request.app["hub"]
    if not same_origin(request):
        raise web.HTTPForbidden(text="cross-origin request blocked")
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
    for ws in list(hub.clients | hub.lite):   # 브라우저 페이지에도 새로고침 신호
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
            if hub.clients or hub.lite:
                await hub.broadcast()
    except asyncio.CancelledError:
        pass


async def on_startup(app: web.Application) -> None:
    app["watchdog"] = asyncio.create_task(watchdog(app))
    if app.get("hotkeys_autostart"):                     # 실제 실행(main) 일 때만 전역 단축키 등록 (테스트에서는 등록하지 않음)
        import deck_api
        from hotkeys import HotkeyManager
        loop = asyncio.get_running_loop()
        hub = app["hub"]

        def on_action(action: str) -> None:
            asyncio.run_coroutine_threadsafe(deck_api.do_action(hub, action), loop)
        app["hotkey_mgr"] = HotkeyManager(on_action)
        await loop.run_in_executor(None, deck_api.apply_hotkeys, app)


async def on_shutdown(app: web.Application) -> None:
    if app.get("hotkey_mgr"):
        app["hotkey_mgr"].stop()
    app["watchdog"].cancel()
    for ws in list(app["hub"].clients | app["hub"].lite | app["hub"].agents):
        await ws.close()


@web.middleware
async def no_cache_mw(request: web.Request, handler):
    resp = await handler(request)
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def create_app(cfg: dict | None = None, style_path=None, config_file=None) -> web.Application:
    from server_settings import DEFAULTS
    cfg = cfg or load_config()
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)                         # 누락된 설정은 기본값으로 (구버전 config.json 호환)
    app = web.Application(middlewares=[no_cache_mw])
    sp = style_path if style_path is not None else app_dir() / "style.json"
    app["hub"] = Hub(cfg, sp, review_path=Path(sp).parent / "review.json")
    app["config_file"] = config_file
    app.router.add_get("/agent", agent_ws)
    app.router.add_get("/client", client_ws)
    app.router.add_get("/state", get_state)
    app.router.add_post("/override/text", override_text)
    app.router.add_post("/override/hide", override_hide)
    app.router.add_post("/override/reconnect", override_reconnect)
    import deck_api
    deck_api.setup(app)
    api.setup_api(app)
    mobile_api.setup(app)                      # 모바일 리모컨: QR 페어링·상세 상태·AI 대시보드
    setup_static(app, resource_dir() / "static")
    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    return app


def already_running(port: int) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            return b'"version"' in r.read()
    except Exception:
        return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-tray", action="store_true", help="트레이 아이콘 없이 콘솔로 실행")
    ap.add_argument("--port", type=int)
    ap.add_argument("--open-settings", action="store_true", help="시작하면서 설정 화면을 연다 (설치 직후 등)")
    ap.add_argument("--background", action="store_true", help="창 없이 트레이로만 시작 (Windows 시작 시 자동 실행용)")
    args = ap.parse_args()
    # 바로가기/더블클릭으로 실행하면 항상 설정 '홈'을 연다. 자동 실행(--background)만 조용히 트레이로 시작.
    if sys.platform.startswith("win") and not args.background and not args.no_tray:
        args.open_settings = True
    cfg = load_config()
    if args.port:
        cfg["port"] = args.port
    if already_running(cfg["port"]):                 # 이미 실행 중이면 새로 띄우지 않고 설정 화면만 연다
        if args.open_settings:
            from appwindow import open_window
            open_window(f"http://localhost:{cfg['port']}/settings")
        return
    setup_logging(cfg["log_level"])
    app = create_app(cfg)
    app["hotkeys_autostart"] = True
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
    if args.open_settings:
        from appwindow import open_window
        threading.Timer(1.5, lambda: open_window(url + "/settings")).start()
    run_tray(app, url)


if __name__ == "__main__":
    main()
