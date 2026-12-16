"""모바일 리모컨 API: QR 페어링, 상세 상태, AI 교정 대시보드.

TRAY CAPTION Remote(안드로이드 APK)가 쓰는 서버 쪽 창구.

  GET  /api/qr                 QR 에 넣을 접속 정보 (PC 화면 전용: localhost 또는 allow_remote_override)
  GET  /api/qr.png?ip=         QR 이미지 PNG (외부 패키지 없이 생성)
  GET  /api/qr.svg?ip=         QR 이미지 SVG (PC 화면 삽입용)
  POST /api/pair/rotate        페어링 토큰 새로 발급 (기존 토큰 무효)
  POST /api/pair/check         앱 연결 테스트 (X-Tray-Pair 필요)
  POST /api/pair/register      기기가 붙었다고 기록 (최근 연결 목록)
  GET  /api/mobile/state       대시보드 한 번에 (연결·자막·검수·AI)
  GET  /api/mobile/review      검수 목록 페이징 (filter=flag|all)
  GET  /api/ai                 AI 교정 상태 + 최근 원문↔교정 로그
  POST /api/ai/report          에이전트가 AI 상태를 보고 (X-Tray-Pair 필요)

원칙
- 설정 변경·페어링 정보 노출은 localhost(또는 allow_remote_override)만. 모바일은 '조작'만 토큰으로.
- 페어링 토큰은 config.json 이 아니라 앱 폴더의 `pair.json` 에 둔다(설정 검증·저장 로직과 분리).
- AI 값은 강단 PC 에이전트가 보낸 것만 표시한다. 오지 않으면 reported=False 로 정직하게 알린다.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from aiohttp import web

import qr_encode
from api import VERSION
from server_settings import app_dir

log = logging.getLogger("tray-caption-server.mobile")

PAIR_HEADER = "X-Tray-Pair"
AI_LOG_MAX = 60
DEVICE_MAX = 8
PAIR_URI_SCHEME = "traycaption://pair"

AI_DEFAULT = {
    "reported": False, "enabled": False, "provider": "", "provider_label": "", "model": "", "models": [],
    "calls_today": None, "cache_hits": None, "cache_size": None, "hit_rate": None, "last_ms": None,
    "last_error": "", "updated": "", "source": "",
}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def host_name() -> str:
    try:
        return socket.gethostname() or "TRAY-CAPTION"
    except OSError:
        return "TRAY-CAPTION"


class PairStore:
    """페어링 토큰 + 최근 연결 기기 (pair.json)."""

    def __init__(self, path: Path | None = None) -> None:
        env = os.environ.get("TRAY_CAPTION_PAIR_PATH")
        self.path = Path(path) if path else (Path(env) if env else app_dir() / "pair.json")
        self.token = ""
        self.created = ""
        self.devices: list[dict] = []
        self._load()
        if not self.token:
            self.token = self._new_token()
            self.created = _now_iso()
            self._save()

    @staticmethod
    def _new_token() -> str:
        return secrets.token_hex(8)

    def _load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(d, dict):
            self.token = str(d.get("token", ""))[:32]
            self.created = str(d.get("created", ""))
            devs = d.get("devices")
            if isinstance(devs, list):
                self.devices = [x for x in devs if isinstance(x, dict)][:DEVICE_MAX]

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps({"token": self.token, "created": self.created,
                                       "devices": self.devices}, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        except OSError as e:
            log.warning("pair.json 저장 실패: %s", e)

    def rotate(self) -> str:
        self.token = self._new_token()
        self.created = _now_iso()
        self.devices = []
        self._save()
        return self.token

    def check(self, given: str) -> bool:
        return bool(given) and secrets.compare_digest(str(given), self.token)

    def register(self, name: str, model: str) -> dict:
        name = (name or "").strip()[:40] or "안드로이드 기기"
        model = (model or "").strip()[:40]
        for d in self.devices:
            if d.get("name") == name and d.get("model") == model:
                d["last_seen"] = _now_iso()
                d["count"] = int(d.get("count", 0)) + 1
                self._save()
                return d
        dev = {"name": name, "model": model, "last_seen": _now_iso(), "count": 1}
        self.devices.insert(0, dev)
        del self.devices[DEVICE_MAX:]
        self._save()
        return dev


class MobileBridge:
    """모바일용 상태 묶음: 페어링 토큰 + AI 교정 상태·로그."""

    def __init__(self, hub, pair_path: Path | None = None) -> None:
        self.hub = hub
        self.pairs = PairStore(pair_path)
        self.ai: dict = dict(AI_DEFAULT)
        self.logs: deque[dict] = deque(maxlen=AI_LOG_MAX)
        self.stats = {"ai_reports": 0, "ai_logs": 0, "log_dropped": 0}
        self._last_ai_sig: tuple | None = None

    # ---- 페어링 ----
    def pair_token(self) -> str:
        return self.pairs.token

    def token_ok(self, request: web.Request) -> bool:
        given = request.headers.get(PAIR_HEADER) or request.query.get("pair") or ""
        return self.pairs.check(given)

    # ---- AI 상태 ----
    def update_ai(self, payload: dict, source: str = "agent") -> None:
        """에이전트가 보낸 AI 상태를 병합. 키 같은 비밀값은 절대 저장하지 않는다(마스킹된 값만)."""
        if not isinstance(payload, dict):
            return
        cur = dict(self.ai)
        for key in ("enabled", "provider", "provider_label", "model", "last_error"):
            if key in payload:
                cur[key] = payload[key]
        for key in ("calls_today", "cache_hits", "cache_size", "last_ms", "hit_rate"):
            if key in payload and isinstance(payload[key], (int, float)):
                cur[key] = payload[key]
        if isinstance(payload.get("models"), list):
            cur["models"] = [str(m)[:64] for m in payload["models"]][:8]
        if payload.get("chain") and isinstance(payload["chain"], list):
            cur["chain"] = [str(m)[:48] for m in payload["chain"]][:8]
        cur["reported"] = True
        cur["source"] = source
        cur["updated"] = _now_iso()
        cur["hit_rate"] = self._hit_rate(cur)
        self.ai = cur
        self.stats["ai_reports"] += 1
        log.info("AI 상태 보고: %s / %s", cur.get("provider_label") or cur.get("provider"), cur.get("model"))

    @staticmethod
    def _hit_rate(ai: dict) -> float | None:
        hits, size = ai.get("cache_hits"), ai.get("cache_size")
        if isinstance(hits, (int, float)) and isinstance(size, (int, float)) and size:
            return round(min(1.0, hits / size) * 100.0, 1)
        if isinstance(ai.get("hit_rate"), (int, float)):
            v = float(ai["hit_rate"])
            return round(v * 100.0, 1) if v <= 1.0 else round(v, 1)
        return None

    def add_log(self, original: str, corrected: str, provider: str = "", model: str = "",
                ms: float | None = None, source: str = "ai") -> None:
        original = (original or "").strip()
        corrected = (corrected or "").strip()
        if not original and not corrected:
            return
        item = {"at": _now_iso(), "original": original[:500], "corrected": corrected[:500],
                "changed": original != corrected, "provider": str(provider)[:40],
                "model": str(model)[:48], "ms": round(ms) if isinstance(ms, (int, float)) else None,
                "source": source}
        self.logs.appendleft(item)
        self.stats["ai_logs"] += 1

    def ai_status(self) -> dict:
        ai = dict(self.ai)
        ai["hit_rate"] = self._hit_rate(ai)
        ai["log"] = list(self.logs)[:20]
        ai["log_count"] = len(self.logs)
        ai["stats"] = dict(self.stats)
        if not ai.get("reported"):
            ai["hint"] = ("에이전트가 AI 교정 상태를 아직 보내지 않았습니다. "
                          "v1.3 에이전트가 {\\\"type\\\":\\\"ai_status\\\", …} 를 보내면 자동으로 표시됩니다.")
        return ai

    def note_slide(self, msg: dict) -> None:
        """slide_update 에 원문(raw)과 AI 정보가 실려 오면 교정 로그로 남긴다 (선택 필드)."""
        ai = msg.get("ai")
        if isinstance(ai, dict):
            self.update_ai(ai)
        raw = msg.get("raw")
        cur = msg.get("current")
        if isinstance(raw, str) and isinstance(cur, str) and raw.strip() and raw != cur:
            src = "ai" if (isinstance(ai, dict) and ai) else "corrector"
            prov = str(ai.get("provider", "")) if isinstance(ai, dict) else ""
            model = str(ai.get("model", "")) if isinstance(ai, dict) else ""
            self.add_log(raw, cur, prov, model, ai.get("ms") if isinstance(ai, dict) else None, source=src)

    # ---- 상태 ----
    def snapshot(self) -> dict:
        hub = self.hub
        s = hub.state
        slides = hub.deck_review()
        counts = {"total": len(slides), "flag": 0, "approved": 0, "corrected": 0, "ok": 0}
        for r in slides:
            st = r.get("status")
            if st in counts:
                counts[st] += 1
        ips = _local_ips()
        return {
            "ok": True,
            "server": {"name": host_name(), "version": VERSION, "port": hub.cfg.get("port"),
                       "primary_ip": ips[0] if ips else "", "ips": ips, "review_mode": hub.review_mode,
                       "deck": hub.deck.get("name", "")},
            "agent": {"connected": s.agent_connected, "last_received": s.last_received_iso,
                      "latency_ms": None if s.latency_ms is None else round(s.latency_ms, 1),
                      "rate_per_sec": s.rate_per_sec(), "packets_total": s.packets_total},
            "caption": {"current": s.displayed, "agent_current": s.current, "prev": s.prev, "next": s.next,
                        "slide_index": s.slide_index, "hidden": s.hidden, "frozen": s.frozen,
                        "overridden": s.override_text is not None},
            "review": {"status": s.review.get("status"), "hash": s.review.get("hash"),
                       "flags": s.review.get("flags", []), "held": s.review.get("held", False),
                       "counts": counts},
            "ai": self.ai_status(),
            "server_time": _now_iso(),
        }


def _local_ips() -> list[str]:
    from api import local_ips
    return local_ips()


# ---------------- 핸들러 ----------------
def _bridge(request: web.Request) -> MobileBridge:
    return request.app["mobile"]


def _local_only(request: web.Request) -> None:
    from main import is_local
    hub = request.app["hub"]
    if not (is_local(request) or hub.cfg.get("allow_remote_override")):
        raise web.HTTPForbidden(text="QR 정보는 이 PC(또는 원격 조작 허용)에서만 볼 수 있습니다")


def _need_token(request: web.Request) -> None:
    if not _bridge(request).token_ok(request):
        raise web.HTTPUnauthorized(text="pair token required", headers={"WWW-Authenticate": "X-Tray-Pair"})


def _pick_ip(request: web.Request, ips: list[str]) -> str:
    want = (request.query.get("ip") or "").strip()
    if want and want in ips:
        return want
    return ips[0] if ips else "127.0.0.1"


def _qr_uri(ip: str, port: int, token: str) -> str:
    return f"{PAIR_URI_SCHEME}?h={ip}&p={port}&t={token}&v=1"


async def qr_info(request: web.Request) -> web.Response:
    _local_only(request)
    b = _bridge(request)
    hub = request.app["hub"]
    port = int(hub.cfg.get("port") or 8765)
    ips = _local_ips()
    primary = _pick_ip(request, ips)
    token = b.pair_token()
    return web.json_response({
        "ok": True, "name": host_name(), "version": VERSION, "port": port, "ips": ips,
        "primary_ip": primary, "pair_token": token,
        "pair_token_hint": f"…{token[-4:]}" if token else "",
        "pair_uri": _qr_uri(primary, port, token),
        "http_url": f"http://{primary}:{port}",
        "ws_url": f"ws://{primary}:{port}/client",
        "endpoints": {"png": "/api/qr.png", "svg": "/api/qr.svg"},
        "devices": b.pairs.devices,
        "created": b.pairs.created,
        "android": {"min_sdk": 26, "app": "TRAY CAPTION Remote"},
    }, headers={"Cache-Control": "no-store"})


def _qr_matrix(request: web.Request) -> list[list[bool]]:
    _local_only(request)
    hub = request.app["hub"]
    port = int(hub.cfg.get("port") or 8765)
    ip = _pick_ip(request, _local_ips())
    uri = _qr_uri(ip, port, _bridge(request).pair_token())
    return qr_encode.encode(uri, "M")


async def qr_png(request: web.Request) -> web.Response:
    m = _qr_matrix(request)
    try:
        scale = max(2, min(16, int(request.query.get("scale", "8"))))
    except ValueError:
        scale = 8
    body = qr_encode.to_png(m, scale=scale, border=4)
    return web.Response(body=body, content_type="image/png", headers={"Cache-Control": "no-store"})


async def qr_svg(request: web.Request) -> web.Response:
    svg = qr_encode.to_svg(_qr_matrix(request), scale=8, border=4)
    return web.Response(text=svg, content_type="image/svg+xml", headers={"Cache-Control": "no-store"})


async def pair_rotate(request: web.Request) -> web.Response:
    _local_only(request)
    if not request.app["hub"].cfg.get("allow_remote_override"):
        from main import is_local
        if not is_local(request):
            raise web.HTTPForbidden(text="로컬에서만 토큰을 바꿀 수 있습니다")
    token = _bridge(request).pairs.rotate()
    log.info("페어링 토큰 재발급")
    return web.json_response({"ok": True, "pair_token": token, "pair_token_hint": f"…{token[-4:]}",
                              "devices": []}, headers={"Cache-Control": "no-store"})


async def pair_check(request: web.Request) -> web.Response:
    _need_token(request)
    b = _bridge(request)
    hub = request.app["hub"]
    return web.json_response({"ok": True, "name": host_name(), "version": VERSION,
                              "port": hub.cfg.get("port"), "agent_connected": hub.state.agent_connected,
                              "license": "TRAY CAPTION Remote"}, headers={"Cache-Control": "no-store"})


async def pair_register(request: web.Request) -> web.Response:
    _need_token(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    dev = _bridge(request).pairs.register(str(body.get("name", "")), str(body.get("model", "")))
    return web.json_response({"ok": True, "device": dev, "name": host_name(), "version": VERSION})


async def mobile_state(request: web.Request) -> web.Response:
    return web.json_response(_bridge(request).snapshot(), headers={"Cache-Control": "no-store"})


async def mobile_review(request: web.Request) -> web.Response:
    hub = request.app["hub"]
    rows = hub.deck_review()
    if request.query.get("filter") == "flag":
        rows = [r for r in rows if r["status"] == "flag"]
    try:
        off = max(0, int(request.query.get("offset", "0")))
        lim = max(1, min(300, int(request.query.get("limit", "100"))))
    except ValueError:
        off, lim = 0, 100
    return web.json_response({"ok": True, "total": len(rows), "offset": off,
                              "items": rows[off:off + lim], "mode": hub.review_mode,
                              "deck": hub.deck.get("name", "")}, headers={"Cache-Control": "no-store"})


async def ai_status(request: web.Request) -> web.Response:
    return web.json_response(_bridge(request).ai_status(), headers={"Cache-Control": "no-store"})


async def ai_report(request: web.Request) -> web.Response:
    """에이전트(또는 동반 도구)가 AI 교정 상태를 올린다. 본문은 ai_corrector.status() 형태를 그대로 받는다."""
    _need_token(request)
    try:
        body = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text="json body required")
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text="json object required")
    b = _bridge(request)
    if isinstance(body.get("log"), list):
        for it in body["log"][:10]:
            if isinstance(it, dict):
                b.add_log(str(it.get("original", "")), str(it.get("corrected", "")),
                          str(it.get("provider", "")), str(it.get("model", "")),
                          it.get("ms"), str(it.get("source", "ai")))
        body = {k: v for k, v in body.items() if k != "log"}
    b.update_ai(body)
    return web.json_response({"ok": True, **{"reported": True}})


def setup(app: web.Application) -> None:
    app["mobile"] = MobileBridge(app["hub"])
    r = app.router
    r.add_get("/api/qr", qr_info)
    r.add_get("/api/qr.png", qr_png)
    r.add_get("/api/qr.svg", qr_svg)
    r.add_post("/api/pair/rotate", pair_rotate)
    r.add_post("/api/pair/check", pair_check)
    r.add_post("/api/pair/register", pair_register)
    r.add_get("/api/mobile/state", mobile_state)
    r.add_get("/api/mobile/review", mobile_review)
    r.add_get("/api/ai", ai_status)
    r.add_post("/api/ai/report", ai_report)
