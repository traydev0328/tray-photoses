"""AI 재인식 설정 탭 E2E: 가짜 Gemini 서버로 '실제로 한 번 시험' 버튼, 키 저장/마스킹, 상한 표시를 브라우저에서 확인하고 스크린샷."""
import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
for p in ("tray-caption-agent", "tray-caption-server", "tests"):
    sys.path.insert(0, str(ROOT / p))
OUT = ROOT / "docs" / "screenshots"
from playwright.sync_api import sync_playwright
import agent_settings, settings_server, ai_recog
from ocr_prep import OcrPrep
from hotkeys import HotkeyManager
import importlib.util

class G(BaseHTTPRequestHandler):
    keys = []
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers["Content-Length"]); self.rfile.read(n); G.keys.append(self.headers.get("x-goog-api-key"))
        b = json.dumps({"candidates": [{"content": {"parts": [{"text": "하나님의 사랑"}]}}]}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
gs = HTTPServer(("127.0.0.1", 0), G); threading.Thread(target=gs.serve_forever, daemon=True).start()

tmp = Path(tempfile.mkdtemp()); agent_settings.app_dir = lambda: tmp; settings_server.app_dir = lambda: tmp
os.chdir(tmp)
cfg = dict(agent_settings.DEFAULTS, ai_api_key="")
os.environ.pop("TRAY_GEMINI_KEY", None)
ai = ai_recog.AiRecognizer(cfg, usage_path=tmp / "u.json", key_dirs=[tmp],
                           client_factory=lambda k, t: ai_recog.GeminiClient(k, t, "127.0.0.1", gs.server_address[1], tls=False))
ocr = OcrPrep(cfg, engine=None, cache_path=tmp / "c.json", ai=ai)
_sp = importlib.util.spec_from_file_location('agent_main_mod', ROOT / 'tray-caption-agent' / 'main.py'); am = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(am)
w = type("W", (), {"prepper": None, "command": lambda self, c: None, "reload_config": lambda self: None})()
a = type("A", (), {})(); a.cfg, a.ocr, a.ai, a.watcher = cfg, ocr, ai, w
a.ws = type("S", (), {"connected": False, "sent_count": 0, "force_reconnect": lambda s: None})()
a.ppt_status, a.ppt_detail, a.last_snapshot = "no_powerpoint", "", None
a.dict_path = tmp / "d.txt"; a.status = lambda: ("idle", "대기"); a.HK_ACTIONS = am.AgentApp.HK_ACTIONS; a.hk = HotkeyManager(lambda x: None)
a.hotkeys_local_server = lambda: False; a.apply_hotkeys = lambda: None
def apply(new): cfg.update(new); ai.reset_block()
a.apply_config = apply
ui = settings_server.SettingsServer(a, 18796); ui.start()
SECRET = "AQ.TESTSECRET-abcdefghijk"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ["CHROMIUM_PATH"], args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1280, "height": 900}, color_scheme="dark"); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(ui.url + "#ocr"); pg.wait_for_selector("#aiOn", timeout=4000); pg.wait_for_timeout(900)
    assert "API 키 없음" in pg.inner_text("#aiState"), pg.inner_text("#aiState")
    pg.fill("#aiKey", SECRET); pg.fill("#aiCap", "200"); pg.click("#aiSave"); pg.wait_for_timeout(700)
    assert pg.input_value("#aiKey") == "", "저장 뒤 키 입력칸은 비워져야 한다"
    txt = pg.inner_text("#aiInfo"); assert "AQ.T…ijk" in txt and SECRET not in pg.content(), txt
    assert cfg["ai_api_key"] == SECRET and cfg["ai_daily_cap"] == 200
    pg.click("#aiTest"); pg.wait_for_function("document.querySelector('#aiMsg').textContent.includes('성공')", timeout=6000)
    assert "하나님의 사랑" in pg.inner_text("#aiMsg") and G.keys == [SECRET]
    pg.wait_for_timeout(900); assert "1/200" in pg.inner_text("#aiInfo") and "작동 중" in pg.inner_text("#aiState"), pg.inner_text("#aiInfo")
    cfgjson = pg.evaluate("fetch('/api/config').then(r=>r.text())"); assert SECRET not in cfgjson
    pg.click("#aiOn"); pg.wait_for_timeout(800); assert "꺼짐" in pg.inner_text("#aiState"), pg.inner_text("#aiState")
    pg.click("#aiOn"); pg.wait_for_timeout(500)
    pg.locator("#aiOn").scroll_into_view_if_needed(); OUT.mkdir(exist_ok=True)
    pg.screenshot(path=str(OUT / "126_ai_tab.png")); print("JS 오류:", errs or "없음"); assert not errs
    b.close()
print("OK")
