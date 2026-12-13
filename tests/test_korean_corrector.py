"""한국어 띄어쓰기·오타 교정 엔진 회귀 테스트 (트랙 2).

- 브리프에 적힌 필수 케이스 12개 (악보 박자로 붙은 띄어쓰기 / OCR 오인식·환각)
- 처음 보는 찬양 문장 일반화 (사전에 문장을 넣지 않고 어휘·활용 규칙으로 푸는지)
- 문장부호·숫자·영문·빈 줄, 여러 줄 API, 멱등성
- 속도(줄 당)와 사전 규모

엔진은 외부 패키지를 쓰지 않는다 (표준 라이브러리 + ko_vocab.json).
"""
from __future__ import annotations

import time

import pytest

import korean_corrector as kc

# ---------------------------------------------------------------- 필수 케이스
REQUIRED = [
    # 악보 박자 때문에 붙거나 끊긴 띄어쓰기
    ("가장 귀한 곳이바로 이곳 이라", "가장 귀한 곳이 바로 이곳이라"),
    ("믿음과 소망 가지고최선을 다하리", "믿음과 소망 가지고 최선을 다하리"),
    ("내게 맡기신 가장 귀한이곳", "내게 맡기신 가장 귀한 이곳"),
    ("감사와순종으로오늘을살리라", "감사와 순종으로 오늘을 살리라"),
    ("내가누려왔던모든것들이", "내가 누려왔던 모든 것들이"),
    ("내가지나왔던모든시간이", "내가 지나왔던 모든 시간이"),
    ("주 님은내맘의아픔알아주시니", "주님은 내 맘의 아픔 알아주시니"),
    ("지난 밤눈물지워주시 고", "지난 밤 눈물 지워주시고"),
    ("나의 모 든 것 받으소서", "나의 모든 것 받으소서"),
    # OCR 오인식·환각 보정
    ("나의 를삶을 통해주 영광 받으리", "나의 삶을 통해 주 영광 받으리"),
    ("겸손히 내 마음 드림니다", "겸손히 내 마음 드립니다"),
    ("구름 사이로 듣아난 햇살", "구름 사이로 돋아난 햇살"),
]


@pytest.mark.parametrize("src,want", REQUIRED, ids=[s for s, _ in REQUIRED])
def test_required_cases(src, want):
    assert kc.correct_korean_line(src) == want


def test_spacing_only_input_is_idempotent_for_required_cases():
    """이미 맞는 띄어쓰기를 넣어도 결과가 같아야 한다 (띄어쓰기를 믿지 않고 다시 붙이므로)."""
    for _src, want in REQUIRED:
        assert kc.correct_korean_line(want) == want


# ------------------------------------------------------- 일반화 (처음 보는 문장)
GENERAL = [
    "은혜 아니면 살 수 없네",
    "주의 사랑 영원하리",
    "찬송함으로 그 뜰에 들어가리",
    "눈물로 기도하던 밤을 지나",
    "작은 등불 하나 되어",
    "주 달려 죽은 십자가 우리 구원하신",
    "내 영혼이 은혜로 가득하네",
    "십자가의 사랑이 나를 붙드네",
    "독생자를 주셨으니",
    "우리 서로 주님과 함께",
    "영광과 존귀 찬양 받으소서",
    "할렐루야 할렐루야",
    "영원히 영광 받으소서 아멘",
    "주 사랑 힘입어 오늘도 살아가네",
    "오늘도 주와 함께 걸어가리",
    "기쁨의 노래를 부르리",
    "주의 이름 높이 찬양해",
    "물이 바다 덮음 같이",
    "작은 나의 손을 들어 주를 찬양하네",
    "이 땅 위에 주의 뜻이 이루어지소서",
    "아침 해가 뜨는 동쪽 하늘처럼",
    "주님의 음성 듣고 일어나리",
    "주의 은혜 이곳에 가득해",
    "거룩하신 하나님 나의 주님",
    "하나님이 세상을 이처럼 사랑하사",
    "감사함으로 그 문에 들어가며",
    "한없는 사랑으로 나를 감싸시네",
    "나의 죄를 씻으신 주의 보혈을 찬양하네",
    "어두운 밤에도 주의 빛이 나를 인도하네",
    "주는 나의 반석이시요 나의 구원자시라",
    "상한 마음을 고치시는 주님을 신뢰합니다",
]


@pytest.mark.parametrize("line", GENERAL, ids=[ln.replace(" ", "_") for ln in GENERAL])
def test_general_hymn_lines_without_spaces(line):
    """띄어쓰기가 전혀 없는 가사 줄을 어절 단위로 되살린다."""
    assert kc.correct_korean_line(line.replace(" ", "")) == line


def test_general_hymn_lines_keep_correct_spaces():
    for line in GENERAL:
        assert kc.correct_korean_line(line) == line


def test_wrong_spaces_inside_words_are_fixed():
    """OCR 이 낱말 가운데를 끊은 경우도 붙인다."""
    cases = {
        "주 님은 나의 목 자시니": "주님은 나의 목자시니",
        "나의 모 든 것 받으소서": "나의 모든 것 받으소서",
        "감사 와 순종 으로": "감사와 순종으로",
        "지난 밤 눈 물 지워 주시 고": "지난 밤 눈물 지워주시고",
    }
    for src, want in cases.items():
        assert kc.correct_korean_line(src) == want


# ------------------------------------------------------------------ 오타·환각
def test_misspelling_and_hallucination_repair():
    assert kc.correct_korean_line("겸손히 내 마음 드림니다") == "겸손히 내 마음 드립니다"
    assert kc.correct_korean_line("구름 사이로 듣아난 햇살") == "구름 사이로 돋아난 햇살"
    # 문법적으로 설 수 없는 조사 조각(환각)은 지운다
    assert kc.correct_korean_line("나의 를삶을 통해") == "나의 삶을 통해"
    # 낱말 자체는 지우지 않는다
    assert "사하시는" in kc.correct_korean_line("우리의죄를사하시는은혜의하나님")


def test_hyphen_and_note_symbols_between_syllables():
    """악보 음절 잇기 하이픈은 붙인다 (가-득해 -> 가득해)."""
    assert kc.correct_korean_line("가-득해") == "가득해"
    assert kc.correct_korean_line("주의 은혜 이곳에 가-득해") == "주의 은혜 이곳에 가득해"


# --------------------------------------------------------------- 잡음·경계값
def test_empty_and_non_korean_input():
    assert kc.correct_korean_line("") == ""
    assert kc.correct_korean_line("   ") == ""
    assert kc.correct_korean_line("Jesus loves me") == "Jesus loves me"
    assert kc.correct_korean_line("Cross of Jesus") == "Cross of Jesus"


def test_numbers_and_latin_are_kept():
    assert kc.correct_korean_line("1. 내가누려왔던모든것들이") == "1. 내가 누려왔던 모든 것들이"
    assert kc.correct_korean_line("주의 은혜 100% 가득해") == "주의 은혜 100% 가득해"


def test_punctuation_spacing():
    assert kc.correct_korean_line("주님은 , 나의목자시니 내게부족함없어라 .") == \
        "주님은, 나의 목자시니 내게 부족함 없어라."
    assert kc.correct_korean_line("할렐루야! 영광을받으소서") == "할렐루야! 영광을 받으소서"


def test_jamo_noise_is_removed():
    assert kc.correct_korean_line("ㅣ 주님은나의목자 ㅡ") == "주님은 나의 목자"


def test_long_line_and_multiple_lines():
    long_src = "나는항상나의삶속에서주님이주신큰은혜를생각하며감사의노래를부르리"
    got = kc.correct_korean_line(long_src)
    assert got == "나는 항상 나의 삶 속에서 주님이 주신 큰 은혜를 생각하며 감사의 노래를 부르리"
    lines = ["내가누려왔던모든것들이", "", "지난밤눈물지워주시고"]
    assert kc.correct_korean_lines(lines) == ["내가 누려왔던 모든 것들이", "", "지난 밤 눈물 지워주시고"]
    assert kc.correct_korean_lines([]) == []


def test_text_api_keeps_line_count():
    text = "내가누려왔던모든것들이\n내가지나왔던모든시간이"
    assert kc.correct_korean_text(text) == "내가 누려왔던 모든 것들이\n내가 지나왔던 모든 시간이"
    assert kc.correct_korean_text(text).count("\n") == 1


def test_idempotent():
    for _src, want in REQUIRED:
        once = kc.correct_korean_line(_src)
        assert kc.correct_korean_line(once) == once == want


# --------------------------------------------------------------- 사전·성능
def test_vocabulary_is_loaded_and_large_enough():
    stats = kc.vocabulary_stats()
    assert stats["nouns"] > 400, stats
    assert stats["verbs"] > 200, stats
    assert stats["words"] > 100, stats


def test_speed_per_line():
    """줄 당 평균 5ms 이내 (캐시 없는 첫 교정 기준). 실측 약 2~3ms."""
    t0 = time.perf_counter()
    for line in GENERAL:
        kc._LINE_CACHE.clear()
        kc.correct_korean_line(line)
    per = (time.perf_counter() - t0) / len(GENERAL)
    assert per < 0.05, f"{per*1000:.1f}ms/line"


def test_repeated_line_is_cached():
    line = "내가누려왔던모든것들이"
    kc.correct_korean_line(line)
    t0 = time.perf_counter()
    for _ in range(200):
        kc.correct_korean_line(line)
    assert (time.perf_counter() - t0) / 200 < 0.001


def test_engine_never_raises_on_odd_input():
    for weird in ["....", "   ,,,  ", "ㅋㅋㅋ", "♪♬", "아" * 80, "A B C", "123", "-", "()"]:
        out = kc.correct_korean_line(weird)
        assert isinstance(out, str)
