import pytest
from make_sample_pptx import SONG, build
from ppt_watcher import PptxBackend
from text_extractor import ShapeText, clean_text, extract_lyrics, resolve_override


def test_clean_text_normalizes_ppt_breaks():
    assert clean_text("가\r나\x0b다\n\n  라  ") == "가\n나\n다\n라"


def test_only_large_fonts_kept():
    shapes = [ShapeText("가사 한 줄", 54, 200), ShapeText("미리보기", 18, 500),
              ShapeText("로고", 14, 10), ShapeText("1/5", 12, 600)]
    assert extract_lyrics(shapes) == "가사 한 줄"


def test_threshold_is_80_percent_of_max():
    shapes = [ShapeText("A", 50, 1), ShapeText("B", 40, 2), ShapeText("C", 39.9, 3)]
    assert extract_lyrics(shapes, 0.8) == "A\nB"          # 40 == 50*0.8 포함, 39.9 제외


def test_sorted_top_then_left():
    shapes = [ShapeText("아래", 40, 300, 0), ShapeText("위-오른", 40, 100, 500), ShapeText("위-왼", 40, 100, 10)]
    assert extract_lyrics(shapes) == "위-왼\n위-오른\n아래"


def test_unknown_sizes_excluded_when_some_known_but_all_unknown_kept():
    assert extract_lyrics([ShapeText("크기모름", None), ShapeText("큰글자", 40)]) == "큰글자"
    assert extract_lyrics([ShapeText("a", None, 1), ShapeText("b", None, 2)]) == "a\nb"


def test_empty():
    assert extract_lyrics([]) == ""
    assert extract_lyrics([ShapeText("  \r ", 40)]) == ""


def test_manual_override_priority():
    ov = {"3": "일반", "찬양.pptx#3": "파일지정"}
    assert resolve_override(ov, "찬양.pptx", 3) == "파일지정"
    assert resolve_override(ov, "다른.pptx", 3) == "일반"
    assert resolve_override(ov, "다른.pptx", 4) is None


def test_real_pptx_extraction(tmp_path):
    f = tmp_path / "s.pptx"
    build(str(f))
    b = PptxBackend(str(f))
    for i, lyric in enumerate(SONG, start=1):
        assert extract_lyrics(b.slide_shapes(i)) == lyric      # 로고/미리보기/페이지번호는 빠져야 함
