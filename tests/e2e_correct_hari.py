"""HARI 무료 AI 라우터 기본 연결 E2E — 실제 hari.ai-trak-tray.workers.dev 로 교정 시험을 돌리고 스크린샷.

    LD_LIBRARY_PATH=/workspace/.chromedeps/root/usr/lib/x86_64-linux-gnu \
    CHROMIUM_PATH=/workspace/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
      python tests/e2e_correct_hari.py
"""
import importlib.util
import json
import os
import sys
import tempfile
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

tmp = Path(tempfile.mkdtemp())
agent_settings.app_dir = lambda: tmp
settings_server.app_dir = lambda: tmp
os.chdir(tmp)

# 실제 설치 기본값 — provider=hari, 내장 앱 키, 실제 HARI 주소
cfg = dict(agent_settings.DEFAULTS, ai_api_key="")
os.environ.pop("TRAY_GEMINI_KEY", None)
assert cfg["ai_correct_provider"] == "hari" and cfg["ai_correct_use_builtin"] is True

corr = ac.AiCorrector(cfg, dirs=[tmp], usage_path=tmp / "u.json")
ocr = OcrPrep(cfg, engine=None, cache_path=tmp / "c.json", corrector=corr)
_sp = importlib.util.spec_from_file_location("agent_main_mod", ROOT / "tray-caption-agent" / "main.py")
am = importlib.util.module_from_spec(_sp)
_sp.loader.exec_module(am)
w = type("W", (), {"prepper": None, "command": lambda self, c: None, "reload_config": lambda self: None})()
a = type("A", (), {})()
a.cfg, a.ocr, a.corrector, a.watcher = cfg, ocr, corr, w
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
ui = settings_server.SettingsServer(a, 18798)
ui.start()

SHOTS.mkdir(parents=True, exist_ok=True)
OUT.mkdir(exist_ok=True)
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1280, "height": 940}, color_scheme="dark")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(ui.url + "#ocr")
        pg.wait_for_selector("#acOn", timeout=5000)
        pg.wait_for_timeout(1200)

        # 기본 상태: HARI · 내장 키 · 키 입력 없이 작동
        assert pg.input_value("#acProvider") == "hari", pg.input_value("#acProvider")
        assert "작동 중" in pg.inner_text("#acState"), pg.inner_text("#acState")
        info = pg.inner_text("#acInfo")
        assert "HARI" in info and "내장" in info, info
        assert ac.HARI_APP_KEY not in pg.content(), "내장 키가 화면에 노출됨"

        # 실제 HARI 라우터로 교정 시험 (실네트워크)
        pg.click("#acTest")
        pg.wait_for_function("document.querySelector('#acMsg').textContent.includes('성공')", timeout=20000)
        msg = pg.inner_text("#acMsg")
        assert "드립니다" in msg and "돋아난" in msg, msg
        pg.wait_for_timeout(1200)
        info2 = pg.inner_text("#acInfo")
        assert "HARI" in info2 and "최근 응답" in info2, info2

        pg.locator("#acOn").scroll_into_view_if_needed()
        pg.wait_for_timeout(2400)          # 토스트가 사라진 뒤
        pg.screenshot(path=str(SHOTS / "tray_caption_v13_hari_settings.png"))
        pg.locator("#acOn").locator("xpath=ancestor::div[contains(@class,'card')][1]").screenshot(
            path=str(SHOTS / "tray_caption_v13_hari_card.png"))
        pg.screenshot(path=str(OUT / "128_ai_correct_hari.png"), full_page=True)

        print("상태:", pg.inner_text("#acState"))
        print("정보:", info2)
        print("시험:", msg)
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

for f in ("tray_caption_v13_hari_settings.png", "tray_caption_v13_hari_card.png"):
    q = SHOTS / f
    print(f"{q} {q.stat().st_size if q.exists() else 'MISSING'}")
print("OK")
