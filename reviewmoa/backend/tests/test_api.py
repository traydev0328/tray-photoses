def test_health(client):
    j = client.get("/api/health").json()
    assert j["ok"] and j["mode"] == "demo"


def test_search_product_report_and_cache(client):
    r = client.get("/api/search", params={"q": "에어팟 프로"})
    assert r.status_code == 200
    j = r.json()
    assert j["category"]["key"] == "product" and j["category"]["auto"] is True
    assert j["is_demo"] and any("데모" in n for n in j["notices"])
    s = j["summary"]
    assert len(s["pros"]) <= 3 and len(s["cons"]) <= 3 and s["pros"]
    assert s["price"]["type"] == "product" and s["price"]["history"]
    assert s["trust"]["suspect_count"] >= 1  # 데모 어뷰징 리뷰가 걸러짐
    assert j["from_cache"] is False
    assert client.get("/api/search", params={"q": "  에어팟   프로 "}).json()["from_cache"] is True  # 정규화된 캐시 히트

    d = client.get(f"/api/reports/{j['id']}/detail").json()["detail"]
    assert len(d["reviews"]) >= 60  # 의심 리뷰 포함 원본 전체 노출
    assert any(x["suspect"] for x in d["reviews"]) and any(not x["suspect"] for x in d["reviews"])
    assert d["sentiment"]["timeline"] and d["quotes"]


def test_manual_category_correction(client):
    j = client.get("/api/search", params={"q": "에어팟 프로", "category": "service"}).json()
    assert j["category"]["key"] == "service" and j["category"]["auto"] is False
    assert j["summary"]["price"] is None or j["summary"]["price"]["type"] == "metric"  # 비상품은 가격그래프 대신 지표


def test_food_uses_metric_not_price_graph(client):
    j = client.get("/api/search", params={"q": "성수동 파스타 맛집"}).json()
    assert j["category"]["key"] == "food"
    p = j["summary"]["price"]
    assert p and p["type"] == "metric" and p["label"] == "1인당 가격대"


def test_compare(client):
    j = client.get("/api/search", params={"q": "다이슨 청소기"}).json()
    c = client.get(f"/api/reports/{j['id']}/compare").json()
    assert len(c["rows"]) >= 3 and c["rows"][0]["is_base"]
    assert client.get(f"/api/reports/{j['id']}/compare").json() == c  # 캐시됨


def test_validation_and_missing(client):
    assert client.get("/api/search", params={"q": "   "}).status_code == 422
    assert client.get("/api/search", params={"q": "x", "category": "bogus"}).status_code == 422
    assert client.get("/api/reports/999999/detail").status_code == 404


def test_auth_favorites_history_alerts(client):
    assert client.get("/api/me/favorites").status_code == 401
    r = client.post("/api/auth/register", json={"email": "a@b.co", "password": "password123"})
    assert r.status_code == 200
    h = {"Authorization": "Bearer " + r.json()["token"]}
    assert client.post("/api/auth/register", json={"email": "a@b.co", "password": "password123"}).status_code == 409
    assert client.post("/api/auth/login", json={"email": "a@b.co", "password": "wrongpass1"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "a@b.co", "password": "password123"}).status_code == 200
    assert client.get("/api/me/favorites", headers={"Authorization": "Bearer bad.token"}).status_code == 401

    client.get("/api/search", params={"q": "로지텍 마우스"}, headers=h)
    assert client.get("/api/me/history", headers=h).json()[0]["query"] == "로지텍 마우스"
    client.post("/api/me/favorites", json={"query": "로지텍 마우스", "category": "product"}, headers=h)
    client.post("/api/me/favorites", json={"query": "로지텍 마우스", "category": "product"}, headers=h)  # 중복 → 멱등
    favs = client.get("/api/me/favorites", headers=h).json()
    assert len(favs) == 1
    assert client.delete(f"/api/me/favorites/{favs[0]['id']}", headers=h).status_code == 200
    client.post("/api/me/alerts", json={"query": "로지텍 마우스", "target_price": 30000}, headers=h)
    assert len(client.get("/api/me/alerts", headers=h).json()) == 1
    assert client.delete("/api/me/history", headers=h).status_code == 200
    # 비회원도 검색 가능 + 다른 유저 데이터 접근 불가
    h2 = {"Authorization": "Bearer " + client.post("/api/auth/register", json={"email": "c@d.co", "password": "password123"}).json()["token"]}
    assert client.get("/api/me/alerts", headers=h2).json() == []


def test_manual_correction_does_not_leak_into_auto_search(client):
    q = "소니 헤드폰 격리테스트"
    client.get("/api/search", params={"q": q, "category": "service"})  # 누군가의 수동 보정
    j = client.get("/api/search", params={"q": q}).json()
    assert j["category"]["key"] == "product" and j["category"]["auto"] is True
