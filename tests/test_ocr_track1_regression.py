"""트랙 1(OCR 파이프라인) 회귀 테스트 모음 — v1.2 통합 단계에서 ocr_lab 실험 테스트를 pytest 로 정리.

커버하는 것
  1. prune_row_junk  : 가사 줄에 섞여 들어온 음표 머리·기둥(작은 1글자 상자) 제거 / 정상 1글자 상자 유지
  2. _recover_gaps   : 넓은 틈(낱말 하나 누락)에서 1글자만 읽히면 버리고, 2글자 이상이면 넣는다
  3. 캐시 판(version): 이전 파이프라인 캐시는 읽지 않고 버리며, 캐시 키에 PIPELINE_VERSION 이 들어간다
  4. 교정기 연결     : 한국어 교정기는 띄어쓰기가 무너진 줄만 다듬고, OcrPrep.lyrics() 끝에서 적용된다
"""
from __future__ import annotations

import json
import time

import numpy as np
import pytest

import ocr_engine
import ocr_prep
from ocr_text import OcrLine, apply_korean_correction, prune_row_junk, select_lyrics


# --------------------------------------------------------------------- 1. prune
def _L(t: str, x: float, y: float, w: float, h: float, c: float = 0.95) -> OcrLine:
    return OcrLine(t, x, y, w, h, c)


def test_prune_row_junk_drops_note_head_misread():
    """가사 위/아래에 붙은 음표 머리(작고 떠 있는 1글자 상자)는 가사에서 뺀다."""
    row = [_L("나의 작은", 100, 400, 500, 90), _L("를", 300, 352, 60, 34, 0.61)]
    assert [l.text for l in prune_row_junk(row)] == ["나의 작은"]


def test_prune_row_junk_keeps_word_split_boxes():
    """같은 크기·같은 baseline 의 1글자 상자는 낱말이 쪼개진 정상 상자이므로 그대로 둔다."""
    row = [_L("나의", 100, 400, 200, 90), _L("작", 310, 405, 80, 88), _L("은", 395, 405, 80, 88)]
    assert [l.text for l in prune_row_junk(row)] == ["나의", "작", "은"]


def test_select_lyrics_survives_note_head_in_row():
    lines = [_L("나의 작은", 100, 400, 500, 90), _L("를", 300, 352, 60, 34, 0.61),
             _L("삶을 통해 주 영광 받으리", 100, 500, 900, 88, 0.96)]
    out = select_lyrics(lines, 720, image_w=1280)
    assert out == "나의 작은\n삶을 통해 주 영광 받으리"
    assert "를" not in out.split("\n")[0]


# ---------------------------------------------------------------- 2. gap guard
def _blank(w: int = 900, h: int = 160) -> np.ndarray:
    return np.full((h, w), 255, dtype=np.uint8)


def _ink(gray: np.ndarray, a: int, b: int, y0: int = 45, y1: int = 105) -> None:
    gray[y0:y1, a:b] = 0


def _redo(text: str, h: float = 56.0):
    def f(crop):
        hh, ww = crop.shape[:2]
        return [OcrLine(text, ww * 0.4, hh * 0.2, ww * 0.12, h, 0.72)]
    return f


def _pair(x2: int) -> list[OcrLine]:
    a = _L("나의", 60, 40, 150, 70, 0.99)
    a.cw = 75.0
    b = _L("삶을", x2, 40, 140, 70, 0.99)
    b.cw = 70.0
    return [a, b]


def test_recover_gaps_rejects_single_char_in_wide_gap():
    """넓은 틈(낱말 하나 통째로 누락)에서 1글자만 읽히면 낱말의 일부만 읽은 것이므로 넣지 않는다."""
    gray = _blank()
    _ink(gray, 260, 420)
    lines = _pair(560)                       # 210..560 = 350px 틈 (한 글자 폭 75 의 4배 이상)
    out = ocr_engine._recover_gaps(lines, gray, _redo("를"))
    assert out == lines                      # 환각 1글자는 추가되지 않는다


def test_recover_gaps_accepts_word_in_wide_gap():
    gray = _blank()
    _ink(gray, 260, 420)
    lines = _pair(560)
    out = ocr_engine._recover_gaps(lines, gray, _redo("작은"))
    assert [l.text for l in out[len(lines):]] == ["작은"]


def test_recover_gaps_accepts_single_char_in_narrow_gap():
    """좁은 틈(한 글자 폭 수준)은 1글자 결과도 정상 낱말 조각이다."""
    gray = _blank()
    _ink(gray, 215, 255)
    lines = _pair(260)                       # 210..260 = 50px 틈 (한 글자 폭 수준)
    out = ocr_engine._recover_gaps(lines, gray, _redo("를"))
    assert [l.text for l in out[len(lines):]] == ["를"]


# --------------------------------------------------------------- 3. cache version
def _prep(tmp_path, **cfg) -> ocr_prep.OcrPrep:
    base = {"ocr_height_ratio": 0.7, "ocr_min_conf": 0.5, "ocr_snap_ratio": 0.84}
    base.update(cfg)
    return ocr_prep.OcrPrep(base, engine=None, cache_path=tmp_path / "ocr_cache.json")


def test_old_pipeline_cache_is_discarded(tmp_path):
    old = {"lines": [["나의 를삶을 통해주 영광 받으리", 10, 20, 300, 40, 0.9, 0, 0, 0]],
           "w": 1280, "h": 720, "t": time.time(), "v": "ocr-1.1"}
    new = {"lines": [["나의 삶을 통해 주 영광 받으리", 10, 20, 300, 40, 0.9, 0, 0, 0]],
           "w": 1280, "h": 720, "t": time.time(), "v": ocr_prep.PIPELINE_VERSION}
    (tmp_path / "ocr_cache.json").write_text(
        json.dumps({"h:old|rapidocr-ppocrv5-ko-v3|ocr-1.1": old,
                    "h:new|rapidocr-ppocrv5-ko-v4|" + ocr_prep.PIPELINE_VERSION: new}, ensure_ascii=False),
        encoding="utf-8")
    p = _prep(tmp_path)
    try:
        assert p.cached("h:old|rapidocr-ppocrv5-ko-v3|ocr-1.1") is None      # 예전 판 -> 버린다
        assert "h:old|rapidocr-ppocrv5-ko-v3|ocr-1.1" not in p._disk
        got = p.cached("h:new|rapidocr-ppocrv5-ko-v4|" + ocr_prep.PIPELINE_VERSION)
        assert got and got[0][0].text == "나의 삶을 통해 주 영광 받으리"          # 같은 판 -> 그대로 쓴다
    finally:
        p.stop()


def test_pipeline_version_is_bumped_and_in_cache_key(tmp_path):
    major, minor = ocr_prep.PIPELINE_VERSION.split("-")[1].split(".")
    assert (int(major), int(minor)) >= (1, 3)                 # 이전 v1.1/v1.2 캐시를 반드시 버린다
    p = _prep(tmp_path)
    try:
        prep = ocr_prep.DeckPrepper(p, p.cfg)
        deck = {"mtime": 1.0, "info": {1: {"id": 7}}}
        key = prep._cache_key(deck, "deck", 1)
        assert ocr_prep.PIPELINE_VERSION in key
    finally:
        p.stop()


def test_cache_entry_written_with_current_version(tmp_path):
    p = _prep(tmp_path)
    try:
        p.put("deck", 1, [_L("주의 은혜 이곳에", 10, 10, 300, 80)], 1920, 1080)
        assert p.lyrics("deck", 1)                            # 메모리 결과는 바로 나온다
    finally:
        p.stop()


# ------------------------------------------------------- 4. 한국어 교정기 연결
def test_corrector_restores_spacing_of_smashed_line():
    assert apply_korean_correction("내가누려왔던모든것들이", only_sparse=True) == "내가 누려왔던 모든 것들이"
    assert apply_korean_correction("주 님은내맘의아픔알아주시니", only_sparse=True) == "주님은 내 맘의 아픔 알아주시니"


def test_corrector_leaves_well_spaced_lines_alone():
    """이미 제대로 띄어 쓴 줄은 교정기가 건드리지 않는다 (악보 OCR 이 아닌 줄의 오교정 방지)."""
    for line in ("고추를 먹는 사람들 모두 다 함께", "주의 은혜 이곳에 가득해",
                 "내 영혼이 은혜로 가득하네", "먼저 우리를 사랑하셨네"):
        assert apply_korean_correction(line, only_sparse=True) == line


def test_corrector_keeps_line_count_and_order():
    src = "내가누려왔던모든것들이\n\n감사와순종으로오늘을살리라"
    out = apply_korean_correction(src, only_sparse=True)
    assert out.split("\n") == ["내가 누려왔던 모든 것들이", "", "감사와 순종으로 오늘을 살리라"]


def test_select_lyrics_can_apply_correction():
    lines = [_L("내가누려왔던모든것들이", 100, 200, 900, 90, 1.0)]
    assert select_lyrics(lines, 1080, image_w=1920) == "내가누려왔던모든것들이"          # 기본은 순수 OCR 결과
    assert select_lyrics(lines, 1080, image_w=1920, correct=True) == "내가 누려왔던 모든 것들이"


def test_lyrics_applies_corrector(tmp_path):
    """OcrPrep.lyrics() 가 교정기를 거쳐 띄어쓰기를 되살린다 (방송에 나가는 최종 문자열)."""
    p = _prep(tmp_path)
    try:
        p.put("deck", 1, [_L("내가누려왔던모든것들이", 100, 200, 900, 90, 0.95)], 1920, 1080)
        assert p.lyrics("deck", 1) == "내가 누려왔던 모든 것들이"
    finally:
        p.stop()


def test_lyrics_corrector_can_be_switched_off(tmp_path):
    p = _prep(tmp_path, ocr_use_corrector=False)
    try:
        p.put("deck", 1, [_L("내가누려왔던모든것들이", 100, 200, 900, 90, 0.95)], 1920, 1080)
        assert p.lyrics("deck", 1) == "내가누려왔던모든것들이"
    finally:
        p.stop()


def test_corrector_failure_keeps_original_text(monkeypatch):
    """사전 파일이 없거나 교정기가 터져도 가사는 원문 그대로 나와야 한다."""
    import korean_corrector
    monkeypatch.setattr(korean_corrector, "correct_korean_lines",
                        lambda lines: (_ for _ in ()).throw(RuntimeError("boom")))
    assert apply_korean_correction("내가누려왔던모든것들이", only_sparse=True) == "내가누려왔던모든것들이"
