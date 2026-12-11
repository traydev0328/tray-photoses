"""슬라이드 -> 가사 텍스트 추출 규칙.

규칙: 슬라이드의 모든 텍스트 상자 중 '최대 폰트 크기 * ratio' 이상인 것만 가사 본문으로 채택한다.
(작은 미리보기 / 로고 / 페이지 번호 텍스트 제외). 위->아래, 왼쪽->오른쪽 순으로 이어붙인다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class ShapeText:
    text: str
    font_size: float | None      # pt. 알 수 없으면 None
    top: float = 0.0
    left: float = 0.0


_LINE_BREAKS = re.compile(r"[\r\x0b  ]+")


def clean_text(text: str) -> str:
    """PowerPoint 의 \\r(문단) / \\x0b(줄바꿈) 을 \\n 으로 통일하고 빈 줄을 제거."""
    text = _LINE_BREAKS.sub("\n", text or "")
    lines = [ln.strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def extract_lyrics(shapes: list[ShapeText], ratio: float = 0.8) -> str:
    items = [ShapeText(clean_text(s.text), s.font_size, s.top, s.left) for s in shapes]
    items = [s for s in items if s.text]
    if not items:
        return ""
    sizes = [s.font_size for s in items if s.font_size]
    if sizes:
        threshold = max(sizes) * ratio
        # 크기를 알 수 없는 상자(None)는 안전하게 제외(알 수 없는 것을 방송에 내보내지 않음)
        items = [s for s in items if s.font_size and s.font_size >= threshold]
    # 크기 정보가 전혀 없으면 전부 사용
    items.sort(key=lambda s: (round(s.top, 1), s.left))
    return "\n".join(s.text for s in items)


def resolve_override(overrides: dict, presentation: str, index: int) -> str | None:
    """manual_overrides: '파일명#번호' 가 '번호' 보다 우선."""
    if not overrides:
        return None
    for key in (f"{presentation}#{index}", str(index)):
        if key in overrides:
            return clean_text(str(overrides[key]))
    return None
