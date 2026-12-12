"""이미지 가사 OCR 종단 검증: 가짜 PPT(그림 가사) -> 에이전트(사전 준비) -> 서버 -> 오버레이 화면 + OCR 설정 화면 스크린샷.
실행: TRAY_OCR_MODELS=... CHROMIUM_PATH=... python tests/e2e_ocr.py"""
import asyncio, io, os, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in ("tray-caption-agent", "tray-caption-server", "tests"):
    sys.path.insert(0, str(ROOT / p))
OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)

from aiohttp import web
from playwright.sync_api import sync_playwright
import main as server_main
import agent_settings, settings_server
from ocr_engine import RapidOcrEngine
from ocr_prep import OcrPrep
from ppt_watcher import PptWatcher, PptxBackend
from test_ocr import HYMNS, build_image_deck
from ws_client import WsClient

tmp = Path(tempfile.mkdtemp())
agent_settings.app_dir = lambda: tmp
settings_server.app_dir = lambda: tmp
SPORT, UPORT = 8793, 18793
st = {}


def run_server():
    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
    app = server_main.create_app({"host": "127.0.0.1", "port": SPORT, "heartbeat_timeout_sec": 5.0, "auth_token": "",
                                  "allow_remote_override": False, "log_level": "WARNING"},
                                 style_path=tmp / "s.json", config_file=tmp / "c.json")
    r = web.AppRunner(app); loop.run_until_complete(r.setup())
    loop.run_until_complete(web.TCPSite(r, "127.0.0.1", SPORT).start())
    st["app"] = app; st["ready"].set(); loop.run_forever()

st["ready"] = threading.Event(); threading.Thread(target=run_server, daemon=True).start(); st["ready"].wait(5)
deck = tmp / "은혜찬양_이미지가사.pptx"
build_image_deck(deck, HYMNS, mixed=True)

cfg = dict(agent_settings.DEFAULTS, server_url=f"ws://127.0.0.1:{SPORT}/agent", poll_interval_sec=0.05)
ws = WsClient(cfg["server_url"], "", 1.0); ws.start(); ws.wait_ready()
backend = PptxBackend(str(deck))
ocr = OcrPrep(cfg, engine=RapidOcrEngine(), cache_path=tmp / "ocr_cache.json")
w = PptWatcher(lambda: backend, cfg, ws.send_update, lambda s, d: None, ocr=ocr, on_deck=ws.send_deck); w.start()


class A:                                              # settings_server 가 필요로 하는 최소 앱
    pass
a = A(); a.cfg = cfg; a.ws = ws; a.ocr = ocr; a.watcher = w
a.ppt_status, a.ppt_detail, a.last_snapshot = "no_slideshow", "", None
a.status = lambda: ("ok", "연결됨 · 슬라이드쇼 대기 중")
a.apply_config = lambda new: (cfg.update(new), w.reload_config())
ui = settings_server.SettingsServer(a, UPORT); ui.start()

key = backend.presentation_key()
t0 = time.time()
while not all(ocr.get(key, i) is not None for i in (1, 3, 4, 5)):
    time.sleep(0.05); assert time.time() - t0 < 60, ocr.status()
print(f"PPT 열고 이미지 가사 4장 준비: {time.time() - t0:.1f}s, 슬라이드당 평균 {ocr.status()['avg_ms']}ms")

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ["CHROMIUM_PATH"], args=["--no-sandbox"])
    base = f"http://127.0.0.1:{SPORT}"
    ov = b.new_page(viewport={"width": 1280, "height": 720}); ov.goto(base + "/overlay?bg=1"); ov.wait_for_timeout(700)
    errs = []
    ov.on("pageerror", lambda e: errs.append(str(e)))
    ov.wait_for_function("window.__cap.deck.length > 0 && window.__cap.fitCache.size > 0", timeout=15000)
    print("오버레이 사전 렌더링:", ov.evaluate("[window.__cap.deck.length, window.__cap.fitCache.size]"), "(슬라이드 수, 계산해 둔 배율 수)")
    lat = []
    for i in (1, 3, 4, 5):
        t = time.perf_counter(); backend.goto(i)
        ov.wait_for_function(f"document.querySelector('.cap-text').textContent.length > 3 && document.querySelector('.cap-text').dataset.i !== '{i}'", timeout=3000)
        ov.wait_for_timeout(500)
        txt = ov.inner_text(".cap-text")
        print(f"슬라이드 {i}: 오버레이 표시 -> {txt!r}")
        ov.screenshot(path=OUT / f"100_ocr_overlay_slide{i}.png")
    # OCR 설정 화면
    pg = b.new_page(viewport={"width": 1280, "height": 900}, color_scheme="dark")
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(ui.url + "#ocr"); pg.wait_for_timeout(2200)
    pg.screenshot(path=OUT / "101_agent_ocr_tab.png")
    pg.click("#oDecks [data-deck]"); pg.wait_for_timeout(2000)
    pg.evaluate("document.querySelector('#oSlidesCard').scrollIntoView()")
    pg.screenshot(path=OUT / "102_agent_ocr_results.png")
    pg.click("[data-tab=sys]"); pg.click("[data-tab=st]"); pg.wait_for_timeout(1700)
    pg.screenshot(path=OUT / "103_agent_status_with_ocr.png")
    print("JS 오류:", errs or "없음")
    b.close()
# 원본 예시 이미지도 docs 로
import shutil
shutil.copy(ROOT / "tests" / "ocr_samples" / "hymn_example.png", OUT / "104_ocr_sample_input.png") if (ROOT / "tests" / "ocr_samples" / "hymn_example.png").exists() else None
w.stop(); ocr.stop()
assert not errs
print("OK")
