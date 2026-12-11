"""검색어 카테고리 자동 판단: 규칙(무료·즉시) → 소스 신호 → (애매할 때만) LLM."""
from __future__ import annotations

import re

from . import llm

KW = {
    "food": ["맛집", "카페", "식당", "레스토랑", "치킨", "피자", "파스타", "라멘", "국밥", "삼겹살", "고깃집", "베이커리", "빵집", "초밥", "스시",
             "떡볶이", "햄버거", "횟집", "술집", "이자카야", "브런치", "디저트", "곱창", "냉면", "분식", "족발", "보쌈", "커피", "맥주", "와인바", "뷔페"],
    "movie": ["영화", "드라마", "시리즈", "개봉", "감독", "주연", "넷플릭스", "시즌", "애니", "애니메이션", "예고편", "OTT", "웹툰", "다큐"],
    "service": ["병원", "의원", "치과", "한의원", "학원", "헬스", "필라테스", "미용실", "네일", "호텔", "숙소", "펜션", "리조트", "이사", "인테리어",
                "클리닉", "피부과", "렌탈", "구독", "수리", "세탁", "여행", "항공", "보험", "은행", "앱", "서비스", "요금제", "통신사", "고시원", "공유오피스"],
    "product": ["노트북", "이어폰", "헤드폰", "청소기", "냉장고", "세탁기", "에어컨", "모니터", "키보드", "마우스", "스마트폰", "폰", "아이폰", "갤럭시",
                "태블릿", "tv", "카메라", "선풍기", "가습기", "공기청정기", "로봇", "화장품", "세럼", "크림", "샴푸", "운동화", "신발", "가방", "시계",
                "의자", "책상", "매트리스", "침대", "텐트", "자전거", "에어팟", "버즈", "워치", "ssd", "gpu", "그래픽카드", "충전기", "보조배터리", "프라이어", "밥솥"],
}
MODEL_RE = re.compile(r"(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9\-]{3,}")  # S24, WH-1000XM5 같은 모델명 패턴
LABELS = {"product", "food", "movie", "service", "other"}


def rule_scores(q: str) -> dict[str, int]:
    ql = q.lower()
    sc = {k: sum(2 for w in ws if w.lower() in ql) for k, ws in KW.items()}
    if MODEL_RE.search(q):
        sc["product"] += 1
    return sc


def classify(query: str, hints: dict | None = None) -> tuple[str, float, str]:
    """(category, confidence 0~1, method) 반환."""
    sc = rule_scores(query)
    best = max(sc, key=sc.get)
    top = sc[best]
    if top >= 2 and sorted(sc.values())[-2] < top:
        return best, 0.9 if top >= 4 else 0.8, "rule"
    if hints:
        loc = " ".join(hints.get("local_categories", []))
        if "음식" in loc or "카페" in loc:
            return "food", 0.75, "source-signal"
        if hints.get("shop_hits", 0) >= 20:
            return "product", 0.6, "source-signal"
    if llm.available():
        try:
            res = llm.generate_json(
                f'검색어 "{query}"는 다음 중 무엇을 찾는 검색인가? product(제품), food(맛집/카페), movie(영화/드라마), service(병원/숙박/학원 등 서비스), other. '
                '{"category": "...", "confidence": 0~1} JSON으로만 답하세요.'
            )
            cat = res.get("category") if isinstance(res, dict) else None
            if cat in LABELS:
                return cat, float(res.get("confidence", 0.7)), "llm"
        except llm.LLMUnavailable:
            pass
    if top >= 1:
        return best, 0.5, "rule-weak"
    return "other", 0.3, "default"
