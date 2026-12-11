"""E2E 시연 + 스크린샷: 실제 서버 프로세스 + 에이전트(PptWatcher/WsClient) + Chromium(Playwright).
실행:  python tests/e2e_screenshots.py   ->  docs/screenshots/*.png
(PowerPoint 대신 PptxBackend 로 슬라이드쇼를 흉내낸다. COM 부분은 Windows 실기에서 별도 검증 필요)
"""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tray-caption-agent"), str(ROOT / "tests")]

from playwright.async_api import async_playwright  # noqa: E402

from make_sample_pptx import SONG, build  # noqa: E402
from ppt_watcher import PptWatcher, PptxBackend  # noqa: E402
from ws_client import WsClient  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)
PORT = 18765
BASE = f"http://127.0.0.1:{PORT}"

# 방송 카메라 영상 흉내 (투명 오버레이가 실제로 합성되는지 보여주기 위한 배경)
COMPOSITE = f"""<html><body style="margin:0;width:1920px;height:1080px;overflow:hidden;position:relative;
background:radial-gradient(ellipse at 50% 30%,#d9c7a0 0%,#8a6f4a 35%,#2c2118 80%);">
<div style="position:absolute;left:760px;top:180px;width:400px;height:620px;border-radius:200px 200px 40px 40px;
background:linear-gradient(#1b1b22,#0d0d12);box-shadow:0 0 120px rgba(255,220,150,.4)"></div>
<div style="position:absolute;left:880px;top:130px;width:160px;height:190px;border-radius:50%;background:#c79a76"></div>
<div style="position:absolute;left:30px;top:24px;color:#fff;font:700 28px sans-serif;background:#d00;padding:6px 16px;border-radius:6px">● LIVE (카메라 영상 시뮬레이션)</div>
<iframe src="{BASE}/overlay" style="position:absolute;inset:0;width:1920px;height:1080px;border:0;background:transparent" allowtransparency="true"></iframe>
</body></html>"""


async def main():
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    tmp = Path(tempfile.mkdtemp())
    pptx = tmp / "찬양_샘플.pptx"
    build(str(pptx))
    comp = tmp / "composite.html"
    comp.write_text(COMPOSITE, encoding="utf-8")

    srv = subprocess.Popen([sys.executable, str(ROOT / "tray-caption-server" / "main.py"), "--no-tray", "--port", str(PORT)],
                           cwd=ROOT / "tray-caption-server", env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    await asyncio.sleep(1.5)

    backend = PptxBackend(str(pptx))
    ws = WsClient(f"ws://127.0.0.1:{PORT}/agent", heartbeat=1.0, max_backoff=2)
    cfg = {"font_size_ratio": 0.8, "poll_interval_sec": 0.2, "ppt_retry_sec": 1, "manual_overrides": {}}
    watcher = PptWatcher(lambda: backend, cfg, ws.send_update, lambda s, d: None)
    ws.start(); ws.wait_ready(); watcher.start()

    try:
        async with async_playwright() as pw:
            br = await pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
            ctx = await br.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
            ov = await ctx.new_page()
            await ov.goto(comp.as_uri())
            mon = await ctx.new_page()
            await mon.set_viewport_size({"width": 1440, "height": 900})
            await mon.goto(f"{BASE}/monitor")
            await asyncio.sleep(1)

            async def shot(page, name, wait=0.9, **kw):
                await page.bring_to_front()          # 백그라운드 탭은 CSS 트랜지션이 멈추므로 앞으로
                await asyncio.sleep(wait)
                await page.screenshot(path=str(OUT / name), **kw)
                print("saved", name)

            await shot(mon, "01_monitor_waiting.png")                       # 슬라이드쇼 시작 전
            backend.goto(1)
            await shot(ov, "02_overlay_slide1.png")
            await shot(mon, "03_monitor_slide1.png")
            backend.goto(2); await shot(ov, "04_overlay_slide2.png")
            backend.goto(3); await shot(ov, "05_overlay_slide3.png")
            await shot(mon, "06_monitor_slide3.png")

            # 수동 조작 3종 (모니터 버튼을 실제로 클릭)
            await mon.fill("#txt", "오늘 말씀: 시편 23편\n여호와는 나의 목자시니")
            await mon.click("#btnSend"); await shot(mon, "07_monitor_manual_text.png")
            await shot(ov, "08_overlay_manual_text.png")
            await mon.click("#btnHide"); await shot(ov, "09_overlay_hidden.png")
            await shot(mon, "10_monitor_hidden.png")
            await mon.click("#btnHide")
            await mon.fill("#txt", ""); await mon.click("#btnSend")
            await mon.click("#btnReconnect"); await asyncio.sleep(1.5)
            await shot(mon, "11_monitor_after_reconnect.png")

            # 긴 텍스트(줄 수 많음) 자동 축소
            await mon.fill("#txt", "첫째 줄 가사입니다\n둘째 줄 가사입니다\n셋째 줄 가사입니다\n넷째 줄 가사입니다")
            await mon.click("#btnSend"); await shot(ov, "12_overlay_4lines.png")
            await mon.fill("#txt", ""); await mon.click("#btnSend")

            # 네트워크 단절: 서버를 두고 에이전트를 끊는다 -> freeze
            backend.goto(5); await asyncio.sleep(0.8)
            ws.stop()
            await asyncio.sleep(7)       # 하트비트 5초 타임아웃 경과
            await shot(ov, "13_overlay_freeze_agent_down.png", wait=0.3)    # 자막은 그대로 유지
            await shot(mon, "14_monitor_agent_down.png", wait=0.3)

            # 서버 재시작(페이지는 그대로) -> 재연결 후 텍스트 유지/복구
            srv.terminate(); srv.wait()
            await asyncio.sleep(1.5)
            await shot(ov, "15_overlay_freeze_server_down.png", wait=0.2)   # 서버가 죽어도 자막 유지
            await shot(mon, "16_monitor_server_down.png", wait=0.2)

            await br.close()
    finally:
        watcher.stop()
        if srv.poll() is None:
            srv.terminate()


asyncio.run(main())
