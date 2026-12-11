"""어뷰징(가짜 리뷰) 1차 통계 필터. 원본은 지우지 않고 '플래그+신뢰도'만 붙인다."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..crawler.base import RawReview

FLAGS = {
    "duplicate": ("반복·복붙 의심", 0.70),
    "too_short": ("내용이 너무 짧음", 0.25),
    "promo": ("광고·협찬성", 0.50),
    "author_burst": ("동일 작성자 다수 작성", 0.40),
    "date_burst": ("특정 날짜 집중 작성", 0.35),
    "spam_chars": ("반복 문자·도배", 0.30),
}
PROMO = re.compile(r"(협찬|제공받|원고료|체험단|광고|소정의|서포터즈|#ad|파트너스 활동)")
SPAM = re.compile(r"(.)\1{5,}|[!?]{5,}|(ㅋ{6,})|(ㅠ{6,})")


def _norm(t: str) -> str:
    return re.sub(r"[^0-9a-zA-Z가-힣]", "", t.lower())


def _shingles(t: str, n: int = 3) -> set[str]:
    t = _norm(t)
    return {t[i:i + n] for i in range(max(1, len(t) - n + 1))}


def analyze(reviews: list[RawReview]) -> list[dict]:
    n = len(reviews)
    flags: list[set[str]] = [set() for _ in reviews]
    sh = [_shingles(r.text) for r in reviews]

    # 반복 문장: 정규화 후 완전 일치 또는 3-gram Jaccard >= 0.8
    for i in range(n):
        for j in range(i + 1, n):
            a, b = sh[i], sh[j]
            if not a or not b:
                continue
            if len(a & b) / len(a | b) >= 0.8:
                flags[i].add("duplicate")
                flags[j].add("duplicate")

    by_author: dict[str, list[int]] = defaultdict(list)
    by_day: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, r in enumerate(reviews):
        if r.author:
            by_author[(r.source + "|" + r.author)].append(i)
        if r.date:
            by_day[(r.source, r.date)].append(i)
        if len(_norm(r.text)) < 8:
            flags[i].add("too_short")
        if PROMO.search(r.text):
            flags[i].add("promo")
        if SPAM.search(r.text):
            flags[i].add("spam_chars")
    for idxs in by_author.values():
        if len(idxs) >= 4:
            days = Counter(reviews[i].date for i in idxs)
            if days.most_common(1)[0][1] >= 3:
                for i in idxs:
                    flags[i].add("author_burst")
    for idxs in by_day.values():
        if len(idxs) >= 6 and len(idxs) / max(n, 1) >= 0.10:
            for i in idxs:
                flags[i].add("date_burst")

    out = []
    for i, r in enumerate(reviews):
        keep = 1.0
        for f in flags[i]:
            keep *= 1 - FLAGS[f][1]
        susp = round(1 - keep, 3)
        out.append({
            "idx": i,
            "flags": [{"code": f, "label": FLAGS[f][0]} for f in sorted(flags[i])],
            "suspicion": susp,
            "trust": round(100 * (1 - susp)),
            "suspect": susp >= 0.5,
        })
    return out


def stat_trust_score(marks: list[dict]) -> float:
    return round(sum(m["trust"] for m in marks) / len(marks), 1) if marks else 0.0
