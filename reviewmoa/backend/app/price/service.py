"""가격 모듈: 제품은 최저가+추이 그래프, 비상품은 분야별 맞춤 지표로 자동 대체."""
from __future__ import annotations

import re
import statistics
from datetime import timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crawler.base import Collected
from ..models import PriceSnapshot

KEYWORD_PRICE = re.compile(r"(인당|1인|한 ?명당?|관람료|티켓|예매|요금|비용|가격)\D{0,6}?(\d{1,3}(?:,\d{3})+|\d{4,6})\s?원")
MAN_PRICE = re.compile(r"(인당|1인|한 ?명당?|관람료|요금|비용)\D{0,6}?(\d+(?:\.\d)?)\s?만\s?원")
METRIC_LABEL = {"food": "1인당 가격대", "movie": "평균 관람료", "service": "평균 이용 요금"}


def metric_block(category: str, texts: list[str]) -> dict | None:
    label = METRIC_LABEL.get(category)
    if not label:
        return None
    vals: list[int] = []
    for t in texts:
        for m in KEYWORD_PRICE.finditer(t):
            vals.append(int(m.group(2).replace(",", "")))
        for m in MAN_PRICE.finditer(t):
            vals.append(int(float(m.group(2)) * 10000))
    vals = [v for v in vals if 1000 <= v <= 1_000_000]
    if len(vals) < 3:
        return None  # 표본이 부족하면 숨김 (추정으로 채우지 않는다)
    return {
        "type": "metric", "label": label, "unit": "원",
        "value": int(statistics.median(vals)), "min": min(vals), "max": max(vals), "sample": len(vals),
        "note": "리뷰 본문에서 언급된 금액의 중앙값",
    }


def product_block(db: Session, qnorm: str, col: Collected, record: bool = True) -> dict | None:
    if not col.prices:
        return None  # 가격 매칭 실패 → 섹션 자동 숨김
    by_mall: dict[str, object] = {}
    for p in sorted(col.prices, key=lambda x: x.price):
        by_mall.setdefault(p.mall or "알 수 없음", p)
    malls = list(by_mall.values())[:5]
    low = malls[0]
    if record and not col.is_demo:
        db.add(PriceSnapshot(query_norm=qnorm, lowest_price=low.price, mall=low.mall))
        db.commit()
    return {
        "type": "product",
        "lowest": {"price": low.price, "mall": low.mall, "title": low.title, "url": low.url},
        "malls": [{"mall": m.mall, "price": m.price, "url": m.url} for m in malls],
        "demo_history": col.is_demo,
    }


def history(db: Session, qnorm: str, col: Collected | None = None) -> list[dict]:
    if col is not None and col.price_history:
        return col.price_history
    rows = db.scalars(select(PriceSnapshot).where(PriceSnapshot.query_norm == qnorm).order_by(PriceSnapshot.captured_at)).all()
    return [{"t": r.captured_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M"), "price": r.lowest_price} for r in rows][-60:]
