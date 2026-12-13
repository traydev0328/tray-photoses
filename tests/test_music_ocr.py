"""악보 슬라이드 가사 OCR 회귀 테스트 (v1.1).

- 실제 사용자 슬라이드 사진(원근 보정 크롭) 2장: 가사 두 줄을 하이픈·기호 없이 정확히 읽는지
- 곡 제목 + 하단 이동 버튼이 있는 사진: 제목·버튼이 가사에 섞이지 않는지
- 좌하단 페이지 번호 + 우하단 영문 워터마크가 있는 사진: 잡음이 섞이지 않는지
- 하이픈/음표 기호/제목 정리 규칙(엔진 불필요)
- 악보 기호 상자가 같은 줄에 섞여도 가사 줄이 통째로 사라지지 않는지(엔진 불필요)
- 검출기가 첫 줄을 통째로 놓친 경우 복구되는지
"""
from __future__ import annotations

import os

import numpy as np
import pytest

from ocr_text import OcrLine, clean_line, normalize_lyrics, select_lyrics

SAMPLES = os.path.join(os.path.dirname(__file__), "ocr_samples")


def _img(name):
    import cv2
    p = os.path.join(SAMPLES, name)
    im = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert im is not None, p
    return im


# ---------- 후처리 규칙 (엔진 없이) ----------
def test_hyphen_and_note_symbols_are_cleaned():
    assert normalize_lyrics("가-득해") == "가득해"
    assert normalize_lyrics("뜻대-로--") == "뜻대로"
    assert normalize_lyrics("주님이- 원하시는") == "주님이 원하시는"
    assert normalize_lyrics("모든 열방 주볼 때까지♬") == "모든 열방 주볼 때까지"
    assert normalize_lyrics("— 가득해 —") == "가득해"
    assert clean_line("가-득해") == "가득해"
    # 하이픈 뒤 공백은 낱말 경계이므로 살린다
    assert clean_line("주님이- 원하시는") == "주님이 원하시는"


def test_junk_box_in_same_row_does_not_remove_lyric():
    """악보 기호 오인식 상자가 가사 줄과 같은 줄로 묶여도 가사는 살아남는다 (v1.0 은 줄 전체를 버렸다)."""
    lines = [OcrLine("♪♬||||", 1400, 400, 420, 190, 0.72),
             OcrLine("그 빛난 영광 온 하늘 덮고", 233, 389, 1100, 210, 0.94),
             OcrLine("그 찬송 온 땅 가득해", 831, 757, 1015, 167, 0.89)]
    assert select_lyrics(lines, 1080, image_w=1920) == "그 빛난 영광 온 하늘 덮고\n그 찬송 온 땅 가득해"


def test_short_junk_line_is_dropped():
    lines = [OcrLine("$AA", 300, 120, 200, 90, 0.8),
             OcrLine("주의 은혜 이곳에", 200, 400, 900, 90, 0.95),
             OcrLine("가득해", 200, 540, 400, 90, 0.95)]
    assert select_lyrics(lines, 1080, image_w=1920) == "주의 은혜 이곳에\n가득해"


# ---------- 실제 슬라이드 사진 ----------
def _engine():
    pytest.importorskip("rapidocr")
    pytest.importorskip("onnxruntime")
    from ocr_engine import RapidOcrEngine, models_present
    if not models_present():
        pytest.skip("OCR 모델 파일 없음 (TRAY_OCR_MODELS)")
    e = RapidOcrEngine(limit_side=1280)
    e.load()
    return e


@pytest.fixture(scope="module")
def engine():
    return _engine()


def _lyrics(engine, im):
    return select_lyrics(engine.recognize(im), im.shape[0], image_w=im.shape[1])


def test_music_slide_first_line_is_not_lost(engine):
    """사용자 신고 1: 악보 위 첫째 줄이 통째로 사라지던 슬라이드."""
    im = _img("music_slide_b.png")
    assert _lyrics(engine, im) == "그 빛난 영광 온 하늘 덮고\n그 찬송 온 땅 가득해"


def test_music_slide_hyphens_removed(engine):
    """사용자 신고 2: '-'(음절 이어짐)가 그대로 나오던 슬라이드."""
    im = _img("music_slide_a.png")
    assert _lyrics(engine, im) == "바로 주님이 원하시는 뜻대로\n주님의 크신 영광"


def test_music_title_and_nav_buttons_are_excluded(engine):
    """곡 제목(♬ 나 주님의 기쁨 되기 원하네)과 하단 이동 버튼 3개가 가사에 섞이지 않는다."""
    im = _img("music_title_nav.png")
    got = _lyrics(engine, im)
    lines = got.split("\n")
    assert len(lines) == 2, got
    assert "기쁨 되기" not in got and "원하네" not in got, got      # 제목
    assert "겸손히" in got and "받으소" in got, got                # 두 가사 줄 모두


def test_music_page_number_and_watermark_are_excluded(engine):
    """좌하단 '1/6', 우하단 'Cross of Jesus' 같은 잡음이 가사에 섞이지 않는다."""
    im = _img("music_page_watermark.png")
    got = _lyrics(engine, im)
    assert "1/6" not in got and "Cross" not in got, got
    assert len(got.split("\n")) == 2, got
    import re as _re
    flat = _re.sub(r"[^가-힣]", "", got)
    assert "주님은내맘의아픔알아주시니" in flat and "지난밤눈물지워주시고" in flat, got


def test_missing_first_line_is_recovered(engine):
    """검출기가 첫 가사 줄을 통째로 놓쳐도 굵은 획 띠를 찾아 다시 읽어 복구한다."""
    from ocr_engine import merge_rows_by_ink
    im = _img("music_slide_b.png")
    raw = engine._run(im, 1.0)
    kept = [l for l in raw if "빛난" not in l.text]              # 첫 줄 검출 실패를 흉내
    got = engine.recognize  # noqa: F841  (문서화용)
    merged = merge_rows_by_ink(kept, im, redo=engine._redo_crop)
    rec = engine._recover_rows(merged, im)
    assert select_lyrics(rec, im.shape[0], image_w=im.shape[1]) == "그 빛난 영광 온 하늘 덮고\n그 찬송 온 땅 가득해"
