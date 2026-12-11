from __future__ import annotations

from ..config import settings
from . import demo, naver
from .base import Collected


class NoSourceError(RuntimeError):
    pass


def collect(query: str, category: str, want_candidates: bool = True) -> Collected:
    """사용 가능한 소스를 고른다. 실데이터 키가 있으면 실데이터만, 없으면 (허용 시) 데모."""
    if naver.available():
        return naver.collect(query, category, want_candidates)
    if settings.allow_demo_source:
        return demo.collect(query, category, want_candidates)
    raise NoSourceError("수집 소스가 없습니다. NAVER_CLIENT_ID/SECRET 을 설정하거나 ALLOW_DEMO_SOURCE=true 로 두세요.")
