from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import security, service
from ..ai import llm
from ..cache import manager as cache
from ..config import CATEGORIES, settings
from ..crawler import NoSourceError, naver
from ..db import get_db
from ..models import Favorite, PriceAlert, SearchHistory, User

router = APIRouter(prefix="/api")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------- 인증 (선택적 로그인) ----------
def current_user(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> User | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    uid = security.read_token(authorization[7:])
    return db.get(User, uid) if uid else None


def require_user(u: User | None = Depends(current_user)) -> User:
    if not u:
        raise HTTPException(401, "로그인이 필요합니다.")
    return u


class Cred(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=128)


@router.post("/auth/register")
def register(c: Cred, db: Session = Depends(get_db)):
    if not EMAIL.match(c.email):
        raise HTTPException(422, "이메일 형식이 올바르지 않습니다.")
    u = User(email=c.email.lower(), password_hash=security.hash_password(c.password))
    db.add(u)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "이미 가입된 이메일입니다.")
    return {"token": security.make_token(u.id), "email": u.email}


@router.post("/auth/login")
def login(c: Cred, db: Session = Depends(get_db)):
    u = db.scalar(select(User).where(User.email == c.email.lower()))
    if not u or not security.verify_password(c.password, u.password_hash):
        raise HTTPException(401, "이메일 또는 비밀번호가 올바르지 않습니다.")
    return {"token": security.make_token(u.id), "email": u.email}


@router.get("/auth/me")
def me(u: User = Depends(require_user)):
    return {"email": u.email}


# ---------- 검색/리포트 ----------
def _public(payload: dict, rid: int, from_cache: bool, db: Session, level: str) -> dict:
    p = service.with_live_price(db, payload)
    out = {k: p[k] for k in ("query", "category", "generated_at", "is_demo", "ai", "notices", "sources", "summary")}
    out.update(id=rid, from_cache=from_cache, has_compare=True)
    if level == "detail":
        out["detail"] = p["detail"]
    return out


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=100), category: str | None = None, refresh: bool = False,
           db: Session = Depends(get_db), user: User | None = Depends(current_user)):
    q = q.strip()
    if not q:
        raise HTTPException(422, "검색어를 입력해 주세요.")
    if category and category not in CATEGORIES:
        raise HTTPException(422, f"category 는 {list(CATEGORIES)} 중 하나여야 합니다.")
    try:
        payload, rid, from_cache = service.build_report(db, q, category, refresh)
    except NoSourceError as e:
        raise HTTPException(503, str(e))
    except service.NoDataError as e:
        raise HTTPException(404, str(e))
    if user:
        db.add(SearchHistory(user_id=user.id, query=q, category=payload["category"]["key"]))
        db.commit()
    return _public(payload, rid, from_cache, db, "summary")


def _row(db: Session, rid: int):
    row = cache.get_by_id(db, rid)
    if not row:
        raise HTTPException(404, "리포트를 찾을 수 없습니다. 다시 검색해 주세요.")
    return row


@router.get("/reports/{rid}/detail")
def detail(rid: int, db: Session = Depends(get_db)):
    row = _row(db, rid)
    return _public(row.payload, row.id, True, db, "detail")


@router.get("/reports/{rid}/compare")
def compare(rid: int, db: Session = Depends(get_db)):
    _row(db, rid)
    return service.build_compare(db, rid)


# ---------- 내 기능 (로그인 시) ----------
class FavIn(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    category: str


@router.get("/me/favorites")
def favorites(u: User = Depends(require_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Favorite).where(Favorite.user_id == u.id).order_by(Favorite.created_at.desc())).all()
    return [{"id": r.id, "query": r.query, "category": r.category} for r in rows]


@router.post("/me/favorites")
def add_favorite(f: FavIn, u: User = Depends(require_user), db: Session = Depends(get_db)):
    if f.category not in CATEGORIES:
        raise HTTPException(422, "알 수 없는 카테고리")
    db.add(Favorite(user_id=u.id, query=f.query, category=f.category))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()  # 이미 있으면 멱등 처리
    return {"ok": True}


@router.delete("/me/favorites/{fid}")
def del_favorite(fid: int, u: User = Depends(require_user), db: Session = Depends(get_db)):
    r = db.get(Favorite, fid)
    if not r or r.user_id != u.id:
        raise HTTPException(404, "없는 항목")
    db.delete(r)
    db.commit()
    return {"ok": True}


@router.get("/me/history")
def history(u: User = Depends(require_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(SearchHistory).where(SearchHistory.user_id == u.id).order_by(SearchHistory.created_at.desc()).limit(30)).all()
    return [{"id": r.id, "query": r.query, "category": r.category, "at": r.created_at.isoformat()} for r in rows]


@router.delete("/me/history")
def clear_history(u: User = Depends(require_user), db: Session = Depends(get_db)):
    for r in db.scalars(select(SearchHistory).where(SearchHistory.user_id == u.id)).all():
        db.delete(r)
    db.commit()
    return {"ok": True}


class AlertIn(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    target_price: float = Field(gt=0)


@router.get("/me/alerts")
def alerts(u: User = Depends(require_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(PriceAlert).where(PriceAlert.user_id == u.id)).all()
    return [{"id": r.id, "query": r.query, "target_price": r.target_price} for r in rows]


@router.post("/me/alerts")
def add_alert(a: AlertIn, u: User = Depends(require_user), db: Session = Depends(get_db)):
    db.add(PriceAlert(user_id=u.id, query=a.query, target_price=a.target_price))
    db.commit()
    return {"ok": True, "note": "웹 단계에서는 설정만 저장되며, 알림 발송은 앱 출시 시점에 도입됩니다."}


@router.delete("/me/alerts/{aid}")
def del_alert(aid: int, u: User = Depends(require_user), db: Session = Depends(get_db)):
    r = db.get(PriceAlert, aid)
    if not r or r.user_id != u.id:
        raise HTTPException(404, "없는 항목")
    db.delete(r)
    db.commit()
    return {"ok": True}


@router.get("/health")
def health():
    return {
        "ok": True,
        "mode": "naver" if naver.available() else ("demo" if settings.allow_demo_source else "no-source"),
        "llm": "gemini" if llm.available() else "disabled(statistical fallback)",
    }
