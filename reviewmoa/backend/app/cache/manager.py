from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import CACHE_TTL_HOURS
from ..models import ReportCache


def normalize(q: str) -> str:
    return re.sub(r"\s+", " ", q.strip().lower())[:200]


def ttl_for(category: str) -> timedelta:
    return timedelta(hours=CACHE_TTL_HOURS.get(category, 72))


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def is_fresh(row: ReportCache, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    return now - _aware(row.created_at) < ttl_for(row.category)


def get(db: Session, qnorm: str, category: str | None = None) -> ReportCache | None:
    """category 지정 시 그 카테고리 캐시, 미지정(자동 검색)이면 '자동 판단'으로 만든 최신 캐시만.
    한 사용자의 수동 보정이 다른 사용자의 자동 검색 결과를 바꾸지 않게 한다."""
    stmt = select(ReportCache).where(ReportCache.query_norm == qnorm)
    if category:
        stmt = stmt.where(ReportCache.category == category)
    rows = db.scalars(stmt.order_by(ReportCache.created_at.desc())).all()
    if not category:
        rows = [r for r in rows if r.payload.get("category", {}).get("auto", True)]
    return rows[0] if rows else None


def get_by_id(db: Session, rid: int) -> ReportCache | None:
    return db.get(ReportCache, rid)


def put(db: Session, qnorm: str, category: str, payload: dict) -> ReportCache:
    row = db.scalar(select(ReportCache).where(ReportCache.query_norm == qnorm, ReportCache.category == category))
    now = datetime.now(timezone.utc)
    if row:
        row.payload, row.created_at = payload, now
    else:
        row = ReportCache(query_norm=qnorm, category=category, payload=payload, created_at=now)
        db.add(row)
    db.commit()
    db.refresh(row)
    return row


def save_payload(db: Session, row: ReportCache, payload: dict) -> None:
    row.payload = dict(payload)  # 새 dict 로 교체해야 JSON 변경이 감지됨
    db.commit()
