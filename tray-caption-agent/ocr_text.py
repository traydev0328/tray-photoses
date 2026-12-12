"""OCR 결과(글자 상자들) -> 가사 텍스트. 엔진과 무관한 순수 함수 (단위 테스트 가능).

처리 순서: 신뢰도 필터 -> 같은 줄 묶기(가로로 쪼개진 상자 합치기) -> 글자 높이 규칙(큰 글자만 가사) -> 잡음 정리.
글자 높이 규칙은 PPT 텍스트 추출의 '최대 폰트의 80%' 규칙과 같은 생각이다 (상자 높이 ≈ 글자 크기).
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class OcrLine:
    text: str
    x: float          # 왼쪽 (픽셀)
    y: float          # 위쪽
    w: float
    h: float
    conf: float = 1.0
    ink0: float = 0.0   # 첫 글자 왼쪽 끝 (글자 상자 기준, 0 이면 모름)
    ink1: float = 0.0   # 마지막 글자 오른쪽 끝
    cw: float = 0.0     # 평균 글자 폭
    chars: list | None = None   # [(글자, x_left, x_right)] 엔진이 채움 (캐시에는 저장하지 않음)
    spaced: bool = False        # True 이면 text 의 띄어쓰기를 이미 잉크 분석으로 확정함 (row_text 가 그대로 사용)

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    def to_json(self) -> list:
        return [self.text, round(self.x, 1), round(self.y, 1), round(self.w, 1), round(self.h, 1), round(self.conf, 3),
                round(self.ink0, 1), round(self.ink1, 1), round(self.cw, 1)]

    @staticmethod
    def from_json(v: list) -> "OcrLine":
        return OcrLine(str(v[0]), float(v[1]), float(v[2]), float(v[3]), float(v[4]), float(v[5]),
                       *(float(x) for x in v[6:9]))


_JAMO_ALONE = re.compile(r"(?:(?<=\s)|^)[ㄱ-ㅎㅏ-ㅣ|ㅣ丨_~`]+(?=\s|$)")
_JUNK_EDGES = re.compile(r"^[\s|ㅣ丨_~`'\"·•.,;:]+|[\s|ㅣ丨_~`·•]+$")
_SPACES = re.compile(r"[ \t　]+")


def clean_line(text: str) -> str:
    t = _JAMO_ALONE.sub(" ", text or "")
    t = _JUNK_EDGES.sub("", t)
    return _SPACES.sub(" ", t).strip()


def group_rows(lines: list[OcrLine]) -> list[list[OcrLine]]:
    """세로 중심이 겹치는 상자들을 한 줄로 묶는다 (큰 글자는 단어 단위로 쪼개져 검출되기 때문)."""
    rows: list[list[OcrLine]] = []
    for ln in sorted(lines, key=lambda l: l.cy):
        if rows:
            r = rows[-1]
            rcy = sum(x.cy for x in r) / len(r)
            rh = max(x.h for x in r)
            if abs(ln.cy - rcy) <= 0.5 * min(rh, ln.h):
                r.append(ln)
                continue
        rows.append([ln])
    return rows


def row_text(row: list[OcrLine]) -> str:
    parts = sorted(row, key=lambda l: l.x)
    if len(parts) == 1 or all(p.spaced for p in parts):
        if len(parts) == 1:
            return parts[0].text
    out = parts[0].text
    for prev, cur in zip(parts, parts[1:]):
        if prev.ink1 and cur.ink0 and prev.cw and cur.cw:      # 글자 상자 기준 빈틈 (검출 상자는 여백이 있어 빈틈이 가려진다)
            sep = cur.ink0 - prev.ink1 > 0.3 * min(prev.cw, cur.cw)
        else:
            sep = cur.x - (prev.x + prev.w) >= 0.15 * min(prev.h, cur.h)
        out += (" " if sep else "") + cur.text
    return out


_WORDCH = re.compile(r"[가-힣A-Za-z0-9]")


def _is_text_like(t: str) -> bool:
    """악보 기호/장식선이 글자로 오인식된 것을 거른다: 글자(한글/영문/숫자)가 절반 이상이어야 한다."""
    return len(_WORDCH.findall(t)) >= max(1, (len(t.replace(" ", "")) + 1) // 2)


def select_rows(lines: list[OcrLine], image_h: float, ratio: float = 0.6, min_conf: float = 0.5,
                  min_h_frac: float = 0.02, image_w: float | None = None) -> str:
    """lines -> 가사 문자열(줄바꿈 구분). ratio: 가장 큰 글자 줄 높이의 이 비율 이상만 채택.

    화면 위/아래 가장자리 띠(9%)에 있는 짧고 상대적으로 작은 줄(로고·쪽번호·워터마크)은 높이가 비슷해 보여도 버린다.
    기준 높이는 '확실한 글자 줄'(2글자 이상, 신뢰도 0.6 이상)의 최대값이다. 악보 기호처럼 크지만 글자가 아닌 잡음이
    기준을 끌어올려 진짜 가사가 탈락하는 일을 막는다."""
    kept = []
    for ln in lines:
        t = clean_line(ln.text)
        if not t or ln.conf < min_conf or ln.h < min_h_frac * image_h or not _is_text_like(t):
            continue
        kept.append(OcrLine(t, ln.x, ln.y, ln.w, ln.h, ln.conf, ln.ink0, ln.ink1, ln.cw, ln.chars, ln.spaced))
    if not kept:
        return []
    rows = group_rows(kept)
    heights = [max(l.h for l in r) for r in rows]
    solid = [h for r, h in zip(rows, heights)
             if len(_WORDCH.findall(row_text(r))) >= 2 and min(l.conf for l in r) >= 0.6]
    ref = max(solid) if solid else max(heights)
    thr = ref * ratio

    def furniture(r, h) -> bool:
        cy = sum(l.cy for l in r) / len(r)
        width = max(l.x + l.w for l in r) - min(l.x for l in r)
        return ((cy < 0.09 * image_h or cy > 0.91 * image_h) and h < 0.9 * ref
                and (image_w is None or width < 0.4 * image_w))

    return [(clean_line(row_text(r)), min(l.conf for l in r)) for r, h in zip(rows, heights)
            if h >= thr and not furniture(r, h) and len(_WORDCH.findall(row_text(r))) >= 2]


def select_lyrics(*a, **k) -> str:
    return "\n".join(t for t, _ in select_rows(*a, **k) if t)


_ODD = re.compile(r"[^가-힣0-9\s.,!?'\"~:;()\-·…’‘“”]")


def review_flags(rows: list[tuple[str, float]], strict_conf: float = 0.9) -> list[str]:
    """1단 자동 검수: OCR 가사에서 사람이 확인해야 할 의심 사유 (비어 있으면 통과)."""
    flags: list[str] = []
    texts = [t for t, _ in rows if t]
    if not texts:
        return ["가사 없음"]
    cmin = min(c for _, c in rows)
    if cmin < strict_conf:
        flags.append(f"신뢰도 낮음 {cmin:.0%}")
    joined = "".join(texts)
    if _ODD.search(joined):
        flags.append("이상한 글자")
    if len(joined.replace(" ", "")) < 4:
        flags.append("너무 짧음")
    if len(texts) > 4:
        flags.append("줄 수 많음")
    if len(texts) > 1 and min(len(t.replace(" ", "")) for t in texts) < 3:
        flags.append("짧은 줄")
    if len(joined.replace(" ", "")) > 80:
        flags.append("너무 김")
    return flags
