"""설정 GUI 실화면 검증 + 스크린샷 (서버/에이전트 설정 화면, 디자인 프리셋 전체, 실시간 반영).
실행: CHROMIUM_PATH=... python tests/e2e_gui_screenshots.py [출력폴더]"""
import asyncio
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in ("tray-caption-agent", "tray-caption-server", "tests"):
    sys.path.insert(0, str(ROOT / p))
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)

from aiohttp import web
from playwright.sync_api import sync_playwright

import main as server_main
import styles

tmp = Path(tempfile.mkdtemp())
SPORT = 8791
state = {}


def run_server():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    app = server_main.create_app({"host": "127.0.0.1", "port": SPORT, "heartbeat_timeout_sec": 5.0, "auth_token": "",
                                  "allow_remote_override": False, "log_level": "WARNING"},
                                 style_path=tmp / "style.json", config_file=tmp / "config.json")
    runner = web.AppRunner(app)
    loop.run_until_complete(runner.setup())
    loop.run_until_complete(web.TCPSite(runner, "127.0.0.1", SPORT).start())
    state["app"], state["loop"] = app, loop
    state["ready"].set()
    loop.run_forever()


state["ready"] = threading.Event()
threading.Thread(target=run_server, daemon=True).start()
state["ready"].wait(5)

# 에이전트(설정 서버) — 가짜 앱 + 실제 설정 서버
import agent_settings, settings_server
from ws_client import WsClient
agent_settings.app_dir = lambda: tmp
settings_server.app_dir = lambda: tmp


class FakeApp:
    def __init__(self):
        self.cfg = dict(agent_settings.DEFAULTS, server_url=f"ws://127.0.0.1:{SPORT}/agent",
                        manual_overrides={"12": "주님의 사랑이\n나를 감싸네"})
        self.ws = WsClient(self.cfg["server_url"], "", 1.0)
        self.ws.start(); self.ws.wait_ready()
        self.ppt_status, self.ppt_detail = "running", "슬라이드쇼 3/12"
        self.last_snapshot = {"slide_index": 3, "current": "주의 은혜 이곳에 가득해\n우리 서로 주님과 함께", "presentation": "찬양.pptx"}

    def status(self): return "ok", "연결됨 · 슬라이드쇼 3/12"
    def apply_config(self, new): self.cfg.update(new); self.ws.reconfigure(self.cfg["server_url"], self.cfg.get("auth_token", ""))


fake = FakeApp()
ui = settings_server.SettingsServer(fake, 18790); ui.start()
time.sleep(1.5)

errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ["CHROMIUM_PATH"], args=["--no-sandbox"])
    def newpage(w=1440, h=900, scheme="dark"):
        pg = b.new_page(viewport={"width": w, "height": h}, color_scheme=scheme, device_scale_factor=1)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "favicon" not in m.text else None)
        return pg
    base = f"http://127.0.0.1:{SPORT}"

    # 에이전트 먼저: 서버에 슬라이드 하나 보내 실제 자막이 있는 상태로 만든다
    fake.ws.send_update({"current": "주의 은혜 이곳에 가득해\n우리 서로 주님과 함께", "prev": "", "next": "사랑으로 하나 되어", "slide_index": 3, "presentation": "찬양.pptx"})
    time.sleep(0.8)

    pg = newpage()
    pg.goto(base + "/settings"); pg.wait_for_timeout(1200)
    pg.screenshot(path=OUT / "80_gui_dashboard_dark.png")
    pg.click("[data-tab=design]"); pg.wait_for_timeout(700)
    pg.screenshot(path=OUT / "81_gui_design_dark.png")
    pg.evaluate("document.querySelector('#controls').scrollIntoView()"); pg.wait_for_timeout(300)
    pg.screenshot(path=OUT / "82_gui_design_controls.png")

    # 디자인 변경 → 방송에 적용 → 오버레이에 실시간 반영되는지 (실제 오버레이 페이지를 따로 띄워 확인)
    ov = newpage(1280, 720); ov.goto(base + "/overlay?bg=1"); ov.wait_for_timeout(900)
    ov.screenshot(path=OUT / "83_overlay_before.png")
    before = ov.evaluate("getComputedStyle(document.querySelector('.cap-text')).color")
    pg.evaluate("window.scrollTo(0,0)")
    pg.click("[data-id=neon]"); pg.wait_for_timeout(300)
    assert pg.is_visible("#dirty"), "프리셋 선택 후 '적용 안 된 변경' 표시가 없음"
    pg.click("#apply"); pg.wait_for_timeout(900)
    ov.screenshot(path=OUT / "84_overlay_after_neon.png")
    after = ov.evaluate("getComputedStyle(document.querySelector('.cap-text')).textShadow")
    assert "rgb(0, 229, 255)" in after, f"네온 글로우가 오버레이에 반영되지 않음: {after}"
    print("오버레이 실시간 반영 확인:", before, "->", after[:60])

    # 모든 내장 프리셋을 실제 오버레이에서 캡처 (프리셋 갤러리 시트용)
    for pid in styles.PRESETS:
        pg.click(f"[data-id={pid}]"); pg.click("#apply"); pg.wait_for_timeout(650)
        ov.screenshot(path=OUT / f"85_preset_{pid}.png")
    # 슬라이더 조작: 글자 크기 키우기 (실시간 반영 켜기)
    pg.click("[data-id=classic]"); pg.click("#apply"); pg.wait_for_timeout(400)
    pg.click("#liveSync")
    pg.evaluate("""() => { const r = document.querySelector('.ctl[data-key=font_size_vw] input[type=range]'); r.value = 5.5; r.dispatchEvent(new Event('input')); }""")
    pg.wait_for_timeout(900)
    fs = ov.evaluate("getComputedStyle(document.querySelector('.cap-text')).fontSize")
    ov.screenshot(path=OUT / "86_overlay_live_sync_bigger.png")
    assert abs(float(fs[:-2]) - 5.5 * 12.8) < 3, f"실시간 반영 글자 크기 불일치 {fs}"
    print("실시간 반영 글자 크기:", fs)
    pg.screenshot(path=OUT / "87_gui_design_livesync.png")

    # 6줄 자동 축소
    pg.select_option("#sample", "3"); pg.wait_for_timeout(500)
    pg.evaluate("document.querySelector('#stage').scrollIntoView()")
    pg.screenshot(path=OUT / "88_gui_autoshrink_6lines.png")

    pg.click("[data-tab=net]"); pg.wait_for_timeout(1500); pg.screenshot(path=OUT / "89_gui_net.png")
    pg.click("[data-tab=srv]"); pg.wait_for_timeout(500); pg.screenshot(path=OUT / "90_gui_server_settings.png")
    # 서버 설정 저장 (heartbeat 변경 → 즉시 적용 메시지)
    pg.evaluate("() => { const r=document.getElementById('fHb'); r.value=8; r.dispatchEvent(new Event('input')); }")
    pg.click("#srvSave"); pg.wait_for_timeout(700)
    assert state["app"]["hub"].cfg["heartbeat_timeout_sec"] == 8, "서버 설정 저장이 반영되지 않음"
    pg.screenshot(path=OUT / "91_gui_server_saved.png")

    # 화이트 테마 + 모바일
    pg.click("#themeBtn"); pg.click("[data-tab=design]"); pg.wait_for_timeout(600)
    pg.screenshot(path=OUT / "92_gui_design_light.png")
    mb = newpage(420, 860, "light"); mb.goto(base + "/settings#design"); mb.wait_for_timeout(1200); mb.screenshot(path=OUT / "93_gui_mobile.png")

    # 에이전트 설정 화면
    ag = newpage(1280, 860)
    ag.goto(ui.url); ag.wait_for_timeout(1500); ag.screenshot(path=OUT / "94_agent_status.png")
    ag.click("[data-tab=conn]"); ag.wait_for_timeout(800)
    ag.fill("#host", "127.0.0.1"); ag.fill("#port", str(SPORT)); ag.click("#testBtn"); ag.wait_for_timeout(1200)
    txt = ag.inner_text("#testRes"); print("연결 테스트(성공):", txt); assert "연결 성공" in txt
    ag.screenshot(path=OUT / "95_agent_connect_test_ok.png")
    ag.fill("#port", "9"); ag.click("#testBtn"); ag.wait_for_timeout(1500)
    txt = ag.inner_text("#testRes"); print("연결 테스트(실패):", txt); assert "연결할 수 없습니다" in txt
    ag.screenshot(path=OUT / "96_agent_connect_test_fail.png")
    ag.fill("#port", str(SPORT)); ag.click("#saveConn"); ag.wait_for_timeout(1800)
    assert fake.cfg["server_url"] == f"ws://127.0.0.1:{SPORT}/agent"
    ag.click("[data-tab=rec]"); ag.wait_for_timeout(500); ag.screenshot(path=OUT / "97_agent_recognition.png")
    ag.click("[data-tab=sys]"); ag.wait_for_timeout(300); ag.screenshot(path=OUT / "98_agent_system.png")
    b.close()

print("JS 오류:", errors or "없음")
assert not errors
print("OK")
