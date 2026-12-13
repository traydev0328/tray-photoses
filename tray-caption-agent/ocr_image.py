"""악보(오선지·음표) 슬라이드 전용 이미지 전처리.

가사 글자는 오선지·음표보다 '획이 굵고 크다'는 점을 이용한다.
  ink_mask      : 배경 대비(국소 명암차)로 잉크만 남긴다 (밝은 배경의 검은 글씨, 어두운 배경의 흰 글씨 모두).
  staff_groups  : 가로로 긴 가는 선이 5줄 가까이 반복되는 구간 = 오선지.
  remove_staff  : 오선지 선만 지운 사본 (글자/음표는 유지).
  thick_mask    : 얇은 선·작은 점을 지우고 굵은 획(가사 글자)만 남긴다.
  text_bands    : 굵은 획이 가로로 넓게 깔린 띠 = 가사 줄 후보.
"""
from __future__ import annotations

import cv2
import numpy as np


def to_gray(image) -> np.ndarray:
    if image.ndim == 2:
        return image
    return cv2.cvtColor(image[..., :3], cv2.COLOR_BGR2GRAY)


def _unsharp(gray: np.ndarray) -> np.ndarray:
    blur = cv2.GaussianBlur(gray, (0, 0), 1.2)
    return cv2.addWeighted(gray, 1.55, blur, -0.55, 0)


def ink_mask(image) -> np.ndarray:
    """배경과 명암이 다른 픽셀 = 잉크 (255). 사진(모아레·조명 얼룩)에도 강하도록 국소 중앙값과 비교한다."""
    gray = to_gray(image)
    gray = _unsharp(gray)
    bg = cv2.medianBlur(gray, max(15, (min(gray.shape) // 24) | 1))
    diff = cv2.absdiff(gray, bg)
    thr = max(28, int(0.18 * float(diff.max())))
    _, m = cv2.threshold(diff, thr, 255, cv2.THRESH_BINARY)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return m


def _runs(mask_row: np.ndarray) -> tuple[int, int]:
    """행의 (가장 긴 연속 1 길이)."""
    idx = np.flatnonzero(np.diff(np.r_[0, mask_row, 0]))
    if not len(idx):
        return 0, 0
    lens = idx[1::2] - idx[0::2]
    k = int(np.argmax(lens))
    return int(lens[k]), int(idx[0::2][k])


def staff_groups(gray: np.ndarray, min_len_frac: float = 0.10) -> list[tuple[int, int, int]]:
    """가로로 긴 가는 선이 겹겹이 쌓인 구간(오선지)을 찾는다 -> [(y0, y1, 줄간격)].
    실제 오선지는 5줄이 6~40px 간격으로 반복되므로, '긴 가로선 행'이 3줄 이상 3*간격 안에 모여야 인정한다."""
    h, w = gray.shape[:2]
    m = (ink_mask(gray) > 0).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((1, max(9, w // 60)), np.uint8))
    long_row = np.zeros(h, bool)
    for y in range(h):
        if y and long_row[y - 1] and m[y].sum() < m[y - 1].sum():
            long_row[y] = long_row[y - 1] if m[y].sum() > 0.5 * m[y - 1].sum() else False
        ln, _ = _runs(m[y])
        if ln >= min_len_frac * w:
            long_row[y] = True
    ys = np.flatnonzero(long_row)
    groups = []
    if not len(ys):
        return groups
    start = prev = int(ys[0])
    run = [int(ys[0])]
    for y in ys[1:]:
        y = int(y)
        if y - prev <= 40:
            run.append(y)
            prev = y
            continue
        if len(run) >= 3:
            groups.append((start, prev, max(3, (prev - start) // max(1, len(run) - 1))))
        start, run = y, [y]
        prev = y
    if len(run) >= 3:
        groups.append((start, prev, max(3, (prev - start) // max(1, len(run) - 1))))
    return groups


def has_music(image) -> bool:
    g = to_gray(image)
    return bool(staff_groups(g))


def remove_staff(image) -> np.ndarray:
    """오선지의 가로 긴 선만 지운 사본 (글자·음표는 그대로)."""
    gray = to_gray(image)
    h, w = gray.shape[:2]
    m = ink_mask(image)
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, int(w * 0.08)), 1))
    horiz = cv2.morphologyEx(m, cv2.MORPH_OPEN, hk)
    # 두꺼운 획(가사)은 지우지 않는다: 세로로 5px 넘게 이어지는 부분이 있으면 글자로 본다
    thick = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 1), np.uint8))
    lines = cv2.subtract(horiz, thick)
    lines = cv2.dilate(lines, np.ones((3, 3), np.uint8), iterations=1)
    out = image.copy() if image.ndim == 3 else cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    fill = int(np.median(gray))
    out[lines > 0] = fill
    return out


def thick_mask(image, k: int | None = None) -> np.ndarray:
    h, w = image.shape[:2]
    m = ink_mask(image)
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, int(w * 0.08)), 1))
    horiz = cv2.morphologyEx(m, cv2.MORPH_OPEN, hk)
    m = cv2.subtract(m, cv2.subtract(horiz, cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 1), np.uint8))))
    k = k or max(5, int(round(h * 0.007)) | 1)          # 1080p -> 7px
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    thick = cv2.morphologyEx(m, cv2.MORPH_OPEN, ker)     # 얇은 획(오선·기둥·작은 음표) 제거
    thick = cv2.morphologyEx(thick, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    return thick


def text_bands(image, min_h_frac: float = 0.035, min_w_frac: float = 0.08) -> list[tuple[int, int, int, int]]:
    """굵은 획이 가로로 깔린 띠 -> [(x0, y0, x1, y1)] (위->아래)."""
    h, w = image.shape[:2]
    t = thick_mask(image)
    prof = (t > 0).sum(axis=1).astype(np.float32)
    win = max(3, int(h * 0.012) | 1)
    prof = np.convolve(prof, np.ones(win) / win, mode="same")
    on = prof > max(3.0, 0.012 * w)
    boxes = []
    y = 0
    while y < h:
        if not on[y]:
            y += 1
            continue
        y2 = y
        while y2 + 1 < h and on[y2 + 1]:
            y2 += 1
        band = t[y:y2 + 1]
        cols = np.flatnonzero((band > 0).any(axis=0))
        if len(cols) and (y2 - y + 1) >= min_h_frac * h and (cols[-1] - cols[0]) >= min_w_frac * w:
            boxes.append((int(cols[0]), int(y), int(cols[-1]), int(y2)))
        y = y2 + 1
    return boxes
