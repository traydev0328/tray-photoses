"""컨트롤 덱 종단 검증: 실제 /deck 페이지에서 E(자막 끄기)·F(고정)·A(승인)·X(수정) 키와 검수 목록을 조작하고 스크린샷.
실행: CHROMIUM_PATH=... python tests/e2e_deck.py"""
import asyncio, json, os, sys, tempfile, threading, time
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tray-caption-server"))
OUT = ROOT / "docs" / "screenshots"
from aiohttp import web
from playwright.sync_api import sync_playwright
from websockets.sync.client import connect
import main as sm

tmp = Path(tempfile.mkdtemp()); ev = threading.Event(); PORT = 8798


def run():
    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
    app = sm.create_app({"host": "127.0.0.1", "port": PORT, "heartbeat_timeout_sec": 5.0, "auth_token": "",
                         "allow_remote_override": False, "review_mode": "strict", "log_level": "WARNING"},
                        style_path=tmp / "s.json", config_file=tmp / "c.json")
    r = web.AppRunner(app); loop.run_until_complete(r.setup())
    loop.run_until_complete(web.TCPSite(r, "127.0.0.1", PORT).start()); ev.set(); loop.run_forever()

threading.Thread(target=run, daemon=True).start(); ev.wait(5)
state = lambda: json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/state"))
agent = connect(f"ws://127.0.0.1:{PORT}/agent")
slides = ["내가 하나님의 자녀로 살며\n오늘 찬양하고 예배하는 삶", "주 달려 죽은 십자가\n우리 구원하신", "할렐 루야 $$ 할렐루야", "영원히 영광 받으소서 아멘"]
flags = [[], [], ["이상한 글자", "신뢰도 낮음 71%"], ["신뢰도 낮음 84%"]]
agent.send(json.dumps({"type": "deck", "name": "은혜찬양.pptx", "slides": slides, "flags": flags}))
agent.send(json.dumps({"type": "slide_update", "current": slides[2], "prev": slides[1], "next": slides[3], "slide_index": 3,
                       "review": {"flags": flags[2]}}))
time.sleep(0.3)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ["CHROMIUM_PATH"], args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1440, "height": 900}); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/deck"); pg.wait_for_timeout(700)
    assert state()["review"]["held"] is True                   # 엄격: 의심 슬라이드는 송출 보류
    pg.screenshot(path=OUT / "110_deck_held.png")
    pg.keyboard.press("a"); pg.wait_for_timeout(400)           # A = 승인
    assert state()["review"]["status"] == "approved" and state()["current"] == slides[2]
    pg.keyboard.press("e"); pg.wait_for_timeout(300)           # E = 자막 끄기
    assert state()["hidden"] is True
    pg.keyboard.press("e"); pg.wait_for_timeout(300); assert state()["hidden"] is False
    pg.keyboard.press("f"); pg.wait_for_timeout(300); assert state()["frozen"] is True
    pg.keyboard.press("f"); pg.wait_for_timeout(300)
    pg.keyboard.press("ArrowRight"); pg.wait_for_timeout(300)
    assert json.loads(agent.recv(timeout=2)) == {"type": "cmd", "cmd": "next"}   # → 에이전트에 다음 슬라이드 명령
    pg.keyboard.press("x"); pg.wait_for_timeout(300)           # X = 수정
    pg.fill("#ta", "할렐루야 할렐루야"); pg.keyboard.press("Control+Enter"); pg.wait_for_timeout(500)
    st = state(); assert st["current"] == "할렐루야 할렐루야" and st["review"]["status"] == "corrected", st
    pg.click("#btnKeys"); pg.wait_for_timeout(200); pg.screenshot(path=OUT / "112_deck_keys.png"); pg.keyboard.press("Escape")
    pg.wait_for_timeout(300)
    pg.screenshot(path=OUT / "111_deck_after.png")
    # 모바일 크기에서도 깨지지 않는지
    pg.set_viewport_size({"width": 420, "height": 860}); pg.wait_for_timeout(300); pg.screenshot(path=OUT / "113_deck_mobile.png")
    print("JS 오류:", errs or "없음"); assert not errs
    b.close()
print("OK")
