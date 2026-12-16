"""AI 교정(v1.3) 설정 E2E: 가짜 OpenAI 호환 서버로 키 저장·마스킹·교정 시험·상한 표시를 브라우저에서 확인하고 스크린샷.

    CHROMIUM_PATH=/workspace/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
      python tests/e2e_correct.py
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in ("tray-caption-agent", "tray-caption-server", "tests"):
    sys.path.insert(0, str(ROOT / p))
OUT = ROOT / "docs" / "screenshots"
SHOTS = Path(os.environ.get("SHOT_DIR") or "/workspace/downloads")
from playwright.sync_api import sync_playwright  # noqa: E402

import agent_settings  # noqa: E402
import ai_corrector as ac  # noqa: E402
import ai_recog  # noqa: E402
import settings_server  # noqa: E402
from hotkeys import HotkeyManager  # noqa: E402
from ocr_prep import OcrPrep  # noqa: E402

REPLY = "겸손히 내 마음 드립니다\n구름 사이로 돋아난 햇살"


class FakeOpenAI(BaseHTTPRequestHandler):
    keys = []
    paths = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers["Content-Length"])
        body = json.loads(self.rfile.read(n) or b"{}")
        FakeOpenAI.keys.append(self.headers.get("Authorization"))
        FakeOpenAI.paths.append(self.path)
        text = REPLY
        b = json.dumps({"choices": [{"message": {"role": "assistant", "content": text}}]},
                       ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


gs = HTTPServer(("127.0.0.1", 0), FakeOpenAI)
threading.Thread(target=gs.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{gs.server_address[1]}/v1"

tmp = Path(tempfile.mkdtemp())
agent_settings.app_dir = lambda: tmp
settings_server.app_dir = lambda: tmp
os.chdir(tmp)
for env in ("TRAY_GROQ_KEY", "GROQ_API_KEY", "TRAY_GEMINI_KEY", "GEMINI_API_KEY"):
    os.environ.pop(env, None)

cfg = dict(agent_settings.DEFAULTS, ai_correct_api_key="", ai_correct_provider="groq",
           ai_correct_base_url=base)
corr = ac.AiCorrector(cfg, dirs=[tmp], usage_path=tmp / "u.json",
                      client_factory=lambda p, k: ac.ChatClient("groq", k, timeout=4.0, base_url=base))
ocr = OcrPrep(cfg, engine=None, cache_path=tmp / "c.json", corrector=corr)

_sp = importlib.util.spec_from_file_location("agent_main_mod", ROOT / "tray-caption-agent" / "main.py")
am = importlib.util.module_from_spec(_sp)
_sp.loader.exec_module(am)
w = type("W", (), {"prepper": None, "command": lambda self, c: None, "reload_config": lambda self: None})()
a = type("A", (), {})()
a.cfg, a.ocr, a.corrector, a.watcher = cfg, ocr, corr, w
# 위쪽 'AI 재인식' 카드도 실제와 같은 상태(키 없음 → 대기)로 보이게 실제 객체를 넣는다
a.ai = ai_recog.AiRecognizer(cfg, usage_path=tmp / "ai_u.json", key_dirs=[tmp])
a.ws = type("S", (), {"connected": False, "sent_count": 0, "force_reconnect": lambda s: None})()
a.ppt_status, a.ppt_detail, a.last_snapshot = "no_powerpoint", "", None
a.dict_path = tmp / "d.txt"
a.status = lambda: ("idle", "대기")
a.HK_ACTIONS = am.AgentApp.HK_ACTIONS
a.hk = HotkeyManager(lambda x: None)
a.hotkeys_local_server = lambda: False
a.apply_hotkeys = lambda: None


def apply(new):
    cfg.update(new)
    corr.reset_block()


a.apply_config = apply
ui = settings_server.SettingsServer(a, 18797)
ui.start()

SECRET = "gsk_TESTSECRETabcdefghijk"
SHOTS.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None,
                              args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1280, "height": 900}, color_scheme="dark")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(ui.url + "#ocr")
        pg.wait_for_selector("#acOn", timeout=5000)
        pg.wait_for_timeout(900)
        assert "API 키 없음" in pg.inner_text("#acState"), pg.inner_text("#acState")

        pg.fill("#acKey", SECRET)
        pg.select_option("#acProvider", "groq")
        pg.fill("#acCap", "500")
        pg.click("#acSave")
        pg.wait_for_timeout(700)
        assert pg.input_value("#acKey") == "", "저장 뒤 키 입력칸은 비워져야 한다"
        info = pg.inner_text("#acInfo")
        assert "gsk_…ijk" in info and SECRET not in pg.content(), info

        pg.click("#acTest")
        pg.wait_for_function("document.querySelector('#acMsg').textContent.includes('성공')", timeout=8000)
        msg = pg.inner_text("#acMsg")
        assert "드립니다" in msg and "돋아난" in msg, msg
        assert FakeOpenAI.paths == ["/v1/chat/completions"], FakeOpenAI.paths
        assert FakeOpenAI.keys == [f"Bearer {SECRET}"], FakeOpenAI.keys

        pg.wait_for_timeout(900)
        st = pg.inner_text("#acState")
        assert "작동 중" in st, st
        assert "1/500" in pg.inner_text("#acInfo"), pg.inner_text("#acInfo")
        body = pg.evaluate("fetch('/api/config').then(r=>r.text())")
        assert SECRET not in body, "키가 /api/config 에 노출됨"

        # 새 카드를 화면 가운데로 올려 스크린샷 (토스트가 사라진 뒤)
        pg.locator("#acOn").scroll_into_view_if_needed()
        pg.wait_for_timeout(2600)
        pg.screenshot(path=str(SHOTS / "tray_caption_v13_settings.png"))
        pg.locator("#acOn").locator("xpath=ancestor::div[contains(@class,'card')][1]").screenshot(
            path=str(SHOTS / "tray_caption_v13_settings_card.png"))
        pg.screenshot(path=str(OUT / "127_ai_correct_tab.png"), full_page=True)

        # 끄기 → 꺼짐 표시 → 다시 켜기
        pg.click("#acOn")
        pg.wait_for_timeout(800)
        assert "꺼짐" in pg.inner_text("#acState"), pg.inner_text("#acState")
        pg.click("#acOn")
        pg.wait_for_timeout(600)
        print("JS 오류:", errs or "없음")
        assert not errs
        b.close()
finally:
    try:
        ui.stop()
    except Exception:
        pass
    ocr.stop()
    corr.stop()

for f in ("tray_caption_v13_settings.png", "tray_caption_v13_settings_card.png"):
    q = SHOTS / f
    print(f"{q} {q.stat().st_size if q.exists() else 'MISSING'}")
print("OK")
