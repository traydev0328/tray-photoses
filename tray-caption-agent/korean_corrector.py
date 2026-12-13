"""한국어 띄어쓰기·오타·문법 교정 엔진 (트랙 2) — 순수 표준 라이브러리.

악보 슬라이드를 OCR 하면 박자·음표·자간 때문에 띄어쓰기가 붙거나 끊기고,
비슷한 글자로 오인식된다. 이 모듈은 그 결과를 방송용 한국어 문장으로 되돌린다.

    >>> from korean_corrector import correct_korean_line
    >>> correct_korean_line("가장 귀한 곳이바로 이곳 이라")
    '가장 귀한 곳이 바로 이곳이라'

동작 방식
---------
1. 정규화: 자모 분해 없이 NFC, 제로폭 문자/탭 정리, 음절 사이 하이픈(`가-득해`) 제거.
   **기존 띄어쓰기는 믿지 않는다** — 구간(마침표·쉼표 등) 안의 공백을 모두 지우고 아래 DP 로 다시 붙인다.
2. 어절 분할(DP/Viterbi): 한글 음절열을 비용 최소로 어절 경계에서 자른다.
   - 어절 후보: 고정 어휘, 명사+조사(최대 2개)+서술격, 용언 어간+어미(최대 3개, 보조용언 포함)
   - 사전에 없는 어절은 '미지어' 비용으로 받아들이고, 나중에 오타 교정 대상이 된다.
   - 앞 어절의 종류(맨 명사/명사+조사/용언/미지어)를 상태로 두고, 맨 명사가 연달아 오는
     분할에 벌점을 준다 (`죽음 십자가` X → `죽은 십자가` O, `가득 네` X → `가득하네` O).
3. 오타·환각 보정: 사전에 없는 어절을 한 글자 자모 혼동(ㄷ/ㄴ, ㅁ/ㅂ, ㅡ/ㅗ …)으로만 고쳐 보고
   자주 쓰는 어절이 되면 바꾼다(`드림니다`→`드립니다`, `듣아난`→`돋아난`).
   조사만 남은 어절(`나의 를삶을` 의 `를`)은 문법적으로 설 수 없으므로 지운다.
4. 문장부호 결합: 쉼표·마침표는 앞말에 붙이고 뒤에 한 칸, 괄호·따옴표는 안쪽을 붙인다.

비용 모델
--------
비용 = -log(확률) 의 근사. 어절 하나마다 `BASE_WORD`, 어휘 등급(A~E)만큼 더하고,
긴 복합어에는 약간의 보너스를 준다(띄어쓰기 단위가 길수록 한 단어일 확률이 높다).
조사·어미는 어절 안에서만 붙으므로 어절을 새로 시작하는 것보다 싸다.

외부 패키지 없음, 어휘는 같은 폴더의 `ko_vocab.json`(PyInstaller 에서는 _MEIPASS).
한 줄 교정은 보통 2~3ms (같은 줄은 캐시로 즉시).
"""
from __future__ import annotations

import functools
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Iterable

__all__ = [
    "correct_korean_line",
    "correct_korean_lines",
    "correct_korean_text",
    "load_vocabulary",
    "vocabulary_stats",
    "has_hangul",
]


# ---------------------------------------------------------------------------
# 한글 자모 유틸 (완성형 <-> 자모)
# ---------------------------------------------------------------------------
_SBASE = 0xAC00
_SLAST = 0xD7A3
_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_JONG = " ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"
_CHO_I = {c: i for i, c in enumerate(_CHO)}
_CHO_I.update({"ㄳ": 9, "ㄵ": 2, "ㄶ": 2, "ㄺ": 1, "ㄻ": 5, "ㄼ": 5, "ㄽ": 5,
               "ㄾ": 5, "ㄿ": 17, "ㅀ": 5, "ㅄ": 7})          # 겹받침 첫 자리 대체
_JUNG_I = {c: i for i, c in enumerate(_JUNG)}
_JONG_I = {c: i for i, c in enumerate(_JONG)}


def is_hangul(ch: str) -> bool:
    return bool(ch) and _SBASE <= ord(ch) <= _SLAST


def _decompose(ch: str) -> tuple[str, str, str]:
    i = ord(ch) - _SBASE
    return _CHO[i // 588], _JUNG[(i % 588) // 28], _JONG[i % 28]


def _compose(cho: str, jung: str, jong: str = " ") -> str | None:
    try:
        return chr(_SBASE + (_CHO_I[cho] * 21 + _JUNG_I[jung]) * 28 + _JONG_I[jong])
    except KeyError:
        return None


def _last_jong(word: str) -> str:
    return _decompose(word[-1])[2] if word and is_hangul(word[-1]) else " "


# 아/어 결합(모음 축약) 표: (앞 모음, 뒤 모음) -> 결과 모음
_CONTRACT = {
    ("ㅏ", "ㅏ"): "ㅏ", ("ㅑ", "ㅏ"): "ㅑ", ("ㅓ", "ㅓ"): "ㅓ", ("ㅕ", "ㅓ"): "ㅕ",
    ("ㅐ", "ㅏ"): "ㅐ", ("ㅔ", "ㅓ"): "ㅔ", ("ㅗ", "ㅏ"): "ㅘ", ("ㅜ", "ㅓ"): "ㅝ",
    ("ㅣ", "ㅓ"): "ㅕ", ("ㅡ", "ㅓ"): "ㅓ", ("ㅚ", "ㅓ"): "ㅙ", ("ㅟ", "ㅓ"): "ㅝ",
    ("ㅠ", "ㅓ"): "ㅠ", ("ㅛ", "ㅏ"): "ㅛ", ("ㅢ", "ㅓ"): "ㅔ",
}


def _harmony_vowel(word: str) -> str:
    """어간 끝 모음에 맞는 아/어."""
    if not word or not is_hangul(word[-1]):
        return "ㅓ"
    _, jung, _ = _decompose(word[-1])
    return "ㅏ" if jung in ("ㅏ", "ㅗ", "ㅑ", "ㅘ") else "ㅓ"


# ---------------------------------------------------------------------------
# 활용(어미 결합)
# ---------------------------------------------------------------------------
@functools.lru_cache(maxsize=131072)
def _fuse(cur: str, typ: str, irr: str | None = None, surf: str = "") -> str | None:
    """현재 표면 `cur` 뒤에 어미를 붙인 새 표면을 만든다. 불가능하면 None.

    typ: C(그대로 붙임) A(아/어) N(ㄴ/은) L(ㄹ/을) M(ㅁ/음) P(ㅂ니다/습니다) EU(으…)
    irr: 불규칙 활용 등급 (ㄷ/ㅅ/ㄹ/ㅂ/르)
    """
    if not cur or not is_hangul(cur[-1]):
        return None
    if typ == "C":
        return cur + surf if surf else None
    cho, jung, jong = _decompose(cur[-1])
    head = cur[:-1]

    has_jong = jong != " "

    if typ == "EU":                                   # 으면/으니/으며/으소서 …
        if not surf.startswith("으"):
            return cur + surf
        rest = surf[1:]
        if irr == "ㄹ" and jong == "ㄹ":              # 살면(살+으면), 살며
            return cur + rest
        if has_jong:
            return cur + surf
        return cur + rest

    if typ == "A":                                    # 아/어 (모음 조화 + 축약)
        v = _harmony_vowel(cur)
        if irr == "ㄷ" and jong == "ㄷ":              # 듣어 -> 들어, 걷어 -> 걸어
            return head + _compose(cho, jung, "ㄹ") + _compose("ㅇ", v, " ")
        if irr == "ㅅ" and jong == "ㅅ":              # 짓어 -> 지어
            return head + _compose(cho, jung, " ") + _compose("ㅇ", v, " ")
        if irr == "ㅂ" and jong == "ㅂ":              # 돕아 -> 도와, 가깝아 -> 가까워
            base = head + _compose(cho, jung, " ")
            return base + _compose("ㅇ", "ㅘ" if v == "ㅏ" else "ㅝ", " ")
        if irr == "르" and cur.endswith("르") and len(cur) >= 2:   # 흐르어 -> 흘러
            pcho, pjung, _ = _decompose(cur[-2])
            return head[:-1] + _compose(pcho, pjung, "ㄹ") + _compose("ㄹ", v, " ")
        if has_jong:                                  # 받침 있음: 받아 / 먹어 / 살아
            return cur + _compose("ㅇ", v, " ")
        # 받침 없음: 모음 축약 (하+아 -> 해, 지우+어 -> 지워, 오+아 -> 와)
        if cho == "ㅎ" and jung == "ㅏ":               # 하 -> 해
            return head + _compose("ㅎ", "ㅐ", " ")
        merged = _CONTRACT.get((jung, v))
        if merged is None:
            return cur + _compose("ㅇ", v, " ")
        return head + _compose(cho, merged, " ")

    # N / L / M / P — 받침을 붙이는 어미
    if has_jong:
        if irr == "ㄹ" and jong == "ㄹ":               # 살+ㄴ -> 산, 살+ㅂ니다 -> 삽니다
            if typ == "L":
                return cur
            bare = head + _compose(cho, jung, " ")
            if typ == "P":
                return bare + _compose("ㅂ", "ㅣ", " ") + "니다"
            return _fuse(bare, typ)
        if irr == "ㅂ" and jong == "ㅂ":               # 아름답+ㄴ -> 아름다운
            bare = head + _compose(cho, jung, " ") + _compose("ㅇ", "ㅜ", " ")
            return _fuse(bare, typ)
        if irr == "ㄷ" and jong == "ㄷ":               # 듣+ㄴ -> 들은
            return _fuse(head + _compose(cho, jung, "ㄹ"), typ)
        tail = {"N": "은", "L": "을", "M": "음", "P": "습니다"}[typ]
        return cur + tail
    if typ == "P":
        return cur[:-1] + _compose(cho, jung, "ㅂ") + "니다"
    jt = {"N": "ㄴ", "L": "ㄹ", "M": "ㅁ"}[typ]
    return cur[:-1] + _compose(cho, jung, jt)


# ---------------------------------------------------------------------------
# 어휘 사전 + DP 분할기
# ---------------------------------------------------------------------------
_BASE_WORD = 1.0
_TIER = {"A": 0.0, "B": 1.3, "C": 2.8, "D": 4.4, "E": 5.6}
_MAX_WORD = 10
_MAX_NOUN = 10
_MAX_STEM = 10
_MAX_PART = 4
_MAX_TOK = 8
_MAX_CHAIN = 3
_CHAIN_PEN = 0.30
_UNK_BASE = 9.0
_UNK_PER = 1.8
_REPAIR_MAX = 4.6
# 어절 끝에 홀로 붙은 한 글자 보조용언은 새 낱말(주 영광)일 가능성이 커서 벌점을 준다
_FINAL_PEN = {"주": 2.2, "보": 1.8, "두": 1.8, "놓": 1.8, "나": 1.6, "가": 1.6, "오": 1.6,
              "하": 2.0, "되": 1.6, "않": 0.8, "싶": 0.6}
_AFTER_D = {"N", "는", "겠", "던", "시", "았", "었", "왔", "갔", "리", "오", "가", "있", "L", "M"}
INF = float("inf")

# 두 번째 조사가 올 수 있는 앞 조사 / 붙을 수 있는 뒤 조사
_SECOND_AFTER = {"에서", "에게", "에게서", "께", "께서", "한테", "으로", "로", "부터", "까지",
                 "보다", "처럼", "마다", "에", "이랑", "랑", "하고", "으로서", "로서", "으로써", "들"}
_SECOND_PART = {"은", "는", "도", "만", "까지", "부터", "조차", "마저", "밖에"}
_M_PART = {"에", "으로", "로", "은", "는", "이", "가", "을", "를", "의", "도", "만",
           "에서", "부터", "까지", "과", "와", "으로서", "로서"}
_CASE_PART = {"이", "가", "을", "를", "은", "는", "의", "에", "에게", "에서", "으로", "로", "와", "과"}

# 자모 혼동표 (OCR 이 헷갈리는 짝) — 오타 교정 후보 생성에만 쓴다
_CONFUSE = {
    "cho": {"ㄱ": "ㅋㄷ", "ㄴ": "ㄷㅁ", "ㄷ": "ㄴㅌㄹ", "ㄹ": "ㄷㄴ", "ㅁ": "ㄴㅂ", "ㅂ": "ㅁㅍ",
            "ㅅ": "ㅆㅈㅊ", "ㅈ": "ㅊㅅ", "ㅊ": "ㅈㅅ", "ㅋ": "ㄱ", "ㅌ": "ㄷ", "ㅍ": "ㅂ", "ㅎ": "ㅇ"},
    "jung": {"ㅏ": "ㅓㅑ", "ㅓ": "ㅏㅕ", "ㅗ": "ㅜㅡ", "ㅜ": "ㅗㅡ", "ㅡ": "ㅗㅜ", "ㅣ": "ㅓ",
             "ㅐ": "ㅔㅏ", "ㅔ": "ㅐㅓ", "ㅑ": "ㅏㅕ", "ㅕ": "ㅓㅑ", "ㅛ": "ㅠㅗ", "ㅠ": "ㅛㅜ",
             "ㅘ": "ㅝ", "ㅝ": "ㅘ", "ㅟ": "ㅚ", "ㅚ": "ㅟ"},
    "jong": {" ": "ㄴㅇ", "ㄴ": "ㅇㅁ", "ㅇ": "ㄴ", "ㅁ": "ㅂㄴ", "ㅂ": "ㅁ", "ㄱ": "ㅋ", "ㄷ": "ㅅ",
             "ㅅ": "ㄷㅆ", "ㄹ": "ㅇ", "ㅆ": "ㅅ", "ㅋ": "ㄱ", "ㅌ": "ㄷ", "ㅍ": "ㅂ", "ㄺ": "ㄱ", "ㄻ": "ㅁ"},
}


def _fuse_variants(cur: str, typ: str, irr: str | None = None, surf: str = "") -> list[str]:
    """활용형 후보들. 모음 축약은 두 표기가 모두 쓰인다(이루어 / 이뤄)."""
    out: list[str] = []
    f = _fuse(cur, typ, irr, surf)
    if f == cur and typ == "A":
        out.append(cur)                      # 지나 + 아 -> 지나 (축약이 항등인 경우)
    elif f and f != cur:
        out.append(f)
    if typ == "A" and cur and is_hangul(cur[-1]) and _last_jong(cur) == " ":
        alt = cur + _compose("ㅇ", _harmony_vowel(cur), " ")
        if alt and alt not in out:
            out.append(alt)
    return out


def _append(cur: str, surf: str, irr: str | None) -> str:
    """자음 어미 붙이기. ㄹ 받침은 ㄴ 앞에서 떨어진다(붙들+네 -> 붙드네)."""
    if (irr == "ㄹ" and _last_jong(cur) == "ㄹ" and surf and is_hangul(surf[0])
            and _decompose(surf[0])[0] in ("ㄴ", "ㅅ")):
        cho, jung, _ = _decompose(cur[-1])
        return cur[:-1] + _compose(cho, jung, " ") + surf
    return cur + surf


def _is_ha_syllable(ch: str) -> bool:
    """명사 뒤에 붙어 '-하다' 활용을 만드는 첫 음절인가 (하/한/함/합/해/했)."""
    if not is_hangul(ch):
        return False
    cho, jung, jong = _decompose(ch)
    if cho != "ㅎ":
        return False
    return jung == "ㅏ" or (jung == "ㅐ" and jong == "ㅆ")


def _realizations(stem: str, irr: str | None) -> frozenset:
    """어간 끝 음절이 활용으로 바뀔 수 있는 표면들 (가지치기용)."""
    out = {stem[-1]}
    for typ in ("A", "N", "L", "M", "P"):
        f = _fuse(stem, typ, irr)
        if f and len(f) >= len(stem):
            out.add(f[len(stem) - 1])
    if irr == "ㄹ" and _last_jong(stem) == "ㄹ":
        cho, jung, _ = _decompose(stem[-1])
        bare = _compose(cho, jung, " ")
        if bare:
            out.add(bare)
    return frozenset(out)


def _provisional_ok(s: str, start: int, cand: str) -> bool:
    """cand 의 마지막 음절만 빼고 입력과 맞으면, 뒤 어미가 그 음절을 확정해 줄 수 있다."""
    if not cand:
        return False
    last = cand[-1]
    if not is_hangul(last) or _last_jong(cand) != " ":
        return False
    return s.startswith(cand[:-1], start)


def _trie_add(trie: dict, key: str, val) -> None:
    node = trie
    for ch in key:
        node = node.setdefault(ch, {})
    slot = node.get("")
    if slot is None:
        node[""] = val if isinstance(val, list) else [val]
    elif isinstance(val, list):
        slot.extend(val)
    else:
        slot.append(val)


def _walk(trie: dict, s: str, start: int, maxlen: int):
    """trie 를 따라가며 (끝 위치, 값목록) 을 낸다."""
    node = trie
    i = start
    n = len(s)
    while i < n and i - start < maxlen:
        node = node.get(s[i])
        if node is None:
            return
        i += 1
        slot = node.get("")
        if slot is not None:
            yield i, slot


def _word_cost(tier: str, word: str) -> float:
    bonus = min(1.5, 0.3 * (len(word) - 1))
    return _BASE_WORD + _TIER.get(tier, _TIER["C"]) - bonus


class _Lexicon:
    """어휘 트라이와 교정 규칙. 프로세스 당 한 번만 만든다."""

    def __init__(self, data: dict):
        self.noun: dict = {}
        self.word: dict = {}
        self.verb: dict = {}
        self.stem: dict = {}                           # 어간[:-1] -> [(어간, 비용, 불규칙)]
        self.part: dict = {}
        self.end: dict = {}
        self.eu_full: dict = {}                        # 으… 어미 trie (받침 뒤)
        self.eu_bare: dict = {}                        # 으… 어미 trie (모음 뒤, 으 생략형)
        self.end_list: list[tuple[str, float]] = []    # (표면, 비용) — 자음/모음 어미·보조용언
        self.prov_end: list[tuple[str, float]] = []    # 잠정 상태에서 이어 볼 한 음절 어미
        self.alt_end: list[tuple[str, float]] = []     # ㄹ 탈락처럼 표면이 달라지는 어미
        self.stem1: dict[str, list] = {}               # 한 음절 어간 색인 (표면 첫 음절 -> 어간들)
        self.abstract: dict[str, float] = {}           # ㄴ/ㄹ/ㅁ/ㅂ니다
        self.irregular: dict[str, str] = dict(data.get("irregular") or {})
        self.typos: dict[str, str] = dict(data.get("typos") or {})
        self.pron: set[str] = set(data.get("pronouns") or [])
        self.first_syl: dict[str, frozenset] = {}
        self.part_surfaces: set[str] = set()
        self._parse_cache: dict[str, tuple[float, str]] = {}

        for tier, items in (data.get("nouns") or {}).items():
            for w in items:
                _trie_add(self.noun, w, (None, _word_cost(tier, w)))
        for tier, items in (data.get("words") or {}).items():
            for w in items:
                _trie_add(self.word, w, (None, _word_cost(tier, w)))
        for tier, items in (data.get("verbs") or {}).items():
            for w in items:
                _trie_add(self.verb, w, (None, _word_cost(tier, w)))
                irr = self.irregular.get(w)
                cost = _word_cost(tier, w)
                real = _realizations(w, irr)
                self.first_syl[w] = real
                if len(w) == 1:
                    for syl in real:
                        self.stem1.setdefault(syl, []).append((w, cost, irr))
                else:
                    _trie_add(self.stem, w[:-1], (w, cost, irr))

        for cons, vowel, tier in data.get("particles") or []:
            c = _BASE_WORD + _TIER.get(tier, _TIER["C"]) - 0.9      # 붙어 있으니 어절 비용은 0
            cost = max(0.25, c - _BASE_WORD)
            cop = cons in ("이", "이라", "이다", "이란", "이라는", "이며", "이고", "입니다",
                           "입니까", "이야", "이에요", "이므로", "이시")
            if cons == vowel:
                _trie_add(self.part, cons, (cons, cost, "any", cop))
                self.part_surfaces.add(cons)
            else:
                _trie_add(self.part, cons, (cons, cost, "C", cop))
                _trie_add(self.part, vowel, (vowel, cost, "V", cop))
                self.part_surfaces.update((cons, vowel))

        self.part_surfaces -= {"인", "임", "일"}     # 서술격 꼴은 낱말 속 '인'(인자)과 겹쳐 지우면 안 된다

        for surf, typ, tier in data.get("endings") or []:
            cost = _BASE_WORD * 0.35 + _TIER.get(tier, _TIER["C"]) * 0.55
            cost = max(0.25, cost)
            if typ == "EU":
                _trie_add(self.eu_full, surf, (surf, cost))
                _trie_add(self.eu_bare, surf[1:], (surf, cost))
            elif surf == "":
                self.abstract[typ] = cost
            else:
                _trie_add(self.end, surf, (surf, cost))
                self.end_list.append((surf, cost))
                if len(surf) == 1 and is_hangul(surf) and _last_jong(surf) == " ":
                    self.prov_end.append((surf, cost))
                if is_hangul(surf[0]) and _decompose(surf[0])[0] in ("ㄴ", "ㅅ"):
                    self.alt_end.append((surf, cost))

    # -- 후보 생성 ---------------------------------------------------------
    def candidates(self, s: str, i: int) -> list[tuple[int, float, bool, str]]:
        out: list[tuple[int, float, bool, str]] = []
        for end, items in _walk(self.word, s, i, _MAX_WORD):
            for _t, c in items:
                out.append((end, c, True, "W"))
        for end, items in _walk(self.noun, s, i, _MAX_NOUN):
            for _t, c in items:
                kind = "W" if s[i:end] in self.pron else "NB"
                out.append((end, c, True, kind))
                self._josa_chain(s, end, c, 0, None, out)
                if end < len(s) and _is_ha_syllable(s[end]):   # 명사+하 복합어 (찬송하-, 사랑하-, 기도하-)
                    self._ending_chain(s, i, s[i:end] + "하", c + 0.5, 0, None, out, "", False)
        self._verb_candidates(s, i, out)
        return out

    def _verb_candidates(self, s: str, i: int, out: list) -> None:
        """어간은 마지막 음절이 활용으로 바뀌므로(귀하->귀한, 지우->지워, 맡기시->맡기신)
        앞부분만 입력과 맞춰 보고 나머지는 '만들어서' 대조한다."""
        n = len(s)
        if i < n:
            for st, c, irr in self.stem1.get(s[i], ()):
                self._ending_chain(s, i, st, c, 0, irr, out, "", False)
        for k, items in _walk(self.stem, s, i, _MAX_STEM):
            prefix = s[i:k]
            if k >= n:
                continue
            for st, c, irr in items:
                if s[k] not in self.first_syl.get(st, ()):
                    continue
                self._ending_chain(s, i, prefix + st[-1], c, 0, irr, out, "", False)

    def _josa_chain(self, s: str, pos: int, cost: float, depth: int, prev: str | None,
                    out: list, only: set[str] | None = None) -> None:
        jong = _last_jong(s[:pos])
        for end, items in _walk(self.part, s, pos, _MAX_PART):
            for surf, c, need, cop in items:
                if only is not None and surf not in only:
                    continue
                if need == "C" and jong == " ":
                    continue
                if need == "V" and jong not in (" ", "ㄹ"):
                    continue
                if depth >= 1:
                    if cop:
                        cop = False          # 둘째 자리의 '이'는 서술격이 아니라 주격 조사로 본다
                    if not (prev == "들" and surf in _CASE_PART) and not (
                            prev in _SECOND_AFTER and surf in _SECOND_PART):
                        continue
                nc = cost + c + (0.0 if depth == 0 else _CHAIN_PEN)
                out.append((end, nc, True, "NP"))
                if depth == 0:
                    self._josa_chain(s, end, nc, 1, surf, out, only)

    def _ending_chain(self, s: str, start: int, cur: str, cost: float, depth: int,
                      irr: str | None, out: list, prev: str = "", prov: bool = False) -> None:
        """`cur`(지금까지 만든 표면) 뒤에 어미/보조용언을 붙여 본다.

        prov=True 는 '마지막 음절이 아직 확정되지 않은' 상태다. 예: `맡기시` 는 입력 `맡기신` 의
        접두가 아니지만 뒤에 ㄴ 이 붙으면 `맡기신` 이 된다. 이런 상태에서는 음절을 확정하는
        어미(ㄴ/ㄹ/ㅁ/ㅂ니다)만 이어 볼 수 있다.
        """
        if cost > 7.0:                       # 이미 비싼 어절은 더 늘리지 않는다 (탐색 한계)
            return
        ok_full = s.startswith(cur, start)
        base_end = start + len(cur)

        def step(ncur: str, nc: float, label: str, allow_same: bool = False) -> None:
            if allow_same:
                if not s.startswith(ncur, start):
                    return
                out.append((start + len(ncur), nc, True, "V"))
                if label == "M":                                  # 찬송함 + 으로
                    self._josa_chain(s, start + len(ncur), nc, 0, None, out, _M_PART)
                if depth + 1 < _MAX_CHAIN:
                    self._ending_chain(s, start, ncur, nc, depth + 1, irr, out, label, False)
                return
            ok = s.startswith(ncur, start)
            if not ok and not _provisional_ok(s, start, ncur):
                return
            if ok:
                nc2 = nc + _FINAL_PEN.get(label, 0.0)
                out.append((start + len(ncur), nc2, True, "V"))
                if label == "M":                                  # 믿음으로 / 찬송함으로
                    self._josa_chain(s, start + len(ncur), nc2, 0, None, out, _M_PART)
            if depth + 1 < _MAX_CHAIN:
                self._ending_chain(s, start, ncur, nc, depth + 1, irr, out, label, not ok)

        pen = 0.0 if depth == 0 else _CHAIN_PEN

        # 1) 음절을 확정하는 어미: 아/어 · ㄴ · ㄹ · ㅁ · ㅂ니다
        for typ, tc in self.abstract.items():
            if prov and typ == "A":
                continue          # 잠정 상태에서는 받침을 붙이는 어미만 의미가 있다
            variants = _fuse_variants(cur, typ, irr)
            if typ == "L" and not variants and _last_jong(cur) == "ㄹ":
                step(cur, cost + tc + pen, typ, allow_same=True)   # 관형형 ㄹ: 살, 갈, 할
                continue
            for fused in variants:
                step(fused, cost + tc + pen, typ, allow_same=(fused == cur))
        if prov:
            return

        # 2) 으… 어미 (으면/으니/으소서 …). 표면이 이어지므로 접두가 맞을 때만 본다.
        if ok_full:
            # 받침 있으면 '으면', 없으면 '면' 꼴 — 두 trie 로 입력에서 바로 찾는다
            trie = self.eu_full if _last_jong(cur) != " " else self.eu_bare
            for end, items in _walk(trie, s, base_end, _MAX_TOK):
                for surf, tc in items:
                    step(s[start:end], cost + tc + pen, surf)

        if ok_full:
            # 3) 표면이 그대로 이어지는 어미는 입력에서 바로 찾는다 (가장 흔한 길)
            for end, items in _walk(self.end, s, base_end, _MAX_TOK):
                for surf, tc in items:
                    if surf == "다" and prev not in _AFTER_D:
                        continue
                    step(s[start:end], cost + tc + pen, surf)
            # 4) 표면이 달라지는 어미(ㄹ 탈락: 붙들+네) 몇 개만 따로
            # ㄹ 탈락처럼 표면이 달라지는 어미는 ㄹ 어간에서만, 그 외에는 한 음절 어미만
            for surf, tc in (self.alt_end if irr == "ㄹ" else self.prov_end):
                if surf == "다" and prev not in _AFTER_D:
                    continue
                step(_append(cur, surf, irr), cost + tc + pen, surf)
            return

        # 5) 잠정 상태: 한 음절짜리 모음 어미만 이어 볼 수 있다 (시/주/보/하/오/가 …)
        for surf, tc in self.prov_end:
            if surf == "다" and prev not in _AFTER_D:
                continue
            step(_append(cur, surf, irr), cost + tc + pen, surf)

    # -- 검사/교정 ---------------------------------------------------------
    def parse_cost(self, w: str) -> tuple[float, str]:
        """한 어절 전체를 하나로 읽을 때의 최소 비용과 종류(known/unknown)."""
        hit = self._parse_cache.get(w)
        if hit is not None:
            return hit
        best = (INF, "unknown")
        if w and all(map(is_hangul, w)):
            for end, cost, known, _kind in self.candidates(w, 0):
                if end == len(w) and cost < best[0]:
                    best = (cost, "known" if known else "unknown")
        if len(self._parse_cache) > 20000:
            self._parse_cache.clear()
        self._parse_cache[w] = best
        return best

    def is_known(self, w: str) -> bool:
        return self.parse_cost(w)[1] == "known"

    def fix_word(self, w: str) -> str:
        """사전에 없는 어절을 한 글자 자모 혼동으로만 고쳐 본다 (보수적)."""
        if not w or len(w) < 2 or len(w) > 8:
            return w
        fixed = self.typos.get(w)
        if fixed:
            return fixed
        if self.parse_cost(w)[0] < INF:
            return w
        best: tuple[float, str] | None = None
        for idx, ch in enumerate(w):
            if not is_hangul(ch):
                continue
            cho, jung, jong = _decompose(ch)
            opts = []
            for alt in _CONFUSE["cho"].get(cho, ""):
                opts.append(_compose(alt, jung, jong))
            for alt in _CONFUSE["jung"].get(jung, ""):
                opts.append(_compose(cho, alt, jong))
            for alt in _CONFUSE["jong"].get(jong, ""):
                opts.append(_compose(cho, jung, alt))
            for cand_ch in opts:
                if not cand_ch or cand_ch == ch:
                    continue
                cand = w[:idx] + cand_ch + w[idx + 1:]
                cost, kind = self.parse_cost(cand)
                if kind == "known" and cost <= _REPAIR_MAX and (best is None or cost < best[0]):
                    best = (cost, cand)
        return best[1] if best else w


# ---------------------------------------------------------------------------
# 어휘 로드
# ---------------------------------------------------------------------------
_DEF_PATH = Path(__file__).with_name("ko_vocab.json")
_LEX: _Lexicon | None = None
_LEX_PATH: Path | None = None
_LINE_CACHE: dict[str, str] = {}


def vocab_path() -> Path:
    if getattr(sys, "frozen", False):                 # PyInstaller onefile
        return Path(getattr(sys, "_MEIPASS", _DEF_PATH.parent)) / "ko_vocab.json"
    return _DEF_PATH


def load_vocabulary(path: str | Path | None = None, force: bool = False) -> _Lexicon:
    global _LEX, _LEX_PATH
    p = Path(path) if path else vocab_path()
    if _LEX is not None and not force and _LEX_PATH == p:
        return _LEX
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    _LEX = _Lexicon(data)
    _LEX_PATH = p
    _LINE_CACHE.clear()
    return _LEX


def _lex() -> _Lexicon:
    if _LEX is None:
        load_vocabulary()
    return _LEX  # type: ignore[return-value]


def vocabulary_stats() -> dict:
    lx = _lex()
    return {"nouns": _trie_size(lx.noun), "words": _trie_size(lx.word), "verbs": _trie_size(lx.verb),
            "path": str(_LEX_PATH)}


def _trie_size(t: dict, _memo=None) -> int:
    n = 1 if "" in t else 0
    for k, v in t.items():
        if k != "":
            n += _trie_size(v)
    return n


# ---------------------------------------------------------------------------
# 정규화
# ---------------------------------------------------------------------------
_ZW = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u00ad]")
_WS = re.compile(r"\s+")
_HYPHEN_INSIDE = re.compile(r"(?<=[가-힣])[ \t]*[-–—―−]{1,2}[ \t]*(?=[가-힣])")
_JAMO_NOISE = re.compile(r"(?:(?<=\s)|^)[ㄱ-ㅎㅏ-ㅣ|ㅣ]+(?=\s|$)")
_ODD = re.compile(r"[|ㅣ丨_`\\]+")


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "")
    t = _ZW.sub("", t).replace("\t", " ").replace("\u3000", " ")
    t = _WS.sub(" ", t).strip()
    t = _HYPHEN_INSIDE.sub("", t)               # 악보 음절 잇기: 가-득해 -> 가득해
    t = _ODD.sub(" ", t)                        # 세로막대 오인식
    t = _JAMO_NOISE.sub(" ", t)                 # 홀로 남은 자모
    return _WS.sub(" ", t).strip()


def has_hangul(text: str) -> bool:
    return any(is_hangul(c) for c in text or "")


# ---------------------------------------------------------------------------
# DP 분할
# ---------------------------------------------------------------------------
def _bigram_pen(prev: str, cur: str) -> float:
    """앞 어절 종류에 따른 벌점. 맨 명사 뒤에 맨 명사가 오는 분할은 실제로 드물다
    (죽음 십자가 X, 죽은 십자가 O / 가득 네 X, 가득하네 O)."""
    if prev == "NB" and cur == "NB":
        return 0.9
    if prev == "NP" and cur == "NB":
        return 0.25
    if prev == "NB" and cur == "V":
        return 0.35
    return 0.0


_KINDS = ("W", "NB", "NP", "V", "U")
_PEN = {a: {b: _bigram_pen(a, b) for b in _KINDS} for a in _KINDS}


def _segment(text: str) -> list[tuple[str, bool]]:
    """한글 음절열 -> [(어절, 사전에_없음)] ."""
    lx = _lex()
    n = len(text)
    dp = [{k: INF for k in _KINDS} for _ in range(n + 1)]
    bp: list[dict[str, tuple[int, str] | None]] = [{k: None for k in _KINDS} for _ in range(n + 1)]
    dp[0]["W"] = 0.0
    for i in range(n):
        cur_dp = dp[i]
        if min(cur_dp.values()) == INF:
            continue
        reach = [(kp, b) for kp, b in cur_dp.items() if b != INF]
        for end, cost, known, kind in lx.candidates(text, i):
            dst = dp[end]
            for kp, base in reach:
                c = base + cost + _PEN[kp][kind]
                if c < dst[kind] - 1e-9:
                    dst[kind] = c
                    bp[end][kind] = (i, kp)
        for L in range(1, min(6, n - i) + 1):
            dst = dp[i + L]
            for kp, base in reach:
                c = base + _UNK_BASE + _UNK_PER * L + _PEN[kp]["U"]
                if c < dst["U"] - 1e-9:
                    dst["U"] = c
                    bp[i + L]["U"] = (i, kp)
    end_kind = min(dp[n].items(), key=lambda kv: kv[1])
    if end_kind[1] == INF:
        return [(text, False)]
    words: list[tuple[str, bool]] = []
    j, kj = n, end_kind[0]
    while j > 0:
        snap = bp[j][kj]
        if snap is None:
            words.append((text[:j], False))
            break
        i, kp = snap
        words.append((text[i:j], kj not in ("U",)))
        j, kj = i, kp
    words.reverse()
    return words


def _postprocess(words: list[tuple[str, bool]]) -> list[str]:
    lx = _lex()
    out: list[str] = []
    for w, known in words:
        if not w:
            continue
        if not known and len(words) > 1 and w in lx.part_surfaces:
            continue                              # 문법적으로 설 수 없는 조사 조각 (OCR 환각) -> 버린다
        if not known:
            w = lx.fix_word(w)
        out.append(w)
    return out or [w for w, _ in words]


def _correct_run(run: str) -> list[str]:
    lx = _lex()
    for bad, good in lx.typos.items():             # 명시적 오타 표 (드림니다 -> 드립니다)
        if bad in run:
            run = run.replace(bad, good)
    return _postprocess(_segment(run))


# ---------------------------------------------------------------------------
# 문장부호 결합
# ---------------------------------------------------------------------------
_OPEN = "([{（「『〈《“‘<"
_CLOSE = ")]}）」』〉》”’>"
_STOP = ",.!?;:…·、。？！，；：~"
_LATIN = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?|[0-9]+(?:[.,][0-9]+)*[%]?")


def _pieces(text: str) -> list[tuple[str, str]]:
    """줄 -> [('ko'|'lat'|'punct', 조각)]. 한글 조각 안의 공백은 경계로 치지 않는다(DP 가 다시 정한다)."""
    out: list[tuple[str, str]] = []
    buf = ""
    kind = None

    def flush():
        nonlocal buf, kind
        if buf:
            out.append((kind or "punct", buf))
        buf = ""
        kind = None

    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            if kind == "ko":
                i += 1
                continue                    #한글 조각 안의 공백은 버리고 이어 읽는다
            flush()
            i += 1
            continue
        if is_hangul(ch):
            k = "ko"
        elif ch.isalnum():
            k = "lat"
        else:
            k = "punct"
        if k == "lat":
            flush()
            m = _LATIN.match(text, i)
            out.append(("lat", m.group(0)))
            i = m.end()
            continue
        if k != kind:
            flush()
            kind = k
        buf += ch
        i += 1
    flush()
    return out


def _join(pieces: list[tuple[str, str]]) -> str:
    buf: list[str] = []
    prev: tuple[str, str] | None = None
    for kind, txt in pieces:
        if kind == "punct":
            # 문장부호 덩어리를 낱개로 나눠 규칙 적용
            for ch in txt:
                if prev is None:
                    buf.append(ch)
                elif ch in _OPEN:
                    buf.append((" " if prev[0] in ("ko", "lat") and prev[1] and prev[1][-1] in _STOP else "") + ch)
                elif ch in _CLOSE or ch in _STOP:
                    buf.append(ch)
                elif ch in "-–—―":
                    buf.append(" " + ch + " ")
                else:
                    buf.append(ch)
                prev = ("punct", ch)
            continue
        need_space = False
        if prev is not None:
            if prev[0] == "punct":
                last = prev[1][-1:] if prev[1] else ""
                need_space = last not in _OPEN
            else:
                need_space = True
        if need_space and buf and not buf[-1].endswith(" "):
            buf.append(" ")
        buf.append(txt)
        prev = (kind, txt)
    s = "".join(buf)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([,.!?;:…·、。？！，；：~)\]}>])", r"\1", s)
    s = re.sub(r"([(\[{<「『〈《“‘])\s+", r"\1", s)
    return s


# ---------------------------------------------------------------------------
# 공개 API
# ---------------------------------------------------------------------------
def correct_korean_line(text: str) -> str:
    """한 줄(가사 한 줄)의 띄어쓰기·오타를 바로잡는다."""
    if not text:
        return ""
    hit = _LINE_CACHE.get(text)
    if hit is not None:
        return hit
    t = normalize(text)
    if not has_hangul(t):
        _LINE_CACHE[text] = t
        return t
    out: list[tuple[str, str]] = []
    for kind, txt in _pieces(t):
        if kind == "ko":
            out.append(("ko", " ".join(_correct_run(txt))))
        else:
            out.append((kind, txt))
    res = _join(out)
    if len(_LINE_CACHE) > 1024:
        _LINE_CACHE.clear()
    _LINE_CACHE[text] = res
    return res


def correct_korean_lines(lines: Iterable[str]) -> list[str]:
    """여러 줄(슬라이드 가사 전체)을 교정한다. 줄 수와 순서는 그대로."""
    return [correct_korean_line(ln) for ln in lines]


def correct_korean_text(text: str) -> str:
    """여러 줄 문자열을 줄 단위로 교정한다."""
    return "\n".join(correct_korean_lines((text or "").splitlines()))


if __name__ == "__main__":                        # 간단한 수동 확인용
    import sys as _sys

    args = _sys.argv[1:]
    if args and args[0] == "--stats":
        print(vocabulary_stats())
    elif args:
        for a in args:
            print(correct_korean_line(a))
    else:
        for line in _sys.stdin.read().splitlines():
            print(correct_korean_line(line))
