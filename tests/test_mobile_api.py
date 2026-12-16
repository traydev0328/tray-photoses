"""모바일 리모컨 서버 기능: QR 생성/페어링 토큰/상세 상태/AI 대시보드.

- QR 은 외부 패키지 없이 생성 — 여기서는 OpenCV 로 실제로 다시 읽어(디코드) 검증한다.
- 페어링 토큰은 localhost 가 아닌 요청에만 요구되고(원격 조작 허용이 꺼진 기본값), 회전하면 옛 토큰은 죽는다.
"""
import asyncio
import json

import aiohttp
import pytest

import main as server_main
import mobile_api
import qr_encode
from test_gui_server import start


# ---------------- 순수 로직: QR ----------------
def _decode(png: bytes):
    """만든 QR 을 실제 디코더로 다시 읽는다 (zxing-cpp 있으면 그것, 없으면 OpenCV)."""
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
    try:
        import zxingcpp
        found = zxingcpp.read_barcodes(img)
        return found[0].text if found else ""
    except ImportError:
        return cv2.QRCodeDetector().detectAndDecode(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR))[0]


def test_qr_roundtrip_ascii_payloads():
    for text in ("traycaption://pair?h=192.168.0.5&p=8765&t=3f9c1a7b2e5d4086",
                 "http://192.168.219.101:8765",
                 "traycaption://pair?h=10.0.0.7&p=8765&t=" + "a" * 40):
        m = qr_encode.encode(text, "M")
        assert len(m) % 4 == 1 and len(m) >= 21
        assert all(len(row) == len(m) for row in m)
        assert _decode(qr_encode.to_png(m, scale=8)) == text


def test_qr_long_payload_needs_bigger_version():
    small = qr_encode.encode("x" * 20)
    big = qr_encode.encode("x" * 400)
    assert len(big) > len(small)
    assert _decode(qr_encode.to_png(big, scale=6)) == "x" * 400


def test_qr_rejects_empty_and_overflow():
    with pytest.raises(qr_encode.QrError):
        qr_encode.encode("")
    with pytest.raises(qr_encode.QrError):
        qr_encode.encode("x" * 4000)


def test_qr_svg_and_png_headers():
    m = qr_encode.encode("traycaption://pair?h=1.2.3.4&p=8765&t=zz")
    svg = qr_encode.to_svg(m)
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")
    assert qr_encode.to_png(m, scale=4).startswith(b"\x89PNG\r\n\x1a\n")


# ---------------- 순수 로직: 페어링 ----------------
def test_pair_store_persist_rotate_and_register(tmp_path):
    st = mobile_api.PairStore(tmp_path / "pair.json")
    tok = st.token
    assert len(tok) == 16
    st.register("갤럭시 S23", "SM-S918N")
    st.register("갤럭시 S23", "SM-S918N")           # 같은 기기는 한 줄로 합쳐진다
    assert len(st.devices) == 1 and st.devices[0]["count"] == 2
    reloaded = mobile_api.PairStore(tmp_path / "pair.json")
    assert reloaded.token == tok and reloaded.devices[0]["name"] == "갤럭시 S23"
    new = st.rotate()
    assert new != tok and st.check(new) and not st.check(tok) and st.devices == []
    assert (tmp_path / "pair.json").exists()


def test_ai_bridge_merges_only_safe_fields(tmp_path):
    b = _bare_bridge()                                                # hub 불필요한 부분만
    b.update_ai({"provider": "hari", "provider_label": "HARI 무료 체인", "model": "free-chain",
                 "calls_today": 12, "cache_hits": 30, "cache_size": 40, "last_ms": 480,
                 "api_key": "SECRET", "models": ["free-chain"]})
    ai = b.ai_status()
    assert ai["reported"] is True and ai["calls_today"] == 12 and ai["hit_rate"] == 75.0
    assert "SECRET" not in json.dumps(ai)                             # 키는 저장·노출하지 않는다
    b.add_log("겸손히 내 마음 드림니다", "겸손히 내 마음 드립니다", "hari", "free-chain", 512)
    b.add_log("같은 글", "같은 글", "hari", "free-chain", 3)
    logs = b.ai_status()["log"]
    assert logs[0]["changed"] is False and logs[1]["changed"] is True and logs[1]["ms"] == 512


def _bare_bridge():
    b = mobile_api.MobileBridge.__new__(mobile_api.MobileBridge)
    b.ai = dict(mobile_api.AI_DEFAULT)
    b.logs = __import__("collections").deque(maxlen=5)
    b.stats = {"ai_reports": 0, "ai_logs": 0, "log_dropped": 0}
    return b


def test_ai_hit_rate_accepts_ratio_or_percent():
    b = _bare_bridge()
    b.ai = dict(mobile_api.AI_DEFAULT, cache_hits=None, cache_size=None, hit_rate=0.42)
    assert b.ai_status()["hit_rate"] == 42.0
    b.ai = dict(mobile_api.AI_DEFAULT, cache_hits=None, cache_size=None, hit_rate=42.0)
    assert b.ai_status()["hit_rate"] == 42.0


# ---------------- HTTP ----------------
@pytest.fixture()
async def srv(tmp_path, monkeypatch):
    monkeypatch.setenv("TRAY_CAPTION_PAIR_PATH", str(tmp_path / "pair.json"))
    runner, app, port = await start(tmp_path)
    try:
        yield app, f"http://127.0.0.1:{port}", port
    finally:
        await runner.cleanup()


async def test_qr_info_and_images_local(srv):
    app, base, _ = srv
    async with aiohttp.ClientSession() as http:
        d = await (await http.get(base + "/api/qr")).json()
        assert d["pair_uri"].startswith("traycaption://pair?h=")
        assert d["pair_token"] == app["mobile"].pair_token() and d["pair_token_hint"].startswith("…")
        assert f"t={d['pair_token']}" in d["pair_uri"] and f"p={d['port']}" in d["pair_uri"]
        png = await http.get(base + "/api/qr.png")
        assert png.status == 200 and png.headers["Content-Type"] == "image/png"
        assert (await png.read()).startswith(b"\x89PNG")
        svg = await http.get(base + "/api/qr.svg")
        assert svg.status == 200 and (await svg.text()).startswith("<svg")
        page = await http.get(base + "/remote")
        assert page.status == 200 and "모바일 리모컨" in await page.text()


async def test_qr_hidden_from_remote_but_token_controls(srv, monkeypatch):
    app, base, pid = srv
    monkeypatch.setattr(server_main, "is_local", lambda request: False)   # 이제 '외부 폰'으로 취급
    tok = app["mobile"].pair_token()
    async with aiohttp.ClientSession() as http:
        assert (await http.get(base + "/api/qr")).status == 403           # QR·토큰은 PC 화면에서만
        assert (await http.post(base + "/api/ctl", json={"action": "toggle_hide"})).status == 403
        r = await http.post(base + "/api/ctl", json={"action": "toggle_hide"},
                            headers={mobile_api.PAIR_HEADER: tok})
        assert r.status == 200 and (await r.json())["hidden"] is True
        bad = await http.post(base + "/api/ctl", json={"action": "show"}, headers={mobile_api.PAIR_HEADER: "nope"})
        assert bad.status == 403
        chk = await (await http.post(base + "/api/pair/check", headers={mobile_api.PAIR_HEADER: tok})).json()
        assert chk["ok"] is True and chk["version"]
        assert (await http.post(base + "/api/pair/check")).status == 401


async def test_rotate_kills_old_token(srv, monkeypatch):
    app, base, _ = srv
    old = app["mobile"].pair_token()
    async with aiohttp.ClientSession() as http:
        d = await (await http.post(base + "/api/pair/rotate")).json()
        new = d["pair_token"]
        assert new != old
    monkeypatch.setattr(server_main, "is_local", lambda request: False)
    async with aiohttp.ClientSession() as http:
        assert (await http.post(base + "/api/ctl", json={"action": "hide"},
                                headers={mobile_api.PAIR_HEADER: old})).status == 403
        assert (await http.post(base + "/api/ctl", json={"action": "hide"},
                                headers={mobile_api.PAIR_HEADER: new})).status == 200


async def test_register_and_state(srv):
    app, base, port = srv
    tok = app["mobile"].pair_token()
    async with aiohttp.ClientSession() as http:
        d = await (await http.post(base + "/api/pair/register", json={"name": "갤럭시 S23", "model": "SM-S918N"},
                                   headers={mobile_api.PAIR_HEADER: tok})).json()
        assert d["device"]["name"] == "갤럭시 S23"
        ws = await http.ws_connect(f"http://127.0.0.1:{port}/agent")
        await ws.send_json({"type": "slide_update", "current": "내가 하나님의 자녀로", "prev": "", "next": "다음 줄",
                            "slide_index": 3, "review": {"flags": []}})
        await asyncio.sleep(0.15)
        s = await (await http.get(base + "/api/mobile/state")).json()
        assert s["caption"]["current"] == "내가 하나님의 자녀로" and s["caption"]["slide_index"] == 3
        assert s["agent"]["connected"] is True and s["review"]["status"] == "ok"
        assert s["ai"]["reported"] is False and "ai_status" in s["ai"]["hint"]   # 아직 보고 없음 = 정직 표시
        await ws.close()


async def test_ai_status_from_agent_and_human_correction_log(srv):
    app, base, port = srv
    tok = app["mobile"].pair_token()
    async with aiohttp.ClientSession() as http:
        ws = await http.ws_connect(f"http://127.0.0.1:{port}/agent")
        await ws.send_json({"type": "deck", "name": "주일 3부.pptx",
                            "slides": ["겸손히 내 마음 드림니다", "주님 앞에 나아갑니다"],
                            "flags": [["의심"], []]})
        await ws.send_json({"type": "ai_status", "provider": "hari", "provider_label": "HARI 무료 체인",
                            "model": "free-chain", "calls_today": 31, "cache_hits": 12, "cache_size": 40,
                            "last_ms": 610, "enabled": True})
        await ws.send_json({"type": "slide_update", "current": "겸손히 내 마음 드립니다", "prev": "", "next": "",
                            "slide_index": 1, "raw": "겸손히 내 마음 드림니다",
                            "ai": {"provider": "hari", "model": "free-chain", "ms": 620},
                            "review": {"flags": ["의심"]}})
        await asyncio.sleep(0.2)
        ai = await (await http.get(base + "/api/ai")).json()
        assert ai["reported"] is True and ai["provider_label"] == "HARI 무료 체인"
        assert ai["calls_today"] == 31 and ai["last_ms"] == 610
        assert any(x["original"] == "겸손히 내 마음 드림니다" and x["changed"] for x in ai["log"])
        # 사람이 고친 것도 같은 로그에 남는다
        rows = await (await http.get(base + "/api/mobile/review?filter=flag")).json()
        h = rows["items"][0]["hash"]
        r = await http.post(base + "/api/review/correct", json={"hash": h, "text": "겸손히 내 마음 드립니다"},
                            headers={mobile_api.PAIR_HEADER: tok})
        assert r.status == 200
        ai2 = await (await http.get(base + "/api/ai")).json()
        assert any(x["source"] == "human" and x["corrected"] == "겸손히 내 마음 드립니다" for x in ai2["log"])
        await ws.close()


async def test_ai_report_endpoint_requires_token(srv, monkeypatch):
    app, base, _ = srv
    tok = app["mobile"].pair_token()
    monkeypatch.setattr(server_main, "is_local", lambda request: False)
    async with aiohttp.ClientSession() as http:
        assert (await http.post(base + "/api/ai/report", json={"provider": "groq"})).status == 401
        r = await http.post(base + "/api/ai/report",
                            json={"provider": "groq", "model": "llama-3.1-8b-instant", "calls_today": 5},
                            headers={mobile_api.PAIR_HEADER: tok})
        assert r.status == 200
        ai = await (await http.get(base + "/api/ai")).json()
        assert ai["provider"] == "groq" and ai["calls_today"] == 5


async def test_review_paging_and_filter(srv):
    app, base, port = srv
    async with aiohttp.ClientSession() as http:
        ws = await http.ws_connect(f"http://127.0.0.1:{port}/agent")
        slides = [f"{i}번째 가사 줄입니다" for i in range(1, 31)]
        flags = [(["신뢰도 낮음"] if i % 3 == 0 else []) for i in range(1, 31)]
        await ws.send_json({"type": "deck", "name": "t.pptx", "slides": slides, "flags": flags})
        await asyncio.sleep(0.15)
        allrows = await (await http.get(base + "/api/mobile/review?limit=10")).json()
        assert allrows["total"] == 30 and len(allrows["items"]) == 10
        page3 = await (await http.get(base + "/api/mobile/review?offset=20&limit=10")).json()
        assert page3["items"][0]["index"] == 21
        only = await (await http.get(base + "/api/mobile/review?filter=flag")).json()
        assert only["total"] == 10 and all(x["status"] == "flag" for x in only["items"])
        await ws.close()
