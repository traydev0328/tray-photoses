"""AI 재인식(Gemini) 테스트: 실제 네트워크 없이 가짜 클라이언트/가짜 HTTP 서버로 동작을 검증한다."""
import json
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SAMPLE = Path(__file__).parent / "ocr_samples" / "hymn_example.png"


def wait(cond, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


class FakeClient:
    def __init__(self, reply="내가 고추 같은 은혜를 누리며", errors=None):
        self.reply, self.errors, self.calls = reply, list(errors or []), []

    def generate(self, model, jpeg, prompt):
        from ai_recog import AiError
        self.calls.append((model, len(jpeg), prompt))
        if self.errors:
            e = self.errors.pop(0)
            if e:
                raise AiError(e, "fake")
        return self.reply


class FakeEngine:
    """고추 → 고주 로 잘못 읽고 신뢰도가 낮은(의심) 줄 하나를 돌려주는 가짜 엔진."""
    name = "fake"; loaded = True
    def __init__(self, text="내가 고주 같은 은혜를 누리며", conf=0.6):
        self.text, self.conf = text, conf
    def load(self): pass
    def recognize(self, img):
        from ocr_text import OcrLine
        return [OcrLine(self.text, 200, 400, 1500, 120, self.conf)]


def make_prep(tmp_path, client, engine=None, **cfg_over):
    from ai_recog import AiRecognizer
    from ocr_prep import OcrPrep
    cfg = {"ocr_mode": "auto", "ocr_height_ratio": 0.6, "ocr_min_conf": 0.5, "ai_enabled": True,
           "ai_api_key": "TESTKEY-1234567890", "ai_daily_cap": 5, "ai_model": "m-main",
           "ai_fallback_models": ["m-fb"], **cfg_over}
    ai = AiRecognizer(cfg, usage_path=tmp_path / "usage.json", client_factory=lambda k, t: client)
    ready = []
    ocr = OcrPrep(cfg, on_ready=lambda k, i: ready.append((k, i)), engine=engine or FakeEngine(),
                  cache_path=tmp_path / "c.json", ai=ai)
    return ocr, ai, ready, cfg


def submit(ocr, tmp_path, idx=1, name=None):
    png = tmp_path / (name or f"s{idx}.png")
    shutil.copy(SAMPLE, png)
    ocr.submit("deck", idx, str(png), f"ck{idx}", 1)


def test_flagged_slide_is_fixed_by_ai_and_marked_for_review(tmp_path):
    client = FakeClient()
    ocr, ai, ready, _ = make_prep(tmp_path, client)
    submit(ocr, tmp_path)
    assert wait(lambda: ocr.get("deck", 1) is not None)
    assert "고주" in ocr.lyrics("deck", 1) or ocr.lyrics("deck", 1)       # 먼저 로컬 결과가 즉시 나온다 (AI 를 기다리지 않음)
    assert wait(lambda: ("deck", 1) in ocr._ai_text)
    assert "고추" in ocr.lyrics("deck", 1)
    assert ocr.flags("deck", 1) == ["AI 재인식으로 고침 (확인 필요)"]
    assert client.calls[0][0] == "m-main"
    assert "고주" in client.calls[0][2]                                    # 로컬 초안이 참고로 전달됨
    assert ai.usage.used() == 1
    ocr.stop()


def test_confident_slide_is_not_sent_to_ai(tmp_path):
    client = FakeClient()
    ocr, ai, _, _ = make_prep(tmp_path, client, engine=FakeEngine("내가 고추 같은 은혜를 누리며", conf=0.99))
    submit(ocr, tmp_path)
    assert wait(lambda: ocr.get("deck", 1) is not None)
    time.sleep(0.3)
    assert client.calls == [] and ai.usage.used() == 0
    ocr.stop()


def test_ai_agreeing_with_local_clears_flags_and_keeps_local_spacing(tmp_path):
    client = FakeClient(reply="내가누려왔던모든것이")
    ocr, ai, _, _ = make_prep(tmp_path, client, engine=FakeEngine("내가 누려왔던 모든 것이", conf=0.6))
    submit(ocr, tmp_path)
    assert wait(lambda: ("deck", 1) in ocr._ai_text)
    assert ocr.lyrics("deck", 1) == "내가 누려왔던 모든 것이"            # 글자가 같으면 로컬 띄어쓰기를 유지
    assert ocr.flags("deck", 1) == []                                      # 로컬/AI 일치 → 의심 해제
    ocr.stop()


def test_cache_same_image_never_calls_twice_and_survives_restart(tmp_path):
    client = FakeClient()
    ocr, ai, _, cfg = make_prep(tmp_path, client)
    submit(ocr, tmp_path, 1)
    assert wait(lambda: ("deck", 1) in ocr._ai_text)
    submit(ocr, tmp_path, 2)                                               # 똑같은 그림의 다른 슬라이드
    assert wait(lambda: ("deck", 2) in ocr._ai_text)
    assert len(client.calls) == 1 and ai.hits == 1
    ocr.stop()                                                             # 디스크에 저장
    client2 = FakeClient(errors=["bad"] * 9)
    ocr2, ai2, _, _ = make_prep(tmp_path, client2)
    submit(ocr2, tmp_path, 3)
    assert wait(lambda: ("deck", 3) in ocr2._ai_text)
    assert client2.calls == []                                             # 재시작 후에도 호출 0회
    ocr2.stop()


def test_daily_cap_stops_calls_and_local_text_still_works(tmp_path):
    client = FakeClient()
    ocr, ai, _, _ = make_prep(tmp_path, client, ai_daily_cap=1)
    submit(ocr, tmp_path, 1)
    assert wait(lambda: ("deck", 1) in ocr._ai_text)
    # 다른 그림(바이트 달라지게)으로 두 번째
    from PIL import Image
    Image.open(SAMPLE).convert("RGB").resize((1900, 1070)).save(tmp_path / "other.png")
    ocr.submit("deck", 2, str(tmp_path / "other.png"), "ck2", 1)
    assert wait(lambda: ocr.get("deck", 2) is not None)
    time.sleep(0.3)
    assert len(client.calls) == 1 and ("deck", 2) not in ocr._ai_text
    assert ocr.lyrics("deck", 2)                                           # 로컬 결과는 그대로 나온다
    assert ai.status()["why_inactive"].startswith("오늘 호출 상한")
    ocr.stop()


def test_quota_falls_back_to_next_model_then_pauses(tmp_path):
    client = FakeClient(errors=["quota", None])
    ocr, ai, _, _ = make_prep(tmp_path, client)
    submit(ocr, tmp_path)
    assert wait(lambda: ("deck", 1) in ocr._ai_text)
    assert [c[0] for c in client.calls] == ["m-main", "m-fb"]
    ocr.stop()
    client = FakeClient(errors=["quota", "busy"])
    ocr, ai, _, _ = make_prep(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path, client)
    submit(ocr, tmp_path, 7)
    assert wait(lambda: ai.status()["why_inactive"] != "")
    assert ("deck", 7) not in ocr._ai_text and ocr.lyrics("deck", 7)       # 모두 실패해도 로컬로 계속
    ocr.stop()


def test_bad_key_blocks_ai_without_crashing(tmp_path):
    client = FakeClient(errors=["auth"])
    ocr, ai, _, _ = make_prep(tmp_path, client)
    submit(ocr, tmp_path)
    assert wait(lambda: not ai.available() and ai.last_error)
    assert "키" in ai.status()["why_inactive"]
    assert ocr.lyrics("deck", 1)
    ai.reset_block()                                                       # 설정을 다시 저장하면 재시도 가능
    assert ai.available()
    ocr.stop()


def test_hallucinated_answer_is_rejected(tmp_path):
    client = FakeClient(reply="The quick brown fox jumps over the lazy dog")
    ocr, ai, _, _ = make_prep(tmp_path, client)
    submit(ocr, tmp_path)
    assert wait(lambda: ai.rejected == 1)
    assert ("deck", 1) not in ocr._ai_text
    ocr.stop()


def test_disabled_or_no_key_makes_no_calls(tmp_path, monkeypatch):
    monkeypatch.delenv("TRAY_GEMINI_KEY", raising=False)
    for over in ({"ai_enabled": False}, {"ai_api_key": ""}):
        client = FakeClient()
        sub = tmp_path / str(len(over)) / str(list(over)[0])
        sub.mkdir(parents=True)
        ocr, ai, _, _ = make_prep(sub, client, **over)
        submit(ocr, sub)
        assert wait(lambda: ocr.get("deck", 1) is not None)
        time.sleep(0.2)
        assert client.calls == [] and not ai.available()
        ocr.stop()


def test_key_resolution_order_and_masking(tmp_path, monkeypatch):
    from ai_recog import mask, resolve_key
    monkeypatch.delenv("TRAY_GEMINI_KEY", raising=False)
    (tmp_path / "ai_default.key").write_text("BUNDLED-KEY-000000\n")
    assert resolve_key({}, [tmp_path]) == ("BUNDLED-KEY-000000", "설치 파일")
    (tmp_path / "gemini_key.txt").write_text("FILE-KEY-1111111\n")
    assert resolve_key({}, [tmp_path]) == ("FILE-KEY-1111111", "gemini_key.txt")
    monkeypatch.setenv("TRAY_GEMINI_KEY", "ENV-KEY-22222222")
    assert resolve_key({}, [tmp_path]) == ("ENV-KEY-22222222", "환경변수")
    assert resolve_key({"ai_api_key": "UI-KEY-33333333"}, [tmp_path]) == ("UI-KEY-33333333", "설정")
    assert "ENV-KEY-22222222" not in mask("ENV-KEY-22222222")


def test_status_and_logs_never_contain_key(tmp_path, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    client = FakeClient(errors=["bad"])
    ocr, ai, _, _ = make_prep(tmp_path, client)
    submit(ocr, tmp_path)
    assert wait(lambda: ai.last_error)
    assert "TESTKEY-1234567890" not in json.dumps(ai.status()) and "TESTKEY-1234567890" not in caplog.text
    ocr.stop()


def test_config_validation_and_key_masked_in_api():
    from agent_settings import DEFAULTS, validate_config
    cur = dict(DEFAULTS)
    new, errs = validate_config({"ai_model": "gemini-3.5-flash-lite", "ai_daily_cap": 200, "ai_api_key": "AQ.abc"}, cur)
    assert not errs and new["ai_daily_cap"] == 200
    for bad in ({"ai_model": "x y"}, {"ai_daily_cap": -1}, {"ai_daily_cap": True}, {"ai_api_key": "a b"}, {"ai_enabled": "yes"}):
        assert validate_config(bad, cur)[1], bad


class _G(BaseHTTPRequestHandler):
    seen = []
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers["Content-Length"]); body = json.loads(self.rfile.read(n))
        _G.seen.append((self.path, self.headers.get("x-goog-api-key"), body))
        code, out = (429, {"error": {"message": "quota"}}) if "limited" in self.path else (
            200, {"candidates": [{"content": {"parts": [{"text": "```\n하나님의  사랑\n```"}]}}]})
        b = json.dumps(out).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


def test_real_http_client_against_local_fake_server():
    from ai_recog import AiError, GeminiClient, clean, prep_jpeg
    srv = HTTPServer(("127.0.0.1", 0), _G)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = GeminiClient("SECRET", 3, "127.0.0.1", srv.server_address[1], tls=False)
    jpeg = prep_jpeg(SAMPLE.read_bytes())
    assert len(jpeg) < 400_000
    for _ in range(3):                                                     # keep-alive 로 연결 재사용
        assert clean(c.generate("m1", jpeg, "p")) == "하나님의 사랑"
    path, key, body = _G.seen[0]
    assert path == "/v1beta/models/m1:generateContent" and key == "SECRET"
    assert body["contents"][0]["parts"][1]["inline_data"]["mime_type"] == "image/jpeg"
    assert body["generationConfig"]["temperature"] == 0 and "thinkingConfig" not in body["generationConfig"]
    with pytest.raises(AiError) as e:
        c.generate("limited", jpeg, "p")
    assert e.value.kind == "quota"
    srv.shutdown()
