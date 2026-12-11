import asyncio
import json

import aiohttp
import pytest
from aiohttp import web

import main as server_main
from state import CaptionState


async def start(cfg_over=None, port=0):
    cfg = {"host": "127.0.0.1", "port": port, "heartbeat_timeout_sec": 0.9, "auth_token": "",
           "allow_remote_override": False, "log_level": "WARNING"}
    cfg.update(cfg_over or {})
    app = server_main.create_app(cfg)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", port)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, app, port


async def recv_state(ws, pred=lambda s: True, timeout=3):
    async def loop():
        while True:
            m = await ws.receive_json()
            if m.get("type") == "state" and pred(m):
                return m
    return await asyncio.wait_for(loop(), timeout)


def upd(text, idx=1, nxt="", prev=""):
    from ws_client import now_iso
    return {"type": "slide_update", "current": text, "prev": prev, "next": nxt, "slide_index": idx, "timestamp": now_iso()}


async def test_update_broadcast_and_stats():
    runner, app, port = await start()
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(f"http://127.0.0.1:{port}/client") as cl:
            s0 = await recv_state(cl)
            assert s0["current"] == "" and s0["connected"] is False
            async with http.ws_connect(f"http://127.0.0.1:{port}/agent") as ag:
                await ag.send_json(upd("주의 은혜", 12, nxt="다음 가사"))
                s = await recv_state(cl, lambda s: s["current"] == "주의 은혜")
                assert s["connected"] and s["slide_index"] == 12 and s["next"] == "다음 가사"
                assert s["packets_total"] == 1 and s["latency_ms"] is not None and s["latency_ms"] < 500
                assert s["last_received"]
    await runner.cleanup()


async def test_freeze_on_disconnect_and_heartbeat_timeout():
    runner, app, port = await start()
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(f"http://127.0.0.1:{port}/client") as cl:
            ag = await http.ws_connect(f"http://127.0.0.1:{port}/agent")
            await ag.send_json(upd("마지막 가사"))
            await recv_state(cl, lambda s: s["current"] == "마지막 가사")
            # 1) 하트비트 없이 방치 -> 타임아웃(1초)으로 connected=False, 텍스트는 유지
            s = await recv_state(cl, lambda s: s["connected"] is False, timeout=4)
            assert s["current"] == "마지막 가사"
            # 2) 하트비트 재개 -> 자동 복귀
            await ag.send_json({"type": "heartbeat"})
            await recv_state(cl, lambda s: s["connected"] is True)
            # 3) 완전히 끊김 -> freeze
            await ag.close()
            s = await recv_state(cl, lambda s: s["connected"] is False)
            assert s["current"] == "마지막 가사"
            # 4) 재연결 + 새 슬라이드 -> 최신화
            ag2 = await http.ws_connect(f"http://127.0.0.1:{port}/agent")
            await ag2.send_json(upd("새 가사", 2))
            s = await recv_state(cl, lambda s: s["current"] == "새 가사")
            assert s["connected"]
            await ag2.close()
    await runner.cleanup()


async def test_overrides():
    runner, app, port = await start()
    base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(base + "/client") as cl, http.ws_connect(base + "/agent") as ag:
            await recv_state(cl)
            await ag.send_json(upd("원래 가사"))
            await recv_state(cl, lambda s: s["current"] == "원래 가사")

            r = await http.post(base + "/override/text", json={"text": "수동 텍스트"})
            assert (await r.json())["overridden"] is True
            s = await recv_state(cl, lambda s: s["current"] == "수동 텍스트")
            assert s["overridden"] and s["agent_current"] == "원래 가사"

            r = await http.post(base + "/override/hide", json={})          # 토글
            assert (await r.json())["hidden"] is True
            await recv_state(cl, lambda s: s["hidden"] is True)
            r = await http.post(base + "/override/hide", json={})
            assert (await r.json())["hidden"] is False

            await ag.send_json(upd("다음 슬라이드", 2))                       # 새 슬라이드 -> 수동 교체 해제
            s = await recv_state(cl, lambda s: s["current"] == "다음 슬라이드")
            assert s["overridden"] is False

            r = await http.post(base + "/override/text", json={"text": "x"})
            r = await http.post(base + "/override/text", json={"text": "  "})  # 빈 값 = 해제
            assert (await r.json())["overridden"] is False

            r = await http.post(base + "/override/text", json={"nope": 1})
            assert r.status == 400
    await runner.cleanup()


async def test_reconnect_signal_reaches_agent():
    runner, app, port = await start()
    base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(base + "/agent") as ag, http.ws_connect(base + "/client") as cl:
            r = await http.post(base + "/override/reconnect")
            assert (await r.json())["agents_notified"] == 1
            assert (await ag.receive_json())["type"] == "reconnect"
            got = []
            for _ in range(5):
                m = await asyncio.wait_for(cl.receive_json(), 2)
                got.append(m["type"])
                if m["type"] == "reload_ws":
                    break
            assert "reload_ws" in got
    await runner.cleanup()


async def test_remote_override_blocked(monkeypatch):
    runner, app, port = await start()
    monkeypatch.setattr(server_main, "is_local", lambda r: False)
    async with aiohttp.ClientSession() as http:
        r = await http.post(f"http://127.0.0.1:{port}/override/hide", json={})
        assert r.status == 403
    await runner.cleanup()


async def test_agent_token():
    runner, app, port = await start({"auth_token": "secret"})
    async with aiohttp.ClientSession() as http:
        with pytest.raises(aiohttp.WSServerHandshakeError):
            await http.ws_connect(f"http://127.0.0.1:{port}/agent")
        ws = await http.ws_connect(f"http://127.0.0.1:{port}/agent?token=secret")
        await ws.close()
    await runner.cleanup()


async def test_static_pages():
    runner, app, port = await start()
    async with aiohttp.ClientSession() as http:
        for p in ("/overlay", "/monitor"):
            r = await http.get(f"http://127.0.0.1:{port}{p}")
            assert r.status == 200 and "text/html" in r.headers["Content-Type"]
    await runner.cleanup()


def test_state_rate_and_negative_latency():
    st = CaptionState()
    st.apply_slide_update({"current": "a", "timestamp": "2099-01-01T00:00:00+00:00"})
    assert st.latency_ms == 0.0                    # 시계 어긋남 보정
    st.apply_slide_update({"current": "b"})
    assert st.packets_total == 2 and st.rate_per_sec() > 0
