"""외부 API(Gemini/Naver)는 httpx 를 모킹해서 어댑터·폴백 동작을 검증한다. (실제 네트워크 호출 아님)"""
import json

import httpx
import pytest

from app.ai import llm, summarizer
from app.config import settings
from app.crawler import naver
from app.crawler.base import with_retry


def _patch_post(monkeypatch, handler):
    monkeypatch.setattr(llm.httpx, "post", lambda url, **kw: handler(url, **kw))


@pytest.fixture(autouse=True)
def _llm_state(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "dummy")
    monkeypatch.setattr(llm, "_blocked_until", 0.0)
    monkeypatch.setattr(llm, "_limiter", llm._Limiter(100))


def _resp(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "http://x"))


def test_llm_success_and_sanitize(monkeypatch):
    out = {"one_line": "좋음", "pros": [{"title": "가성비", "evidence": "싸요"}] * 5, "cons": [{"title": ""}], "keywords": ["배터리", 3, ""],
           "trust_score": 150, "trust_reason": "ok"}
    _patch_post(monkeypatch, lambda u, **kw: _resp(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]}))
    r = summarizer.analyze("q", "product", [{"text": "t", "source": "s", "flags": []}])
    assert len(r["pros"]) == 3 and r["cons"] == [] and r["trust_score"] == 100  # 개수/범위 보정
    assert [k["word"] for k in r["keywords"]] == ["배터리", "3"]


def test_llm_quota_blocks_and_falls_back(monkeypatch, client):
    _patch_post(monkeypatch, lambda u, **kw: _resp(429, {}))
    with pytest.raises(llm.LLMUnavailable):
        llm.generate_json("x")
    assert not llm.available()  # 쿼터 초과 후 잠시 호출 중단
    r = client.get("/api/search", params={"q": "쿼터테스트 키보드", "refresh": "true"})
    assert r.status_code == 200
    j = r.json()
    assert j["ai"]["used"] is False and j["summary"]["trust"]["method"] == "statistical"  # 통계 폴백


def test_llm_bad_json_falls_back(monkeypatch):
    _patch_post(monkeypatch, lambda u, **kw: _resp(200, {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}))
    with pytest.raises(llm.LLMUnavailable):
        llm.generate_json("x")


def test_ai_path_end_to_end(monkeypatch, client):
    out = {"one_line": "AI 총평", "pros": [{"title": "AI장점", "evidence": "e"}], "cons": [{"title": "AI단점", "evidence": "e"}],
           "keywords": ["키워드1"], "trust_score": 80, "trust_reason": "AI 판단"}
    _patch_post(monkeypatch, lambda u, **kw: _resp(200, {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]}))
    j = client.get("/api/search", params={"q": "AI경로 모니터", "refresh": "true"}).json()
    assert j["ai"]["used"] and j["summary"]["one_line"] == "AI 총평" and j["summary"]["pros"][0]["title"] == "AI장점"
    t = j["summary"]["trust"]
    assert t["method"] == "hybrid" and t["ai_score"] == 80 and t["score"] == round((t["stat_score"] + 80) / 2, 1)


def test_naver_adapter_parses_and_degrades(monkeypatch):
    monkeypatch.setattr(settings, "naver_client_id", "id")
    monkeypatch.setattr(settings, "naver_client_secret", "sec")

    def handler(req: httpx.Request):
        assert req.headers["X-Naver-Client-Id"] == "id"
        if "/blog.json" in req.url.path:
            return httpx.Response(200, json={"items": [{"title": "<b>후기</b>", "description": "정말 <b>좋아요</b> &amp; 만족", "bloggername": "kim", "postdate": "20250310", "link": "http://b"}]})
        if "/shop.json" in req.url.path:
            return httpx.Response(200, json={"items": [{"title": "<b>제품</b> A", "lprice": "12000", "mallName": "몰1", "link": "http://s", "brand": "X"},
                                                       {"title": "제품 B", "lprice": "11000", "mallName": "몰2", "link": "http://s2", "brand": "Y"}]})
        return httpx.Response(500)  # local 은 실패

    real = httpx.Client
    monkeypatch.setattr(naver.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr("app.crawler.base.time.sleep", lambda s: None)
    col = naver.collect("제품", "product")
    assert col.reviews[0].text.startswith("후기. 정말 좋아요 & 만족") and col.reviews[0].date == "2025-03-10"
    assert sorted(p.price for p in col.prices) == [11000, 12000]
    assert col.candidates == ["제품 B"]
    assert [s.ok for s in col.statuses] == [True, True]

    col2 = naver.collect("가게", "food")  # local 500 → 해당 소스만 실패 표기, 나머지는 유지
    assert any(s.name == "네이버 지역" and not s.ok for s in col2.statuses) and col2.reviews


def test_retry_only_on_transient():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("x")
        return "ok"

    assert with_retry(flaky, base_delay=0) == "ok" and calls["n"] == 3

    def auth_fail():
        calls["n"] += 1
        raise httpx.HTTPStatusError("x", request=httpx.Request("GET", "http://x"), response=httpx.Response(401))

    calls["n"] = 0
    with pytest.raises(httpx.HTTPStatusError):
        with_retry(auth_fail, base_delay=0)
    assert calls["n"] == 1  # 4xx 는 재시도 안 함
