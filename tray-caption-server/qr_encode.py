"""의존성 없는 QR 코드 생성기 (TRAY CAPTION 모바일 페어링용).

서버는 표준 라이브러리만 쓰는 방침이라(PyInstaller exe 크기·오프라인 설치), Pillow·qrcode 같은
외부 패키지 없이 QR 을 직접 만든다.

- 모드: Byte(8bit) 전용 — 페어링 URI 는 ASCII 라 인코딩 문제가 없다.
- 오류정정: L / M / Q / H (기본 M).
- 버전: 1~20 자동 선택 (ASCII 500자 정도까지).
- 마스크: 8가지 페널티 점수 중 최소(표준 규칙).
- 출력: 행렬(list[list[bool]]), PNG 바이트(직접 인코딩), SVG 문자열.

    >>> m = encode("traycaption://pair?h=192.168.0.5&p=8765&t=abc")
    >>> len(m) >= 21
    True
"""
from __future__ import annotations

import struct
import zlib

__all__ = ["encode", "to_png", "to_svg", "QrError", "ecc_label"]

ECC_LEVELS = {"L": 0, "M": 1, "Q": 2, "H": 3}          # 표(ECC_CODEWORDS_PER_BLOCK) 행 번호
FORMAT_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}         # QR 포맷 정보에 들어가는 값(표준)

# 버전별 (블록당 오류정정 코드워드 수) — 표준 표 (Nayuki 구현과 동일 값)
ECC_CODEWORDS_PER_BLOCK = (
    (-1, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28, 28),
    (-1, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26),
    (-1, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24, 28, 26, 24, 20, 30, 24, 28, 28, 26, 30),
    (-1, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28, 24, 28, 22, 24, 24, 30, 28, 28, 26, 28),
)
# 버전별 (오류정정 블록 수)
NUM_ECC_BLOCKS = (
    (-1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 6, 6, 6, 6, 7, 8),
    (-1, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16),
    (-1, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8, 8, 10, 12, 16, 12, 17, 16, 18, 21, 20),
    (-1, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8, 11, 11, 16, 16, 18, 16, 19, 21, 25, 25),
)
MIN_VERSION, MAX_VERSION = 1, 20


class QrError(ValueError):
    """QR 로 만들 수 없는 입력(너무 김 등)."""


def ecc_label(level: str) -> str:
    return (level or "M").upper() if (level or "M").upper() in ECC_LEVELS else "M"


def _raw_data_modules(ver: int) -> int:
    """기능 패턴을 제외한 데이터 모듈 수 (비트)."""
    result = (16 * ver + 128) * ver + 64
    if ver >= 2:
        numalign = ver // 7 + 2
        result -= (25 * numalign - 10) * numalign - 55
        if ver >= 7:
            result -= 36
    return result


def _data_codewords(ver: int, ecc: int) -> int:
    return _raw_data_modules(ver) // 8 - ECC_CODEWORDS_PER_BLOCK[ecc][ver] * NUM_ECC_BLOCKS[ecc][ver]


def _char_count_bits(ver: int) -> int:
    return 8 if ver <= 9 else 16


def _choose_version(nbytes: int, ecc: int) -> int:
    for ver in range(MIN_VERSION, MAX_VERSION + 1):
        bits = _data_codewords(ver, ecc) * 8 - 4 - _char_count_bits(ver)   # 모드(4bit)+글자수 필드 제외
        if nbytes * 8 <= bits:
            return ver
    raise QrError(f"too long for QR byte mode ({nbytes} bytes)")


# ---------- GF(256) / 리드솔로몬 ----------
def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z & 0xFF


def _rs_divisor(degree: int) -> list[int]:
    """(x - r^0)(x - r^1)…(x - r^(degree-1)) 의 계수 (최고차항 1은 생략)."""
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


# ---------- 코드워드 준비 ----------
def _add_ecc_and_interleave(data: list[int], ver: int, ecc: int) -> list[int]:
    numblocks = NUM_ECC_BLOCKS[ecc][ver]
    blockecclen = ECC_CODEWORDS_PER_BLOCK[ecc][ver]
    rawcodewords = _raw_data_modules(ver) // 8
    numshortblocks = numblocks - rawcodewords % numblocks
    shortblocklen = rawcodewords // numblocks

    blocks: list[list[int]] = []
    divisor = _rs_divisor(blockecclen)
    k = 0
    for i in range(numblocks):
        datlen = shortblocklen - blockecclen + (0 if i < numshortblocks else 1)
        dat = data[k:k + datlen]
        k += datlen
        eccb = _rs_remainder(dat, divisor)
        if i < numshortblocks:
            dat = dat + [0]                      # 자리 맞춤(인터리브용 빈 자리)
        blocks.append(dat + eccb)

    out: list[int] = []
    for i in range(len(blocks[0])):
        for j, blk in enumerate(blocks):
            if i != shortblocklen - blockecclen or j >= numshortblocks:
                out.append(blk[i])
    return out


def _build_codewords(text: str, ver: int, ecc: int) -> list[int]:
    data = text.encode("utf-8")
    bits: list[int] = []

    def put(val: int, n: int) -> None:
        bits.extend((val >> (n - 1 - i)) & 1 for i in range(n))

    put(0b0100, 4)                                # Byte 모드
    put(len(data), _char_count_bits(ver))
    for b in data:
        put(b, 8)
    capacity = _data_codewords(ver, ecc) * 8
    put(0, min(4, capacity - len(bits)))          # 종료자
    put(0, (-len(bits)) % 8)                      # 바이트 정렬
    pad = 0xEC
    while len(bits) < capacity:
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    return [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]


# ---------- 행렬 ----------
class _Matrix:
    def __init__(self, size: int) -> None:
        self.size = size
        self.mod = [[False] * size for _ in range(size)]
        self.fn = [[False] * size for _ in range(size)]    # 기능 패턴(마스크 제외) 표시

    def set_fn(self, x: int, y: int, dark: bool) -> None:
        self.mod[y][x] = dark
        self.fn[y][x] = True


def _draw_function_patterns(m: _Matrix, ver: int, fmt: int) -> None:
    size = m.size
    # 타이밍
    for i in range(size):
        m.set_fn(6, i, i % 2 == 0)
        m.set_fn(i, 6, i % 2 == 0)
    # 파인더 + 분리선
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    dist = max(abs(dx), abs(dy))
                    m.set_fn(x, y, dist != 2 and dist != 4)
    # 얼라인먼트
    if ver > 1:
        numalign = ver // 7 + 2
        step = 26 if ver == 32 else (ver * 4 + numalign * 2 + 1) // (numalign * 2 - 2) * 2
        pos = [6] + [size - 7 - i * step for i in range(numalign - 1)][::-1]
        for i, px in enumerate(pos):
            for j, py in enumerate(pos):
                if (i, j) in ((0, 0), (0, numalign - 1), (numalign - 1, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        m.set_fn(px + dx, py + dy, max(abs(dx), abs(dy)) != 1)
    # 다크 모듈 + 포맷/버전 자리 예약
    _draw_format_bits(m, fmt, 0)
    _draw_version_bits(m, ver)


def _draw_format_bits(m: _Matrix, fmt: int, mask: int) -> None:
    size = m.size
    data = fmt << 3 | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    bits = (data << 10 | rem) ^ 0x5412
    for i in range(0, 6):
        m.set_fn(8, i, bool((bits >> i) & 1))
    m.set_fn(8, 7, bool((bits >> 6) & 1))
    m.set_fn(8, 8, bool((bits >> 7) & 1))
    m.set_fn(7, 8, bool((bits >> 8) & 1))
    for i in range(9, 15):
        m.set_fn(14 - i, 8, bool((bits >> i) & 1))
    for i in range(0, 8):
        m.set_fn(size - 1 - i, 8, bool((bits >> i) & 1))
    for i in range(8, 15):
        m.set_fn(8, size - 15 + i, bool((bits >> i) & 1))
    m.set_fn(8, size - 8, True)                    # 다크 모듈


def _draw_version_bits(m: _Matrix, ver: int) -> None:
    if ver < 7:
        return
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    bits = ver << 12 | rem
    for i in range(18):
        bit = bool((bits >> i) & 1)
        a, b = m.size - 11 + i % 3, i // 3
        m.set_fn(a, b, bit)
        m.set_fn(b, a, bit)


def _draw_codewords(m: _Matrix, codewords: list[int]) -> None:
    size, i = m.size, 0
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                upward = ((right + 1) & 2) == 0
                y = (size - 1 - vert) if upward else vert
                if not m.fn[y][x] and i < len(codewords) * 8:
                    m.mod[y][x] = bool((codewords[i >> 3] >> (7 - (i & 7))) & 1)
                    i += 1
        right -= 2


def _mask_bit(mask: int, x: int, y: int) -> bool:
    return (
        (x + y) % 2 == 0,
        y % 2 == 0,
        x % 3 == 0,
        (x + y) % 3 == 0,
        (x // 3 + y // 2) % 2 == 0,
        x * y % 2 + x * y % 3 == 0,
        (x * y % 2 + x * y % 3) % 2 == 0,
        ((x + y) % 2 + x * y % 3) % 2 == 0,
    )[mask]


def _apply_mask(m: _Matrix, mask: int) -> None:
    for y in range(m.size):
        for x in range(m.size):
            if not m.fn[y][x] and _mask_bit(mask, x, y):
                m.mod[y][x] = not m.mod[y][x]


def _penalty(m: _Matrix) -> int:
    size = m.size
    score = 0
    rows = [[m.mod[y][x] for x in range(size)] for y in range(size)]
    cols = [[m.mod[y][x] for y in range(size)] for x in range(size)]
    for line in rows + cols:
        run, prev = 0, None
        for v in line:
            if v == prev:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run, prev = 1, v
        if run >= 5:
            score += run - 2
        # 파인더 유사 패턴 (1:1:3:1:1)
        pat = [True, False, True, True, True, False, True]
        for i in range(size - 6):
            if line[i:i + 7] == pat:
                left = line[max(0, i - 4):i]
                right = line[i + 7:i + 11]
                if all(not v for v in left) or all(not v for v in right):
                    score += 40
    for y in range(size - 1):
        for x in range(size - 1):
            c = m.mod[y][x]
            if c == m.mod[y][x + 1] == m.mod[y + 1][x] == m.mod[y + 1][x + 1]:
                score += 3
    dark = sum(row.count(True) for row in rows)
    total = size * size
    k = (abs(dark * 20 - total * 10) + total - 1) // total
    score += k * 10
    return score


def encode(text: str, ecc: str = "M") -> list[list[bool]]:
    """텍스트 → QR 모듈 행렬 (True = 검정)."""
    if not text:
        raise QrError("empty text")
    label = ecc_label(ecc)
    lvl = ECC_LEVELS[label]
    fmt = FORMAT_BITS[label]
    data = text.encode("utf-8")
    ver = _choose_version(len(data), lvl)
    codewords = _add_ecc_and_interleave(_build_codewords(text, ver, lvl), ver, lvl)
    size = ver * 4 + 17
    best: tuple[int, _Matrix] | None = None
    for mask in range(8):
        m = _Matrix(size)
        _draw_function_patterns(m, ver, fmt)
        _draw_codewords(m, codewords)
        _draw_format_bits(m, fmt, mask)
        _apply_mask(m, mask)
        p = _penalty(m)
        if best is None or p < best[0]:
            best = (p, m)
    assert best is not None
    return best[1].mod


# ---------- 출력 ----------
def to_png(matrix: list[list[bool]], scale: int = 8, border: int = 4,
           dark: tuple[int, int, int] = (11, 13, 16), light: tuple[int, int, int] = (255, 255, 255)) -> bytes:
    """QR 행렬 → PNG 바이트 (직접 인코딩, 외부 라이브러리 없음)."""
    n = len(matrix)
    dim = (n + border * 2) * scale
    raw = bytearray()
    light_row = bytes(light) * dim
    for y in range(dim):
        raw.append(0)                                   # 필터 없음
        my = y // scale - border
        if my < 0 or my >= n:
            raw += light_row
            continue
        row = matrix[my]
        px = bytearray()
        px += bytes(light) * (border * scale)
        for v in row:
            px += (bytes(dark) if v else bytes(light)) * scale
        px += bytes(light) * (border * scale)
        raw += px

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", dim, dim, 8, 2, 0, 0, 0)      # 8bit RGB
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def to_svg(matrix: list[list[bool]], scale: int = 8, border: int = 4,
           dark: str = "#0b0d10", light: str = "#ffffff") -> str:
    """QR 행렬 → SVG (브라우저에서 선명하게)."""
    n = len(matrix)
    dim = (n + border * 2) * scale
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{dim}" height="{dim}" '
             f'viewBox="0 0 {dim} {dim}" shape-rendering="crispEdges">',
             f'<rect width="{dim}" height="{dim}" fill="{light}"/>']
    for y, row in enumerate(matrix):
        x = 0
        while x < n:
            if row[x]:
                start = x
                while x < n and row[x]:
                    x += 1
                parts.append(f'<rect x="{(start + border) * scale}" y="{(y + border) * scale}" '
                             f'width="{(x - start) * scale}" height="{scale}" fill="{dark}"/>')
            else:
                x += 1
    parts.append("</svg>")
    return "".join(parts)
