"""데모 소스: API 키 없이도 전체 파이프라인을 돌려볼 수 있게 하는 **합성 데이터** 생성기.

실제 리뷰가 아닙니다. 같은 검색어는 항상 같은 결과가 나오며(결정적), UI에는 '데모 데이터' 배너가 표시됩니다.
어뷰징 필터 시연을 위해 일부러 광고성/복붙/집중 작성 리뷰를 섞어 둡니다.
"""
from __future__ import annotations

import hashlib
import random
from datetime import date, timedelta

from .base import Collected, PriceItem, RawReview, SourceStatus

POS = {
    "product": ["성능이 정말 좋고 만족합니다", "배송이 빠르고 포장도 꼼꼼했어요", "가성비가 훌륭해서 추천해요", "디자인이 예쁘고 마감이 깔끔합니다",
                "배터리가 오래가서 편해요", "사용법이 쉬워서 편하게 쓰고 있어요", "품질이 기대 이상이라 대만족입니다"],
    "food": ["맛이 정말 좋아요 재방문 의사 있습니다", "직원분들이 친절해서 기분 좋게 먹었어요", "분위기가 좋고 인테리어가 깔끔해요",
             "양이 푸짐하고 가성비가 좋아요", "음식이 빨리 나와서 만족했습니다", "재료가 신선하고 맛있어요 추천합니다"],
    "movie": ["연출이 훌륭하고 몰입감이 최고였어요", "배우들의 연기가 감동적이었습니다", "스토리가 탄탄해서 끝까지 재밌게 봤어요",
              "영상미가 뛰어나서 극장에서 보길 추천해요", "음악이 정말 좋아서 여운이 남아요"],
    "service": ["상담이 친절하고 설명이 자세했어요", "시설이 깔끔하고 만족스러웠습니다", "예약이 편하고 대기가 짧아서 좋았어요",
                "결과가 만족스러워서 추천합니다", "직원분들이 전문적이고 믿음이 가요"],
    "other": ["전반적으로 만족합니다 추천해요", "품질이 좋고 깔끔해서 마음에 들어요", "친절하고 빠르게 처리해주셨어요"],
}
NEG = {
    "product": ["가격이 비싸서 아쉽습니다", "배송이 너무 느려서 실망했어요", "초기 불량이 있어서 교환했어요", "소음이 커서 불편했어요",
                "설명서가 불친절해서 헷갈렸어요", "발열이 심해서 별로였어요"],
    "food": ["가격이 비싸서 부담스러웠어요", "웨이팅이 너무 길어서 힘들었어요", "음식이 짜고 간이 세서 아쉬웠어요",
             "직원이 불친절해서 기분이 상했어요", "주차가 불편해서 별로였어요", "양이 적어서 실망했어요"],
    "movie": ["스토리가 지루하고 전개가 느려서 아쉬웠어요", "결말이 허무해서 실망했습니다", "러닝타임이 너무 길어서 지쳤어요",
              "기대에 못 미치는 연출이라 별로였어요"],
    "service": ["대기시간이 너무 길어서 불편했어요", "가격이 비싸서 부담스러웠습니다", "응대가 불친절해서 실망했어요", "예약이 어려워서 아쉬웠어요"],
    "other": ["가격이 비싸서 아쉬워요", "응대가 불친절해서 실망했습니다", "기대보다 별로였어요"],
}
PRICE_TALK = {
    "food": ["인당 {p}원 정도 나왔어요", "1인 {p}원 수준이라 합리적이에요", "한 명당 {p}원 정도 들었습니다"],
    "movie": ["관람료 {p}원이 아깝지 않았어요", "예매 {p}원 주고 봤는데 만족해요", "티켓 {p}원 정도예요"],
    "service": ["이용 요금 {p}원 정도였어요", "비용은 {p}원 나왔습니다"],
}
BASE_PRICE = {"food": (9000, 32000, 1000), "movie": (13000, 17000, 500), "service": (20000, 90000, 5000)}
FILLER = ["{n}개월 정도 이용해 봤어요", "지인 추천으로 알게 됐어요", "{n}번째 이용인데 느낌이 비슷해요", "주말에 시간 내서 다녀왔어요",
          "솔직하게 느낀 점만 적어요", "비교해 보다가 결정했어요", "처음엔 반신반의했어요", "{n}일 전에 경험했습니다", "가족들 반응도 괜찮았어요",
          "다른 후기들도 참고했어요", "퇴근하고 들러봤습니다", "{n}주 정도 써보고 남겨요"]
SPAM_PROMO = "소정의 원고료를 받고 제공받아 작성한 솔직 후기입니다 정말 좋아요 강력 추천드립니다"
SPAM_DUP = "대박 최고 완전 강추 무조건 사세요 후회 없어요 최고예요"
SOURCES = {
    "product": ["데모 블로그", "데모 쇼핑몰", "데모 커뮤니티"],
    "food": ["데모 블로그", "데모 지도", "데모 커뮤니티"],
    "movie": ["데모 블로그", "데모 영화평", "데모 커뮤니티"],
    "service": ["데모 블로그", "데모 지도", "데모 커뮤니티"],
    "other": ["데모 블로그", "데모 커뮤니티"],
}


def seed_of(*parts: str) -> int:
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:12], 16)


def collect(query: str, category: str, want_candidates: bool = True) -> Collected:
    cat = category if category in POS else "other"
    rnd = random.Random(seed_of(query, cat))
    today = date.today()
    sources = SOURCES[cat]
    pos_ratio = rnd.uniform(0.45, 0.85)  # 검색어별로 평판이 다르게
    out = Collected(is_demo=True)
    n = rnd.randint(55, 80)
    for i in range(n):
        positive = rnd.random() < pos_ratio
        sents = [rnd.choice(POS[cat] if positive else NEG[cat])]
        if rnd.random() < 0.55:  # 반대 의견 섞기
            sents.append(rnd.choice(NEG[cat] if positive else POS[cat]))
        if cat in PRICE_TALK and rnd.random() < 0.35:
            lo, hi, step = BASE_PRICE[cat]
            p = rnd.randrange(lo, hi + 1, step)
            sents.append(rnd.choice(PRICE_TALK[cat]).format(p=f"{p:,}"))
        sents.insert(rnd.randint(0, len(sents)), rnd.choice(FILLER).format(n=rnd.randint(1, 30)))
        base = 4.4 if positive else 2.2
        rating = round(min(5, max(1, rnd.gauss(base, 0.6))) * 2) / 2
        src = rnd.choice(sources)
        d = today - timedelta(days=rnd.randint(1, 240))
        out.reviews.append(RawReview(src, f"{query} " + ". ".join(sents) + ".", f"user{rnd.randint(100, 999)}",
                                     rating if src != sources[0] else None, d.isoformat(), f"https://example.invalid/demo/{i}"))
    # 어뷰징 시연용 합성 리뷰
    burst = today - timedelta(days=3)
    for k in range(6):
        out.reviews.append(RawReview(sources[-1], SPAM_DUP, "bot_a", 5.0, burst.isoformat(), f"https://example.invalid/demo/spam{k}"))
    for k in range(3):
        out.reviews.append(RawReview(sources[0], f"{query} {SPAM_PROMO}", f"promo{k}", 5.0, (today - timedelta(days=9 + k)).isoformat(), ""))
    rnd.shuffle(out.reviews)

    for s in sources:
        out.statuses.append(SourceStatus(s, True, sum(1 for r in out.reviews if r.source == s)))

    if cat == "product":
        base_price = rnd.randrange(30000, 900000, 1000)
        malls = ["데모몰A", "데모몰B", "데모마켓", "데모스토어", "데모플러스"]
        for m in malls:
            out.prices.append(PriceItem(m, int(base_price * rnd.uniform(1.0, 1.25)), f"{query} ({m})", ""))
        hist, price = [], base_price * 1.15
        for d in range(60, -1, -3):
            price = max(base_price * 0.8, price * rnd.uniform(0.96, 1.025))
            hist.append({"t": (today - timedelta(days=d)).isoformat(), "price": int(price)})
        hist[-1]["price"] = min(p.price for p in out.prices)
        out.price_history = hist
    if want_candidates:
        suffix = {"product": ["라이트", "프로", "맥스"], "food": ["2호점", "본점", "별관"], "movie": ["2편", "프리퀄", "스핀오프"]}.get(cat, ["A", "B", "C"])
        out.candidates = [f"{query} {s}" for s in suffix]
    return out
