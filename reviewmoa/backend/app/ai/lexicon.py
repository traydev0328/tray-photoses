"""한국어 감성/측면(aspect) 사전과 문장 단위 분석 (통계 기반 폴백의 핵심)."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

POS = ["좋", "맛있", "만족", "추천", "친절", "훌륭", "최고", "깔끔", "빠르", "빨리", "저렴", "가성비", "대박", "감동", "예쁘", "편하", "편해", "편리",
       "쉬워", "푸짐", "신선", "재방문", "완벽", "뛰어", "몰입", "탄탄", "재밌", "재미있", "여운", "믿음", "전문적", "오래가", "기대 이상", "강추",
       "넉넉", "합리적", "쾌적", "든든", "꼼꼼"]
NEG = ["별로", "아쉽", "실망", "불친절", "비싸", "느리", "느려", "불편", "최악", "후회", "냄새", "고장", "불량", r"짜(서|고|요|다|지|증)", "싱겁", "부담",
       "힘들", "지루", "허무", "소음", "발열", "아깝", "어렵", "불만", r"웨이팅이? ?(너무|길)", r"너무 길", r"양이 적", r"적어서", "못 미치", "지쳤", "상했",
       "헷갈", "짜증", "엉망", "시끄럽"]
POS_PHRASE = re.compile(r"(문제 ?없|흠잡을 데 ?없|나무랄 데 ?없|부담 ?없|걱정 ?없|후회 ?(는 )?없|불만 ?없|불편 ?(함|한 점) ?없)")
NEGATION_AFTER = re.compile(r"^.{0,4}?(지 ?않|지 ?못|진 ?않|지는 ?않)")
NEG_FLIP_AFTER = re.compile(r"^.{0,4}?(지 ?않|지 ?못|없|안 )")
_pos_re = [re.compile(p) for p in POS]
_neg_re = [re.compile(p) for p in NEG]

ASPECTS = {
    "가격": ["가격", "가성비", "비싸", "저렴", "값", "요금", "비용", "부담", "합리적"],
    "품질": ["품질", "마감", "퀄리티", "내구", "튼튼", "불량", "고장", "재료", "신선"],
    "응대/서비스": ["친절", "응대", "서비스", "직원", "상담", "불친절", "전문적"],
    "배송/포장": ["배송", "포장", "도착", "택배"],
    "맛/양": ["맛", "간이", "짜", "싱겁", "양이", "푸짐", "음식"],
    "분위기/시설": ["분위기", "인테리어", "시설", "깔끔", "청결", "주차", "웨이팅", "대기", "예약", "쾌적"],
    "성능": ["성능", "속도", "배터리", "소음", "발열", "화질", "음질"],
    "디자인": ["디자인", "예쁘", "색상", "크기"],
    "연출/스토리": ["스토리", "연출", "전개", "결말", "영상미", "음악", "러닝타임", "연기", "배우", "몰입"],
    "사용성": ["사용", "편해", "편하", "불편", "설명서", "쉬워", "어려"],
}

SPLIT = re.compile(r"[.!?…\n]+|(?<=[요다죠음])\s{2,}")
STOP = set("정말 너무 진짜 그냥 완전 매우 아주 그리고 하지만 그래서 때문 이번 우리 제가 저는 있는 없는 하는 같아요 입니다 합니다 후기 리뷰 사용 이용 구매 방문 생각 정도 이것 그것 다른 많이 조금 다시 처음 오늘 하나".split())
VERB_END = re.compile(r"(요|다|죠|서|고|며|네|음|함|임|는데|지만|으나|니다|지|라|이라|이다|던|은데|인데)$")
JOSA = re.compile(r"(은|는|이|가|을|를|의|도|에|로|와|과)$")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in SPLIT.split(text) if len(s.strip()) >= 4]


def polarity(sentence: str) -> int:
    """+1 긍정 / -1 부정 / 0 중립. 부정어(‘좋지 않다’)·이중부정(‘불편하지 않다’) 처리."""
    s = sentence
    pos = len(POS_PHRASE.findall(s))
    s = POS_PHRASE.sub(" ", s)
    neg = 0
    taken: list[tuple[int, int]] = []  # 부정어가 차지한 구간(‘불편’ 속 ‘편하’ 이중 집계 방지)
    for rx in _neg_re:
        for m in rx.finditer(s):
            taken.append((m.start(), m.end() + 1))
            if NEG_FLIP_AFTER.match(s[m.end():]):
                pos += 1
            else:
                neg += 1
    for rx in _pos_re:
        for m in rx.finditer(s):
            if any(a <= m.start() < b for a, b in taken):
                continue
            if NEGATION_AFTER.match(s[m.end():]):
                neg += 1
            else:
                pos += 1
    return (pos > neg) - (pos < neg)


def review_sentiment(text: str) -> tuple[str, int, int]:
    p = n = 0
    for s in sentences(text) or [text]:
        v = polarity(s)
        p += v > 0
        n += v < 0
    label = "pos" if p > n else "neg" if n > p else "neu"
    return label, p, n


def aspect_stats(texts: list[str]) -> dict[str, dict]:
    st: dict[str, dict] = defaultdict(lambda: {"pos": 0, "neg": 0, "pos_ex": [], "neg_ex": []})
    for t in texts:
        for s in sentences(t):
            v = polarity(s)
            if v == 0:
                continue
            for asp, words in ASPECTS.items():
                if any(w in s for w in words):
                    key = "pos" if v > 0 else "neg"
                    st[asp][key] += 1
                    if len(st[asp][key + "_ex"]) < 2:
                        st[asp][key + "_ex"].append(s[:90])
    return st


def top_pros_cons(texts: list[str], k: int = 3) -> tuple[list[dict], list[dict]]:
    st = aspect_stats(texts)
    pros = sorted(((a, d) for a, d in st.items() if d["pos"] > d["neg"]), key=lambda x: x[1]["pos"] - x[1]["neg"], reverse=True)[:k]
    cons = sorted(((a, d) for a, d in st.items() if d["neg"] > 0 and d["neg"] >= d["pos"] * 0.5), key=lambda x: x[1]["neg"], reverse=True)[:k]
    mk = lambda a, d, key, suf: {"title": f"{a} {suf}", "count": d[key], "evidence": d[key + "_ex"][0] if d[key + "_ex"] else ""}  # noqa: E731
    return [mk(a, d, "pos", "만족") for a, d in pros], [mk(a, d, "neg", "아쉬움") for a, d in cons]


def keywords(texts: list[str], exclude: str = "", k: int = 10) -> list[dict]:
    ex = set(re.findall(r"[가-힣A-Za-z0-9]{2,}", exclude.lower()))
    df: Counter = Counter()
    for t in texts:
        seen = set()
        for tok in re.findall(r"[가-힣A-Za-z0-9]{2,}", t):
            if VERB_END.search(tok):
                continue  # 서술어 조각은 키워드가 아님 (조사 제거보다 먼저 검사)
            if len(tok) >= 3 and JOSA.search(tok):
                tok = JOSA.sub("", tok)
            if len(tok) < 2 or tok in STOP or tok.lower() in ex or tok[0].isdigit():
                continue
            seen.add(tok)
        df.update(seen)
    return [{"word": w, "count": c} for w, c in df.most_common(k) if c >= 2]


def estimate_rating(pos: int, neg: int) -> float:
    return round(1 + 4 * (pos + 1) / (pos + neg + 2), 2)
