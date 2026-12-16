"""컨트롤 덱 API: /deck 페이지가 쓰고, Stream Deck / Companion / 단축키 앱도 HTTP POST 로 호출할 수 있다.

POST /api/ctl      {"action": "toggle_hide|hide|show|toggle_freeze|freeze|unfreeze|next|prev|first|last|approve|reconnect"}
GET  /api/review   검수 목록(슬라이드별 상태) + 현재 슬라이드 판정
POST /api/review/approve  {"hash": "..."} | {"all_flagged": true}
POST /api/review/correct  {"hash": "...", "text": "수정한 가사"}
POST /api/review/undo     {"hash": "..."}  (승인/수정 기록 취소)
"""
from __future__ import annotations

import asyncio
import json
import logging

from aiohttp import web

log = logging.getLogger("tray-caption-server.deck")
ACTIONS = {"toggle_hide", "hide", "show", "toggle_freeze", "freeze", "unfreeze", "next", "prev", "first", "last",
           "approve", "reconnect", "reload_overlay"}
AGENT_CMDS = {"next", "prev", "first", "last"}
AGENT_ALLOWED = {"toggle_hide", "hide", "show", "toggle_freeze", "approve", "reload_overlay"}   # 에이전트가 서버에 요청할 수 있는 동작


def _guard(request: web.Request) -> None:
    from main import is_local, same_origin
    hub = request.app["hub"]
    if not same_origin(request):
        raise web.HTTPForbidden(text="cross-origin request blocked")
    if hub.cfg.get("allow_remote_override") or is_local(request):
        return
    mobile = request.app.get("mobile")           # QR 로 페어링한 모바일 리모컨은 토큰으로 통과
    if mobile is not None and mobile.token_ok(request):
        return
    raise web.HTTPForbidden(text="control is allowed from localhost only (QR 페어링 또는 설정에서 '원격 조작 허용')")


async def _body(request: web.Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text="json body required")
    if not isinstance(b, dict):
        raise web.HTTPBadRequest(text="json object required")
    return b


async def _agents(hub, msg: dict) -> int:
    n = 0
    for ws in list(hub.agents):
        try:
            await ws.send_str(json.dumps(msg))
            n += 1
        except Exception:
            pass
    return n


async def _refresh(hub) -> None:
    hub.apply_review(hub.state.review.get("flags", []))
    hub.build_deck_payload()
    await hub.broadcast()
    if hub.deck_payload:
        await hub._send_all(hub.lite, hub.deck_payload)


async def do_action(hub, action: str) -> dict:
    """컨트롤 덱/단축키/에이전트가 공통으로 쓰는 동작 실행."""
    s = hub.state
    res: dict = {"ok": True, "action": action}
    if action in ("toggle_hide", "hide", "show"):
        s.hidden = (not s.hidden) if action == "toggle_hide" else action == "hide"
    elif action in ("toggle_freeze", "freeze", "unfreeze"):
        on = (not s.frozen) if action == "toggle_freeze" else action == "freeze"
        if on and not s.frozen:
            s.frozen_text = s.displayed
        s.frozen = on
    elif action in AGENT_CMDS:
        res["agents"] = await _agents(hub, {"type": "cmd", "cmd": action})
        if not res["agents"]:
            res["ok"] = False
            res["error"] = "에이전트가 연결되어 있지 않습니다"
        return res
    elif action == "approve":
        h = s.review.get("hash")
        if h:
            hub.reviews.approve(h)
            await _refresh(hub)
        return res | {"review": s.review}
    elif action == "reconnect":
        res["agents"] = await _agents(hub, {"type": "reconnect"})
    elif action == "reload_overlay":
        await hub._send_all(hub.lite | hub.clients, json.dumps({"type": "reload_ws"}))
    log.info("ctl %s", action)
    await hub.broadcast()
    res["hidden"], res["frozen"] = s.hidden, s.frozen
    return res


async def ctl(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    action = (await _body(request)).get("action")
    if action not in ACTIONS:
        raise web.HTTPBadRequest(text="unknown action")
    return web.json_response(await do_action(hub, action))


async def review_list(request: web.Request) -> web.Response:
    hub = request.app["hub"]
    s = hub.state
    return web.json_response({"mode": hub.review_mode, "deck": hub.deck["name"], "slides": hub.deck_review(),
                              "current": {"index": s.slide_index, **s.review, "text": s.current}})


async def review_approve(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    b = await _body(request)
    n = 0
    if b.get("all_flagged"):
        for r in hub.deck_review():
            if r["status"] == "flag":
                hub.reviews.approve(r["hash"]); n += 1
    elif isinstance(b.get("hash"), str) and len(b["hash"]) <= 16:
        hub.reviews.approve(b["hash"]); n = 1
    else:
        raise web.HTTPBadRequest(text="hash or all_flagged required")
    await _refresh(hub)
    return web.json_response({"ok": True, "approved": n})


async def review_correct(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    b = await _body(request)
    h, text = b.get("hash"), b.get("text")
    if not isinstance(h, str) or len(h) > 16 or not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise web.HTTPBadRequest(text="hash and non-empty text required")
    mobile = request.app.get("mobile")
    original = ""
    if mobile is not None:
        for r in hub.deck_review():
            if r["hash"] == h:
                original = r["original"]
                break
    hub.reviews.correct(h, text.strip())
    if mobile is not None and original:
        mobile.add_log(original, text.strip(), model="사람(검수)", source="human")
    await _refresh(hub)
    return web.json_response({"ok": True})


async def review_undo(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    h = (await _body(request)).get("hash")
    if not isinstance(h, str) or len(h) > 16:
        raise web.HTTPBadRequest(text="hash required")
    hub.reviews.forget(h)
    await _refresh(hub)
    return web.json_response({"ok": True})


HOTKEY_ACTIONS = {"toggle_hide": "자막 끄기/켜기", "toggle_freeze": "자막 고정/해제", "approve": "현재 가사 승인",
                  "prev": "이전 슬라이드", "next": "다음 슬라이드", "first": "처음 슬라이드", "last": "마지막 슬라이드",
                  "reconnect": "에이전트 재연결", "reload_overlay": "오버레이 새로고침"}


def _hk_view(app) -> dict:
    import hotkeys as hk
    from server_settings import DEFAULTS
    hub, mgr = app["hub"], app.get("hotkey_mgr")
    return {"enabled": bool(hub.cfg.get("hotkeys_enabled", True)), "bindings": hub.cfg.get("hotkeys", {}),
            "defaults": DEFAULTS["hotkeys"], "actions": HOTKEY_ACTIONS,
            "status": mgr.status if mgr else {}, "supported": bool(mgr and mgr.supported) if mgr else False,
            "active": bool(mgr and mgr._thread)}


def apply_hotkeys(app) -> None:
    mgr = app.get("hotkey_mgr")
    if mgr:
        hub = app["hub"]
        mgr.apply(hub.cfg.get("hotkeys", {}), bool(hub.cfg.get("hotkeys_enabled", True)))


async def hotkeys_get(request: web.Request) -> web.Response:
    return web.json_response(_hk_view(request.app))


async def hotkeys_put(request: web.Request) -> web.Response:
    _guard(request)
    import hotkeys as hk
    from server_settings import save_config
    hub = request.app["hub"]
    b = await _body(request)
    new_b, errs = hk.validate_bindings(b.get("bindings", hub.cfg.get("hotkeys", {})), set(HOTKEY_ACTIONS))
    if errs:
        return web.json_response({"ok": False, "errors": errs}, status=400)
    hub.cfg["hotkeys"] = new_b
    if "enabled" in b and isinstance(b["enabled"], bool):
        hub.cfg["hotkeys_enabled"] = b["enabled"]
    try:
        save_config(hub.cfg, request.app.get("config_file"))
    except OSError as e:
        return web.json_response({"ok": False, "errors": [f"저장 실패: {e}"]}, status=500)
    await asyncio.get_running_loop().run_in_executor(None, apply_hotkeys, request.app)
    return web.json_response({"ok": True, **_hk_view(request.app)})


def setup(app: web.Application) -> None:
    app.router.add_get("/api/hotkeys", hotkeys_get)
    app.router.add_put("/api/hotkeys", hotkeys_put)
    r = app.router
    r.add_post("/api/ctl", ctl)
    r.add_get("/api/review", review_list)
    r.add_post("/api/review/approve", review_approve)
    r.add_post("/api/review/correct", review_correct)
    r.add_post("/api/review/undo", review_undo)
