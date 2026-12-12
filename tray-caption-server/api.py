"""설정 GUI 용 REST API: /api/info /api/config /api/style* /api/tailscale*
읽기(GET)는 누구나, 쓰기는 localhost(또는 allow_remote_override) + 같은 출처만 허용한다."""
from __future__ import annotations

import ipaddress
import logging
import socket
import sys

from aiohttp import web

import tailscale_util
from server_settings import CONFIG_KEYS, app_dir, config_path, save_config
from styles import DEFAULT_STYLE

log = logging.getLogger("tray-caption-server.api")
VERSION = "1.0.0"
LIVE_KEYS = {"heartbeat_timeout_sec", "auth_token", "allow_remote_override", "review_mode"}     # 재시작 없이 즉시 반영
RESTART_KEYS = {"host", "port", "log_level"}


def _guard(request: web.Request) -> None:
    from main import is_local, same_origin
    hub = request.app["hub"]
    if not same_origin(request):
        raise web.HTTPForbidden(text="cross-origin request blocked")
    if not hub.cfg.get("allow_remote_override") and not is_local(request):
        raise web.HTTPForbidden(text="settings can be changed from localhost only")


async def _json(request: web.Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text="json body required")
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text="json object required")
    return body


def local_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))            # 실제 전송 없음: 기본 경로의 NIC 주소만 알아낸다
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.append(info[4][0])
    except OSError:
        pass
    seen, out = set(), []
    for ip in ips:
        if ip not in seen and not ip.startswith("127."):
            seen.add(ip)
            out.append(ip)
    return out


def validate_config(raw: dict, current: dict) -> tuple[dict, list[str]]:
    """검증된 새 설정과 오류 메시지 목록을 돌려준다."""
    new, errs = dict(current), []
    if "port" in raw:
        p = raw["port"]
        if isinstance(p, bool) or not isinstance(p, int) or not 1024 <= p <= 65535:
            errs.append("포트는 1024~65535 사이 정수여야 합니다")
        else:
            new["port"] = p
    if "host" in raw:
        try:
            ipaddress.IPv4Address(raw["host"])
            new["host"] = raw["host"]
        except (ValueError, TypeError):
            errs.append("바인드 주소는 IPv4 (예: 0.0.0.0 또는 127.0.0.1) 여야 합니다")
    if "heartbeat_timeout_sec" in raw:
        v = raw["heartbeat_timeout_sec"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 2 <= v <= 60:
            errs.append("하트비트 타임아웃은 2~60초여야 합니다")
        else:
            new["heartbeat_timeout_sec"] = float(v)
    if "auth_token" in raw:
        v = raw["auth_token"]
        if not isinstance(v, str) or len(v) > 64 or any(c.isspace() or c in '&?#"\'<>' for c in v):
            errs.append("토큰은 공백/특수문자(& ? # 따옴표 등) 없이 64자 이하여야 합니다")
        else:
            new["auth_token"] = v
    if "allow_remote_override" in raw:
        if isinstance(raw["allow_remote_override"], bool):
            new["allow_remote_override"] = raw["allow_remote_override"]
        else:
            errs.append("allow_remote_override 는 true/false 여야 합니다")
    if "review_mode" in raw:
        if raw["review_mode"] in ("off", "warn", "strict"):
            new["review_mode"] = raw["review_mode"]
        else:
            errs.append("review_mode 는 off / warn / strict 중 하나여야 합니다")
    if "log_level" in raw:
        if raw["log_level"] in ("DEBUG", "INFO", "WARNING", "ERROR"):
            new["log_level"] = raw["log_level"]
        else:
            errs.append("log_level 이 올바르지 않습니다")
    return new, errs


async def info(request: web.Request) -> web.Response:
    hub = request.app["hub"]
    port = hub.cfg["port"]
    ts = tailscale_util.status()
    ips = local_ips()
    return web.json_response({
        "version": VERSION, "platform": sys.platform, "port": port,
        "app_dir": str(app_dir()), "config_path": str(config_path()),
        "local_ips": ips, "tailscale": ts,
        "can_edit": hub.cfg.get("allow_remote_override") or request.remote in ("127.0.0.1", "::1"),
        "urls": {"overlay": f"http://localhost:{port}/overlay", "monitor": f"http://localhost:{port}/monitor",
                 "settings": f"http://localhost:{port}/settings"},
        "agent_url": [f"ws://{ip}:{port}/agent" for ip in (ts.get("ips") or []) + ips],
        "auth_required": bool(hub.cfg.get("auth_token")),
    })


async def ping(request: web.Request) -> web.Response:
    """에이전트 설정 화면의 '연결 테스트'용. 부작용 없음(에이전트로 등록되지 않음)."""
    token = request.app["hub"].cfg.get("auth_token", "")
    return web.json_response({"ok": True, "version": VERSION, "auth_required": bool(token),
                              "token_ok": (not token) or request.query.get("token") == token})


async def get_config(request: web.Request) -> web.Response:
    cfg = request.app["hub"].cfg
    return web.json_response({"config": {k: cfg.get(k) for k in CONFIG_KEYS},
                              "live_keys": sorted(LIVE_KEYS), "restart_keys": sorted(RESTART_KEYS)})


async def put_config(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    body = await _json(request)
    new, errs = validate_config(body, hub.cfg)
    if errs:
        return web.json_response({"ok": False, "errors": errs}, status=400)
    changed = [k for k in CONFIG_KEYS if new.get(k) != hub.cfg.get(k)]
    hub.cfg.update(new)
    hub.state.heartbeat_timeout = hub.cfg["heartbeat_timeout_sec"]
    try:
        save_config(hub.cfg, request.app.get("config_file"))
    except OSError as e:
        return web.json_response({"ok": False, "errors": [f"config.json 저장 실패: {e}"]}, status=500)
    log.info("config saved: %s", changed)
    return web.json_response({"ok": True, "changed": changed,
                              "restart_required": [k for k in changed if k in RESTART_KEYS]})


async def get_style(request: web.Request) -> web.Response:
    return web.json_response(request.app["hub"].styles.to_dict())


async def put_style(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    body = await _json(request)
    hub.styles.set_active(body.get("style", body), preset=body.get("preset"))
    await hub.broadcast_style()
    return web.json_response({"ok": True, "active": hub.styles.active, "active_preset": hub.styles.active_preset})


async def apply_preset(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    body = await _json(request)
    st = hub.styles.apply_preset(str(body.get("id", "")))
    if st is None:
        raise web.HTTPNotFound(text="no such preset")
    await hub.broadcast_style()
    return web.json_response({"ok": True, "active": st, "active_preset": hub.styles.active_preset})


async def save_user_preset(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    body = await _json(request)
    name = hub.styles.save_user(str(body.get("name", "")), body.get("style"))
    if not name:
        raise web.HTTPBadRequest(text="이름이 비었거나 내장 프리셋과 같거나 저장 개수(30)를 넘었습니다")
    return web.json_response({"ok": True, "name": name, **hub.styles.to_dict()})


async def delete_user_preset(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    if not hub.styles.delete_user(request.match_info["name"]):
        raise web.HTTPNotFound(text="no such user preset")
    return web.json_response({"ok": True, **hub.styles.to_dict()})


async def reset_style(request: web.Request) -> web.Response:
    _guard(request)
    hub = request.app["hub"]
    hub.styles.set_active(DEFAULT_STYLE, "classic")
    await hub.broadcast_style()
    return web.json_response({"ok": True, "active": hub.styles.active})


async def ts_status(request: web.Request) -> web.Response:
    import asyncio
    return web.json_response(await asyncio.get_running_loop().run_in_executor(None, tailscale_util.status))


async def ts_install(request: web.Request) -> web.Response:
    _guard(request)
    started = tailscale_util.start_install()
    return web.json_response({"ok": started, **tailscale_util.install_status()})


def setup_api(app: web.Application) -> None:
    r = app.router
    r.add_get("/api/info", info)
    r.add_get("/api/ping", ping)
    r.add_get("/api/config", get_config)
    r.add_put("/api/config", put_config)
    r.add_get("/api/style", get_style)
    r.add_put("/api/style", put_style)
    r.add_post("/api/style/preset", apply_preset)
    r.add_post("/api/style/user", save_user_preset)
    r.add_delete("/api/style/user/{name}", delete_user_preset)
    r.add_post("/api/style/reset", reset_style)
    r.add_get("/api/tailscale", ts_status)
    r.add_post("/api/tailscale/install", ts_install)
