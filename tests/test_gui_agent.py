"""에이전트 설정 GUI 백엔드: 설정 검증/저장, 로컬 설정 서버 보안(Host/Origin/헤더), 연결 테스트, 즉시 적용."""
import json
import threading
import urllib.error
import urllib.request

import pytest

import agent_settings
import settings_server
from ws_client import WsClient


class FakeApp:
    def __init__(self):
        self.cfg = dict(agent_settings.DEFAULTS)
        self.ws = WsClient(self.cfg["server_url"])
        self.ppt_status, self.ppt_detail = "no_slideshow", ""
        self.last_snapshot = {"slide_index": 4, "current": "가사", "presentation": "a.pptx"}
        self.applied = None

    def status(self):
        return "ok", "연결됨"

    def apply_config(self, new):
        self.applied = new
        self.cfg.update(new)


@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_settings, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(settings_server, "app_dir", lambda: tmp_path)
    app = FakeApp()
    srv = settings_server.SettingsServer(app, 18766)
    srv.start()
    yield app, srv, tmp_path
    srv.stop()


def call(srv, method, path, body=None, headers=None, host=None):
    h = {"Host": host or f"127.0.0.1:{srv.port}"}
    if body is not None:
        h.update({"Content-Type": "application/json", "X-Tray": "1"})
    h.update(headers or {})
    req = urllib.request.Request(srv.url + path, method=method, headers=h,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, json.loads(r.read().decode()) if "json" in r.headers["Content-Type"] else r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def test_validate_config():
    cur = dict(agent_settings.DEFAULTS)
    new, errs = agent_settings.validate_config({"server_url": "ws://100.64.0.5:8765/agent", "font_size_ratio": 0.7,
                                                "manual_overrides": {"3": "가"}}, cur)
    assert not errs and new["font_size_ratio"] == 0.7 and new["server_url"].startswith("ws://100.64")
    _, errs = agent_settings.validate_config({"server_url": "http://x", "font_size_ratio": 5, "poll_interval_sec": 0,
                                              "auth_token": "a b", "manual_overrides": {"1": 2}, "log_level": "X"}, cur)
    assert len(errs) == 6
    _, errs = agent_settings.validate_config({"server_url": "ws://host:99999/agent"}, cur)
    assert errs


def test_status_page_and_config_roundtrip(ui):
    app, srv, tmp = ui
    code, html = call(srv, "GET", "/")
    assert code == 200 and "Agent 설정" in html
    code, st = call(srv, "GET", "/api/status")
    assert st["last_slide"] == 4 and st["connected"] is False and st["level"] == "ok"
    code, r = call(srv, "PUT", "/api/config", {"server_url": "ws://100.64.1.2:9000/agent", "font_size_ratio": 0.65})
    assert code == 200 and r["ok"] and set(r["changed"]) == {"server_url", "font_size_ratio"}
    assert app.applied["server_url"] == "ws://100.64.1.2:9000/agent"            # 실행 중 앱에 즉시 반영
    saved = json.loads((tmp / "config.json").read_text(encoding="utf-8"))
    assert saved["font_size_ratio"] == 0.65 and saved["server_url"].endswith(":9000/agent")
    code, r = call(srv, "PUT", "/api/config", {"font_size_ratio": 9})
    assert code == 400 and r["errors"]


def test_security_guards(ui):
    app, srv, _ = ui
    assert call(srv, "GET", "/api/status", host="evil.example:80")[0] == 403               # DNS 리바인딩
    assert call(srv, "PUT", "/api/config", {"font_size_ratio": 0.5}, headers={"Origin": "http://evil.example"})[0] == 403
    req = urllib.request.Request(srv.url + "/api/config", method="PUT", data=b'{"font_size_ratio":0.5}',
                                 headers={"Host": f"127.0.0.1:{srv.port}", "Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as e:                                       # X-Tray 헤더 없음
        urllib.request.urlopen(req, timeout=3)
    assert e.value.code == 403
    assert app.applied is None


def test_connection_test_against_real_server(tmp_path):
    """에이전트의 '연결 테스트'가 실제 서버 /api/ping 과 맞물려 동작하는지 (성공/토큰 불일치/도달 불가)."""
    import asyncio
    from aiohttp import web
    import main as server_main

    result = {}

    def run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        app = server_main.create_app({"host": "127.0.0.1", "port": 0, "heartbeat_timeout_sec": 5.0, "auth_token": "s3cret",
                                      "allow_remote_override": False, "log_level": "WARNING"},
                                     style_path=tmp_path / "s.json", config_file=tmp_path / "c.json")
        runner = web.AppRunner(app)
        loop.run_until_complete(runner.setup())
        site = web.TCPSite(runner, "127.0.0.1", 0)
        loop.run_until_complete(site.start())
        result["port"] = site._server.sockets[0].getsockname()[1]
        result["loop"], result["ev"] = loop, threading.Event()
        result["ready"].set()
        loop.run_forever()
        loop.run_until_complete(runner.cleanup())

    result["ready"] = threading.Event()
    threading.Thread(target=run, daemon=True).start()
    assert result["ready"].wait(5)
    url = f"ws://127.0.0.1:{result['port']}/agent"
    assert settings_server.test_server(url, "s3cret")["ok"]
    bad = settings_server.test_server(url, "wrong")
    assert not bad["ok"] and "토큰" in bad["message"]
    gone = settings_server.test_server("ws://127.0.0.1:1/agent", "")
    assert not gone["ok"] and "연결할 수 없습니다" in gone["message"]
    result["loop"].call_soon_threadsafe(result["loop"].stop)


def test_wsclient_reconfigure_changes_url():
    c = WsClient("ws://127.0.0.1:1/agent")
    c.reconfigure("ws://100.64.0.9:8765/agent", "tok")
    assert c.url == "ws://100.64.0.9:8765/agent?token=tok"
    assert WsClient.build_url("ws://h/agent?x=1", "t k") == "ws://h/agent?x=1&token=t%20k"
