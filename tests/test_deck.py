"""컨트롤 덱 + 2단 검수: 자막 끄기/고정, 슬라이드 명령 전달, 검수 보류(strict)/승인/수정(기억), 덱 페이지."""
import asyncio
import json

import aiohttp

from test_gui_server import start
from review import ReviewStore, text_hash
from ocr_text import review_flags


def test_text_hash_ignores_spaces():
    assert text_hash("내가 하나님의\n자녀로") == text_hash("내가하나님의 자녀로")


def test_review_flags_rules():
    assert review_flags([("내가 하나님의 자녀로 살며", 0.99), ("오늘 찬양하고 예배하는 삶", 0.98)]) == []
    f = review_flags([("내가 하나님의 자녀로", 0.7)])
    assert any("신뢰도" in x for x in f)
    assert "이상한 글자" in review_flags([("내가 $%^ 하나님의", 0.99)])
    assert "너무 짧음" in review_flags([("하나", 0.99)])
    assert review_flags([]) == ["가사 없음"]


def test_store_persists(tmp_path):
    s = ReviewStore(tmp_path / "r.json")
    s.approve("aaa"); s.correct("bbb", "수정본")
    s2 = ReviewStore(tmp_path / "r.json")
    assert "aaa" in s2.approved and s2.corrections["bbb"] == "수정본" and "bbb" in s2.approved
    assert s2.judge("x", ["f"], "strict")["held"] is True
    s2.forget("bbb"); assert "bbb" not in s2.corrections


async def _agent(port):
    s = aiohttp.ClientSession()
    ws = await s.ws_connect(f"http://127.0.0.1:{port}/agent")
    return s, ws


async def _lite(port):
    s = aiohttp.ClientSession()
    ws = await s.ws_connect(f"http://127.0.0.1:{port}/client?lite=1")
    await ws.receive(timeout=2); await ws.receive(timeout=2)       # style, state
    return s, ws


async def test_ctl_hide_freeze_and_agent_commands(tmp_path):
    runner, app, port = await start(tmp_path, {"allow_remote_override": True})
    base = f"http://127.0.0.1:{port}"
    try:
        sa, agent = await _agent(port)
        async with aiohttp.ClientSession() as http:
            await agent.send_json({"type": "slide_update", "current": "첫째 줄", "next": "", "prev": "", "slide_index": 1})
            await asyncio.sleep(0.1)
            r = await (await http.post(base + "/api/ctl", json={"action": "toggle_hide"})).json()
            assert r["hidden"] is True
            await http.post(base + "/api/ctl", json={"action": "show"})
            r = await (await http.post(base + "/api/ctl", json={"action": "freeze"})).json()
            assert r["frozen"] is True
            await agent.send_json({"type": "slide_update", "current": "둘째 줄", "next": "", "prev": "", "slide_index": 2})
            await asyncio.sleep(0.1)
            st = await (await http.get(base + "/state")).json()
            assert st["current"] == "첫째 줄" and st["agent_current"] == "둘째 줄"      # 고정: 화면은 그대로
            await http.post(base + "/api/ctl", json={"action": "unfreeze"})
            st = await (await http.get(base + "/state")).json()
            assert st["current"] == "둘째 줄"
            await http.post(base + "/api/ctl", json={"action": "next"})
            m = await agent.receive_json(timeout=2)
            assert m == {"type": "cmd", "cmd": "next"}
            assert (await http.post(base + "/api/ctl", json={"action": "nope"})).status == 400
        await agent.close(); await sa.close()
        async with aiohttp.ClientSession() as http:      # 에이전트가 없으면 실패를 알려준다
            r = await (await http.post(base + "/api/ctl", json={"action": "next"})).json()
            assert r["ok"] is False
    finally:
        await runner.cleanup()


async def test_strict_review_holds_until_approved_then_remembers(tmp_path):
    runner, app, port = await start(tmp_path, {"review_mode": "strict", "allow_remote_override": True})
    base = f"http://127.0.0.1:{port}"
    try:
        sa, agent = await _agent(port)
        sl, lite = await _lite(port)
        async with aiohttp.ClientSession() as http:
            upd = {"type": "slide_update", "current": "내가 하나님의 자녀로", "next": "", "prev": "", "slide_index": 3,
                   "review": {"flags": ["신뢰도 낮음 70%"]}}
            await agent.send_json(upd)
            await asyncio.sleep(0.15)                                     # 엄격 모드: 승인 전에는 오버레이로 아무것도 안 간다
            st = await (await http.get(base + "/state")).json()
            assert st["review"]["status"] == "flag" and st["review"]["held"] is True
            assert (await http.post(base + "/api/ctl", json={"action": "approve"})).status == 200
            m = json.loads((await lite.receive(timeout=2)).data)
            assert m["current"] == "내가 하나님의 자녀로"                 # 승인하면 송출
            # 같은 가사가 다시 오면(공백 달라도) 다시 묻지 않는다
            await agent.send_json(dict(upd, current="내가 하나님의 자녀로 ".replace(" ", "  "), slide_index=9))
            await asyncio.sleep(0.15)
            st = await (await http.get(base + "/state")).json()
            assert st["review"]["status"] == "approved" and st["current"].startswith("내가")
            # 수정: 원문 해시 -> 수정본이 송출되고, 다음에도 자동 적용
            await agent.send_json(dict(upd, current="오늘 찬얌하고 예배하는 삶", slide_index=4))
            await asyncio.sleep(0.1)
            h = (await (await http.get(base + "/state")).json())["review"]["hash"]
            r = await http.post(base + "/api/review/correct", json={"hash": h, "text": "오늘 찬양하고 예배하는 삶"})
            assert r.status == 200
            st = await (await http.get(base + "/state")).json()
            assert st["current"] == "오늘 찬양하고 예배하는 삶" and st["review"]["status"] == "corrected"
            await agent.send_json(dict(upd, current="오늘 찬얌하고 예배하는 삶", slide_index=11))
            await asyncio.sleep(0.1)
            st = await (await http.get(base + "/state")).json()
            assert st["current"] == "오늘 찬양하고 예배하는 삶"
            # 되돌리기
            await http.post(base + "/api/review/undo", json={"hash": h})
            st = await (await http.get(base + "/state")).json()
            assert st["review"]["status"] == "flag"
        await sl.close(); await agent.close(); await sa.close()
    finally:
        await runner.cleanup()


async def test_warn_mode_shows_text_and_deck_list(tmp_path):
    runner, app, port = await start(tmp_path, {"review_mode": "warn", "allow_remote_override": True})
    base = f"http://127.0.0.1:{port}"
    try:
        sa, agent = await _agent(port)
        async with aiohttp.ClientSession() as http:
            await agent.send_json({"type": "deck", "name": "테스트", "slides": ["가나다라마", "바사아자차카", "타파하하하"],
                                   "flags": [[], ["신뢰도 낮음 60%"], []]})
            await asyncio.sleep(0.1)
            rv = await (await http.get(base + "/api/review")).json()
            assert [s["status"] for s in rv["slides"]] == ["ok", "flag", "ok"] and rv["deck"] == "테스트"
            await agent.send_json({"type": "slide_update", "current": "바사아자차카", "next": "", "prev": "", "slide_index": 2,
                                   "review": {"flags": ["신뢰도 낮음 60%"]}})
            await asyncio.sleep(0.1)
            st = await (await http.get(base + "/state")).json()
            assert st["current"] == "바사아자차카" and st["review"]["held"] is False   # 경고만: 송출은 됨
            r = await (await http.post(base + "/api/review/approve", json={"all_flagged": True})).json()
            assert r["approved"] == 1
            rv = await (await http.get(base + "/api/review")).json()
            assert rv["slides"][1]["status"] == "approved"
            page = await http.get(base + "/deck")
            assert page.status == 200 and "컨트롤 덱" in await page.text()
        await agent.close(); await sa.close()
    finally:
        await runner.cleanup()


async def test_ctl_blocked_from_other_origin_and_remote(tmp_path):
    runner, app, port = await start(tmp_path)          # allow_remote_override False: 로컬만, 같은 출처만
    try:
        async with aiohttp.ClientSession() as http:
            r = await http.post(f"http://127.0.0.1:{port}/api/ctl", json={"action": "hide"}, headers={"Origin": "http://evil.example"})
            assert r.status == 403
    finally:
        await runner.cleanup()
