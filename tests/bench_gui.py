"""실측 벤치마크 (루프백, 이 컨테이너 환경). 실제 두 PC/Tailscale 환경의 수치가 아님.
실행: python tests/bench_gui.py"""
import asyncio
import gzip
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in ("tray-caption-agent", "tray-caption-server", "tests"):
    sys.path.insert(0, str(ROOT / p))
import aiohttp
from aiohttp import web

import main as server_main
from test_server import upd


async def main():
    tmp = Path(tempfile.mkdtemp())
    cfg = {"host": "127.0.0.1", "port": 0, "heartbeat_timeout_sec": 5.0, "auth_token": "", "allow_remote_override": False, "log_level": "ERROR"}
    app = server_main.create_app(cfg, style_path=tmp / "s.json", config_file=tmp / "c.json")
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    port = site._server.sockets[0].getsockname()[1]; base = f"http://127.0.0.1:{port}"
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as http:
        # 1) 유휴 10초 동안 오버레이가 받는 트래픽: 이전 방식(full /client) vs 경량(lite)
        async def count(url, secs):
            n = b = 0
            async with http.ws_connect(url) as ws:
                end = time.monotonic() + secs
                while (left := end - time.monotonic()) > 0:
                    try:
                        m = await ws.receive(timeout=left)
                    except asyncio.TimeoutError:
                        break
                    if m.type == aiohttp.WSMsgType.TEXT:
                        n += 1; b += len(m.data.encode())
            return n, b
        (fn, fb), (ln, lb) = await asyncio.gather(count(f"{base}/client", 6), count(f"{base}/client?lite=1", 6))
        print(f"[유휴 6초] full(/client): {fn}개 {fb}B | lite(오버레이): {ln}개 {lb}B")

        # 2) 슬라이드 전환 → 오버레이 수신 지연 (클라이언트 N개)
        for n_clients in (1, 20, 100):
            conns = [await http.ws_connect(f"{base}/client?lite=1") for _ in range(n_clients)]
            for c in conns:
                await c.receive_json(); await c.receive_json()
            ag = await http.ws_connect(f"{base}/agent")
            lat = []
            for i in range(60):
                t0 = time.perf_counter()
                await ag.send_json(upd(f"가사 {i}", i + 1))
                for c in conns:
                    while True:
                        m = await c.receive_json()
                        if m.get("current") == f"가사 {i}":
                            break
                lat.append((time.perf_counter() - t0) * 1000)
            lat.sort()
            print(f"[전환 지연 · 오버레이 {n_clients:3d}개] 중앙값 {statistics.median(lat):.2f}ms  p95 {lat[int(len(lat)*.95)]:.2f}ms  최대 {lat[-1]:.2f}ms (에이전트 송신→모든 오버레이 수신 완료)")
            await ag.close()
            for c in conns:
                await c.close()

        # 3) 정적 파일 전송량
        tot_raw = tot_gz = 0
        for path in ("/settings", "/static/caption.js", "/static/caption.css", "/overlay"):
            r = await http.get(base + path, headers={"Accept-Encoding": "gzip"}, auto_decompress=False)
            wire = len(await r.read()); raw = len((ROOT / "tray-caption-server" / "static" / path.split("/")[-1].replace("settings", "settings.html").replace("overlay", "overlay.html")).read_bytes())
            etag = r.headers["ETag"]
            r2 = await http.get(base + path, headers={"If-None-Match": etag}); await r2.read()
            print(f"[정적] {path:20s} 원본 {raw:6d}B → 전송 {wire:6d}B ({r.headers.get('Content-Encoding','none')}) · 재방문 {r2.status}")
    await runner.cleanup()


asyncio.run(main())
