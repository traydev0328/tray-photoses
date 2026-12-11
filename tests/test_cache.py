from cache import SlideCache


def make(n=5, hidden=()):
    calls = []

    def ex(i):
        calls.append(i)
        return f"s{i}"
    return SlideCache(ex, lambda: n, lambda i: i in hidden), calls


def test_triplet_middle():
    c, _ = make()
    assert c.triplet(3) == ("s2", "s3", "s4")


def test_edges():
    c, _ = make()
    assert c.triplet(1) == ("", "s1", "s2")
    assert c.triplet(5) == ("s4", "s5", "")


def test_cache_hits_and_window_eviction():
    c, calls = make()
    c.triplet(2)                 # 1,2,3 추출
    c.triplet(3)                 # 4 만 새로 추출 (2,3 은 캐시)
    assert calls == [1, 2, 3, 4]
    assert set(c._data) == {2, 3, 4}   # 1 은 윈도우 밖 -> 제거


def test_hidden_slides_skipped():
    c, _ = make(hidden={3})
    assert c.triplet(2) == ("s1", "s2", "s4")
    assert c.triplet(4) == ("s2", "s4", "s5")


def test_invalidate():
    c, calls = make()
    c.triplet(2); c.invalidate(); c.triplet(2)
    assert calls.count(2) == 2
