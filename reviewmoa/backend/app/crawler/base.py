from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, TypeVar

import httpx
from bs4 import BeautifulSoup

T = TypeVar("T")


@dataclass
class RawReview:
    source: str
    text: str
    author: str = ""
    rating: float | None = None  # 0~5 스케일 (없으면 None)
    date: str = ""  # YYYY-MM-DD
    url: str = ""


@dataclass
class PriceItem:
    mall: str
    price: int
    title: str = ""
    url: str = ""


@dataclass
class SourceStatus:
    name: str
    ok: bool
    count: int = 0
    error: str = ""


@dataclass
class Collected:
    reviews: list[RawReview] = field(default_factory=list)
    prices: list[PriceItem] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)  # 비교용 유사 항목 후보
    statuses: list[SourceStatus] = field(default_factory=list)
    price_history: list[dict] | None = None  # 데모 소스만 제공
    is_demo: bool = False
    hints: dict = field(default_factory=dict)  # 카테고리 판단 보조 신호


def clean_html(s: str) -> str:
    return BeautifulSoup(s or "", "html.parser").get_text(" ", strip=True)


def with_retry(fn: Callable[[], T], tries: int = 3, base_delay: float = 0.6) -> T:
    """네트워크성 오류만 재시도(지수 백오프). 마지막 실패는 그대로 던진다."""
    last: Exception | None = None
    for i in range(tries):
        try:
            return fn()
        except (httpx.TransportError, httpx.HTTPStatusError) as e:
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500 and e.response.status_code != 429:
                raise  # 4xx(인증 오류 등)는 재시도해도 소용없음
            last = e
            time.sleep(base_delay * (2**i))
    assert last is not None
    raise last
