"""네이버 검색 OpenAPI 어댑터 (무료). https://developers.naver.com/docs/serviceapi/search/blog/blog.md

주의: 블로그 검색 API는 본문 전체가 아니라 요약 스니펫(약 100자)만 돌려줍니다.
리뷰 '문장 단위' 분석은 이 스니펫을 기준으로 합니다.
"""
from __future__ import annotations

import re

import httpx

from ..config import settings
from .base import Collected, PriceItem, RawReview, SourceStatus, clean_html, with_retry

BASE = "https://openapi.naver.com/v1/search"


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=8.0,
        headers={
            "X-Naver-Client-Id": settings.naver_client_id,
            "X-Naver-Client-Secret": settings.naver_client_secret,
        },
    )


def _get(c: httpx.Client, kind: str, **params) -> dict:
    def call():
        r = c.get(f"{BASE}/{kind}.json", params=params)
        r.raise_for_status()
        return r.json()

    return with_retry(call)


def _date(s: str) -> str:
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s or "")
    return f"{m[1]}-{m[2]}-{m[3]}" if m else ""


def available() -> bool:
    return bool(settings.naver_client_id and settings.naver_client_secret)


def collect(query: str, category: str, want_candidates: bool = True) -> Collected:
    out = Collected()
    with _client() as c:
        # 1) 블로그 후기 (모든 카테고리 공통)
        try:
            data = _get(c, "blog", query=f"{query} 후기", display=60, sort="sim")
            for it in data.get("items", []):
                text = clean_html(it.get("description", ""))
                title = clean_html(it.get("title", ""))
                if text:
                    out.reviews.append(
                        RawReview("네이버 블로그", f"{title}. {text}" if title else text,
                                  it.get("bloggername", ""), None, _date(it.get("postdate", "")), it.get("link", ""))
                    )
            out.statuses.append(SourceStatus("네이버 블로그", True, len(data.get("items", []))))
        except Exception as e:  # noqa: BLE001
            out.statuses.append(SourceStatus("네이버 블로그", False, 0, _err(e)))

        # 2) 쇼핑 (제품: 가격/후보. 그 외 카테고리: 카테고리 판단 신호로만 1건 조회)
        try:
            n = 30 if category in ("product", "unknown") else 5
            data = _get(c, "shop", query=query, display=n, sort="sim")
            items = data.get("items", [])
            out.hints["shop_hits"] = len(items)
            if category in ("product", "unknown"):
                for it in items:
                    p = int(it.get("lprice") or 0)
                    if p > 0:
                        out.prices.append(PriceItem(it.get("mallName", ""), p, clean_html(it.get("title", "")), it.get("link", "")))
                if want_candidates:
                    out.candidates = _distinct_products(items, query)
                out.statuses.append(SourceStatus("네이버 쇼핑", True, len(items)))
        except Exception as e:  # noqa: BLE001
            out.statuses.append(SourceStatus("네이버 쇼핑", False, 0, _err(e)))

        # 3) 지역(맛집/서비스): 장소 정보 + 유사 장소 후보 + 카테고리 신호
        if category in ("food", "service", "unknown"):
            try:
                data = _get(c, "local", query=query, display=5)
                items = data.get("items", [])
                out.hints["local_categories"] = [it.get("category", "") for it in items]
                if category != "unknown" and want_candidates:
                    names = [clean_html(it.get("title", "")) for it in items]
                    out.candidates = [n for n in names if n and n.replace(" ", "") != query.replace(" ", "")][:3]
                out.statuses.append(SourceStatus("네이버 지역", True, len(items)))
            except Exception as e:  # noqa: BLE001
                out.statuses.append(SourceStatus("네이버 지역", False, 0, _err(e)))
    return out


def _distinct_products(items: list[dict], query: str) -> list[str]:
    seen: set[str] = set()
    names: list[str] = []
    for it in items:
        brand = (it.get("brand") or it.get("maker") or "").strip()
        title = clean_html(it.get("title", ""))
        key = brand or title[:12]
        if key in seen or not title:
            continue
        seen.add(key)
        names.append(" ".join(title.split()[:5]))
    return [n for n in names[1:4]]  # 첫 항목은 검색 대상 자신일 가능성이 높음


def _err(e: Exception) -> str:
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code}"
    return type(e).__name__
