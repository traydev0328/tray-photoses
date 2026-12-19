"""에이전트 설정 GUI 서버: 127.0.0.1 전용 작은 웹 서버(표준 라이브러리). 트레이 '설정 열기'로 앱 창처럼 열린다."""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import autostart
import tailscale_util
from agent_settings import app_dir, resource_dir, save_config, validate_config

log = logging.getLogger("tray-caption-agent.ui")
VERSION = "1.3.0"


def http_base(ws_url: str) -> str:
    p = urlparse(ws_url)
    return f"{'https' if p.scheme == 'wss' else 'http'}://{p.netloc}"


def _img_bytes(im) -> bytes:
    import io
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def test_server(ws_url: str, token: str) -> dict:
    """부작용 없는 연결 테스트: 서버의 /api/ping 을 호출해 도달 가능 여부, 토큰 일치 여부를 확인."""
    try:
        base = http_base(ws_url)
    except ValueError:
        return {"ok": False, "message": "주소 형식이 올바르지 않습니다"}
    url = f"{base}/api/ping?token={urllib.request.quote(token or '')}"
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            d = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"ok": False, "message": f"서버가 응답했지만 오류입니다 (HTTP {e.code}). 서버 버전이 오래됐을 수 있습니다"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        return {"ok": False, "message": f"연결할 수 없습니다: {reason}. 주소/포트, 방송 PC 의 서버 실행 여부, Tailscale 연결을 확인하세요"}
    ms = round((time.perf_counter() - t0) * 1000)
    if d.get("auth_required") and not d.get("token_ok"):
        return {"ok": False, "message": "서버에 연결됐지만 토큰이 맞지 않습니다", "latency_ms": ms}
    return {"ok": True, "message": f"연결 성공 ({ms} ms) · 서버 v{d.get('version', '?')}", "latency_ms": ms}


class SettingsServer:
    def __init__(self, agent_app, port: int = 8766):
        self.app = agent_app
        self.want_port = port
        self.port = port
        self.httpd: ThreadingHTTPServer | None = None
        self._ts_cache = (0.0, None)

    def ts_status(self) -> dict:
        t, v = self._ts_cache
        if v is None or time.time() - t > 4:
            v = tailscale_util.status()
            self._ts_cache = (time.time(), v)
        else:
            v = dict(v, install=tailscale_util.install_status())
        return v

    # ---- 응답 데이터 ----
    def status(self) -> dict:
        a = self.app
        level, text = a.status()
        last = getattr(a, "last_snapshot", None) or {}
        return {"level": level, "text": text, "ppt_status": a.ppt_status, "ppt_detail": a.ppt_detail,
                "connected": a.ws.connected, "sent_count": a.ws.sent_count, "server_url": a.cfg["server_url"],
                "last_slide": last.get("slide_index"), "last_text": last.get("current", ""),
                "last_presentation": last.get("presentation", ""),
                "ocr": self.ocr_status(),
                "autostart": autostart.is_enabled(), "autostart_supported": autostart.supported(),
                "version": VERSION, "app_dir": str(app_dir())}

    def hotkeys_view(self) -> dict:
        from agent_settings import DEFAULTS
        a = self.app
        local = a.hotkeys_local_server()
        return {"enabled": bool(a.cfg.get("hotkeys_enabled", True)), "bindings": a.cfg.get("hotkeys", {}),
                "defaults": DEFAULTS["hotkeys"], "actions": a.HK_ACTIONS,
                "status": a.hk.status, "supported": a.hk.supported and not local,
                "active": bool(a.hk._thread), "note": "같은 PC 의 서버가 단축키를 처리합니다" if local else ""}

    def ai_test(self) -> dict:
        """실제 키로 작은 이미지를 한 번 읽혀 본다 (호출 1회 사용). 키는 응답에 싣지 않는다."""
        a = self.app.ai
        if not a.key()[0]:
            return {"ok": False, "error": "API 키가 없습니다"}
        try:
            from PIL import Image, ImageDraw, ImageFont
            from ai_recog import prep_jpeg
            im = Image.new("RGB", (900, 220), "white")
            f = None
            for p in ("C:/Windows/Fonts/malgunbd.ttf", "C:/Windows/Fonts/malgun.ttf",
                      "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf"):
                try:
                    f = ImageFont.truetype(p, 90)
                    break
                except OSError:
                    continue
            if f is None:
                return {"ok": False, "error": "시험용 한글 글꼴을 찾지 못했습니다"}
            ImageDraw.Draw(im).text((40, 50), "하나님의 사랑", font=f, fill="black")
            import time as _t
            a.reset_block()
            t0 = _t.perf_counter()
            text = a.ask(prep_jpeg(_img_bytes(im)), "")
            ms = round((_t.perf_counter() - t0) * 1000)
            if text is None:
                return {"ok": False, "error": a.last_error or "응답 없음 (상한/꺼짐/키 확인)", **a.status()}
            return {"ok": True, "text": text, "ms": ms, "match": "하나님의사랑" in text.replace(" ", ""), **a.status()}
        except Exception as e:      # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}

    def correct_test(self, text: str = "겸손히내마음드림니다\n구름사이로듣아난햇살") -> dict:
        """AI 교정기를 실제로 한 번 불러 본다 (호출 1회). 키는 응답에 싣지 않는다."""
        a = getattr(self.app, "corrector", None)
        if a is None:
            return {"ok": False, "error": "AI 교정기가 없습니다"}
        if not a.enabled:
            return {"ok": False, "error": "AI 교정이 꺼져 있습니다"}
        prov, key, _src = a.resolve()
        if not key:
            return {"ok": False, "error": "API 키가 없습니다"}
        a.reset_block()
        before = (a.ok, a.rejected)
        t0 = time.perf_counter()
        a.clear_cache()
        got = a.correct_blocking(text, wait=a.timeout + 2.0)
        ms = round((time.perf_counter() - t0) * 1000)
        used_ai = a.ok > before[0]
        return {"ok": bool(used_ai), "text": got, "ms": ms,
                "matched": "드립니다" in got and "돋아난" in got,
                "error": "" if used_ai else (a.last_error or "응답 없음 — 키·한도·네트워크를 확인하세요"),
                **a.status()}

    def ocr_status(self) -> dict:
        a = self.app
        ocr = getattr(a, "ocr", None)
        if ocr is None:
            return {"state": "disabled", "decks": []}
        from ocr_engine import models_present
        st = ocr.status()
        st["mode"] = a.cfg.get("ocr_mode", "auto")
        st["models"] = models_present()
        prep = getattr(a.watcher, "prepper", None)
        st["decks"] = prep.progress() if prep else []
        return st

    def ocr_slides(self, key: str) -> list[dict]:
        """한 프레젠테이션의 OCR 결과 목록 (설정 화면의 '인식 결과 확인'용)."""
        ocr = self.app.ocr
        prep = self.app.watcher.prepper
        deck = prep.decks.get(key) if prep else None
        out = []
        if deck:
            for i in sorted(deck["need"]):
                if deck["need"][i]:
                    out.append({"index": i, "text": ocr.lyrics(key, i), "ready": ocr.get(key, i) is not None})
        return out

    def start(self) -> None:
        srv = self
        mypage = resource_dir() / "ui" / "settings.html"

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):      # 콘솔 소음 방지
                pass

            def _hosts(self):
                return {f"127.0.0.1:{srv.port}", f"localhost:{srv.port}"}

            def _json(self, obj, code=200):
                b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(b)

            def _safe(self, write: bool) -> bool:
                """DNS 리바인딩/CSRF 방지: Host 는 localhost 계열만, 쓰기는 커스텀 헤더 + 같은 출처만."""
                if self.headers.get("Host", "") not in self._hosts():
                    self._json({"ok": False, "errors": ["bad host"]}, 403)
                    return False
                if write:
                    origin = self.headers.get("Origin")
                    if self.headers.get("X-Tray") != "1" or (origin and urlparse(origin).netloc not in self._hosts()):
                        self._json({"ok": False, "errors": ["blocked"]}, 403)
                        return False
                return True

            def _body(self) -> dict:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 200_000:
                    raise ValueError("too large")
                d = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(d, dict):
                    raise ValueError("object required")
                return d

            def do_GET(self):
                if not self._safe(False):
                    return
                path = urlparse(self.path).path
                if path in ("/", "/settings"):
                    try:
                        b = mypage.read_bytes()
                    except OSError:
                        return self._json({"error": "ui/settings.html 없음"}, 500)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(b)))
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self.wfile.write(b)
                elif path == "/api/status":
                    self._json(srv.status())
                elif path == "/api/config":
                    self._json({"config": {k: srv.app.cfg.get(k) for k in srv.app.cfg
                                           if k not in ("ai_api_key", "ai_correct_api_key", "ai_correct_hari_key",
                                                        "ai_correct_tray_key")}})
                elif path == "/api/tailscale":
                    self._json(srv.ts_status())
                elif path == "/api/hotkeys":
                    self._json(srv.hotkeys_view())
                elif path == "/api/ai":
                    ai = getattr(srv.app, "ai", None)
                    self._json(ai.status() if ai else {"enabled": False, "has_key": False, "active": False,
                                                       "why_inactive": "AI 기능 없음", "used_today": 0, "cap": 0,
                                                       "key_masked": "", "key_source": "", "model": ""})
                elif path == "/api/correct":
                    c = getattr(srv.app, "corrector", None)
                    self._json(c.status() if c else {"enabled": False, "has_key": False, "active": False,
                                                     "why_inactive": "AI 교정 기능 없음", "used_today": 0,
                                                     "cap": 0, "key_masked": "", "key_source": "",
                                                     "model": "", "provider": "", "provider_label": "없음"})
                elif path == "/api/dict":
                    d = srv.app.ocr.dictionary
                    try:
                        txt = srv.app.dict_path.read_text(encoding="utf-8")
                    except OSError:
                        txt = ""
                    self._json({"text": txt, "user_lines": len(d._user), "total_lines": len(d)})
                elif path == "/api/ocr":
                    q = parse_qs(urlparse(self.path).query)
                    d = srv.ocr_status()
                    if q.get("key"):
                        d["slides"] = srv.ocr_slides(q["key"][0])
                    self._json(d)
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):
                self._write()

            def do_PUT(self):
                self._write()

            def _write(self):
                if not self._safe(True):
                    return
                path = urlparse(self.path).path
                try:
                    body = self._body()
                except (ValueError, json.JSONDecodeError) as e:
                    return self._json({"ok": False, "errors": [str(e)]}, 400)
                a = srv.app
                if path == "/api/config" and self.command == "PUT":
                    new, errs = validate_config(body, a.cfg)
                    if errs:
                        return self._json({"ok": False, "errors": errs}, 400)
                    try:
                        save_config(new)
                    except OSError as e:
                        return self._json({"ok": False, "errors": [f"config.json 저장 실패: {e}"]}, 500)
                    changed = [k for k in new if new[k] != a.cfg.get(k)]
                    a.apply_config(new)
                    log.info("설정 저장/적용: %s", changed)
                    self._json({"ok": True, "changed": changed,
                                "restart_required": [k for k in changed if k == "log_level"]})
                elif path == "/api/dict" and self.command == "PUT":
                    txt = body.get("text", "")
                    if not isinstance(txt, str) or len(txt) > 400_000:
                        return self._json({"ok": False, "errors": ["텍스트가 너무 깁니다 (40만 자 이하)"]}, 400)
                    try:
                        from agent_settings import atomic_write_text
                        atomic_write_text(a.dict_path, txt)
                    except Exception as e:      # noqa: BLE001
                        return self._json({"ok": False, "errors": [f"저장 실패: {e}"]}, 500)
                    n = a.watcher.reload_user_dict(txt)
                    self._json({"ok": True, "user_lines": n, "total_lines": len(a.ocr.dictionary)})
                elif path == "/api/hotkeys" and self.command == "PUT":
                    import hotkeys as hk
                    nb, errs = hk.validate_bindings(body.get("bindings", a.cfg.get("hotkeys", {})), set(a.HK_ACTIONS))
                    if errs:
                        return self._json({"ok": False, "errors": errs}, 400)
                    new = {"hotkeys": nb}
                    if isinstance(body.get("enabled"), bool):
                        new["hotkeys_enabled"] = body["enabled"]
                    merged = dict(a.cfg, **new)
                    try:
                        save_config(merged)
                    except OSError as e:
                        return self._json({"ok": False, "errors": [f"config.json 저장 실패: {e}"]}, 500)
                    a.cfg.update(new)
                    a.apply_hotkeys()
                    self._json({"ok": True, **srv.hotkeys_view()})
                elif path == "/api/ai" and self.command == "PUT":
                    raw = {k: body[k] for k in ("ai_enabled", "ai_model", "ai_daily_cap", "ai_api_key") if k in body}
                    if raw.get("ai_api_key") == "" and not body.get("clear_key"):
                        raw.pop("ai_api_key")                      # 빈 칸은 '기존 키 유지'
                    new, errs = validate_config(raw, a.cfg)
                    if errs:
                        return self._json({"ok": False, "errors": errs}, 400)
                    try:
                        save_config(new)
                    except OSError as e:
                        return self._json({"ok": False, "errors": [f"config.json 저장 실패: {e}"]}, 500)
                    a.apply_config(new)
                    self._json({"ok": True, **a.ai.status()})
                elif path == "/api/ai/test":
                    self._json(srv.ai_test())
                elif path == "/api/correct" and self.command == "PUT":
                    keys = ("ai_correct_enabled", "ai_correct_provider", "ai_correct_model", "ai_correct_api_key",
                            "ai_correct_timeout", "ai_correct_daily_cap", "ai_correct_cache_ttl_min",
                            "ai_correct_cache_size", "ai_correct_base_url", "ai_correct_use_builtin",
                            "ai_correct_hari_key", "ai_correct_hari_url",
                            "ai_correct_tray_key", "ai_correct_tray_url")
                    raw = {k: body[k] for k in keys if k in body}
                    if raw.get("ai_correct_api_key") == "" and not body.get("clear_key"):
                        raw.pop("ai_correct_api_key")               # 빈 칸은 '기존 키 유지'
                    new, errs = validate_config(raw, a.cfg)
                    if errs:
                        return self._json({"ok": False, "errors": errs}, 400)
                    try:
                        save_config(new)
                    except OSError as e:
                        return self._json({"ok": False, "errors": [f"config.json 저장 실패: {e}"]}, 500)
                    a.apply_config(new)
                    c = getattr(a, "corrector", None)
                    self._json({"ok": True, **(c.status() if c else {})})
                elif path == "/api/correct/test":
                    txt = body.get("text")
                    self._json(srv.correct_test(txt) if isinstance(txt, str) and txt.strip() else srv.correct_test())
                elif path == "/api/ocr/rerun":
                    ocr, prep = a.ocr, a.watcher.prepper
                    ocr._disk.clear(); ocr._dirty = True
                    for k in list(prep.decks):
                        ocr.forget(k)
                    prep.decks.clear()
                    a.watcher.reload_config()
                    self._json({"ok": True})
                elif path == "/api/ocr/models":
                    def dl():
                        from ocr_engine import download_models
                        try:
                            download_models(lambda m: setattr(a.ocr, "message", m))
                            a.ocr.state, a.ocr.message = "idle", ""
                        except Exception as e:      # noqa: BLE001
                            a.ocr.state, a.ocr.message = "error", f"모델 다운로드 실패: {e}"
                    threading.Thread(target=dl, daemon=True).start()
                    self._json({"ok": True})
                elif path == "/api/test":
                    self._json(test_server(str(body.get("server_url", "")), str(body.get("auth_token", ""))))
                elif path == "/api/reconnect":
                    a.ws.force_reconnect()
                    self._json({"ok": True})
                elif path == "/api/autostart":
                    if not autostart.supported():
                        return self._json({"ok": False, "errors": ["설치된 exe 에서만 사용할 수 있습니다"]}, 400)
                    autostart.set_enabled(bool(body.get("enabled")))
                    self._json({"ok": True, "autostart": autostart.is_enabled()})
                elif path == "/api/tailscale/install":
                    ok = tailscale_util.start_install()
                    self._json({"ok": ok, **tailscale_util.install_status()})
                else:
                    self._json({"error": "not found"}, 404)

        last_err = None
        for port in range(self.want_port, self.want_port + 11):      # 포트가 사용 중이면 다음 번호
            try:
                self.httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
                self.port = port
                break
            except OSError as e:
                last_err = e
        if self.httpd is None:
            raise OSError(f"설정 화면 포트를 열 수 없습니다: {last_err}")
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="settings-ui").start()
        log.info("설정 화면: http://127.0.0.1:%d", self.port)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
