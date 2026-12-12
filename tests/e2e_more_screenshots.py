"""추가 스크린샷 대량 생성 (docs/screenshots/2x_*, 3x_*, 4x_*, 5x_*): 모두 실제 실행 결과.
실행: CHROMIUM_PATH=<chrome> python tests/e2e_more_screenshots.py
"""
import asyncio, html, json, os, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tray-caption-agent"), str(ROOT / "tests")]
from playwright.async_api import async_playwright
from PIL import Image
from make_sample_pptx import SONG, build
from ppt_watcher import PptWatcher, PptxBackend
from ws_client import WsClient

OUT = ROOT / "docs" / "screenshots"
PORT = 18780
BASE = f"http://127.0.0.1:{PORT}"
TMP = Path(tempfile.mkdtemp())

def composite(bg_css, label="LIVE (카메라 영상 시뮬레이션)"):
    return f"""<html><body style="margin:0;width:1920px;height:1080px;overflow:hidden;position:relative;background:{bg_css}">
<div style="position:absolute;left:760px;top:180px;width:400px;height:620px;border-radius:200px 200px 40px 40px;background:linear-gradient(#1b1b22,#0d0d12)"></div>
<div style="position:absolute;left:880px;top:130px;width:160px;height:190px;border-radius:50%;background:#c79a76"></div>
<div style="position:absolute;left:30px;top:24px;color:#fff;font:700 28px sans-serif;background:#d00;padding:6px 16px;border-radius:6px">● {label}</div>
<iframe src="{BASE}/overlay" style="position:absolute;inset:0;width:1920px;height:1080px;border:0;background:transparent"></iframe></body></html>"""

DARK = "radial-gradient(ellipse at 50% 30%,#d9c7a0 0%,#8a6f4a 35%,#2c2118 80%)"
LIGHT = "linear-gradient(#f4f7fb,#dfe8f3 60%,#fff)"
BLUE = "linear-gradient(135deg,#1e5aa8,#0b2a52)"

TERM = """<html><body style="margin:0;background:#fff"><div id=t style="display:inline-block;min-width:{w}px;max-width:{w}px;background:#0f1319;border-radius:10px;overflow:hidden;font-family:'NanumGothicCoding','D2Coding',monospace">
<div style="background:#1b2029;padding:8px 14px;color:#9aa4b2;font:13px sans-serif;display:flex;gap:8px;align-items:center"><span style="width:11px;height:11px;border-radius:50%;background:#ff5f56"></span><span style="width:11px;height:11px;border-radius:50%;background:#ffbd2e"></span><span style="width:11px;height:11px;border-radius:50%;background:#27c93f"></span><span style="margin-left:8px">{title}</span></div>
<pre style="margin:0;padding:14px 16px;color:#d6deeb;font-size:{fs}px;line-height:1.5;white-space:pre-wrap">{body}</pre></div></body></html>"""

async def term(ctx, name, title, text, w=1100, fs=14):
    pg = await ctx.new_page()
    await pg.set_content(TERM.format(title=html.escape(title), body=html.escape(text), w=w, fs=fs))
    await pg.locator("#t").screenshot(path=str(OUT / name))
    await pg.close(); print("saved", name)

def sh(cmd, cwd=ROOT, timeout=120):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, timeout=timeout).stdout

def slide_html(pptx_path, idx):
    """pptx 의 슬라이드를 HTML 로 재현하고, 실제 추출 규칙(폰트 80%)의 판정을 색 테두리로 표시."""
    from pptx import Presentation
    prs = Presentation(pptx_path)
    s = prs.slides[idx]
    k = 960 / prs.slide_width
    items = []
    for shp in s.shapes:
        if not shp.has_text_frame or not shp.text_frame.text.strip():
            continue
        sizes = [r.font.size.pt for p in shp.text_frame.paragraphs for r in p.runs if r.font.size]
        items.append((shp, max(sizes), "\n".join(p.text for p in shp.text_frame.paragraphs)))
    mx = max(i[1] for i in items)
    out = []
    for shp, size, text in items:
        ok = size >= mx * 0.8
        col = "#2ecc71" if ok else "#ff4d4f"
        tag = f"{size:.0f}pt · {'채택' if ok else '제외'}"
        out.append(f"""<div style="position:absolute;left:{shp.left*k}px;top:{shp.top*k}px;width:{shp.width*k}px;border:2px {'solid' if ok else 'dashed'} {col};box-sizing:border-box;color:#fff;font:{'800' if ok else '400'} {size*0.75}px 'NanumGothic';white-space:pre-line;min-height:{shp.height*k*0.4}px">
        <span style="position:absolute;top:-17px;left:0;background:{col};color:#000;font:700 11px sans-serif;padding:1px 5px">{tag}</span>{html.escape(text)}</div>""")
    return f"<html><body style='margin:0'><div id=s style='position:relative;width:960px;height:540px;background:#10182a;overflow:hidden'>{''.join(out)}<div style='position:absolute;right:8px;bottom:6px;color:#8aa;font:11px sans-serif'>임계값 = {mx:.0f} × 0.8 = {mx*0.8:.1f}pt</div></div></body></html>"

async def main():
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    pptx = TMP / "찬양_샘플.pptx"; build(str(pptx))
    chrome = os.environ.get("CHROMIUM_PATH") or None

    # ---------- 실제 로그/명령 출력 수집 ----------
    logdir = TMP / "run"; logdir.mkdir()
    srv_log = open(logdir / "server.txt", "w")
    srv = subprocess.Popen([sys.executable, str(ROOT / "tray-caption-server/main.py"), "--no-tray", "--port", str(PORT)],
                           cwd=ROOT / "tray-caption-server", env=env, stdout=srv_log, stderr=subprocess.STDOUT)
    await asyncio.sleep(1.5)
    agent_log = open(logdir / "agent.txt", "w")
    agent = subprocess.Popen([sys.executable, str(ROOT / "tray-caption-agent/main.py"), "--no-tray", "--demo", str(pptx), "--interval", "1.5",
                              "--server", f"ws://127.0.0.1:{PORT}/agent"], cwd=ROOT / "tray-caption-agent", env=env, stdout=agent_log, stderr=subprocess.STDOUT)
    await asyncio.sleep(8)
    state = urllib.request.urlopen(BASE + "/state").read().decode()
    agent.terminate(); agent.wait(); await asyncio.sleep(0.5)
    api = []
    def curl(method, path, data=None):
        req = urllib.request.Request(BASE + path, data=json.dumps(data).encode() if data is not None else (b"" if method == "POST" else None),
                                     method=method, headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(req).read().decode()
    api.append("$ curl http://127.0.0.1:8765/state\n" + json.dumps(json.loads(state), ensure_ascii=False, indent=2))
    api.append("\n$ curl -X POST http://127.0.0.1:8765/override/text -H 'Content-Type: application/json' -d '{\"text\":\"오늘 말씀\"}'\n" + curl("POST", "/override/text", {"text": "오늘 말씀"}))
    api.append("\n$ curl -X POST http://127.0.0.1:8765/override/hide -d '{}'\n" + curl("POST", "/override/hide", {}))
    api.append("\n$ curl -X POST http://127.0.0.1:8765/override/reconnect\n" + curl("POST", "/override/reconnect"))
    curl("POST", "/override/hide", {}); curl("POST", "/override/text", {"text": ""})
    pytest_out = sh(f"{sys.executable} -m pytest -v -W ignore --no-header 2>&1 | sed 's#tests/##'")
    tree = sh("git ls-files | grep -vE 'screenshots|\\.png|\\.pdf|\\.ico' | head -60")
    srv_text = "\n".join(l for l in (logdir / "server.txt").read_text().splitlines() if "aiohttp.access" not in l)[:3000]
    agent_text = (logdir / "agent.txt").read_text()[:3000]

    async with async_playwright() as pw:
        br = await pw.chromium.launch(executable_path=chrome)
        ctx = await br.new_context(viewport={"width": 1920, "height": 1080})

        # ---- 터미널 화면들 ----
        await term(ctx, "30_term_pytest.png", "$ python -m pytest -v   (자동 테스트 26개)", pytest_out, 1250, 13)
        await term(ctx, "31_term_api.png", "서버 API 호출 결과 (실제 응답)", "\n".join(api), 1100, 14)
        await term(ctx, "32_term_server_log.png", "tray-caption-server  로그 (logs/server.log 와 동일 형식)", srv_text, 1250, 13)
        await term(ctx, "33_term_agent_log.png", "tray-caption-agent  로그 (--demo 모드, logs/agent.log 와 동일 형식)", agent_text, 1250, 13)
        await term(ctx, "34_term_tree.png", "$ git ls-files   (프로젝트 파일 목록)", tree, 900, 13)
        for n in ("tray-caption-agent/config.json", "tray-caption-server/config.json"):
            await term(ctx, "35_cfg_" + n.split("/")[0].split("-")[-1] + ".png", n, (ROOT / n).read_text(), 800, 15)

        # ---- 샘플 PPT 슬라이드 + 판정 ----
        pg = await ctx.new_page()
        for i in range(5):
            await pg.set_content(slide_html(str(pptx), i))
            await pg.locator("#s").screenshot(path=str(OUT / f"40_ppt_slide{i+1}_judged.png")); print("saved ppt", i + 1)
        await pg.close()

        # ---- 서버/에이전트 연결 후 브라우저 촬영 ----
        backend = PptxBackend(str(pptx))
        ws = WsClient(f"ws://127.0.0.1:{PORT}/agent", heartbeat=1.0, max_backoff=2)
        cfg = {"font_size_ratio": 0.8, "poll_interval_sec": 0.2, "ppt_retry_sec": 1, "manual_overrides": {}}
        watcher = PptWatcher(lambda: backend, cfg, ws.send_update, lambda s, d: None)
        ws.start(); ws.wait_ready(); watcher.start()
        comp = TMP / "c.html"; compL = TMP / "l.html"; compB = TMP / "b.html"
        comp.write_text(composite(DARK), encoding="utf-8"); compL.write_text(composite(LIGHT), encoding="utf-8"); compB.write_text(composite(BLUE), encoding="utf-8")
        ov = await ctx.new_page(); await ov.goto(comp.as_uri())
        mon = await ctx.new_page(); await mon.set_viewport_size({"width": 1440, "height": 900}); await mon.goto(f"{BASE}/monitor")
        await asyncio.sleep(1)

        async def shot(page, name, wait=0.9, **kw):
            await page.bring_to_front(); await asyncio.sleep(wait)
            await page.screenshot(path=str(OUT / name), **kw); print("saved", name)
        async def over(text):  # 모니터 API 로 수동 텍스트
            curl("POST", "/override/text", {"text": text})

        for i in (4, 5):
            backend.goto(i); await shot(ov, f"50_overlay_slide{i}.png")
        backend.goto(3); await asyncio.sleep(0.8)
        # 줄 수별
        for n, txt in ((1, "주님 한 분만으로 충분합니다"), (3, "첫째 줄 가사\n둘째 줄 가사\n셋째 줄 가사"),
                       (5, "1절 가사 첫째 줄\n1절 가사 둘째 줄\n1절 가사 셋째 줄\n1절 가사 넷째 줄\n1절 가사 다섯째 줄"),
                       (9, "아주 긴 한 줄 가사가 들어와도 화면 폭에 맞춰 자동으로 줄바꿈되어 두 줄 이상으로 표시되는지 확인하는 매우 긴 문장입니다 할렐루야 아멘")):
            await over(txt); await shot(ov, f"51_overlay_{n}line.png")
        # 밝은/파란 배경
        backend.goto(2); await asyncio.sleep(0.8)
        for nm, f in (("light", compL), ("blue", compB)):
            await ov.goto(f.as_uri()); await shot(ov, f"52_overlay_bg_{nm}.png", wait=1.3)
        await ov.goto(comp.as_uri()); await asyncio.sleep(1)
        # 전환 중간 프레임
        backend.goto(1); await asyncio.sleep(1.2)
        await ov.bring_to_front()
        curl("POST", "/override/text", {"text": "다음 가사로 부드럽게 전환됩니다\n페이드 아웃 → 교체 → 페이드 인"})
        await asyncio.sleep(0.12); await ov.screenshot(path=str(OUT / "53_fade_out_mid.png")); print("saved fade out")
        await asyncio.sleep(0.42); await ov.screenshot(path=str(OUT / "54_fade_in_mid.png")); print("saved fade in")
        await shot(ov, "55_fade_done.png", wait=0.8)
        await over("")
        # 투명 배경 증명: 배경 없이 오버레이 단독을 알파로 촬영 -> 체커보드 합성
        solo = await ctx.new_page(); await solo.goto(f"{BASE}/overlay")
        backend.goto(3); await asyncio.sleep(1.2)
        await solo.screenshot(path=str(TMP / "solo.png"), omit_background=True)
        im = Image.open(TMP / "solo.png").convert("RGBA")
        chk = Image.new("RGBA", im.size, (255, 255, 255, 255))
        for y in range(0, im.size[1], 40):
            for x in range(0, im.size[0], 40):
                if (x // 40 + y // 40) % 2: chk.paste((205, 210, 218, 255), (x, y, x + 40, y + 40))
        chk.alpha_composite(im); chk.convert("RGB").save(OUT / "56_overlay_transparent_checker.png"); print("saved checker")
        # 미리보기 모드 ?bg=1
        pv = await ctx.new_page(); await pv.goto(f"{BASE}/overlay?bg=1"); await shot(pv, "57_overlay_preview_bg1.png", wait=1.2)

        # ---- 모니터: 확대 크롭/상태 ----
        await mon.bring_to_front(); await asyncio.sleep(1)
        for sel, nm in (("header", "60_monitor_crop_header.png"), (".live", "61_monitor_crop_live.png"),
                        ("main > section:nth-of-type(2)", "62_monitor_crop_packets.png"), (".ctrl", "63_monitor_crop_controls.png")):
            await mon.locator(sel).first.screenshot(path=str(OUT / nm)); print("saved", nm)
        # 모바일 폭
        mob = await br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        mp = await mob.new_page(); await mp.goto(f"{BASE}/monitor"); await asyncio.sleep(1.3)
        await mp.screenshot(path=str(OUT / "64_monitor_mobile.png"), full_page=True); print("saved mobile")
        await mob.close()
        # 수동 텍스트 입력 중/숨김/모두
        await mon.fill("#txt", "오늘의 말씀\n시편 23편 1절"); await shot(mon, "65_monitor_typing.png", wait=0.3)
        await mon.click("#btnSend"); await shot(mon, "66_monitor_override_on.png")
        await mon.click("#btnHide"); await shot(mon, "67_monitor_override_and_hidden.png")
        await mon.click("#btnHide"); await mon.fill("#txt", ""); await mon.click("#btnSend")
        backend.goto(5); await shot(mon, "68_monitor_last_slide.png")
        # 에이전트 끊기 직전/후 모니터 연속
        ws.stop(); await asyncio.sleep(2.5); await shot(mon, "69_monitor_agent_gone_2s.png", wait=0.1)
        await asyncio.sleep(4.5); await shot(mon, "70_monitor_agent_gone_7s.png", wait=0.1)
        # 에이전트 복귀
        ws2 = WsClient(f"ws://127.0.0.1:{PORT}/agent", heartbeat=1.0); ws2.start(); ws2.wait_ready()
        watcher.on_snapshot = ws2.send_update; backend.goto(2); await asyncio.sleep(0.4); backend.goto(3)
        await shot(mon, "71_monitor_agent_back.png", wait=1.3)
        ws2.stop(); watcher.stop()
        await br.close()
    srv.terminate()

asyncio.run(main())
