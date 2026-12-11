from app.ai import abuse, category, lexicon as lx
from app.crawler.base import RawReview


def test_polarity_basic_and_negation():
    assert lx.polarity("맛이 정말 좋아요") == 1
    assert lx.polarity("직원이 불친절해서 실망했어요") == -1
    assert lx.polarity("성능이 좋지 않아요") == -1  # 부정어로 뒤집힘
    assert lx.polarity("전혀 불편하지 않아요") == 1  # 이중부정
    assert lx.polarity("문제없이 잘 작동해요 만족") == 1
    assert lx.polarity("오늘 방문했습니다") == 0


def test_pros_cons_extraction():
    texts = ["가격이 저렴하고 가성비 좋아요", "가격 합리적이라 만족", "배송이 너무 느려서 실망했어요", "배송이 늦고 불편했어요"]
    pros, cons = lx.top_pros_cons(texts)
    assert pros[0]["title"].startswith("가격")
    assert cons[0]["title"].startswith("배송")


def test_abuse_flags_duplicates_promo_and_keeps_originals():
    base = "정말 좋아요 완전 강추 무조건 사세요 후회 없어요"
    rs = [RawReview("s", base, "a", None, "2025-01-01") for _ in range(3)]
    rs.append(RawReview("s", "소정의 원고료를 받고 작성한 후기입니다 좋아요", "p", None, "2025-01-02"))
    rs.append(RawReview("s", "배터리가 오래가고 화면이 선명해서 한 달째 만족하며 씁니다", "ok", None, "2025-01-03"))
    marks = abuse.analyze(rs)
    assert len(marks) == len(rs)  # 필터링해도 원본 개수 그대로
    assert all(m["suspect"] for m in marks[:3])
    assert any(f["code"] == "promo" for f in marks[3]["flags"])
    assert not marks[4]["suspect"] and marks[4]["trust"] == 100


def test_abuse_date_burst():
    rs = [RawReview("s", f"전혀 다른 내용의 후기 번호 {i} 입니다 각자 다른 문장 {i*7919}", f"u{i}", None, "2025-05-05") for i in range(7)]
    rs += [RawReview("s", f"평범한 후기입니다 {i} 다양한 내용 {i*31337}", f"v{i}", None, f"2025-0{i+1}-01") for i in range(3)]
    marks = abuse.analyze(rs)
    assert sum("date_burst" in [f["code"] for f in m["flags"]] for m in marks) == 7


def test_category_rules():
    assert category.classify("강남역 파스타 맛집")[0] == "food"
    assert category.classify("오펜하이머 영화")[0] == "movie"
    assert category.classify("소니 WH-1000XM5")[0] == "product"
    assert category.classify("강남 피부과")[0] == "service"
    cat, conf, method = category.classify("아무말대잔치")
    assert cat == "other" and conf < 0.5
    assert category.classify("무슨가게", {"local_categories": ["음식점>한식"]})[0] == "food"
