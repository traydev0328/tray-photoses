"""로딩 화면/연결 마법사/단축키 탭 E2E: 가짜 에이전트 앱으로 설정 화면을 열어 스플래시가 사라지고, 마법사가 단계별로 진행되며, 단축키를 바꿔 저장되는지 확인."""
import asyncio, os, sys, tempfile, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
for p in ("tray-caption-agent", "tray-caption-server", "tests"):
    sys.path.insert(0, str(ROOT / p))
OUT = ROOT / "docs" / "screenshots"
from aiohttp import web
from playwright.sync_api import sync_playwright
import main as server_main
import agent_settings, settings_server
from ocr_prep import OcrPrep
from ppt_watcher import PptWatcher, PptxBackend
from ws_client import WsClient
from hotkeys import HotkeyManager

tmp = Path(tempfile.mkdtemp()); agent_settings.app_dir = lambda: tmp; settings_server.app_dir = lambda: tmp
SPORT, UPORT = 8795, 18795; st = {"ready": threading.Event()}

def run_server():
    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
    app = server_main.create_app({"host": "127.0.0.1", "port": SPORT, "heartbeat_timeout_sec": 5.0, "auth_token": "", "allow_remote_override": False,
                                  "log_level": "WARNING"}, style_path=tmp / "s.json", config_file=tmp / "c.json")
    r = web.AppRunner(app); loop.run_until_complete(r.setup()); loop.run_until_complete(web.TCPSite(r, "127.0.0.1", SPORT).start())
    st["ready"].set(); loop.run_forever()
threading.Thread(target=run_server, daemon=True).start(); st["ready"].wait(5)

cfg = dict(agent_settings.DEFAULTS, server_url=f"ws://127.0.0.1:{SPORT}/agent", poll_interval_sec=0.05)
ws = WsClient(cfg["server_url"], "", 1.0); ws.start(); ws.wait_ready()
import importlib.util
_sp = importlib.util.spec_from_file_location('agent_main_mod', ROOT / 'tray-caption-agent' / 'main.py'); agent_main = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(agent_main)
backend = None
ocr = OcrPrep(cfg, engine=None, cache_path=tmp / "ocr_cache.json")
w = type("W", (), {"prepper": None, "command": lambda self, c: None, "reload_config": lambda self: None})()
a = type("A", (), {})(); a.cfg = cfg; a.ws = ws; a.ocr = ocr; a.watcher = w
a.ppt_status, a.ppt_detail, a.last_snapshot, a.sent_count = "no_powerpoint", "", None, 0
a.status = lambda: ("idle", "PowerPoint 를 찾는 중")
a.apply_config = lambda new: cfg.update(new)
a.HK_ACTIONS = agent_main.AgentApp.HK_ACTIONS
a.hk = HotkeyManager(lambda x: None)
a.hotkeys_local_server = lambda: agent_main.AgentApp.hotkeys_local_server(a)
a.apply_hotkeys = lambda: agent_main.AgentApp.apply_hotkeys(a)
ui = settings_server.SettingsServer(a, UPORT); ui.start()

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ["CHROMIUM_PATH"], args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1280, "height": 860}, color_scheme="dark"); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.route("**/api/status", lambda r: (time.sleep(0.8), r.continue_()))        # 느린 응답 → 스플래시가 보여야 한다
    pg.goto(ui.url); pg.wait_for_selector("#splash", timeout=3000)
    pg.screenshot(path=OUT / "120_loading_splash.png")
    pg.wait_for_selector("#splash", state="detached", timeout=8000)
    # 연결 마법사
    pg.unroute("**/api/status")
    pg.click("[data-tab=conn]"); pg.wait_for_timeout(400)
    pg.click("#wizBtn"); pg.wait_for_selector("#wiz.on", timeout=3000); pg.wait_for_timeout(250)
    pg.screenshot(path=OUT / "121_connect_wizard_progress.png")
    pg.wait_for_function("document.querySelector('#wizT').textContent.includes('연결 완료') || document.querySelector('#wizT').textContent.includes('못했')", timeout=20000)
    title = pg.inner_text("#wizT"); print("마법사 결과:", title)
    pg.screenshot(path=OUT / "122_connect_wizard_done.png")
    assert "완료" in title, pg.inner_text("#wizSteps")
    # 서버가 없는 주소 -> 실패 단계 표시
    pg.wait_for_function("!document.querySelector(\"#wiz\").classList.contains(\"on\")", timeout=6000)
    pg.fill("#host", "127.0.0.1"); pg.fill("#port", "1"); pg.click("#wizBtn")
    pg.wait_for_function("document.querySelector('#wizT').textContent.includes('못했')", timeout=20000)
    pg.screenshot(path=OUT / "123_connect_wizard_fail.png"); assert pg.is_visible("#wizRetry")
    pg.click("#wizClose")
    # 단축키 탭
    pg.click("[data-tab=hk]"); pg.wait_for_timeout(400)
    pg.click(".hk[data-a=toggle_hide]"); pg.keyboard.press("Control+Shift+H"); pg.wait_for_timeout(150)
    assert "Ctrl+Shift+H" in pg.inner_text(".hk[data-a=toggle_hide]")
    pg.click("#hkSave"); pg.wait_for_timeout(600)
    assert cfg["hotkeys"]["toggle_hide"] == "Ctrl+Shift+H", cfg["hotkeys"]
    pg.screenshot(path=OUT / "124_hotkeys_tab_agent.png")
    # 서버 설정 화면의 스플래시/단축키 탭
    sp = b.new_page(viewport={"width": 1280, "height": 860}, color_scheme="dark"); sp.on("pageerror", lambda e: errs.append(str(e)))
    sp.goto(f"http://127.0.0.1:{SPORT}/settings#hk"); sp.wait_for_selector("#splash", state="detached", timeout=8000); sp.wait_for_timeout(400)
    sp.screenshot(path=OUT / "125_hotkeys_tab_server.png")
    print("JS 오류:", errs or "없음"); assert not errs
    b.close()
ws.stop()
print("OK")
