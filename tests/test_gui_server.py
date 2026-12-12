"""서버 설정 GUI 백엔드: 스타일 검증/프리셋/저장, REST API, 경량 WS, 출처 검사, /api/ping."""
import json

import aiohttp
from aiohttp import web

import main as server_main
import styles
import tailscale_util


async def start(tmp_path, cfg_over=None):
    cfg = {"host": "127.0.0.1", "port": 0, "heartbeat_timeout_sec": 5.0, "auth_token": "",
           "allow_remote_override": False, "log_level": "WARNING"}
    cfg.update(cfg_over or {})
    app = server_main.create_app(cfg, style_path=tmp_path / "style.json", config_file=tmp_path / "config.json")
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, app, site._server.sockets[0].getsockname()[1]


# ---------- 순수 로직 ----------
def test_sanitize_clamps_and_drops_bad_values():
    s = styles.sanitize_style({"font_size_vw": 999, "bg_opacity": -3, "bg_color": "red", "anim": "explode",
                               "font_family": "x; background:url(http://evil)", "evil_key": 1, "auto_shrink": "yes",
                               "text_color": "#ABCDEF", "font_weight": 850.7})
    assert s["font_size_vw"] == 12 and s["bg_opacity"] == 0
    assert s["bg_color"] == styles.DEFAULT_STYLE["bg_color"] and s["anim"] == "fade"
    assert s["font_family"] == styles.DEFAULT_STYLE["font_family"]          # CSS 주입 차단
    assert "evil_key" not in s and s["auto_shrink"] is True
    assert s["text_color"] == "#abcdef" and s["font_weight"] == 850


def test_all_presets_are_valid_and_unique():
    assert len(styles.PRESETS) >= 9
    for pid, p in styles.PRESETS.items():
        assert styles.sanitize_style(p["style"]) == p["style"], pid
    assert len({json.dumps(p["style"], sort_keys=True) for p in styles.PRESETS.values()}) == len(styles.PRESETS)


def test_style_store_persists_and_user_presets(tmp_path):
    st = styles.StyleStore(tmp_path / "s.json")
    st.apply_preset("neon")
    assert st.save_user("내 스타일") == "내 스타일"
    assert st.save_user("neon") is None and st.save_user("  ") is None        # 내장 이름/빈 이름 거부
    st2 = styles.StyleStore(tmp_path / "s.json")                               # 재시작 시 복원
    assert st2.active == styles.PRESETS["neon"]["style"] and st2.active_preset == "neon"
    assert "내 스타일" in st2.user
    assert st2.apply_preset("user:nonexistent") is None
    assert st2.delete_user("내 스타일") and not st2.delete_user("내 스타일")


def test_style_store_survives_corrupt_file(tmp_path):
    (tmp_path / "s.json").write_text("{not json", encoding="utf-8")
    assert styles.StyleStore(tmp_path / "s.json").active == styles.DEFAULT_STYLE


def test_parse_tailscale_status():
    raw = json.dumps({"BackendState": "Running", "Self": {"HostName": "stage", "TailscaleIPs": ["100.64.0.2", "fd7a::2"]},
                      "Peer": {"a": {"HostName": "broadcast", "TailscaleIPs": ["100.64.0.5"], "Online": True, "OS": "windows"},
                               "b": {"HostName": "old", "TailscaleIPs": ["100.64.0.9"], "Online": False, "OS": "linux"}}})
    d = tailscale_util.parse_status(raw)
    assert d["state"] == "Running" and d["ips"] == ["100.64.0.2"] and d["self"] == "stage"
    assert [p["name"] for p in d["peers"]] == ["broadcast", "old"]            # 온라인 우선
    assert tailscale_util.parse_status("garbage")["state"] == "unknown"


# ---------- REST ----------
async def test_style_api_roundtrip_and_broadcast(tmp_path):
    runner, app, port = await start(tmp_path)
    base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(f"{base}/client?lite=1") as ov:
            m = await ov.receive_json()
            assert m["type"] == "style" and m["style"]["position"] == "bottom"
            assert (await ov.receive_json())["type"] == "state"               # 경량 상태
            r = await http.post(f"{base}/api/style/preset", json={"id": "neon"})
            assert r.status == 200
            m = await ov.receive_json()
            assert m["type"] == "style" and m["style"]["glow_px"] > 0          # 오버레이로 즉시 푸시
            r = await http.put(f"{base}/api/style", json={"style": {"font_size_vw": 5, "bogus": 1}})
            body = await r.json()
            assert body["active"]["font_size_vw"] == 5 and "bogus" not in body["active"]
        j = await (await http.get(f"{base}/api/style")).json()
        assert j["active"]["font_size_vw"] == 5 and len(j["presets"]) >= 9
        r = await http.post(f"{base}/api/style/user", json={"name": "테스트"})
        assert (await r.json())["user_presets"][0]["id"] == "테스트"
        r = await http.delete(f"{base}/api/style/user/테스트")
        assert r.status == 200 and (await r.json())["user_presets"] == []
        assert (await http.delete(f"{base}/api/style/user/없음")).status == 404
        assert (await http.post(f"{base}/api/style/preset", json={"id": "nope"})).status == 404
        r = await http.post(f"{base}/api/style/reset")
        assert (await r.json())["active"] == styles.DEFAULT_STYLE
    assert json.loads((tmp_path / "style.json").read_text(encoding="utf-8"))["active"] == styles.DEFAULT_STYLE
    await runner.cleanup()


async def test_lite_client_gets_only_changes(tmp_path):
    """오버레이(lite)는 자막이 안 바뀌면 워치독 주기 방송을 받지 않는다. 모니터(full)는 계속 받는다."""
    import asyncio
    runner, app, port = await start(tmp_path, {"heartbeat_timeout_sec": 0.9})
    base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(f"{base}/client?lite=1") as lite, http.ws_connect(f"{base}/client") as full:
            await lite.receive_json(); await lite.receive_json()               # style, state
            await full.receive_json(); await full.receive_json()
            await asyncio.sleep(1.3)                                           # 워치독이 몇 번 돈다
            full_n = 0
            while True:
                try:
                    await full.receive_json(timeout=0.05); full_n += 1
                except asyncio.TimeoutError:
                    break
            assert full_n >= 2
            try:
                await lite.receive_json(timeout=0.2)
                raise AssertionError("lite client received an unchanged state")
            except asyncio.TimeoutError:
                pass
            ag = await http.ws_connect(f"{base}/agent")
            from test_server import upd
            await ag.send_json(upd("새 가사", 2, nxt="다음"))
            m = await lite.receive_json(timeout=2)
            assert m == {"type": "state", "current": "새 가사", "next": "다음", "hidden": False}
            await ag.close()
    await runner.cleanup()


async def test_config_api_validation_and_apply(tmp_path):
    runner, app, port = await start(tmp_path)
    base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession() as http:
        r = await http.put(f"{base}/api/config", json={"port": 80, "heartbeat_timeout_sec": 1, "auth_token": "a b", "host": "x"})
        j = await r.json()
        assert r.status == 400 and len(j["errors"]) == 4
        r = await http.put(f"{base}/api/config", json={"port": 9000, "heartbeat_timeout_sec": 7, "auth_token": "abc123"})
        j = await r.json()
        assert j["ok"] and j["restart_required"] == ["port"] and "heartbeat_timeout_sec" in j["changed"]
        assert app["hub"].state.heartbeat_timeout == 7 and app["hub"].cfg["auth_token"] == "abc123"   # 즉시 반영
        saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        assert saved["port"] == 9000 and saved["auth_token"] == "abc123"
        assert (await http.get(f"{base}/api/ping?token=zzz")).status == 200
        p = await (await http.get(f"{base}/api/ping?token=abc123")).json()
        assert p["auth_required"] and p["token_ok"]
        p = await (await http.get(f"{base}/api/ping?token=bad")).json()
        assert p["auth_required"] and not p["token_ok"]
    await runner.cleanup()


async def test_cross_origin_writes_blocked(tmp_path):
    runner, app, port = await start(tmp_path)
    base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession() as http:
        for method, url, body in [("post", "/api/style/preset", {"id": "neon"}), ("put", "/api/config", {"port": 9100}),
                                  ("post", "/override/hide", {}), ("post", "/api/style/reset", {})]:
            r = await getattr(http, method)(base + url, json=body, headers={"Origin": "http://evil.example"})
            assert r.status == 403, url
        r = await http.post(f"{base}/api/style/preset", json={"id": "neon"}, headers={"Origin": f"http://127.0.0.1:{port}"})
        assert r.status == 200
    await runner.cleanup()


async def test_pages_and_static_served(tmp_path):
    runner, app, port = await start(tmp_path)
    base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession() as http:
        for path, needle in [("/settings", "TRAY CAPTION 설정"), ("/overlay", "TRAY CAPTION Overlay"), ("/monitor", "MONITOR"),
                             ("/static/caption.js", "class Caption"), ("/static/caption.css", ".cap-root")]:
            r = await http.get(base + path)
            assert r.status == 200 and needle in await r.text(), path
        assert (await http.get(base + "/static/../main.py")).status in (403, 404)
        assert (await http.get(base + "/static/nope.js")).status == 404
        r = await http.get(base + "/static/caption.js", headers={"Accept-Encoding": "gzip"})
        etag = r.headers.get("ETag")
        assert etag
        r2 = await http.get(base + "/static/caption.js", headers={"If-None-Match": etag})
        assert r2.status == 304                                                # 재방문 시 본문 재전송 없음
    await runner.cleanup()
