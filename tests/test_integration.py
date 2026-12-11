"""에이전트(PptWatcher + WsClient) <-> 서버 통합: 슬라이드 추적, 서버 다운/복구, 재연결 시 재전송."""
import asyncio
import threading
import time

import aiohttp
import pytest
from aiohttp import web

from make_sample_pptx import SONG, build
from ppt_watcher import PptWatcher, PptxBackend
from test_server import recv_state, start
from ws_client import WsClient

CFG = {"font_size_ratio": 0.8, "poll_interval_sec": 0.05, "ppt_retry_sec": 0.2, "manual_overrides": {}}


async def wait_for(cond, timeout=6, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        await asyncio.sleep(step)
    return False


@pytest.fixture
def backend(tmp_path):
    f = tmp_path / "찬양.pptx"
    build(str(f), hide_index=3)                 # 4번째 슬라이드(인덱스 3)는 숨김
    return PptxBackend(str(f))


async def test_end_to_end_slide_following(backend):
    runner, app, port = await start()
    ws = WsClient(f"ws://127.0.0.1:{port}/agent", heartbeat=0.2)
    w = PptWatcher(lambda: backend, CFG, ws.send_update, lambda s, d: None)
    ws.start(); ws.wait_ready(); w.start()
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(f"http://127.0.0.1:{port}/client") as cl:
            assert await wait_for(lambda: ws.connected)
            backend.goto(None)                              # 슬라이드쇼 아님 -> 추출 보류
            await asyncio.sleep(0.3)
            assert app["hub"].state.packets_total == 0

            t0 = time.time()
            backend.goto(1)
            s = await recv_state(cl, lambda s: s["current"] == SONG[0])
            assert s["slide_index"] == 1 and s["next"] == SONG[1] and s["prev"] == ""
            assert time.time() - t0 < 0.5                   # 수백 ms 이내

            backend.goto(2)
            s = await recv_state(cl, lambda s: s["current"] == SONG[1])
            assert s["prev"] == SONG[0] and s["next"] == SONG[2]

            backend.goto(3)                                  # 다음은 숨김 슬라이드(4번째)를 건너뛰고 5번째
            s = await recv_state(cl, lambda s: s["current"] == SONG[2])
            assert s["next"] == SONG[4]
            assert s["latency_ms"] < 300

            # 이벤트 없이 위치만 바뀌어도(폴링 백업) 따라온다
            backend.position = 5
            s = await recv_state(cl, lambda s: s["current"] == SONG[4])
            assert s["prev"] == SONG[2]
    w.stop(); ws.stop()
    await runner.cleanup()


async def test_server_down_freeze_and_recovery(backend):
    runner, app, port = await start()
    ws = WsClient(f"ws://127.0.0.1:{port}/agent", heartbeat=0.2, max_backoff=1.0)
    w = PptWatcher(lambda: backend, CFG, ws.send_update, lambda s, d: None)
    ws.start(); ws.wait_ready(); w.start()
    assert await wait_for(lambda: ws.connected)
    backend.goto(2)
    assert await wait_for(lambda: app["hub"].state.current == SONG[1])

    # 서버 강제 종료 (네트워크 단절 상황)
    await runner.cleanup()
    assert await wait_for(lambda: not ws.connected)
    backend.goto(3)                                  # 끊긴 동안 슬라이드가 넘어감
    await asyncio.sleep(0.4)

    # 같은 포트로 서버 복구 -> 에이전트가 자동 재연결하고 '현재' 상태를 재전송해야 함
    runner2, app2, _ = await start(port=port)
    assert await wait_for(lambda: ws.connected, timeout=8)
    assert await wait_for(lambda: app2["hub"].state.current == SONG[2], timeout=5)
    assert app2["hub"].state.slide_index == 3
    w.stop(); ws.stop()
    await runner2.cleanup()


async def test_powerpoint_missing_then_appears(backend):
    state = {"up": False}

    def factory():
        if not state["up"]:
            raise RuntimeError("PowerPoint not running")
        return backend

    statuses = []
    got = []
    w = PptWatcher(factory, CFG, got.append, lambda s, d: statuses.append(s))
    w.start()
    assert await wait_for(lambda: "no_powerpoint" in statuses)
    state["up"] = True
    assert await wait_for(lambda: "no_slideshow" in statuses)
    backend.goto(1)
    assert await wait_for(lambda: got and got[-1]["current"] == SONG[0])
    # PowerPoint 가 종료되어 예외 발생 -> error 후 재연결
    backend.slideshow_position = lambda: (_ for _ in ()).throw(RuntimeError("RPC server unavailable"))
    assert await wait_for(lambda: "error" in statuses)
    w.stop()


async def test_manual_override_in_watcher(backend):
    got = []
    cfg = dict(CFG, manual_overrides={"2": "수동\n지정 가사"})
    w = PptWatcher(lambda: backend, cfg, got.append, lambda s, d: None)
    w.start()
    backend.goto(2)
    assert await wait_for(lambda: got and got[-1]["current"] == "수동\n지정 가사")
    assert got[-1]["prev"] == SONG[0]
    w.stop()


async def test_client_stop_closes_connection():
    runner, app, port = await start()
    ws = WsClient(f"ws://127.0.0.1:{port}/agent", heartbeat=0.2)
    ws.start(); ws.wait_ready()
    assert await wait_for(lambda: app["hub"].state.agent_connected)
    ws.stop()
    assert await wait_for(lambda: not app["hub"].state.agent_connected, timeout=2)   # 타임아웃 기다리지 않고 즉시
    ws.join(timeout=3)
    assert not ws.is_alive()
    await runner.cleanup()
