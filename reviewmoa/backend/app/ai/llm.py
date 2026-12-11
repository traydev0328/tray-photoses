"""무료 외부 LLM 클라이언트 (Google Gemini 무료 티어, REST). 요약/분석/어뷰징탐지/카테고리 판단 공용.

실패(키 없음·쿼터 초과·네트워크·JSON 깨짐)는 모두 LLMUnavailable 로 통일해서 던지고,
호출하는 쪽이 통계 기반 폴백을 쓴다.
"""
from __future__ import annotations

import json
import threading
import time

import httpx

from ..config import settings

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMUnavailable(RuntimeError):
    pass


class _Limiter:
    """무료 티어 분당 요청 한도(보수적으로 10/min)를 넘지 않게 하는 슬라이딩 윈도우."""

    def __init__(self, per_minute: int = 10):
        self.per_minute, self.hits, self.lock = per_minute, [], threading.Lock()

    def allow(self) -> bool:
        now = time.monotonic()
        with self.lock:
            self.hits = [t for t in self.hits if now - t < 60]
            if len(self.hits) >= self.per_minute:
                return False
            self.hits.append(now)
            return True


_limiter = _Limiter()
_blocked_until = 0.0  # 429 를 받으면 잠시 호출 중단


def available() -> bool:
    return bool(settings.gemini_api_key) and time.monotonic() >= _blocked_until


def generate_json(prompt: str, system: str = "", timeout: float = 25.0) -> dict | list:
    global _blocked_until
    if not available():
        raise LLMUnavailable("LLM 키 없음 또는 쿼터 대기 중")
    if not _limiter.allow():
        raise LLMUnavailable("요청 한도 보호")
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    try:
        r = httpx.post(URL.format(model=settings.gemini_model), json=body, timeout=timeout,
                       headers={"x-goog-api-key": settings.gemini_api_key})
        if r.status_code == 429:
            _blocked_until = time.monotonic() + 60
            raise LLMUnavailable("쿼터 초과(429)")
        r.raise_for_status()
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    except LLMUnavailable:
        raise
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
        raise LLMUnavailable(f"LLM 호출 실패: {type(e).__name__}") from e
