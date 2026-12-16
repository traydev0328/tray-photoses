"""OCR 결과(글자 상자들) -> 가사 텍스트. 엔진과 무관한 순수 함수 (단위 테스트 가능).

처리 순서: 신뢰도 필터 -> 같은 줄 묶기(가로로 쪼개진 상자 합치기) -> 글자 높이 규칙(큰 글자만 가사) -> 잡음 정리.
글자 높이 규칙은 PPT 텍스트 추출의 '최대 폰트의 80%' 규칙과 같은 생각이다 (상자 높이 ≈ 글자 크기).

v1.1 추가
  - normalize_lyrics: 악보 가사의 음절 표기 하이픈(`가-득해` -> `가득해`), 음표 기호(♪♬), 줄머리 번호를 정리.
  - select_rows: 악보 기호 상자가 같은 줄에 섞여 들어와도 '글자 덩어리'만 골라 살린다 (줄 전체가 버려지지 않음).
  - 곡 제목(보라색 큰 제목, ♬ 포함, 화면 위쪽)은 가사에서 제외.

v1.2 추가
  - prune_row_junk: 같은 줄에 섞여 들어온 음표 머리·기둥(작은 1글자 상자)을 걸러낸다.
  - apply_korean_correction / select_lyrics(correct=True): 최종 가사 문자열을 한국어 교정기
    (korean_corrector)로 다듬는 연결점. 기본값은 꺼져 있어 순수 OCR 결과 선택 동작은 그대로다.

v1.3 추가 (ocr_prep 쪽 연결)
  - OcrPrep.correct_text(): 모든 OCR 가사에 AI 교정기(ai_corrector)를 적용한다. AI 결과가
    캐시에 있으면 즉시, 없으면 한국어 교정기 결과로 먼저 내보내고 AI 결과가 오면 그 슬라이드를
    다시 읽어 갱긴다 (음악처럼 반복되는 가사는 호출 0회).
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class OcrLine:
    text: str
    x: float          # 왼쪽 (픽셀)
    y: float          # 위쪽
    w: float
    h: float
    conf: float = 1.0
    ink0: float = 0.0   # 첫 글자 왼쪽 끝 (글자 상자 기준, 0 이면 모름)
    ink1: float = 0.0   # 마지막 글자 오른쪽 끝
    cw: float = 0.0     # 평균 글자 폭
    chars: list | None = None   # [(글자, x_left, x_right)] 엔진이 채움 (캐시에는 저장하지 않음)
    spaced: bool = False        # True 이면 text 의 띄어쓰기를 이미 잉크 분석으로 확정함 (row_text 가 그대로 사용)
    char_scores: list | None = None   # 글자별 신뢰도 (엔진이 채움, 캐시에는 저장하지 않음)

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def x1(self) -> float:
        return self.x + self.w

    @property
    def y1(self) -> float:
        return self.y + self.h

    def to_json(self) -> list:
        return [self.text, round(self.x, 1), round(self.y, 1), round(self.w, 1), round(self.h, 1), round(self.conf, 3),
                round(self.ink0, 1), round(self.ink1, 1), round(self.cw, 1)]

    @staticmethod
    def from_json(v: list) -> "OcrLine":
        return OcrLine(str(v[0]), float(v[1]), float(v[2]), float(v[3]), float(v[4]), float(v[5]),
                       *(float(x) for x in v[6:9]))


_JAMO_ALONE = re.compile(r"(?:(?<=\s)|^)[ㄱ-ㅎㅏ-ㅣ|ㅣ丨_~`]+(?=\s|$)")
_JUNK_EDGES = re.compile(r"^[\s|ㅣ丨_~`'\"·•.,;:]+|[\s|ㅣ丨_~`·•]+$")
_SPACES = re.compile(r"[ \t　]+")
# --- 악보 가사 정리 규칙 -------------------------------------------------------
_NOTE_SYMBOLS = re.compile(r"[♪♫♩♬🎵🎶]+")
# 가사 중간/끝의 음절 연결 하이픈: '가-득해' -> '가득해', '뜻대-로--' -> '뜻대로', '주님이-' -> '주님이'
_HYPHEN_AFTER_HANGUL = re.compile(r"(?<=[가-힣])[ \t]*[-–—―−]+")
_HYPHEN_BEFORE_HANGUL = re.compile(r"[-–—―−]+(?=[가-힣])")
_LONE_DASH_LINE = re.compile(r"^[\s\-–—―−•·~_]+$")
_LEAD_DASH = re.compile(r"^[\s\-–—―−]+")
_NUMBER_HEAD = re.compile(r"^\s*(?:\d{1,3}\s*[.)\]:]|[①-⑳]|[(（]\s*\d{1,3}\s*[)）])\s*")
_QUOTES = str.maketrans({"'": "", "`": "", '"': "", "‘": "", "’": "", "“": "", "”": ""})


def normalize_lyrics(text: str) -> str:
    """악보 가사 표기를 방송용 문장으로 정리한다.
    - 음표 기호(♪♬♩♫) 제거
    - 가사 음절 하이픈 제거: '가-득해' -> '가득해', '뜻대-로--' -> '뜻대로', '주님이- 원하시는' -> '주님이 원하시는'
    - 줄머리 번호(1. / ① / (1)) 제거, 앞뒤 따옴표·군더더기 제거
    """
    t = _NOTE_SYMBOLS.sub("", text or "")
    t = _NUMBER_HEAD.sub("", t)
    t = _HYPHEN_AFTER_HANGUL.sub("", t)          # 한글 뒤 하이픈: 음절 이어짐/늘임 표시 -> 붙임
    t = _HYPHEN_BEFORE_HANGUL.sub("", t)         # 한글 앞 하이픈: '주님 -의' 같은 표기
    t = _LONE_DASH_LINE.sub("", t)
    t = _LEAD_DASH.sub("", t)
    t = _SPACES.sub(" ", t).strip()
    return t


_CHORD = re.compile(r"^(?:[A-G](?:#|b)?(?:maj|min|m|dim|aug|sus|add)?\d{0,2}(?:/[A-G](?:#|b)?)?)$")
_CHORD_KO = re.compile(r"^(?:[A-G](?:#|b)?(?:m|7|maj7|dim|sus4|add9)?(?:/[A-G](?:#|b)?)?)$")


def strip_chords(text: str) -> str:
    """가사 줄에 섞여 들어온 코드 기호(C, G7, Am, D/F#, Bb)를 뗀다.

    한글 가사가 있는 줄에서만 적용한다 (코드만 있는 줄은 악보 기호로 보고 다른 단계에서 버린다).
    """
    t = text or ""
    if not _hangul_chars(t):
        return t
    out = []
    for k, tok in enumerate(t.split()):
        core = tok.strip("()[]·,.'\"")
        if core and (_CHORD.match(core) or _CHORD_KO.match(core)) and not _hangul_chars(core):
            continue
        if core.isdigit() and len(core) <= 2 and k > 0:   # 절 번호가 낱개로 남은 경우
            continue
        out.append(tok)
    return " ".join(out)


def clean_line(text: str) -> str:
    t = _JAMO_ALONE.sub(" ", text or "")
    t = strip_chords(t)
    t = _JUNK_EDGES.sub("", t)
    t = normalize_lyrics(t)
    t = _JUNK_EDGES.sub("", t)
    return _SPACES.sub(" ", t).strip()


def group_rows(lines: list[OcrLine]) -> list[list[OcrLine]]:
    """세로 중심이 겹치는 상자들을 한 줄로 묶는다 (큰 글자는 단어 단위로 쪼개져 검출되기 때문)."""
    rows: list[list[OcrLine]] = []
    for ln in sorted(lines, key=lambda l: l.cy):
        if rows:
            r = rows[-1]
            rcy = sum(x.cy for x in r) / len(r)
            rh = max(x.h for x in r)
            if abs(ln.cy - rcy) <= 0.5 * min(rh, ln.h):
                r.append(ln)
                continue
        rows.append([ln])
    return rows


def split_clusters(row: list[OcrLine], gap_ratio: float = 3.5) -> list[list[OcrLine]]:
    """한 줄 안에서 아주 멀리 떨어진 상자(가사 ↔ 곡 제목/쪽번호/악보 기호)는 서로 다른 덩어리로 나눈다."""
    parts = sorted(row, key=lambda l: l.x)
    if not parts:
        return []
    out = [[parts[0]]]
    for prev, nx in zip(parts, parts[1:]):
        if nx.x - prev.x1 > gap_ratio * max(prev.h, nx.h):
            out.append([nx])
        else:
            out[-1].append(nx)
    return out


_TITLE_HEAD = re.compile(r"^\s*\d{1,3}\s*장")
_VERSE_HEAD = re.compile(r"^\s*\d{1,2}(?:\s*절)?\s*(?=[가-힣])")


def strip_verse_number(t: str) -> str:
    """줄 앞에 붙은 절 번호('1하나님이', '2 절 주님')를 떼어낸다 — 가사가 4자 이상일 때만."""
    m = _VERSE_HEAD.match(t or "")
    if not m:
        return t
    rest = (t or "")[m.end():]
    return rest if _hangul_chars(rest) >= 4 else t


def is_title_line(t: str) -> bool:
    """'49장 하나님이 언약하신 그대로' 처럼 곡 번호로 시작하는 줄 = 곡 제목 (가사 아님)."""
    return bool(_TITLE_HEAD.match(t or ""))


def merge_pieces(pieces: list[list[OcrLine]]) -> list[list[OcrLine]]:
    """음절 간격 때문에 한 줄이 여러 조각으로 쪼개진 것을 다시 합친다.

    가사 줄은 한 줄에 한 어절 흐름이므로, 높이가 비슷하고 둘 다 한글 글자인 조각은
    사이가 넓어도 같은 줄로 본다 (곡 제목/쪽번호는 높이가 다르거나 숫자라 합쳐지지 않는다).
    """
    if len(pieces) < 2:
        return pieces
    out = [list(pieces[0])]
    for piece in pieces[1:]:
        prev = out[-1]
        h1 = max(l.h for l in prev)
        h2 = max(l.h for l in piece)
        t1 = "".join(l.text for l in prev)
        t2 = "".join(l.text for l in piece)
        same_size = min(h1, h2) >= 0.80 * max(h1, h2)
        both_text = _hangul_chars(t1) >= 1 and _hangul_chars(t2) >= 1
        gap = min(l.x for l in piece) - max(l.x1 for l in prev)
        if same_size and both_text and gap < 6.0 * max(h1, h2):
            # 조각을 그대로 이어 붙이면 상자 사이 빈틈으로 띄어쓰기를 다시 계산해 글자가 벌어진다.
            # 각 조각의 글자열을 한 칸으로 이어 붙인 하나의 줄로 합친다.
            x0 = min(l.x for l in prev + piece)
            y0 = min(l.y for l in prev + piece)
            x1 = max(l.x1 for l in prev + piece)
            y1 = max(l.y1 for l in prev + piece)
            text = " ".join(t for t in ("".join(l.text for l in prev), "".join(l.text for l in piece)) if t.strip())
            # 폭은 가장 넓은 조각 기준으로 남긴다 (합친 폭으로 두면 상단 곡 제목이 가사 폭과 같아져
            # 제목 제외 규칙을 피해 간다).
            wmax = max(max(l.x1 for l in prev) - min(l.x for l in prev),
                       max(l.x1 for l in piece) - min(l.x for l in piece))
            out[-1] = [OcrLine(text, x0, y0, wmax, y1 - y0, min(l.conf for l in prev + piece),
                               0.0, 0.0, 0.0, None, True)]
        else:
            out.append(list(piece))
    return out


def prune_row_junk(row: list[OcrLine]) -> list[OcrLine]:
    """같은 줄로 묶인 상자 중 '음표 머리·기둥·장식선'을 글자로 오인식한 것을 걸러낸다.

    악보 슬라이드는 가사 바로 위/아래에 음표가 붙어 있어, 낮은 신뢰도의 1글자 상자가 가사 줄에
    끼어드는 일이 생긴다 (예: '나의 를삶을' 의 '를'). 가사 상자(여러 글자, 가장 큰 높이)와
    세로 중심이 어긋나 있거나 높이가 확연히 작은 1글자 상자는 악보 기호로 본다.
    같은 크기·같은 baseline 의 1글자 상자는 낱말이 쪼개진 정상 상자이므로 그대로 둔다.
    """
    if len(row) < 2:
        return row
    hs = sorted(l.h for l in row if l.h > 0)
    if not hs:
        return row
    hmax = hs[-1]
    hmed = hs[len(hs) // 2]
    multi = [l for l in row if word_chars(l.text) >= 2]
    if not multi:
        return row
    cys = sorted(l.cy for l in multi)
    base = cys[len(cys) // 2]                      # 가사 글자의 세로 중심
    drop: set[int] = set()
    for i, l in enumerate(row):
        if word_chars(l.text) >= 2:                # 두 글자 이상 = 글자로 본다
            continue
        tiny = l.h < 0.50 * hmed                  # 가사 글자의 절반도 안 되는 높이 = 음표/장식
        off = abs(l.cy - base) > 0.30 * hmax and l.h < 0.72 * hmax
        if tiny or off:
            drop.add(i)
    return [l for i, l in enumerate(row) if i not in drop]


def row_text(row: list[OcrLine]) -> str:
    parts = sorted(row, key=lambda l: l.x)
    if len(parts) == 1 or all(p.spaced for p in parts):
        if len(parts) == 1:
            return parts[0].text
    out = parts[0].text
    for prev, cur in zip(parts, parts[1:]):
        if prev.ink1 and cur.ink0 and prev.cw and cur.cw:      # 글자 상자 기준 빈틈 (검출 상자는 여백이 있어 빈틈이 가려진다)
            sep = cur.ink0 - prev.ink1 > 0.3 * min(prev.cw, cur.cw)
        else:
            sep = cur.x - (prev.x + prev.w) >= 0.15 * min(prev.h, cur.h)
        out += (" " if sep else "") + cur.text
    return out


_HANGUL_IN = re.compile(r"[가-힣]")
_WORDCH = re.compile(r"[가-힣A-Za-z0-9]")
_NOTE_ONLY = re.compile(r"^[\s♪♫♩♬🎵🎶\-–—―−·•~_|]*$")


def word_chars(t: str) -> int:
    return len(_WORDCH.findall(t or ""))


def _is_text_like(t: str) -> bool:
    """악보 기호/장식선이 글자로 오인식된 것을 거른다: 글자(한글/영문/숫자)가 절반 이상이어야 한다."""
    t = t or ""
    return word_chars(t) >= max(1, (len(t.replace(" ", "")) + 1) // 2)


def _hangul_chars(t: str) -> int:
    return len(re.findall(r"[가-힣]", t or ""))


def _has_marker(t: str) -> bool:
    """곡 제목 앞의 음표 표시(♪♬)가 'F','5',따옴표 따위로 잘못 읽힌 경우를 잡는다 (예: 'F 나 주님의 기쁨...')."""
    return bool(re.match(r"^\s*[^\w가-힣\s]{0,2}[A-Za-z0-9'\u2018\u2019]\s+[가-힣]", t or ""))


def _strip_marker(t: str) -> str:
    return re.sub(r"^\s*[^\w가-힣\s]{0,2}[A-Za-z0-9'\u2018\u2019]\s+(?=[가-힣])", "", t or "").strip()


def _looks_like_title(r: list[OcrLine], image_h: float, ref: float, image_w: float | None) -> bool:
    """화면 맨 위 띠의 곡 제목(예: '모든 열방 주볼 때까지♬', 보라색 큰 제목)을 가사에서 제외."""
    cy = sum(l.cy for l in r) / len(r)
    h = max(l.h for l in r)
    if cy > 0.20 * image_h:
        return False
    if any(_NOTE_SYMBOLS.search(l.text or "") for l in r):
        return True
    x0 = min(l.x for l in r)
    x1 = max(l.x1 for l in r)
    right_side = image_w is None or x0 > 0.45 * image_w
    return bool(right_side and h < 0.85 * ref)


def select_rows(lines: list[OcrLine], image_h: float, ratio: float = 0.6, min_conf: float = 0.5,
                min_h_frac: float = 0.02, image_w: float | None = None) -> list[tuple[str, float]]:
    """lines -> [(가사 줄, 신뢰도)].

    ratio: 가장 큰 글자 줄 높이의 이 비율 이상만 채택.
    같은 줄에 악보 기호(오인식)가 섞여 있어도 그 덩어리만 버리고 글자 덩어리는 살린다.
    """
    kept = []
    for ln in lines:
        t = clean_line(ln.text)
        if not t or ln.conf < min_conf or ln.h < min_h_frac * image_h:
            continue
        kept.append(OcrLine(t, ln.x, ln.y, ln.w, ln.h, ln.conf, ln.ink0, ln.ink1, ln.cw, ln.chars, ln.spaced))
    if not kept:
        return []

    clusters: list[list[OcrLine]] = []
    for row in group_rows(kept):
        for cluster in merge_pieces(split_clusters(prune_row_junk(row))):
            clusters.append(cluster)

    def text_of(c: list[OcrLine]) -> str:
        return clean_line(row_text(c))

    heights = [max(l.h for l in c) for c in clusters]
    solid = [h for c, h in zip(clusters, heights)
             if word_chars(text_of(c)) >= 2 and _is_text_like(text_of(c)) and min(l.conf for l in c) >= 0.6]
    ref = max(solid) if solid else max(heights)
    thr = ref * ratio

    def furniture(c, h) -> bool:
        cy = sum(l.cy for l in c) / len(c)
        width = max(l.x1 for l in c) - min(l.x for l in c)
        return ((cy < 0.09 * image_h or cy > 0.91 * image_h) and h < 0.9 * ref
                and (image_w is None or width < 0.4 * image_w))

    picked: list[tuple[str, float, float, float, float, list]] = []
    for c, h in zip(clusters, heights):
        t = text_of(c)
        if h < thr or furniture(c, h) or not _is_text_like(t) or is_title_line(t):
            continue
        if not _has_marker(t):           # 음표 표시로 시작하는 곡 제목은 절 번호를 떼지 않는다
            t = strip_verse_number(t)
        if not t:
            continue
        # 글자 2개짜리 잡음('$AA', '||')은 버리고, 한글 2자('아멘')나 띄어쓴 줄은 살린다
        if word_chars(t) < 2 or (word_chars(t) < 3 and not _hangul_chars(t) and " " not in t):
            continue
        width = max(l.x1 for l in c) - min(l.x for l in c)
        conf = min(l.conf for l in c)
        picked.append((t, conf, sum(l.cy for l in c) / len(c), min(l.x for l in c), width, c))

    # 가사 본문(가장 큰 줄들)보다 위에 떨어져 있는 짧은 줄 = 곡 제목 -> 제외
    block = [p for p in picked if p[4] and max(l.h for l in p[5]) >= 0.85 * ref and word_chars(p[0]) >= 3]
    if block:
        block_top = min(p[2] for p in block)
        widths = sorted(p[4] for p in block)
        block_w = widths[len(widths) // 2] or 1.0
        kept = []
        for p in picked:
            h = max(l.h for l in p[5])
            above = p[2] < block_top - 0.15 * ref
            if above and h < 0.95 * ref and (p[4] < 0.80 * block_w or _has_marker(p[0])):
                continue
            kept.append(p)
        picked = kept

    # 맨 위 띠(화면 상단 13%)에 있으면서 아래 가사 줄보다 작은 줄 = 곡 제목 -> 제외
    if len(picked) >= 2:
        top_band = []
        body = [p for p in picked if p[2] >= 0.13 * image_h]
        if body:
            body_h = max(max(l.h for l in p[5]) for p in body)
            for p in picked:
                if p[2] < 0.13 * image_h and max(l.h for l in p[5]) < 0.95 * body_h \
                        and word_chars(p[0]) <= max(6, 0.5 * max(word_chars(q[0]) for q in body)):
                    continue
                top_band.append(p)
            if top_band:
                picked = top_band

    # 맨 위 줄이 '음표 표시 + 곡 제목' 모양이고 아래에 같은 크기 이상의 가사 줄이 있으면 제목으로 본다
    picked_sort = sorted(picked, key=lambda p: p[2])
    if len(picked_sort) >= 2 and _has_marker(picked_sort[0][0]):
        h0 = max(l.h for l in picked_sort[0][5])
        if any(max(l.h for l in q[5]) >= 0.95 * h0 for q in picked_sort[1:]):
            picked = picked_sort[1:]
    picked = [( _strip_marker(p[0]) if _has_marker(p[0]) else p[0], p[1], p[2], p[3], p[4], p[5]) for p in picked]
    picked = [p for p in picked if p[0]]
    picked.sort(key=lambda p: (round(p[2] / max(1.0, 0.02 * image_h)), p[3]))
    out: list[tuple[str, float]] = []
    seen: set[str] = set()
    keys = [p[0].replace(" ", "") for p in picked]
    for (t, conf, _cy, _x, _w, _c), key in zip(picked, keys):
        if key in seen:                      # 같은 줄이 두 번 잡히면(재인식) 한 번만
            continue
        # 다른 줄에 통째로 들어 있는 짧은 줄(제목 조각·부분 재인식)은 버린다
        if any(key != k and len(key) >= 2 and key in k and len(k) > len(key) + 1 for k in keys):
            continue
        # 같은 줄을 다시 읽어 생긴 거의 같은 행('A하나님이…' vs '내가 하나님의…')은 한 번만 남긴다
        dup = [kk for kk in keys if kk != key and abs(len(key) - len(kk)) <= 2 and _similar(key, kk) >= 0.75]
        if dup and (len(key) < max(len(kk) for kk in dup)
                    or (len(key) == max(len(kk) for kk in dup) and keys.index(key) > keys.index(dup[0]))):
            continue
        seen.add(key)
        out.append((t, conf))
    return out


_HANGUL_ONLY = re.compile(r"^[가-힣]+$")


def _similar(a: str, b: str) -> float:
    """두 문자열의 글자 유사도 (0~1)."""
    if not a or not b:
        return 0.0
    import difflib
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _spacing_broken(line: str) -> bool:
    """OCR 이 띄어쓰기를 거의 못 넣은 줄인가.

    교정기는 띄어쓰기를 믿지 않고 어절을 처음부터 다시 나누므로, 이미 제대로 띄어 쓴 줄에 그대로
    들이대면 오히려 틀릴 수 있다 (예: '모두 다 함께' -> '모두다 함께', '먼저' -> '먼 저').
    그래서 '붙은 덩어리가 아주 길거나 공백이 아예 없는' 줄만 교정 대상으로 삼는다.
    """
    t = (line or "").strip()
    if len(_HANGUL_IN.findall(t)) < 4:
        return False
    if " " not in t:
        return True
    toks = [tok for tok in t.split() if tok]
    if not toks:
        return False
    if max(len(tok) for tok in toks) >= 6:
        return True
    # 악보 가사는 음절 사이를 벌려 놓아 '하 나 님 아 버 지' 처럼 한 글자 어절이 늘어선다.
    # 그런 줄은 띄어쓰기를 믿을 수 없으므로 교정기(DP)로 어절을 다시 나눈다.
    single = sum(1 for tok in toks if len(tok) == 1 and _HANGUL_ONLY.match(tok))
    if len(toks) >= 4 and single >= 0.6 * len(toks):
        return True
    # 한 글자 토막이 여럿 섞여 있으면('내 맘 을 편케 하 니') 음절이 갈라진 줄로 본다.
    # '모두 다 함께' 처럼 정상 문장에 한 글자 어절이 하나 있는 경우는 건드리지 않는다.
    if len(toks) >= 5 and single >= 2 and single >= 0.34 * len(toks):
        return True
    # 한두 글자 토막이 과반이면 (음절 일부만 벌어진 경우) 역시 무너진 줄로 본다
    short = sum(1 for tok in toks if len(tok) <= 2)
    return len(toks) >= 5 and short >= 0.7 * len(toks)


def _merge_unknown_by_vocab(line: str) -> str:
    """아직 사전에 없는 짧은 토막을 옆 토막과 붙여 사전에 있는 어절이 되면 붙인다.

    '가 까워' -> '가까워', '임마 뉴엘' -> '임마누엘' 처럼 악보 가사의 음절 간격 때문에
    갈라진 어절을 교정기 사전으로 되붙인다 (사전에 없으면 그대로 둔다).
    """
    toks = (line or "").split()
    if len(toks) < 2:
        return line
    try:
        from korean_corrector import _lex                        # 교정기 사전(싱글턴)
        cor = _lex()
        known = cor.is_known
    except Exception:                                  # noqa: BLE001
        return line
    out = [toks[0]]
    i = 1
    while i < len(toks):
        a, b = out[-1], toks[i]
        if (len(a) + len(b)) <= 8 and _hangul_chars(a) and _hangul_chars(b) \
                and not known(a) and not known(b) and known(a + b):
            out[-1] = a + b
            i += 1
            continue
        out.append(b)
        i += 1
    return " ".join(out)


def apply_korean_correction(text: str, only_sparse: bool = False) -> str:
    """가사 문자열의 띄어쓰기·한 글자 오타를 한국어 교정기(korean_corrector)로 다듬는다.

    줄 수와 순서는 그대로 둔다. only_sparse=True 이면 띄어쓰기가 무너진 줄(붙은 덩어리·공백 없음)만
    교정해, 이미 올바로 띄어 쓴 줄은 건드리지 않는다.
    교정기나 사전(ko_vocab.json)을 쓸 수 없으면 원문을 그대로 돌려준다
    (교정 실패가 가사 자체를 잃게 해서는 안 된다).
    """
    if not text:
        return text
    try:
        from korean_corrector import correct_korean_lines
        lines = text.splitlines()
        if not only_sparse:
            fixed = correct_korean_lines(lines)
        else:
            fixed = [correct_korean_lines([ln])[0] if _spacing_broken(ln) else ln for ln in lines]
        return "\n".join(_merge_unknown_by_vocab(ln) for ln in fixed)
    except Exception:                      # noqa: BLE001 - 교정기는 보조 단계: 실패해도 OCR 결과는 그대로
        return text


def select_lyrics(*a, correct: bool = False, **k) -> str:
    """lines -> 가사 문자열. correct=True 이면 띄어쓰기가 무너진 줄만 교정기로 다듬는다."""
    text = "\n".join(t for t, _ in select_rows(*a, **k) if t)
    return apply_korean_correction(text, only_sparse=True) if correct else text


_ODD = re.compile(r"[^가-힣0-9\s.,!?'\"~:;()\-·…’‘“”]")

def review_flags(rows: list[tuple[str, float]], strict_conf: float = 0.9) -> list[str]:
    """1단 자동 검수: OCR 가사에서 사람이 확인해야 할 의심 사유 (비어 있으면 통과)."""
    flags: list[str] = []
    texts = [t for t, _ in rows if t]
    if not texts:
        return ["가사 없음"]
    cmin = min(c for _, c in rows)
    if cmin < strict_conf:
        flags.append(f"신뢰도 낮음 {cmin:.0%}")
    joined = "".join(texts)
    if _ODD.search(joined):
        flags.append("이상한 글자")
    if len(joined.replace(" ", "")) < 4:
        flags.append("너무 짧음")
    if len(texts) > 4:
        flags.append("줄 수 많음")
    if len(texts) > 1 and min(len(t.replace(" ", "")) for t in texts) < 3:
        flags.append("짧은 줄")
    if len(joined.replace(" ", "")) > 80:
        flags.append("너무 김")
    return flags
