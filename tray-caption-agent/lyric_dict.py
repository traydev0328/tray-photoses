"""가사 사전: 같은 PPT 에 글자(텍스트)로 들어 있는 가사 줄 + 사용자가 직접 넣은 가사로 OCR 결과를 교정한다.

찬양 PPT 는 같은 가사가 여러 번(미리보기 박스, 다른 슬라이드의 글자 가사, 반복되는 후렴) 나온다. OCR 이 한두 글자를 틀리게(예: 고추→고주) 읽어도,
사전에 거의 같은 줄이 있으면 그 줄로 바꾼다 (띄어쓰기도 사전의 것을 쓴다).
규칙 (잘못 고치는 것을 막기 위해 보수적):
  - 공백/숫자 머리/기호를 뺀 글자열의 유사도가 snap_ratio(기본 0.84) 이상이고 길이 차이가 20% 이하일 때만 교체
  - 완전히 같으면(공백 무시) 사전의 띄어쓰기를 그대로 사용
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_NUMHEAD = re.compile(r"^\s*(?:\(?\d{1,3}[.)\]:]|[①-⑳]|[♪♬♩♫])\s*")
_KEEP = re.compile(r"[가-힣A-Za-z0-9]")


def norm(t: str) -> str:
    return "".join(_KEEP.findall(t or ""))


def clean_dict_line(t: str) -> str:
    t = _NUMHEAD.sub("", (t or "").strip())
    return re.sub(r"\s+", " ", t).strip()


class LyricDict:
    def __init__(self, snap_ratio: float = 0.84, min_chars: int = 4):
        self.snap_ratio = snap_ratio
        self.min_chars = min_chars
        self._lines: dict[str, str] = {}          # norm -> 표시용 줄(띄어쓰기 포함)
        self._user: set[str] = set()

    def __len__(self) -> int:
        return len(self._lines)

    def add(self, lines, user: bool = False) -> int:
        n = 0
        for raw in lines:
            for part in str(raw).splitlines():
                t = clean_dict_line(part)
                k = norm(t)
                if len(k) < self.min_chars or len(k) > 80:
                    continue
                if k not in self._lines or user:             # 사용자 사전이 우선
                    self._lines[k] = t
                    n += 1
                if user:
                    self._user.add(k)
        return n

    def clear_auto(self) -> None:
        for k in [k for k in self._lines if k not in self._user]:
            del self._lines[k]

    def snap_line(self, text: str) -> tuple[str, bool]:
        k = norm(text)
        if len(k) < self.min_chars or not self._lines:
            return text, False
        hit = self._lines.get(k)
        if hit is not None:
            return (hit, hit != text)
        best, best_r = None, 0.0
        n = len(k)
        thr = self.snap_ratio - 0.06 if n >= 8 else self.snap_ratio + 0.02      # 긴 줄은 약간 느슨하게, 짧은 줄은 엄격하게
        for cand, disp in self._lines.items():
            m = len(cand)
            if abs(m - n) > 0.2 * max(m, n):
                continue
            sm = SequenceMatcher(None, k, cand, autojunk=False)
            if sm.real_quick_ratio() < thr or sm.quick_ratio() < thr:
                continue
            r = sm.ratio()
            if r > best_r:
                best, best_r = disp, r
        if best is not None and best_r >= thr:
            return best, True
        return text, False

    def snap(self, text: str) -> str:
        """여러 줄 가사: 줄마다 교정."""
        if not text or not self._lines:
            return text
        return "\n".join(self.snap_line(l)[0] for l in text.split("\n"))
