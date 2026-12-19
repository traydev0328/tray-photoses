"""AI 한국어 교정기(v1.3) 테스트 — 실제 네트워크 없이 가짜 클라이언트와 127.0.0.1 가짜 HTTP 서버로 검증한다.

확인하는 것
- 정상 교정: AI 결과가 캐시에 담기고, 방송 경로는 기다리지 않고 로컬 결과를 먼저 돌려준다
- 캐시: 같은 글자(띄어쓰기만 다름)는 두 번째부터 호출 0회, TTL 이 지나면 다시 호출, LRU 상한
- 자동 백업: 키 없음·꺼짐·타임아웃·429·401·과부하·쓰레기 응답에서 로컬 교정기(korean_corrector) 결과
- 이상 응답 방어: 길이 급변·줄 수 변화·번역·설명문·코드블록은 폐기
- 프로바이더: Groq/OpenAI 호환 요청 본문·헤더, Gemini generateContent 경로·헤더, 응답 해석
- 키 결정 순서(설정 > 환경변수 > 파일)와 마스킹(키 비노출)
- OcrPrep 연결: 최종 가사에 교정이 걸리고, AI 결과가 도착하면 그 슬라이드를 다시 읽는다
"""
from __future__ import annotations

import json
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import ai_corrector as ac

SAMPLE = Path(__file__).parent / "ocr_samples" / "hymn_example.png"


def wait(cond, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


class FakeClient:
    """프로바이더 대신 답을 돌려주는 가짜 클라이언트 (호출 기록을 남긴다)."""

    def __init__(self, reply="겸손히 내 마음 드립니다", errors=None, delay=0.0):
        self.reply, self.delay = reply, delay
        self.errors = list(errors or [])
        self.calls: list[tuple[str, str]] = []

    def correct(self, model, text):
        self.calls.append((model, text))
        if self.delay:
            time.sleep(self.delay)
        if self.errors:
            e = self.errors.pop(0)
            if e:
                raise ac.CorrectorError(e, "fake")
        return self.reply

    def close(self):
        pass


def make_corr(tmp_path, client=None, done=None, **over):
    cfg = {"ai_correct_enabled": True, "ai_correct_api_key": "TESTKEY-1234567890",
           "ai_correct_provider": "groq", "ai_correct_model": "m-main",
           "ai_correct_fallback_models": [], "ai_correct_daily_cap": 100, **over}
    client = client or FakeClient()
    corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json",
                          client_factory=lambda prov, key: client, on_done=done)
    return corr, client, cfg


# ------------------------------------------------------------------ 정상 교정
def test_correct_returns_local_immediately_then_ai_from_cache(tmp_path):
    corr, client, _ = make_corr(tmp_path)
    src = "겸손히내마음드림니다"
    first = corr.correct(src)
    assert first == "겸손히 내 마음 드립니다" or first == ac.local_correct(src)   # 기다리지 않는다
    assert wait(lambda: corr.status()["corrected"] == 1)
    assert client.calls and client.calls[0][1] == src
    got = corr.correct(src)                                        # 두 번째는 캐시에서 즉시
    assert got == "겸손히 내 마음 드립니다"
    assert corr.status()["cache_hits"] >= 1
    assert len(client.calls) == 1                                   # 호출은 한 번뿐
    corr.stop()


def test_same_lyrics_with_different_spacing_shares_one_call(tmp_path):
    corr, client, _ = make_corr(tmp_path)
    corr.correct("겸손히내마음드림니다")
    assert wait(lambda: corr.status()["corrected"] == 1)
    corr.correct("겸손히  내 마음  드림니다")                        # 띄어쓰기만 다른 같은 가사
    assert wait(lambda: corr.status()["cache_hits"] >= 1)
    assert len(client.calls) == 1
    corr.stop()


def test_cache_hit_is_sub_millisecond(tmp_path):
    corr, client, _ = make_corr(tmp_path)
    corr.correct("겸손히내마음드림니다")
    assert wait(lambda: corr.status()["corrected"] == 1)
    t0 = time.perf_counter()
    for _ in range(200):
        corr.correct("겸손히내마음드림니다")
    per_ms = (time.perf_counter() - t0) / 200 * 1000
    assert per_ms < 2.0, f"{per_ms:.2f}ms"
    assert len(client.calls) == 1
    corr.stop()


def test_on_done_is_called_when_result_arrives(tmp_path):
    tags = []
    corr, _client, _ = make_corr(tmp_path, done=tags.append)
    corr.correct("겸손히내마음드림니다", tag=("deck", 3))
    assert wait(lambda: tags == [("deck", 3)])
    corr.stop()


# ---------------------------------------------------------------------- 캐시
def test_cache_ttl_expiry_calls_again(tmp_path):
    corr, client, _ = make_corr(tmp_path)
    src = "겸손히내마음드림니다"
    corr.correct(src)
    assert wait(lambda: corr.status()["corrected"] == 1)
    key = corr._cache_key(src)
    corr._cache[key] = (corr._cache[key][0], time.time() - corr.ttl - 5)      # 오래된 캐시로 바꿔 둔다
    corr.correct(src)
    assert wait(lambda: len(client.calls) == 2)
    assert wait(lambda: corr.status()["corrected"] == 2)
    corr.stop()


def test_cache_is_lru_bounded(tmp_path):
    corr, client, _ = make_corr(tmp_path, ai_correct_cache_size=16)
    for i in range(24):
        corr.correct(f"가사 테스트 줄 {i} 입니다")
    assert wait(lambda: corr.status()["cache_size"] <= 16)
    corr.stop()


def test_failure_is_remembered_briefly(tmp_path):
    corr, client, _ = make_corr(tmp_path, client=FakeClient(errors=["bad"]))
    corr.correct("겸손히내마음드림니다")
    assert wait(lambda: corr.pending() == 0 and client.calls)
    n = len(client.calls)
    for _ in range(5):
        corr.correct("겸손히내마음드림니다", tag=("d", 1))
    time.sleep(0.3)
    assert len(client.calls) == n          # 실패한 글자는 곧바로 다시 부르지 않는다 (방송 중 폭주 방지)
    corr.stop()


# -------------------------------------------------------------- 자동 백업
def test_disabled_means_no_calls_and_local_result(tmp_path):
    corr, client, _ = make_corr(tmp_path, ai_correct_enabled=False)
    assert corr.correct("겸손히내마음드림니다") == "겸손히 내 마음 드립니다"
    time.sleep(0.2)
    assert client.calls == [] and not corr.available()
    assert corr.status()["why_inactive"] == "꺼짐"
    corr.stop()


def test_no_key_means_no_calls_and_local_result(tmp_path, monkeypatch):
    for env in ("TRAY_GROQ_KEY", "GROQ_API_KEY", "TRAY_GEMINI_KEY", "GEMINI_API_KEY",
                "TRAY_OPENAI_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    corr, client, _ = make_corr(tmp_path, ai_correct_api_key="")
    assert corr.correct("겸손히내마음드림니다") == "겸손히 내 마음 드립니다"
    time.sleep(0.2)
    assert client.calls == []
    assert corr.status()["why_inactive"] == "API 키 없음"
    corr.stop()


def test_network_error_falls_back_to_local(tmp_path):
    corr, client, _ = make_corr(tmp_path, client=FakeClient(errors=["net"]))
    out = corr.correct_blocking("겸손히내마음드림니다", wait=2.0)
    assert out == "겸손히 내 마음 드립니다"
    assert client.calls and corr.status()["corrected"] == 0
    corr.stop()


def test_quota_switches_model_then_falls_back(tmp_path):
    corr, client, _ = make_corr(tmp_path, client=FakeClient(errors=["quota", None]),
                                ai_correct_fallback_models=["m-fb"])
    out = corr.correct_blocking("겸손히내마음드림니다", wait=2.0)
    assert [c[0] for c in client.calls] == ["m-main", "m-fb"]
    assert out == "겸손히 내 마음 드립니다"
    corr.stop()


def test_all_models_quota_blocks_and_local_keeps_working(tmp_path):
    corr, client, _ = make_corr(tmp_path, client=FakeClient(errors=["quota", "quota"]),
                                ai_correct_fallback_models=["m-fb"])
    out = corr.correct_blocking("겸손히내마음드림니다", wait=2.0)
    assert out == "겸손히 내 마음 드립니다"
    assert "한도" in corr.status()["why_inactive"] or "과부하" in corr.status()["why_inactive"]
    assert corr.correct("다른 가사 줄입니다")                  # 방송은 계속된다
    corr.stop()


def test_auth_error_blocks_until_key_changes(tmp_path):
    corr, client, _ = make_corr(tmp_path, client=FakeClient(errors=["auth"]))
    corr.correct("겸손히내마음드림니다")
    assert wait(lambda: not corr.available() and corr.last_error)
    assert "키" in corr.status()["why_inactive"]
    corr.reset_block()                                        # 설정에서 키를 고치면 즉시 다시 시도
    assert corr.available()
    corr.stop()


def test_daily_cap_stops_calls(tmp_path):
    corr, client, _ = make_corr(tmp_path, ai_correct_daily_cap=1)
    corr.correct("겸손히내마음드림니다")
    assert wait(lambda: corr.status()["corrected"] == 1)
    for i in range(3):
        corr.correct(f"다른 가사 줄 {i} 입니다")
    time.sleep(0.3)
    assert len(client.calls) == 1
    assert corr.status()["why_inactive"].startswith("오늘 호출 상한")
    corr.stop()


# ---------------------------------------------------------- 이상 응답 방어
def test_hallucinated_english_answer_is_rejected(tmp_path):
    corr, _client, _ = make_corr(tmp_path, client=FakeClient(reply="The quick brown fox jumps"))
    out = corr.correct_blocking("겸손히내마음드림니다", wait=2.0)
    assert out == "겸손히 내 마음 드립니다"
    assert corr.status()["rejected"] == 1 and corr.status()["corrected"] == 0
    corr.stop()


def test_answer_with_added_or_removed_words_is_rejected(tmp_path):
    long_reply = "겸손히 내 마음 드립니다 그리고 주님께서 나를 사랑하시고 인도하시며 지켜 주십니다 정말 감사합니다"
    corr, _client, _ = make_corr(tmp_path, client=FakeClient(reply=long_reply))
    assert corr.correct_blocking("겸손히내마음드림니다", wait=2.0) == "겸손히 내 마음 드립니다"
    assert corr.status()["rejected"] == 1
    corr.stop()


def test_explanation_output_is_rejected(tmp_path):
    reply = "교정된 가사: 겸손히 내 마음 드립니다\n\n설명: 띄어쓰기를 고쳤습니다."
    corr, _client, _ = make_corr(tmp_path, client=FakeClient(reply=reply))
    assert corr.correct_blocking("겸손히내마음드림니다", wait=2.0) == "겸손히 내 마음 드립니다"
    assert corr.status()["rejected"] == 1
    corr.stop()


def test_sanitize_strips_fences_labels_and_quotes():
    assert ac.sanitize("```\n겸손히 내 마음 드립니다\n```") == "겸손히 내 마음 드립니다"
    assert ac.sanitize('"겸손히 내 마음 드립니다"') == "겸손히 내 마음 드립니다"
    assert ac.sanitize("교정:\n겸손히 내 마음 드립니다") == "겸손히 내 마음 드립니다"
    assert ac.sanitize("  두   칸   공백  ") == "두 칸 공백"
    assert ac.sanitize("") == ""


def test_plausible_accepts_spacing_only_correction():
    src = "내가누려왔던모든것들이\n내가지나왔던모든시간이"
    ai = "내가 누려왔던 모든 것들이\n내가 지나왔던 모든 시간이"
    assert ac.plausible(ai, src)


def test_plausible_rejects_line_count_change():
    src = "내가누려왔던모든것들이\n내가지나왔던모든시간이"
    ai = "내가 누려왔던 모든 것들이 내가 지나왔던 모든 시간이"
    assert not ac.plausible(ai, src)


def test_plausible_rejects_number_change_and_new_latin():
    assert not ac.plausible("찬송가 2장", "찬송가 1장")
    assert not ac.plausible("Lord 주님 사랑", "주님 사랑")


# ------------------------------------------------------------- 로컬 백업 규칙
def test_local_fallback_keeps_well_spaced_lines_and_fixes_broken_ones():
    text = "모두 다 함께 주님께\n감사와순종으로오늘을살리라"
    out = ac.local_correct(text)
    first, second = out.splitlines()
    assert first == "모두 다 함께 주님께"           # 이미 바른 줄은 건드리지 않는다
    assert second == "감사와 순종으로 오늘을 살리라"
    assert ac.local_correct("그리고 주님 사랑") == "그리고 주님 사랑"


def test_local_fallback_never_raises_on_odd_text():
    for weird in ("", "   ", "♪♬", "ㅋㅋ", "A B", "123", "가" * 500):
        assert isinstance(ac.local_correct(weird), str)
    corr = ac.AiCorrector({"ai_correct_enabled": False}, start=False)
    for weird in ("", None, "♪", "가사"):
        assert isinstance(corr.correct(weird or ""), str)


# ---------------------------------------------------------------- 키 결정
def test_resolve_key_order_and_provider_guessing(tmp_path, monkeypatch):
    for env in ("TRAY_GROQ_KEY", "GROQ_API_KEY", "TRAY_GEMINI_KEY", "GEMINI_API_KEY",
                "TRAY_ROUTER_API_KEY", "TRAY_ROUTER_KEY", "TRAY_HARI_KEY", "HARI_CAPTION_KEY"):
        monkeypatch.delenv(env, raising=False)
    auto = {"ai_correct_provider": "auto"}
    # 파일: groq 가 먼저, 없으면 gemini(설치 파일 기본 키 포함)
    (tmp_path / "gemini_key.txt").write_text("AIza-FILE-KEY-0001\n", encoding="utf-8")
    assert ac.resolve_provider_key(dict(auto), [tmp_path]) == ("gemini", "AIza-FILE-KEY-0001", "gemini_key.txt")
    (tmp_path / "groq_key.txt").write_text("gsk-FILE-KEY-9999\n", encoding="utf-8")
    assert ac.resolve_provider_key(dict(auto), [tmp_path])[0] == "groq"
    # 환경변운가 파일보다 우선
    monkeypatch.setenv("TRAY_GEMINI_KEY", "AIza-ENV-KEY-2222")
    assert ac.resolve_provider_key({"ai_correct_provider": "gemini"}, [tmp_path]) == \
        ("gemini", "AIza-ENV-KEY-2222", "환경변수")
    # 설정 키가 가장 우선이고, auto 면 키 모양으로 프로바이더를 정한다
    assert ac.resolve_provider_key({"ai_correct_api_key": "AIza-UI-KEY-3333", "ai_correct_provider": "auto"}, [tmp_path]) == \
        ("gemini", "AIza-UI-KEY-3333", "설정")
    assert ac.resolve_provider_key({"ai_correct_api_key": "gsk-UI-KEY-4444", "ai_correct_provider": "auto"}, [tmp_path])[0] == "groq"
    assert ac.resolve_provider_key({"ai_correct_api_key": "sk-UI-KEY-5555", "ai_correct_provider": "auto"}, [tmp_path])[0] == "openai"


def test_status_and_logs_never_contain_key(tmp_path, caplog):
    caplog.set_level("DEBUG")
    corr, _client, _ = make_corr(tmp_path, ai_correct_api_key="SECRET-KEY-abcdef123456")
    st = corr.status()
    assert "SECRET-KEY" not in json.dumps(st, ensure_ascii=False)
    assert st["key_masked"] and st["has_key"]
    corr.correct("겸손히내마음드림니다")
    assert wait(lambda: corr.status()["corrected"] == 1)
    for rec in caplog.records:
        assert "SECRET-KEY" not in rec.getMessage()
    corr.stop()


# ---------------------------------------------------- HTTP 프로바이더 (실서버)
class _Handler(BaseHTTPRequestHandler):
    server_version = "fake/1.0"

    def log_message(self, *a):      # 테스트 출력을 더럽히지 않는다
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        srv = self.server
        srv.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
        code, payload = srv.reply()
        if srv.delay:
            time.sleep(srv.delay)
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class _FakeServer:
    def __init__(self, reply, delay=0.0):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.requests = []
        self.httpd.reply = staticmethod(reply)
        self.httpd.delay = delay
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    @property
    def requests(self):
        return self.httpd.requests


def _oai_ok(text):
    return 200, {"choices": [{"message": {"role": "assistant", "content": text}}]}


def test_openai_compatible_request_and_parsing():
    with _FakeServer(lambda: _oai_ok("겸손히 내 마음 드립니다")) as srv:
        c = ac.ChatClient("groq", "gsk-TESTKEY", timeout=3.0, base_url=srv.url + "/openai/v1")
        assert c.correct("llama-3.1-8b-instant", "겸손히내마음드립니다") == "겸손히 내 마음 드립니다"
        r = srv.requests[0]
        assert r["path"] == "/openai/v1/chat/completions"
        assert r["headers"].get("Authorization") == "Bearer gsk-TESTKEY"
        body = json.loads(r["body"])
        assert body["model"] == "llama-3.1-8b-instant"
        assert body["temperature"] == 0
        assert "겸손히내마음드립니다" in body["messages"][-1]["content"]
        sysmsg = body["messages"][0]["content"]
        assert "더하거나 빼거나 다른 글자로 바꾸지 않는다" in sysmsg   # 원문 글자 보호 프롬프트
        assert "띄어쓰기" in sysmsg
        c.close()


def test_gemini_request_and_parsing():
    reply = 200, {"candidates": [{"content": {"parts": [{"text": "겸손히 내 마음 드립니다"}]}}]}
    with _FakeServer(lambda: reply) as srv:
        c = ac.ChatClient("gemini", "AIza-TESTKEY", timeout=3.0, base_url=srv.url + "/v1beta")
        assert c.correct("gemini-3.5-flash-lite", "겸손히내마음드림니다") == "겸손히 내 마음 드립니다"
        r = srv.requests[0]
        assert r["path"] == "/v1beta/models/gemini-3.5-flash-lite:generateContent"
        assert r["headers"].get("x-goog-api-key") == "AIza-TESTKEY"
        body = json.loads(r["body"])
        assert body["contents"][0]["parts"][0]["text"]
        assert body["generationConfig"]["temperature"] == 0
        c.close()


def test_openai_chunked_content_list_is_joined():
    reply = 200, {"choices": [{"message": {"content": [{"text": "겸손히 내 "}, {"text": "마음 드립니다"}]}}]}
    with _FakeServer(lambda: reply) as srv:
        c = ac.ChatClient("groq", "gsk-TESTKEY", timeout=3.0, base_url=srv.url)
        assert c.correct("m", "겸손히내마음드림니다") == "겸손히 내 마음 드립니다"
        c.close()


def test_http_429_and_401_and_bad_body(tmp_path):
    with _FakeServer(lambda: (429, {"error": {"message": "rate limit"}})) as srv:
        corr, _c, _ = make_corr(tmp_path, ai_correct_base_url=srv.url, ai_correct_api_key="gsk-T")
        corr._factory = None
        out = corr.correct_blocking("겸손히내마음드림니다", wait=2.0)
        assert out == "겸손히 내 마음 드립니다"
        assert "429" in corr.status()["last_error"] or "HTTP 4" in corr.status()["last_error"]
        corr.stop()
    with _FakeServer(lambda: (401, {"error": {"message": "bad key"}})) as srv:
        corr, _c, _ = make_corr(tmp_path, ai_correct_base_url=srv.url, ai_correct_api_key="gsk-T")
        corr._factory = None
        corr.correct_blocking("겸손히내마음드림니다", wait=2.0)
        assert not corr.available() and "키" in corr.status()["why_inactive"]
        corr.stop()
    with _FakeServer(lambda: (200, {"nope": 1})) as srv:
        corr, _c, _ = make_corr(tmp_path, ai_correct_base_url=srv.url, ai_correct_api_key="gsk-T")
        corr._factory = None
        assert corr.correct_blocking("겸손히내마음드림니다", wait=2.0) == "겸손히 내 마음 드립니다"
        assert corr.status()["corrected"] == 0
        corr.stop()


def test_timeout_falls_back_fast(tmp_path):
    with _FakeServer(lambda: _oai_ok("겸손히 내 마음 드립니다"), delay=1.2) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_api_key": "gsk-TESTKEY",
               "ai_correct_provider": "groq", "ai_correct_model": "m",
               "ai_correct_fallback_models": [], "ai_correct_timeout": 0.3,
               "ai_correct_base_url": srv.url}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        t0 = time.perf_counter()
        out = corr.correct("겸손히내마음드림니다")               # 방송 경로는 즉시 로컬 결과
        assert (time.perf_counter() - t0) < 0.2
        assert out == "겸손히 내 마음 드립니다"
        assert wait(lambda: corr.pending() == 0, timeout=4.0)     # 뒤에서는 조용히 포기한다
        assert corr.status()["corrected"] == 0
        assert wait(lambda: "net" in (corr.last_error or "") or "timeout" in (corr.last_error or "").lower(),
                    timeout=2.0)
        corr.stop()


# ----------------------------------------------------------------- OcrPrep 연결
class FakeEngine:
    name = "fake"
    loaded = True

    def __init__(self, text):
        self.text = text

    def load(self):
        pass

    def recognize(self, img):
        from ocr_text import OcrLine
        return [OcrLine(self.text, 200, 400, 1500, 120, 0.9)]


def _prep(tmp_path, client, **over):
    from ocr_prep import OcrPrep
    cfg = {"ocr_mode": "auto", "ocr_height_ratio": 0.6, "ocr_min_conf": 0.5,
           "ocr_use_dict": False, "ocr_use_corrector": True,
           "ai_correct_enabled": True, "ai_correct_api_key": "TESTKEY-1234567890",
           "ai_correct_provider": "groq", "ai_correct_model": "m", "ai_correct_fallback_models": [],
           "ai_enabled": False, **over}
    corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json",
                          client_factory=lambda p, k: client)
    ready = []
    ocr = OcrPrep(cfg, on_ready=lambda k, i: ready.append((k, i)), engine=FakeEngine("겸손히 내 마음 드림니다"),
                  cache_path=tmp_path / "c.json", corrector=corr)
    return ocr, corr, client, ready


def test_ocrprep_lyrics_gets_ai_correction_and_rerun(tmp_path):
    corr_client = FakeClient(reply="겸손히 내 마음 드립니다")
    ocr, corr, client, ready = _prep(tmp_path, corr_client)
    png = tmp_path / "s1.png"
    shutil.copy(SAMPLE, png)
    ocr.submit("deck", 1, str(png), "ck1", 1)
    assert wait(lambda: ocr.get("deck", 1) is not None)
    assert ocr.lyrics("deck", 1)                     # 먼저 로컬 결과가 즉시 나온다
    assert wait(lambda: client.calls), "AI 교정 호출이 없다"
    assert wait(lambda: ocr.lyrics("deck", 1) == "겸손히 내 마음 드립니다")
    assert ("deck", 1) in ready                      # 결과가 오면 그 슬라이드를 다시 읽도록 알린다
    ocr.stop()


def test_ocrprep_without_corrector_keeps_local_corrector(tmp_path):
    from ocr_prep import OcrPrep
    cfg = {"ocr_mode": "auto", "ocr_height_ratio": 0.6, "ocr_min_conf": 0.5,
           "ocr_use_dict": False, "ocr_use_corrector": True, "ai_correct_enabled": False}
    ocr = OcrPrep(cfg, engine=FakeEngine("겸손히내마음드림니다"), cache_path=tmp_path / "c.json")
    png = tmp_path / "s1.png"
    shutil.copy(SAMPLE, png)
    ocr.submit("deck", 1, str(png), "ck1", 1)
    assert wait(lambda: ocr.get("deck", 1) is not None)
    assert ocr.lyrics("deck", 1) == "겸손히 내 마음 드립니다"
    assert ocr.corrector is None
    ocr.stop()


def test_ocrprep_ai_disabled_makes_no_calls(tmp_path):
    corr_client = FakeClient()
    ocr, corr, client, _ready = _prep(tmp_path, corr_client, ai_correct_enabled=False)
    png = tmp_path / "s1.png"
    shutil.copy(SAMPLE, png)
    ocr.submit("deck", 1, str(png), "ck1", 1)
    assert wait(lambda: ocr.get("deck", 1) is not None)
    time.sleep(0.3)
    assert client.calls == []
    assert ocr.lyrics("deck", 1)
    ocr.stop()


# ------------------------------------------------- HARI 무료 AI 라우터 (기본 백엔드)
def _hari_reply(text="겸손히 내 마음 드립니다", provider="workers-ai", model="@cf/zai-org/glm-4.7-flash"):
    return 200, {"ok": True, "text": text, "provider": provider, "model": model, "cached": False, "ms": 900}


def test_tray_router_is_default_provider_and_hari_is_fallback(monkeypatch):
    """기본은 TRAY Router(tray-hard) 1순위. tray 키가 없으면 설치 직후 HARI 내장 키로 폴백한다."""
    for env in ("TRAY_ROUTER_API_KEY", "TRAY_ROUTER_KEY", "TRAY_HARI_KEY", "HARI_CAPTION_KEY"):
        monkeypatch.delenv(env, raising=False)
    from agent_settings import DEFAULTS
    assert DEFAULTS["ai_correct_provider"] == "tray"
    # 키가 없을 때 → HARI 내장 키(2순위 폴백)로 동작
    cfg = {"ai_correct_enabled": True, "ai_correct_use_builtin": True}
    assert ac.resolve_provider_key(cfg, []) == ("hari", ac.HARI_APP_KEY, "내장")
    corr = ac.AiCorrector(cfg, start=False)
    st = corr.status()
    assert st["provider"] == "hari" and st["has_key"] and st["key_source"] == "내장"
    assert st["provider_label"].startswith("HARI")
    assert ac.HARI_APP_KEY not in json.dumps(st, ensure_ascii=False)      # 상태에 키 원문 없음
    assert st["why_inactive"] == ""
    # TRAY Router 키가 있으면 1순위 · 기본 모델 tray-hard · HARI 폴백 표시
    cfg2 = {**DEFAULTS, "ai_correct_enabled": True, "ai_correct_use_builtin": True,
            "ai_correct_tray_key": "tr_TESTKEY_0001"}
    assert ac.resolve_provider_key(cfg2, []) == ("tray", "tr_TESTKEY_0001", "설정")
    corr2 = ac.AiCorrector(cfg2, start=False)
    st2 = corr2.status()
    assert st2["provider"] == "tray" and st2["provider_label"] == "TRAY Router"
    assert st2["model"] == "tray-hard" and st2["fallback"].startswith("HARI")
    assert st2["timeout"] >= 45.0                               # tray-hard 체인(라우터 예산 45초) 이상
    assert "tr_TESTKEY_0001" not in json.dumps(st2, ensure_ascii=False)


def test_builtin_key_can_be_turned_off_and_own_key_wins(tmp_path, monkeypatch):
    for env in ("TRAY_HARI_KEY", "HARI_CAPTION_KEY", "TRAY_ROUTER_API_KEY", "TRAY_ROUTER_KEY"):
        monkeypatch.delenv(env, raising=False)
    assert ac.resolve_provider_key({"ai_correct_use_builtin": False}, []) == ("", "", "")
    # 직접 넣은 HARI 앱 키가 내장 키보다 우선
    assert ac.resolve_provider_key({"ai_correct_provider": "hari", "ai_correct_hari_key": "cap_mine_0001", "ai_correct_use_builtin": True}, []) == \
        ("hari", "cap_mine_0001", "설정")
    # 설정 화면에서 Groq 키를 넣으면 auto 는 키 모양으로 그 프로바이더를 고른다
    assert ac.resolve_provider_key({"ai_correct_provider": "auto", "ai_correct_api_key": "gsk_OWNKEY123"}, [])[0] == "groq"


def test_hari_request_shape_and_result(tmp_path):
    with _FakeServer(lambda: _hari_reply()) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "hari",
               "ai_correct_hari_key": "cap_TESTKEY123", "ai_correct_hari_url": srv.url + "/api/v1",
               "ai_correct_timeout": 3.0}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        out = corr.correct_blocking("겸손히내마음드림니다", wait=3.0)
        assert out == "겸손히 내 마음 드립니다"
        r = srv.requests[0]
        assert r["path"] == "/api/v1/caption/correct"
        assert r["headers"].get("x-hari-app-key") == "cap_TESTKEY123"
        assert 500 <= int(r["headers"].get("x-budget-ms") or 0) <= 4000
        body = json.loads(r["body"])
        assert body == {"text": "겸손히내마음드림니다"}                 # 가사 글자만 보낸다
        st = corr.status()
        assert st["corrected"] == 1 and st["last_route"].startswith("workers-ai")
        assert "cap_TESTKEY123" not in json.dumps(st, ensure_ascii=False)
        corr.stop()


def test_hari_429_and_401_fall_back_to_local(tmp_path):
    with _FakeServer(lambda: (429, {"ok": False, "code": "rate_limited", "error": "slow down"})) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "hari", "ai_correct_hari_key": "cap_T",
               "ai_correct_hari_url": srv.url + "/api/v1", "ai_correct_timeout": 2.0}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        assert corr.correct_blocking("겸손히내마음드림니다", wait=2.0) == "겸손히 내 마음 드립니다"
        assert corr.status()["corrected"] == 0
        assert any(x in (corr.status()["last_error"] or "") for x in ("429", "quota"))
        assert not corr.available()                     # 전 모델 한도 → 잠시 쉼
        corr.stop()
    with _FakeServer(lambda: (401, {"ok": False, "code": "unauthorized"})) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "hari", "ai_correct_hari_key": "cap_BAD",
               "ai_correct_hari_url": srv.url + "/api/v1", "ai_correct_timeout": 2.0}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u2.json")
        assert corr.correct_blocking("겸손히내마음드림니다", wait=2.0) == "겸손히 내 마음 드립니다"
        assert "키" in corr.status()["why_inactive"]
        corr.stop()


def test_hari_implausible_answer_is_rejected(tmp_path):
    with _FakeServer(lambda: _hari_reply(text="The Lord is my shepherd, I shall not want")) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "hari", "ai_correct_hari_key": "cap_T",
               "ai_correct_hari_url": srv.url + "/api/v1", "ai_correct_timeout": 2.0}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        assert corr.correct_blocking("겸손히내마음드림니다", wait=2.0) == "겸손히 내 마음 드립니다"
        assert corr.status()["rejected"] == 1 and corr.status()["corrected"] == 0
        corr.stop()


def test_hari_cache_hit_costs_zero_calls(tmp_path):
    with _FakeServer(lambda: _hari_reply()) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "hari", "ai_correct_hari_key": "cap_T",
               "ai_correct_hari_url": srv.url + "/api/v1", "ai_correct_timeout": 2.0}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        corr.correct_blocking("겸손히내마음드림니다", wait=2.0)
        before = len(srv.requests)
        assert corr.correct("겸손히내마음드림니다") == "겸손히 내 마음 드립니다"
        assert len(srv.requests) == before
        assert corr.status()["cache_hits"] >= 1
        corr.stop()


def test_ocrprep_uses_tray_by_default_and_hari_fallback_without_tray_key(tmp_path, monkeypatch):
    """설치 기본값(load_config 결과)은 TRAY Router — tray 키가 없으면 HARI 폴백으로 교정한다."""
    from agent_settings import DEFAULTS
    from ocr_prep import OcrPrep
    for env in ("TRAY_ROUTER_API_KEY", "TRAY_ROUTER_KEY"):
        monkeypatch.delenv(env, raising=False)
    cfg = dict(DEFAULTS, ocr_mode="auto", ocr_height_ratio=0.6, ocr_min_conf=0.5,
               ocr_use_dict=False, ai_enabled=False)
    assert cfg["ai_correct_provider"] == "tray" and cfg["ai_correct_use_builtin"] is True
    with _FakeServer(lambda: _hari_reply()) as srv:
        cfg["ai_correct_hari_url"] = srv.url + "/api/v1"
        ready = []
        ocr = OcrPrep(cfg, on_ready=lambda k, i: ready.append((k, i)),
                      engine=FakeEngine("겸손히 내 마음 드림니다"), cache_path=tmp_path / "c.json")
        png = tmp_path / "s1.png"
        shutil.copy(SAMPLE, png)
        ocr.submit("deck", 1, str(png), "ck1", 1)
        assert wait(lambda: ocr.get("deck", 1) is not None)
        assert ocr.lyrics("deck", 1)                       # 먼저 로컬 결과
        assert wait(lambda: srv.requests, timeout=5.0)
        assert wait(lambda: ("deck", 1) in ready[1:], timeout=5.0)
        corr = ocr.corrector
        assert corr is not None and corr.status()["provider"] == "hari"
        ocr.stop()


# ------------------------------------------------- TRAY Router (1순위) + 원문 글자 보호 가드
def _tray_reply(text="겸손히 내 마음 드립니다", provider="nvidia",
                model="nvidia/nemotron-3-ultra-550b-a55b", cached=False, ms=4100):
    return 200, {"id": "chatcmpl-test", "object": "chat.completion", "model": "tray-hard",
                 "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                              "finish_reason": "stop"}],
                 "x_tray": {"provider": provider, "model": model, "tier": "hard", "cached": cached,
                            "ms": ms, "images": 0, "attempts": []}}


def test_tray_router_request_shape_and_result(tmp_path, monkeypatch):
    for env in ("TRAY_ROUTER_API_KEY", "TRAY_ROUTER_KEY", "TRAY_HARI_KEY", "HARI_CAPTION_KEY"):
        monkeypatch.delenv(env, raising=False)
    with _FakeServer(lambda: _tray_reply()) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "tray",
               "ai_correct_tray_key": "tr_TESTKEY123", "ai_correct_tray_url": srv.url + "/v1",
               "ai_correct_timeout": 30.0, "ai_correct_use_builtin": False}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        out = corr.correct_blocking("겸손히내마음드림니다", wait=3.0)
        assert out == "겸손히 내 마음 드립니다"
        r = srv.requests[0]
        assert r["path"] == "/v1/chat/completions"
        assert r["headers"].get("Authorization") == "Bearer tr_TESTKEY123"
        body = json.loads(r["body"])
        assert body["model"] == "tray-hard" and body["temperature"] == 0 and body["stream"] is False
        assert body["messages"][0]["role"] == "system"
        assert "겸손히내마음드림니다" in body["messages"][1]["content"]
        st = corr.status()
        assert st["corrected"] == 1
        assert st["last_route"] == "tray: nvidia · nvidia/nemotron-3-ultra-550b-a55b"
        assert "tr_TESTKEY123" not in json.dumps(st, ensure_ascii=False)
        corr.stop()


def test_tray_router_429_and_401_fall_back_to_local(tmp_path, monkeypatch):
    for env in ("TRAY_ROUTER_API_KEY", "TRAY_ROUTER_KEY"):
        monkeypatch.delenv(env, raising=False)
    with _FakeServer(lambda: (429, {"error": {"message": "slow down"}})) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "tray", "ai_correct_tray_key": "tr_T",
               "ai_correct_tray_url": srv.url + "/v1", "ai_correct_timeout": 2.0,
               "ai_correct_use_builtin": False}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        assert corr.correct_blocking("겸손히내마음드림니다", wait=2.0) == "겸손히 내 마음 드립니다"
        assert corr.status()["corrected"] == 0
        assert any(x in (corr.status()["last_error"] or "") for x in ("429", "quota"))
        corr.stop()
    with _FakeServer(lambda: (401, {"error": {"message": "bad key"}})) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "tray", "ai_correct_tray_key": "tr_BAD",
               "ai_correct_tray_url": srv.url + "/v1", "ai_correct_timeout": 2.0,
               "ai_correct_use_builtin": False}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u2.json")
        assert corr.correct_blocking("겸손히내마음드림니다", wait=2.0) == "겸손히 내 마음 드립니다"
        assert corr.status()["corrected"] == 0
        corr.stop()


def test_tray_router_falls_back_to_hari_when_router_fails(tmp_path, monkeypatch):
    """TRAY Router 가 503 이면 같은 요청 안에서 HARI 2순위 폴백이 답한다."""
    for env in ("TRAY_ROUTER_API_KEY", "TRAY_ROUTER_KEY"):
        monkeypatch.delenv(env, raising=False)
    calls = []

    def reply():
        calls.append(1)
        if len(calls) == 1:
            return 503, {"error": {"message": "router busy"}}
        return _hari_reply()

    with _FakeServer(reply) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "tray",
               "ai_correct_tray_key": "tr_TESTKEY123", "ai_correct_tray_url": srv.url + "/v1",
               "ai_correct_hari_key": "cap_FALLBACK", "ai_correct_hari_url": srv.url + "/api/v1",
               "ai_correct_timeout": 5.0, "ai_correct_use_builtin": False}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        out = corr.correct_blocking("겸손히내마음드림니다", wait=3.0)
        assert out == "겸손히 내 마음 드립니다"
        st = corr.status()
        assert st["corrected"] == 1 and st["last_route"].startswith("hari: workers-ai")
        assert [r["path"] for r in srv.requests] == ["/v1/chat/completions", "/api/v1/caption/correct"]
        assert st["last_error"] == ""           # 폴백이 답해 오류는 비워진다
        corr.stop()


def test_preserve_source_chars_keeps_source_letters_and_takes_ai_spacing():
    # AI 가 띄어쓰기만 고친 경우: 공백을 뺀 글자열은 원문과 100% 같고 경계는 AI 를 따른다
    src = "겸손히내마음드립니다"
    out = ac.preserve_source_chars("겸손히 내 마음 드립니다", src)
    assert out == "겸손히 내 마음 드립니다"
    assert ac._squash(out) == ac._squash(src)
    # 여러 줄: 줄 수·줄 순서 보존
    src2 = "주님의은혜가넘치네\n나를붙드시는주님"
    out2 = ac.preserve_source_chars("주님의 은혜가 넘치네\n나를 붙드시는 주님", src2)
    assert out2 == "주님의 은혜가 넘치네\n나를 붙드시는 주님"


def test_guard_reverts_ai_invented_or_changed_characters():
    # AI 가 임의로 바꾼 글자(네→고, 혼동 짝 아님)는 원문으로 되돌린다
    out = ac.preserve_source_chars("주님의 은혜가 넘치고", "주님의은혜가넘치네")
    assert out == "주님의 은혜가 넘치네"
    # AI 가 글자를 더하거나 빼도 원문 글자 그대로
    assert ac.preserve_source_chars("주님의 큰 은혜가 넘치네", "주님의은혜가넘치네") == "주님의 은혜가 넘치네"
    assert ac.preserve_source_chars("주님 은혜 넘치네", "주님의은혜가넘치네") == "주님의 은혜가 넘치네"


def test_guard_allows_only_limited_confusable_ocr_typos():
    # ㅁ/ㅂ 받침 혼동 한 글자는 허용 (드림니다 → 드립니다)
    assert ac.preserve_source_chars("겸손히 내 마음 드립니다", "겸손히내마음드림니다") == "겸손히 내 마음 드립니다"
    # ㅡ/ㅗ 모음 혼동 (듣아난 → 돋아난)
    assert ac.preserve_source_chars("구름 사이로 돋아난 햇살", "구름사이로듣아난햇살") == "구름 사이로 돋아난 햇살"
    # 한 줄에 여러 곳을 바꾸면 첫 한 곳만 채택 (제한적 허용)
    out = ac.preserve_source_chars("드립니다드립니다드립니다", "드림니다드림니다드림니다")
    assert out == "드립니다드림니다드림니다"
    # 받침 유무 변화(삽입·삭제)는 허용하지 않는다
    assert ac.preserve_source_chars("주님의 소리가 들리네", "주님의소리가드리네") == "주님의 소리가 드리네" or \
        ac._squash(ac.preserve_source_chars("주님의 소리가 들리네", "주님의소리가드리네")) == "주님의소리가드리네"
    # 줄 수가 다르면 원문 그대로
    assert ac.preserve_source_chars("겸손히 내 마음\n드립니다", "겸손히내마음드립니다") == "겸손히내마음드립니다"


def test_ai_result_with_changed_char_still_keeps_source_chars(tmp_path):
    """AI 교정 결과 글자가 바뀌어도 가드를 거쳐 원문 글자가 보존된다."""
    with _FakeServer(lambda: _tray_reply(text="주님의 은혜가 넘치고")) as srv:
        cfg = {"ai_correct_enabled": True, "ai_correct_provider": "tray",
               "ai_correct_tray_key": "tr_T", "ai_correct_tray_url": srv.url + "/v1",
               "ai_correct_timeout": 3.0, "ai_correct_use_builtin": False}
        corr = ac.AiCorrector(cfg, dirs=[], usage_path=tmp_path / "u.json")
        corr.correct_blocking("주님의은혜가넘치네", wait=3.0)
        st = corr.status()
        assert st["corrected"] == 1
        assert corr.correct("주님의은혜가넘치네") == "주님의 은혜가 넘치네"   # 캐시된 가드 결과
        corr.stop()
