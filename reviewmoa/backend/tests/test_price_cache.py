from datetime import datetime, timedelta, timezone

from app.cache import manager
from app.models import ReportCache
from app.price import service as price


def test_ttl_differs_by_category():
    assert manager.ttl_for("product") < manager.ttl_for("food")
    assert manager.ttl_for("product") < manager.ttl_for("other") <= manager.ttl_for("movie")


def test_is_fresh_boundary():
    now = datetime.now(timezone.utc)
    prod = ReportCache(query_norm="x", category="product", payload={}, created_at=now - timedelta(hours=25))
    food = ReportCache(query_norm="x", category="food", payload={}, created_at=now - timedelta(hours=25))
    assert not manager.is_fresh(prod) and manager.is_fresh(food)


def test_metric_from_review_text():
    texts = ["인당 12,000원 정도 나왔어요", "1인 15,000원 수준", "한 명당 9,000원", "맛있어요"]
    b = price.metric_block("food", texts)
    assert b["value"] == 12000 and b["sample"] == 3 and b["label"] == "1인당 가격대"
    assert price.metric_block("food", ["맛있어요"]) is None  # 표본 부족 → 숨김
    assert price.metric_block("product", texts) is None
    assert price.metric_block("movie", ["관람료 14,500원", "티켓 15,000원", "예매 14,000원"])["label"] == "평균 관람료"
