"""오버레이 종단 지연: 에이전트가 슬라이드 갱신을 보낸 시각 → 실제 브라우저(/overlay) DOM 에 새 글자가 들어간 시각.
실행: python tests/e2e_latency.py   (Chromium + playwright 필요)"""
import asyncio, json, statistics, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tray-caption-server"))
from aiohttp import web
from playwright.sync_api import sync_playwright
from websockets.sync.client import connect
import main as sm

tmp = Path(tempfile.mkdtemp()); ev = threading.Event(); PORT = 8797


def run():
    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
    app = sm.create_app({"host": "127.0.0.1", "port": PORT, "heartbeat_timeout_sec": 5.0, "auth_token": "",
                         "allow_remote_override": False, "log_level": "WARNING"},
                        style_path=tmp / "s.json", config_file=tmp / "c.json")
    r = web.AppRunner(app); loop.run_until_complete(r.setup())
    loop.run_until_complete(web.TCPSite(r, "127.0.0.1", PORT).start()); ev.set(); loop.run_forever()


threading.Thread(target=run, daemon=True).start(); ev.wait(5)
agent = connect(f"ws://127.0.0.1:{PORT}/agent")
with sync_playwright() as p:
    import os
    b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or "/opt/pw-browsers/chromium", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1920, "height": 1080})
    pg.goto(f"http://127.0.0.1:{PORT}/overlay"); pg.wait_for_timeout(800)
    # 오버레이 안에서 직접 측정: 서버 메시지 수신 → 텍스트 DOM 반영 사이 시간, 그리고 화면에 처음 보이는(opacity>0) 시점
    pg.evaluate("""() => { window.__t = []; const el = document.querySelector('.cap-text');
      new MutationObserver(() => { window.__t.push([performance.now(), el.textContent]); }).observe(el, {childList:true, characterData:true, subtree:true}); }""")
    res = []
    for i in range(30):
        text = f"가사 {i}번 첫째 줄\n둘째 줄 하나님의 은혜"
        t0 = pg.evaluate("performance.now()")
        agent.send(json.dumps({"type": "slide_update", "slide_index": i + 1, "current": text, "next": "", "prev": "",
                               "presentation": "p", "slide_count": 99, "timestamp": "2026-01-01T00:00:00+00:00"}))
        pg.wait_for_function("t => window.__t.some(x => x[1] === t)", arg=text, timeout=3000)
        t1 = pg.evaluate("t => window.__t.find(x => x[1] === t)[0]", text)
        res.append(t1 - t0); pg.wait_for_timeout(500)
    res.sort()
    print(f"전송 → 오버레이 DOM 반영: 중앙값 {statistics.median(res):.1f}ms  p95 {res[int(len(res)*.95)]:.1f}ms  최대 {res[-1]:.1f}ms")
    b.close()
