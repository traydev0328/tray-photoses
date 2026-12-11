"""리포트 조립 파이프라인: 수집 → (어뷰징 1차) → 요약(LLM|통계) → 가격 → 리포트."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from .ai import abuse, category as cat_mod, llm, summarizer
from .ai import lexicon as lx
from .cache import manager as cache
from .config import CATEGORIES
from .crawler import collect
from .crawler.base import Collected
from .price import service as price


class NoDataError(RuntimeError):
    pass


def _quotes(rows: list[dict]) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if not r["suspect"]:
            by[r["source"]].append(r)
    out = {}
    for src, rs in by.items():
        rs.sort(key=lambda r: (-r["trust"], -len(r["text"])))
        pick = [r for r in rs if r["sentiment"] == "pos"][:2] + [r for r in rs if r["sentiment"] == "neg"][:1]
        out[src] = [{k: r[k] for k in ("text", "author", "date", "url", "sentiment", "trust", "rating")} for r in (pick or rs[:2])]
    return out


def _sentiment_detail(rows: list[dict]) -> dict:
    def tally(rs):
        c = {"pos": 0, "neu": 0, "neg": 0}
        for r in rs:
            c[r["sentiment"]] += 1
        return c

    by_src: dict[str, list] = defaultdict(list)
    by_month: dict[str, list] = defaultdict(list)
    for r in rows:
        by_src[r["source"]].append(r)
        if r["date"]:
            by_month[r["date"][:7]].append(r)
    timeline = []
    for m in sorted(by_month)[-12:]:
        c = tally(by_month[m])
        tot = len(by_month[m])
        timeline.append({"month": m, "count": tot, "pos_rate": round(100 * c["pos"] / tot), "neg_rate": round(100 * c["neg"] / tot)})
    return {"overall": tally(rows), "by_source": [{"source": s, **tally(rs), "count": len(rs)} for s, rs in by_src.items()], "timeline": timeline}


def analyze_collected(query: str, category: str, col: Collected, use_ai: bool = True) -> dict:
    """수집 결과 → 요약/상세 dict. (DB 비의존: 비교 기능에서도 재사용)"""
    notices: list[str] = []
    marks = abuse.analyze(col.reviews)
    rows: list[dict] = []
    for r, m in zip(col.reviews, marks):
        senti, _, _ = lx.review_sentiment(r.text)
        rows.append({
            "id": m["idx"], "source": r.source, "text": r.text, "author": r.author, "rating": r.rating, "date": r.date, "url": r.url,
            "sentiment": senti, "flags": [f["label"] for f in m["flags"]], "flag_codes": [f["code"] for f in m["flags"]],
            "trust": m["trust"], "suspect": m["suspect"],
        })
    trusted = [r for r in rows if not r["suspect"]]
    if len(trusted) < 3:
        trusted = rows
        notices.append("신뢰할 수 있는 리뷰가 적어 전체 리뷰로 집계했습니다.")
    texts = [r["text"] for r in trusted]

    # --- 통계 기반(항상 계산: 폴백 겸 수치 근거)
    pros, cons = lx.top_pros_cons(texts)
    kws = lx.keywords(texts, exclude=query)
    tally = {"pos": 0, "neu": 0, "neg": 0}
    for r in trusted:
        tally[r["sentiment"]] += 1
    n = len(trusted)
    pos_pct = round(100 * tally["pos"] / n) if n else 0
    rated = [r["rating"] for r in trusted if r["rating"] is not None]
    raw_rated = [r.rating for r in col.reviews if r.rating is not None]
    if len(rated) >= 5:
        rating = {"value": round(sum(rated) / len(rated), 2), "basis": "reviews", "count": len(rated)}
    else:
        rating = {"value": lx.estimate_rating(tally["pos"], tally["neg"]), "basis": "estimated", "count": n}
    rating["raw_value"] = round(sum(raw_rated) / len(raw_rated), 2) if len(raw_rated) >= 5 else None
    stat_trust = abuse.stat_trust_score(marks)
    suspects = sum(1 for r in rows if r["suspect"])
    one_line = f"리뷰 {n}건 중 {pos_pct}%가 긍정적입니다." + (f" 장점: {pros[0]['title']}." if pros else "") + (f" 단점: {cons[0]['title']}." if cons else "")
    trust = {"score": stat_trust, "method": "statistical", "reason": "반복·광고·집중 작성 등 통계 필터 기반", "suspect_count": suspects, "total": len(rows)}

    # --- AI (요약 + 2차 신뢰도). 실패 시 위 통계 결과로 폴백
    ai = {"used": False, "note": ""}
    if use_ai:
        if llm.available():
            try:
                res = summarizer.analyze(query, category, [{"text": r["text"], "source": r["source"], "flags": r["flags"]} for r in rows])
                if res["pros"] or res["cons"]:
                    pros, cons = res["pros"] or pros, res["cons"] or cons
                if res["keywords"]:
                    kws = res["keywords"]
                if res["one_line"]:
                    one_line = res["one_line"]
                if res["trust_score"] is not None:
                    trust.update(score=round((stat_trust + res["trust_score"]) / 2, 1), method="hybrid",
                                 reason=res["trust_reason"] or trust["reason"], ai_score=res["trust_score"], stat_score=stat_trust)
                ai = {"used": True, "note": ""}
            except llm.LLMUnavailable as e:
                ai["note"] = f"AI 분석을 사용할 수 없어 통계 기반으로 생성했습니다 ({e})"
        else:
            ai["note"] = "LLM 키가 없거나 쿼터 대기 중이라 통계 기반 리포트입니다."
        if ai["note"]:
            notices.append(ai["note"])

    return {
        "summary": {"rating": rating, "positive_pct": pos_pct, "one_line": one_line, "pros": pros, "cons": cons, "keywords": kws, "trust": trust},
        "detail": {"sentiment": _sentiment_detail(trusted), "quotes": _quotes(rows), "reviews": rows},
        "ai": ai,
        "notices": notices,
    }


def build_report(db: Session, query: str, forced_category: str | None, refresh: bool = False) -> tuple[dict, int, bool]:
    """(payload, report_id, from_cache) 반환."""
    qn = cache.normalize(query)
    if forced_category and forced_category not in CATEGORIES:
        raise ValueError("알 수 없는 카테고리")

    if not refresh:
        row = cache.get(db, qn, forced_category)  # 보정 없음이면 최신 캐시(어느 카테고리든)
        if row and cache.is_fresh(row):
            return row.payload, row.id, True

    if forced_category:
        category, conf, method, auto = forced_category, 1.0, "manual", False
    else:
        # 소스 신호가 필요할 수 있어, 규칙으로 확정 안 되면 가벼운 1차 수집을 한 번 한다.
        category, conf, method = cat_mod.classify(query)
        if method in ("rule-weak", "default"):
            probe = collect(query, "unknown", want_candidates=False)
            category, conf, method = cat_mod.classify(query, probe.hints)
        auto = True
        row = cache.get(db, qn, category)
        if row and row.payload["category"].get("auto", True) and cache.is_fresh(row) and not refresh:
            return row.payload, row.id, True

    col = collect(query, category)
    if not col.reviews:
        failed = [s for s in col.statuses if not s.ok]
        raise NoDataError("모든 소스가 응답하지 않았습니다. 잠시 후 다시 시도해 주세요." if failed and len(failed) == len(col.statuses)
                          else "리뷰를 찾지 못했습니다. 다른 검색어로 시도해 보세요.")

    core = analyze_collected(query, category, col)
    notices = list(core["notices"])
    if col.is_demo:
        notices.insert(0, "데모 데이터입니다. 실제 리뷰가 아닌 합성 데이터이며, 네이버 API 키를 설정하면 실데이터로 전환됩니다.")
    failed = [s.name for s in col.statuses if not s.ok]
    if failed:
        notices.append("일부 소스 응답 없음: " + ", ".join(failed))

    pblock = None
    if category == "product":
        pblock = price.product_block(db, qn, col)
        if pblock and col.is_demo:
            pblock["history"] = col.price_history
    else:
        pblock = price.metric_block(category, [r["text"] for r in core["detail"]["reviews"] if not r["suspect"]])
    core["summary"]["price"] = pblock

    payload = {
        "query": query.strip(),
        "category": {"key": category, "label": CATEGORIES[category], "auto": auto, "confidence": round(conf, 2), "method": method},
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "is_demo": col.is_demo,
        "ai": core["ai"],
        "notices": notices,
        "sources": [{"name": s.name, "ok": s.ok, "count": s.count, "error": s.error} for s in col.statuses],
        "summary": core["summary"],
        "detail": core["detail"],
        "candidates": col.candidates,
        "compare": None,
    }
    row = cache.put(db, qn, category, payload)
    return payload, row.id, False


def with_live_price(db: Session, payload: dict) -> dict:
    """캐시된 리포트에 최신 가격 추이(스냅샷)를 합쳐 반환."""
    p = payload["summary"].get("price")
    if p and p["type"] == "product" and not p.get("history"):
        p = dict(p)
        p["history"] = price.history(db, cache.normalize(payload["query"]))
        payload = {**payload, "summary": {**payload["summary"], "price": p}}
    return payload


def build_compare(db: Session, rid: int) -> dict:
    row = cache.get_by_id(db, rid)
    if not row:
        raise KeyError(rid)
    pl = row.payload
    if pl.get("compare") is not None:
        return pl["compare"]
    category, query = pl["category"]["key"], pl["query"]
    cands = list(pl.get("candidates") or [])
    if len(cands) < 2 and llm.available():
        try:
            cands += [c for c in summarizer.similar_items(query, category) if c not in cands]
        except llm.LLMUnavailable:
            pass
    cands = cands[:3]
    rows = [_compare_row(query, pl["summary"], pl["summary"].get("price"), is_base=True)]
    skipped = []
    for name in cands:
        try:
            col = collect(name, category, want_candidates=False)
            if not col.reviews:
                skipped.append(name)
                continue
            core = analyze_collected(name, category, col, use_ai=False)  # 비교는 쿼터 절약을 위해 통계 기반
            pb = price.product_block(db, cache.normalize(name), col, record=False) if category == "product" else \
                price.metric_block(category, [r["text"] for r in core["detail"]["reviews"] if not r["suspect"]])
            rows.append(_compare_row(name, core["summary"], pb))
        except Exception:  # noqa: BLE001  (한 후보 실패가 전체를 막지 않게)
            skipped.append(name)
    result = {"rows": rows, "skipped": skipped, "note": "비교 대상은 통계 기반(AI 미사용)으로 분석되었습니다." if len(rows) > 1 else "비교할 유사 항목을 찾지 못했습니다."}
    pl = dict(pl)
    pl["compare"] = result
    cache.save_payload(db, row, pl)
    return result


def _compare_row(name: str, summ: dict, pblock: dict | None, is_base: bool = False) -> dict:
    if pblock and pblock["type"] == "product":
        pv = {"label": "최저가", "value": pblock["lowest"]["price"], "unit": "원"}
    elif pblock:
        pv = {"label": pblock["label"], "value": pblock["value"], "unit": "원"}
    else:
        pv = None
    return {
        "name": name, "is_base": is_base, "rating": summ["rating"]["value"], "rating_basis": summ["rating"]["basis"],
        "positive_pct": summ["positive_pct"], "trust": summ["trust"]["score"],
        "top_pro": summ["pros"][0]["title"] if summ["pros"] else None, "top_con": summ["cons"][0]["title"] if summ["cons"] else None,
        "price": pv,
    }
