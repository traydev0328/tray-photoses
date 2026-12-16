"""OCR 엔진: RapidOCR(PP-OCRv5, 한국어 인식 모델) + ONNX Runtime. 무료·오프라인·CPU 전용.

모델 파일(약 18MB)은 exe 에 포함(models/)되며, 없으면 첫 사용 때 한 번 내려받아 설치 폴더의 models/ 에 저장한다.

v1.1 (악보 가사 전용 파이프라인)
  1) 기본 검출·인식
  2) 줄 합치기: 글자 상자의 실제 빈틈으로 띄어쓰기, 하이픈('-')은 음절 이어짐으로 보고 붙임
  3) 줄 재인식(redo): 악보 기호가 섞였거나 신뢰도가 낮은 줄은 그 줄만 잘라 다시 읽어 글자 누락을 복구
  4) 놓친 줄 구제: 굵은 획(가사) 띠를 찾아 검출기가 통째로 놓친 줄을 다시 읽음
"""
from __future__ import annotations

import difflib
import logging
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

from agent_settings import app_dir, resource_dir
from ocr_text import OcrLine, _is_text_like, group_rows, prune_row_junk, split_clusters, word_chars

log = logging.getLogger("tray-caption-agent.ocr")

MODEL_BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5"
MODELS = {
    "det": ("ch_PP-OCRv5_det_mobile.onnx", f"{MODEL_BASE}/det/ch_PP-OCRv5_det_mobile.onnx", 4_000_000),
    "rec": ("korean_PP-OCRv5_rec_mobile.onnx", f"{MODEL_BASE}/rec/korean_PP-OCRv5_rec_mobile.onnx", 12_000_000),
}


def model_dirs() -> list[Path]:
    dirs = [resource_dir() / "models", app_dir() / "models"]
    env = os.environ.get("TRAY_OCR_MODELS")
    return ([Path(env)] if env else []) + dirs


def find_model(kind: str) -> Path | None:
    name = MODELS[kind][0]
    for d in model_dirs():
        f = d / name
        if f.exists() and f.stat().st_size >= MODELS[kind][2]:
            return f
    return None


def models_present() -> bool:
    return all(find_model(k) for k in MODELS)


def download_models(progress=lambda msg: None, dest: Path | None = None) -> None:
    dest = dest or (app_dir() / "models")
    dest.mkdir(parents=True, exist_ok=True)
    for kind, (name, url, minsize) in MODELS.items():
        if (dest / name).exists() and (dest / name).stat().st_size >= minsize:
            continue
        if dest == app_dir() / "models" and find_model(kind):
            continue
        progress(f"OCR 모델 내려받는 중: {name}")
        tmp = dest / (name + ".part")
        for attempt in range(3):                              # 일시적 네트워크 오류 재시도
            try:
                with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
                    while chunk := r.read(1 << 16):
                        f.write(chunk)
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
        if tmp.stat().st_size < minsize:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"모델 파일이 올바르지 않습니다: {name}")
        os.replace(tmp, dest / name)


class RapidOcrEngine:
    """스레드 안전하지 않으므로 호출은 한 스레드(OCR 작업 스레드)에서만 한다."""

    name = "rapidocr-ppocrv5-ko-v5"      # 파이프라인이 바뀌면 올린다 (OCR 캐시 키에 들어가 이전 결과를 자동으로 버린다)

    def __init__(self, limit_side: int = 1280, threads: int = 0, fast_side: int = 0,
                 recover: bool = True, music_prep: bool = True, min_side: int = 0, confirm: bool = True):
        self.limit_side = limit_side
        self.fast_side = fast_side
        self.threads = threads
        self.recover = recover            # 줄 재인식 + 놓친 줄 구제 (느리지만 글자 누락 방지)
        self.music_prep = music_prep      # 오선지·음표가 있는 슬라이드는 악보 전용 전처리 사용
        self.min_side = min_side          # 너무 작은 이미지는 키워서 인식 (작은 글자 누락 방지)
        self.confirm = confirm            # 낮은 신뢰도 글자만 확대 재인식으로 확인 (한 글자 오인식 교정)
        self._eng = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._eng is not None

    def load(self) -> None:
        with self._lock:
            if self._eng is not None:
                return
            if not models_present():
                download_models()
            from rapidocr import LangRec, OCRVersion, RapidOCR
            params = {
                "Det.model_path": str(find_model("det")), "Det.ocr_version": OCRVersion.PPOCRV5,
                "Det.limit_side_len": self.limit_side, "Det.limit_type": "max",
                "Rec.model_path": str(find_model("rec")), "Rec.lang_type": LangRec.KOREAN,
                "Rec.ocr_version": OCRVersion.PPOCRV5, "Global.use_cls": False,
                "Global.log_level": "error",
            }
            if not self.threads:                       # 방송 중 PowerPoint/OBS 가 쓸 CPU 를 남겨 둔다 (코어의 절반, 최소 1)
                self.threads = max(1, (os.cpu_count() or 2) // 2)
            if self.threads:
                params["EngineConfig.onnxruntime.intra_op_num_threads"] = self.threads
            self._eng = RapidOCR(params=params)
            log.info("OCR 엔진 준비됨 (%s)", self.name)

    def recognize(self, image) -> list[OcrLine]:
        """image: 파일 경로(str/Path) 또는 numpy BGR 배열 -> OcrLine 목록 (좌표는 원본 이미지 픽셀)."""
        self.load()
        if isinstance(image, (str, Path)):
            import cv2
            import numpy as np
            data = np.fromfile(str(image), dtype=np.uint8)          # 한글 경로에서도 안전
            image = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("이미지를 읽을 수 없습니다")
        # 작업 해상도를 limit_side 로 통일한다: 슬라이드를 어떤 크기로 내보내도 같은 결과가 나오게 한다
        # (큰 이미지는 줄이고, ocr_min_side 를 켜면 아주 작은 이미지는 키운다)
        h, w = image.shape[:2]
        up = 1.0
        # 작은 이미지는 글자 높이가 작아 오인식이 급증한다 → 최소 1280 으로 키워서 읽는다
        min_side = self.min_side or 1280
        # 아주 작은 조각(낱장 크롭·미리보기)은 키우면 획이 뭉개져 오히려 나빠진다 -> 슬라이드 크기만 키운다
        # 방송 슬라이드처럼 작게 축소된 가로 화면만 키운다 (문서 스캔·세로 사진·낱장 크롭은 원본 유지)
        if max(h, w) < 900 and w >= h * 1.25 and min(h, w) >= 300:
            up = min(1.6, min_side / max(h, w))
        if up != 1.0:
            import cv2
            interp = cv2.INTER_AREA if up < 1.0 else cv2.INTER_CUBIC
            image = cv2.resize(image, (max(1, round(w * up)), max(1, round(h * up))), interpolation=interp)
            h, w = image.shape[:2]
        image = self._normalize_contrast(image)
        lines = self._recognize_inner(image)
        if up != 1.0:                                             # 좌표를 원본 크기로 되돌린다
            for l in lines:
                l.x /= up; l.y /= up; l.w /= up; l.h /= up
                l.ink0 /= up; l.ink1 /= up; l.cw /= up
                if l.chars:
                    l.chars = [(c, a / up, b / up) for c, a, b in l.chars]
        return lines

    @staticmethod
    def _normalize_contrast(image):
        """대비가 낮은(투사·글레어·블러) 슬라이드의 획을 살린다. 이미 대비가 충분하면 손대지 않는다."""
        try:
            import cv2
            import numpy as np
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            lo, hi = np.percentile(gray, [2, 98])
            if hi - lo >= 105:                      # 대비 충분 → 원본 유지
                return image
            lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            l2 = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(l)
            out = cv2.cvtColor(cv2.merge([l2, a, b]), cv2.COLOR_LAB2BGR)
            return out
        except Exception:                          # noqa: BLE001
            return image

    def _recognize_inner(self, image):
        h, w = image.shape[:2]
        # 1단계: 큰 가사용 빠른 패스(긴 변 fast_side 로 축소) -> 결과가 부실하면 2단계: 원본 해상도(limit_side)로 정밀 재인식
        if self.fast_side and max(h, w) > self.fast_side:
            import cv2
            k = self.fast_side / max(h, w)
            small = cv2.resize(image, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA)
            out = self._run(small, 1 / k)
            if self._good(out):
                return self._recover_rows(self._finish(self._confirm_chars(out, image), small, 1 / k), image)
        return self._recover_rows(self._finish(self._confirm_chars(self._run(image, 1.0), image), image), image)

    @staticmethod
    def _good(lines: list[OcrLine]) -> bool:
        """가사로 쓸 만한 줄(신뢰도 0.8 이상, 3자 이상)이 있고 전체 평균 신뢰도가 낮지 않으면 빠른 패스 결과를 신뢰."""
        solid = [l for l in lines if l.conf >= 0.8 and len(l.text) >= 3]
        return bool(solid) and all(l.conf >= 0.6 for l in solid)

    @staticmethod
    def respace(chars, fallback: str, gap_ratio: float = 0.3) -> str:
        """글자별 상자 사이의 빈틈으로 띄어쓰기를 복원한다 (인식 모델이 공백을 자주 빠뜨리기 때문).
        chars: [(글자, x_left, x_right)]. 평균 글자 폭의 gap_ratio 배보다 넓게 벌어지면 공백."""
        chars = [c for c in chars if c[0].strip()]
        if len(chars) < 2:
            return fallback
        if "".join(c[0] for c in chars) != "".join((fallback or "").split()):
            return fallback                                   # 글자가 서로 안 맞으면 모델 출력을 그대로 신뢰
        widths = sorted(c[2] - c[1] for c in chars)
        wmed = widths[len(widths) // 2] or 1.0
        out = chars[0][0]
        for prev, cur in zip(chars, chars[1:]):
            out += (" " if cur[1] - prev[2] > gap_ratio * wmed else "") + cur[0]
        return out

    def _run(self, image, scale: float) -> list[OcrLine]:
        r = self._eng(image, return_word_box=True, return_single_char_box=True)
        if r is None or r.boxes is None or r.txts is None:
            return []
        wr = getattr(r, "word_results", None)
        out = []
        for n, (box, txt, sc) in enumerate(zip(r.boxes, r.txts, r.scores)):
            xs, ys = [p[0] * scale for p in box], [p[1] * scale for p in box]
            txt = str(txt)
            ink = (0.0, 0.0, 0.0); chs = None; csc = None
            try:
                if wr and n < len(wr) and wr[n]:
                    chars = [(c[0], min(p[0] for p in c[2]) * scale, max(p[0] for p in c[2]) * scale) for c in wr[n]]
                    csc = [float(c[1]) for c in wr[n]]           # 글자별 신뢰도 (낮은 글자만 골라 다시 읽는 데 쓴다)
                    txt = self.respace(chars, txt)
                    chs = chars
                    ink = (min(c[1] for c in chars), max(c[2] for c in chars),
                           sorted(c[2] - c[1] for c in chars)[len(chars) // 2])
            except Exception:
                log.debug("띄어쓰기 복원 실패", exc_info=True)
            out.append(OcrLine(txt, float(min(xs)), float(min(ys)), float(max(xs) - min(xs)), float(max(ys) - min(ys)), float(sc), *map(float, ink), chars=chs))
            out[-1].char_scores = csc
        return out

    def _redo_crop(self, gray):
        import numpy as np
        h, w = gray.shape[:2]
        k = max(1.0, 96.0 / max(1, h))                          # 낱말 하나짜리 작은 조각은 키워서 다시 읽는다
        import cv2
        big = cv2.resize(gray.astype("uint8"), (round(w * k), round(h * k)), interpolation=cv2.INTER_CUBIC)
        big = cv2.copyMakeBorder(big, 20, 20, 20, 20, cv2.BORDER_REPLICATE)
        bgr = cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)
        out = []
        for l in self._run(bgr, 1.0):
            l.x = (l.x - 20) / k; l.y = (l.y - 20) / k; l.w /= k; l.h /= k
            l.ink0 = (l.ink0 - 20) / k if l.ink0 else 0.0; l.ink1 = (l.ink1 - 20) / k if l.ink1 else 0.0; l.cw /= k
            if l.chars:
                l.chars = [(c, (a - 20) / k, (b - 20) / k) for c, a, b in l.chars]
            out.append(l)
        return out

    def _crop_recognize(self, image, x0, y0, x1, y1, target_h: float = 140.0, max_scale: float = 2.6):
        """한 영역만 잘라 (가로세로 비율 유지) 키운 뒤 다시 인식하고 좌표를 원본으로 되돌린다."""
        import cv2
        import numpy as np
        h, w = image.shape[:2]
        x0, y0 = max(0, int(x0)), max(0, int(y0))
        x1, y1 = min(w, int(x1)), min(h, int(y1))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return []
        crop = image[y0:y1, x0:x1]
        k = min(max_scale, max(1.0, target_h / max(1, y1 - y0)))
        if k > 1.05:
            crop = cv2.resize(crop, (round(crop.shape[1] * k), round(crop.shape[0] * k)), interpolation=cv2.INTER_CUBIC)
        pad = 12
        crop = cv2.copyMakeBorder(crop, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
        out = []
        for l in self._run(crop, 1.0):
            l.x = (l.x - pad) / k + x0; l.y = (l.y - pad) / k + y0
            l.w /= k; l.h /= k
            l.ink0 = (l.ink0 - pad) / k + x0 if l.ink0 else 0.0
            l.ink1 = (l.ink1 - pad) / k + x0 if l.ink1 else 0.0
            l.cw /= k
            if l.chars:
                l.chars = [(c, (a - pad) / k + x0, (b - pad) / k + x0) for c, a, b in l.chars]
            out.append(l)
        return out

    # ---- 줄 단위 후처리: 잉크(글자 획)의 실제 빈틈으로 띄어쓰기 확정 ----
    def _finish(self, lines: list[OcrLine], image, scale: float = 1.0) -> list[OcrLine]:
        try:
            return merge_rows_by_ink(lines, image, redo=self._redo_crop)
        except Exception:
            log.debug("잉크 기반 띄어쓰기 실패", exc_info=True)
            return lines

    # ---- v1.2: 글자 단위 확인 (ㅂ/ㅁ, ㅗ/ㅡ 같은 한 글자 오인식 교정) ----
    #   RapidOCR 은 글자별 신뢰도를 준다. 신뢰도가 낮은 글자만 골라 (1) 그 글자만 확대해 다시 읽고
    #   (2) 그 줄 전체를 확대·이진화해 다시 읽어 글자 위치별로 따져, 여러 변형이 같은 글자를 가리킬 때만 바꾼다.
    def _confirm_chars(self, lines: list[OcrLine], image, max_tries: int = 6) -> list[OcrLine]:
        if not self.confirm or not lines:
            return lines
        import cv2
        gray = image if image.ndim == 2 else cv2.cvtColor(image[..., :3], cv2.COLOR_BGR2GRAY)
        H = image.shape[0]
        ref = max((l.h for l in lines if _is_text_like(l.text) and word_chars(l.text) >= 2),
                  default=max((l.h for l in lines), default=0.0))
        if ref <= 0:
            return lines
        tries = 0
        for l in lines:
            if tries >= max_tries:
                break
            if not l.chars or not l.char_scores or len(l.chars) != len(l.char_scores):
                continue
            if l.h < 0.70 * ref or word_chars(l.text) < 3:
                continue
            if l.cy < 0.25 * H and l.h < 0.92 * ref:          # 화면 위쪽의 작은 줄 = 곡 제목/창 제목
                continue
            low = [i for i, (ch, _a, _b) in enumerate(l.chars)
                   if l.char_scores[i] < 0.96 and _HANGUL.match(ch)]
            for i in low:
                if tries >= max_tries:
                    break
                if not _text_matches_chars(l):
                    continue
                tries += 1
                new = self._confirm_one(l, i, image, gray)
                if new and new != l.chars[i][0]:
                    _replace_char(l, i, new)
        return lines

    def _confirm_one(self, line: OcrLine, i: int, image, gray) -> str | None:
        """한 글자만 다시 읽어 본다. 확실할 때만 새 글자를 돌려준다."""
        import cv2
        old = line.chars[i][0]
        x0, x1 = line.chars[i][1], line.chars[i][2]
        h = line.h
        # (1) 그 글자만 떼어 확대: 글자 모양 자체가 분명한 경우(ㅂ/ㅁ 구별 등)에 강하다
        a0 = int(max(0, x0 - 0.10 * h)); a1 = int(min(image.shape[1], x1 + 0.10 * h))
        b0 = int(max(0, line.y - 0.28 * h)); b1 = int(min(image.shape[0], line.y + line.h + 0.28 * h))
        crop = image[b0:b1, a0:a1]
        if crop.size:
            votes: dict[str, list[float]] = {}
            for img in (self._up(crop, 2), self._up(crop, 3), self._up(gray[b0:b1, a0:a1], 2, True),
                        self._otsu(gray[b0:b1, a0:a1], 2)):
                for t, sc in self._read_letters(img):
                    if len(t) == 1:
                        votes.setdefault(t, []).append(sc[0])
            best = max(votes.items(), key=lambda kv: (len(kv[1]), max(kv[1]))) if votes else None
            if best and best[0] != old and _HANGUL.match(best[0]) \
                    and len(best[1]) >= 3 and max(best[1]) >= 0.92 \
                    and sum(1 for s in best[1] if s >= 0.90) >= 2 \
                    and len(votes.get(old, [])) < len(best[1]):
                return best[0]
        # (2) 그 줄 전체를 확대/이진화해 다시 읽고, 같은 자리의 글자만 견준다 (주변 글자가 모두 그대로일 때만)
        if line.char_scores[i] >= 0.85:                  # 아주 낮은 글자만 줄 단위 재인식 (느리기 때문)
            return None
        base, idx, scol = _letters(line)
        if i not in idx:
            return None
        k = idx.index(i)
        a0 = int(max(0, line.x - 0.25 * h)); a1 = int(min(image.shape[1], line.x + line.w + 0.25 * h))
        b0 = int(max(0, line.y - 0.30 * h)); b1 = int(min(image.shape[0], line.y + line.h + 0.30 * h))
        crop = image[b0:b1, a0:a1]
        if crop.size == 0:
            return None
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        votes = {n: {} for n in range(len(base))}
        for img in (self._up(crop, 2), self._up(g, 2, True), self._otsu(g, 2)):
            for got, gsc in self._read_letters(img):
                sm = difflib.SequenceMatcher(None, base, got, autojunk=False)
                if sm.ratio() < 0.5:
                    continue
                for tag, i1, i2, j1, j2 in sm.get_opcodes():
                    if tag in ("equal", "replace") and (i2 - i1) == (j2 - j1):
                        for off in range(i2 - i1):
                            votes[i1 + off].setdefault(got[j1 + off], []).append(gsc[j1 + off])
        cand = {ch: v for ch, v in votes.get(k, {}).items()
                if ch != base[k] and _HANGUL.match(ch) and len(v) >= 3
                and max(v) >= max(0.92, scol[k] + 0.03)}
        if not cand:
            return None
        best = max(cand.items(), key=lambda kv: (len(kv[1]), max(kv[1])))
        for n, d in votes.items():                       # 주변 글자는 기존 판독과 같아야 한다
            if n == k or not d:
                continue
            if max(d.items(), key=lambda kv: (len(kv[1]), max(kv[1])))[0] != base[n]:
                return None
        return best[0]

    @staticmethod
    def _up(img, k: float, gray: bool = False):
        import cv2
        big = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR) if gray else big

    @staticmethod
    def _otsu(gray, k: float):
        import cv2
        big = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        _, th = cv2.threshold(big, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return cv2.cvtColor(th, cv2.COLOR_GRAY2BGR)

    def _read_letters(self, img) -> list[tuple[str, list[float]]]:
        """작은 변형 이미지 하나에서 [(글자만 이은 문자열, 글자별 점수)]"""
        out = []
        for l in self._run(img, 1.0):
            if not l.chars:
                continue
            t = "".join(c[0] for c in l.chars if _WORDCH.match(c[0]))
            if not t:
                continue
            sc = [l.char_scores[i] for i, c in enumerate(l.chars) if _WORDCH.match(c[0])] \
                if l.char_scores and len(l.char_scores) == len(l.chars) else [1.0] * len(t)
            out.append((t, sc))
        return out

    # ---- v1.1: 악보 슬라이드 글자 누락 복구 ----
    def _recover_rows(self, lines: list[OcrLine], image) -> list[OcrLine]:
        if not self.recover or not lines:
            return lines
        try:
            import cv2
            import numpy as np
            gray = image if image.ndim == 2 else cv2.cvtColor(image[..., :3], cv2.COLOR_BGR2GRAY)
            H, W = gray.shape[:2]
            text_lines = [l for l in lines if _is_text_like(l.text) and word_chars(l.text) >= 2]
            ref = max((l.h for l in text_lines), default=max((l.h for l in lines), default=0.0))
            if ref <= 0:
                return lines
            staff = []
            if self.music_prep:
                try:
                    import ocr_image
                    staff = ocr_image.staff_groups(gray)
                except Exception:
                    staff = []
            out: list[OcrLine] = []
            for row in group_rows(lines):
                if not self._row_suspect(row, ref, W, H, staff):
                    out.extend(row)
                    continue
                fixed = self._redo_row(row, image, ref, staff)
                out.extend(fixed if fixed else row)
            # 검출기가 줄을 통째로 놓친 경우: 굵은 획 띠를 찾아 다시 읽는다
            rescued = self._rescue_bands(image, out, ref)
            if not rescued:
                return out
            try:
                return merge_rows_by_ink(out + rescued, image)      # 구제한 줄도 잉크 빈틈으로 띄어쓰기 정리
            except Exception:
                return out + rescued
        except Exception:
            log.debug("줄 재인식 실패", exc_info=True)
            return lines

    @staticmethod
    def _row_suspect(row: list[OcrLine], ref: float, W: int, H: int, staff) -> bool:
        """이 줄을 다시 읽어 볼 가치가 있는가 (악보 기호 섞임 / 신뢰도 낮음 / 높이가 이상함 / 오선지와 겹침)."""
        if any(not _is_text_like(l.text) for l in row):
            return True
        if min(l.conf for l in row) < 0.72:
            return True
        h = max(l.h for l in row)
        if h > 1.55 * ref or h < 0.55 * ref:
            return True
        x0 = min(l.x for l in row); x1 = max(l.x1 for l in row)
        y0 = min(l.y for l in row); y1 = max(l.y1 for l in row)
        if (x1 - x0) > 0.9 * W and word_chars("".join(l.text for l in row)) > 12:
            return True                                        # 화면 폭을 다 채운 줄 = 악보와 붙어 검출됐을 수 있음
        for (sy0, sy1, _gap) in staff:
            overlap = min(y1, sy1) - max(y0, sy0)
            if overlap > 0.25 * (y1 - y0):
                return True
        return False

    def _redo_row(self, row: list[OcrLine], image, ref: float, staff):
        """줄 영역만 잘라 다시 읽고, 글자가 더 많이/더 정확히 나온 결과로 바꾼다."""
        import cv2
        h = max(l.h for l in row)
        x0 = min(l.x for l in row); x1 = max(l.x1 for l in row)
        y0 = min(l.y for l in row); y1 = max(l.y1 for l in row)
        pad = 0.30 * h
        base_w = word_chars(" ".join(l.text for l in row))
        base_conf = min(l.conf for l in row)
        cands = [(image, max(140.0, h * 1.6)), (image, h)]          # 확대본 + 원래 크기(확대가 오히려 흐릴 때)
        if self.music_prep:
            try:
                import ocr_image
                cands.append((ocr_image.remove_staff(image), max(140.0, h * 1.6)))
            except Exception:
                pass
        best, best_score = None, (base_w, base_conf)
        for src, th in cands:
            got = self._crop_recognize(src, x0 - pad, y0 - pad, x1 + pad, y1 + pad, target_h=th)
            # 후보에서 이 줄과 세로로 겹치는 것만 남긴다
            keep = []
            for l in got:
                if l.h < 0.4 * h or l.conf < 0.55 or not _is_text_like(l.text):
                    continue
                ov = min(l.y1, y1 + pad) - max(l.y, y0 - pad)
                if ov <= 0:
                    continue
                keep.append(l)
            if not keep:
                continue
            keep.sort(key=lambda l: (round(l.cy / max(1.0, 0.5 * h)), l.x))
            wc = word_chars(" ".join(l.text for l in keep))
            cf = min(l.conf for l in keep)
            score = (wc, cf)
            if wc >= base_w and cf >= base_conf - 0.06 and score > best_score \
                    and _keeps_chars(" ".join(l.text for l in row), " ".join(l.text for l in keep)):
                # 조각으로 나뉘어 나와도 한 줄로 합쳐 둔다 (줄이 쪼개져 유령 줄이 생기는 것을 막는다)
                import numpy as _np
                gray = image if image.ndim == 2 else _np.dot(image[..., :3], [0.114, 0.587, 0.299])
                try:
                    merged_text = _row_text(keep, gray)
                except Exception:
                    merged_text = " ".join(l.text for l in keep)
                best, best_score = [OcrLine(merged_text, x0, y0, x1 - x0, h, cf, 0.0, 0.0, 0.0, None, False)], score
        return best

    def _rescue_bands(self, image, lines: list[OcrLine], ref: float) -> list[OcrLine]:
        """검출기가 놓친 가사 줄(굵은 획 띠)을 찾아 다시 읽는다."""
        if not self.music_prep:
            return []
        try:
            import ocr_image
        except Exception:
            return []
        import numpy as np
        H, W = image.shape[:2]
        try:
            bands = ocr_image.text_bands(image)
        except Exception:
            return []
        extra: list[OcrLine] = []
        for (bx0, by0, bx1, by1) in bands:
            bh = by1 - by0
            if bh < 0.5 * ref or (bx1 - bx0) < 2.0 * ref:
                continue
            covered = False
            for l in lines:
                ov = min(by1, l.y1) - max(by0, l.y)
                if ov > 0.45 * bh:
                    covered = True
                    break
            if covered:
                continue
            got = self._crop_recognize(image, bx0 - 0.45 * bh, by0 - 0.20 * bh, bx1 + 0.45 * bh, by1 + 0.20 * bh,
                                       target_h=max(150.0, bh * 1.5))
            if by0 < 0.12 * H and bh < 0.85 * ref:          # 화면 맨 위 띠의 작은 줄(제목·시계)은 구제 대상 아님
                continue
            good = [l for l in got if l.conf >= 0.68 and _is_text_like(l.text) and word_chars(l.text) >= 4
                    and l.h >= 0.55 * ref]
            have = {("".join(l.text.split())) for l in lines}
            for l in good:
                key = "".join(l.text.split())
                if any(key and key in h for h in have):
                    continue
                extra.append(l)
        return extra


def _recover_gaps(lines, gray, redo):
    """같은 줄의 두 상자 사이에 글자 크기 이상으로 벌어진 구간에 글자 획이 있으면, 검출기가 놓친 낱말로 보고 그 구간만 다시 인식한다.

    주의: 넓은 틈(낱말 하나가 통째로 빠진 자리)에서 1글자만 읽히면 그 낱말을 일부만 읽은 것이므로
    넣지 않는다. 악보에서 음표·기둥이 섞여 '를' 같은 획자 하나가 끼어들던 원인이다.
    """
    import numpy as np
    from ocr_text import group_rows
    H, W = gray.shape[:2]
    extra = []
    for row in group_rows(lines):
        row = sorted(row, key=lambda l: l.x)
        h = max(l.h for l in row)
        widths = sorted((l.cw or (l.w / max(1, word_chars(l.text)))) for l in row if (l.cw or word_chars(l.text)))
        mw = widths[len(widths) // 2] if widths else 0.5 * h      # 그 줄의 한 글자 폭
        spans = [(int(prev.x + prev.w), int(cur.x), min(prev.y, cur.y), max(prev.y + prev.h, cur.y + cur.h), 0.6, False)
                 for prev, cur in zip(row, row[1:])]
        if h >= 20:                                              # 줄 양끝 바깥에 놓친 낱말이 있는지도 본다 (최대 글자 높이의 2.5배 폭)
            f, l_ = row[0], row[-1]
            spans.append((int(f.x - 2.5 * h), int(f.x), f.y, f.y + f.h, 0.0, True))
            spans.append((int(l_.x + l_.w), int(l_.x + l_.w + 2.5 * h), l_.y, l_.y + l_.h, 0.0, True))
        for a, b, ya, yb, minw, edge in spans:
            a, b = max(0, a), min(W, b)
            if b - a < max(minw * h, 0.5 * h):
                continue
            # 상자 '사이'의 넓은 틈(낱말 하나 이상 누락)에서만 1글자 결과를 의심한다. 줄 양끝은 탐색 범위가 넓을 뿐이다.
            wide = (not edge) and (b - a) > 1.8 * max(mw, 1.0)
            y0 = int(max(0, ya)); y1 = int(min(H, yb))
            seg = gray[y0:y1, a:b]
            if seg.size == 0 or seg.shape[1] < 4:
                continue
            ink = _ink_mask(seg)
            if (ink.sum(axis=0) >= max(1, 0.04 * seg.shape[0])).sum() < 0.35 * h:
                continue                                       # 정말 비어 있는 틈 (띄어쓰기/여백)
            pad = int(0.15 * h)
            xa = max(0, a - pad)
            crop = gray[y0:y1, xa:min(W, b + pad)]
            for l in redo(crop):
                l.x += xa; l.y += y0
                if l.chars:
                    l.chars = [(c, p1 + xa, p2 + xa) for c, p1, p2 in l.chars]
                    l.ink0 += xa; l.ink1 += xa
                t = "".join(c for c in (l.text or "") if _WORDCH.match(c))
                if l.conf < 0.6 or len(t) < 1 or l.h < 0.6 * h:
                    continue
                if wide and len(t) < 2:                        # 넓은 틈에서 1글자 = 낱말의 일부만 읽힌 것 -> 환각 방지
                    continue
                extra.append(l)
    return lines + extra


def _ink_mask(gray):
    """대비가 큰 글자 획만 True. 작은 쪽(획) 집단을 글자로 본다 (검은 글자/흰 글자 모두)."""
    import numpy as np
    g = gray.astype("float32")
    hist, edges = np.histogram(g, bins=64, range=(0, 255))
    p = hist / max(1, hist.sum())
    omega = np.cumsum(p); mu = np.cumsum(p * (edges[:-1] + 2))
    mt = mu[-1]
    sb = (mt * omega - mu) ** 2 / np.maximum(omega * (1 - omega), 1e-9)
    t = edges[int(np.argmax(sb))] + 2
    dark = g <= t
    return dark if dark.mean() <= 0.5 else ~dark


def _line_text(line: OcrLine, gray, x0: float = 0.0, x1: float = 0.0) -> str:
    """한 상자의 글자를 잉크(획) 사이의 실제 빈틈으로 다시 띄어 쓴다 (모델이 넣은 공백은 믿지 않는다).
    - 글자 상자와 인식 글자가 어긋나면 모델 출력을 그대로 쓴다 (글자를 잃지 않기 위해).
    - 빈틈의 경계는 그 줄 안의 빈틈 분포에서 갈라지는 지점(Otsu)으로 정한다: 띄어쓰기만큼 크게 벌어진 곳만 공백.
    - 하이픈('-')은 음절 이어짐 표시이므로 붙여 쓴다 ('가-득해' -> '가득해')."""
    import numpy as np
    chars = [c for c in (line.chars or []) if c[0].strip()]
    if len(chars) < 2:
        return line.text
    if "".join(c[0] for c in chars) != "".join((line.text or "").split()):
        return line.text
    h = line.h
    bx0, bx1 = int(max(0, line.x)), int(min(gray.shape[1], line.x + line.w))
    by0, by1 = int(max(0, line.y + 0.10 * h)), int(min(gray.shape[0], line.y + 0.90 * h))
    if bx1 - bx0 < 8 or by1 - by0 < 6:
        return line.text
    ink = _ink_mask(gray[by0:by1, bx0:bx1])
    solid = ink.mean(axis=0) >= 0.30                       # 세로로 충분히 찬 획만 '글자'
    ext = []
    for c in chars:
        a = max(0, int(c[1]) - bx0); b = min(len(solid), int(c[2]) - bx0)
        if b <= a:
            ext.append((a, a))
            continue
        idx = np.flatnonzero(solid[a:b])
        ext.append((a + int(idx[0]), a + int(idx[-1])) if len(idx) else (a, b))
    gaps = [e2[0] - e1[1] for e1, e2 in zip(ext, ext[1:])]
    mw = float(np.median([c[2] - c[1] for c in chars])) or 1.0
    boundary = _split_boundary(gaps, mw, h)
    spaces = _model_spaces(line.text or "", chars)
    out = chars[0][0]
    for i, g in enumerate(gaps):
        want_space = g > boundary or bool(spaces and spaces[i] and g > 0.7 * boundary)
        if want_space:
            ya = int(max(0, line.y + 0.25 * h)); yb = int(min(gray.shape[0], line.y + 0.75 * h))
            if _is_hyphen(gray, ya, yb, bx0 + ext[i][1], bx0 + ext[i + 1][0], h):
                want_space = False                         # 가운데 가로획 = 하이픈 -> 붙임
        out += (" " if want_space else "") + chars[i + 1][0]
    return out


def _split_boundary(gaps, mw: float, h: float) -> float:
    """줄 안의 글자 사이 빈틈을 '붙어 있음 / 띄어 씀' 두 무리로 가르는 경계값.
    Otsu 방식(두 무리의 분산이 가장 크게 갈라지는 지점)을 쓰되, 양쪽 무리가 각각 2개 이상이 되게 한다
    (아주 큰 빈틈 하나 때문에 경계가 튀는 것을 막는다)."""
    import numpy as np
    vals = sorted(float(g) for g in gaps if g >= 0)
    fallback = max(0.30 * mw, 0.18 * h)
    if len(vals) < 4 or (vals[-1] - vals[0]) < 0.20 * (np.median(vals) + 1):
        return fallback
    best, best_var = None, -1.0
    for i in range(1, len(vals) - 2):
        a, b = np.array(vals[:i + 1]), np.array(vals[i + 1:])
        w = len(a) * len(b) / len(vals) ** 2
        var = w * (a.mean() - b.mean()) ** 2
        if var > best_var:
            best_var, best = var, (vals[i] + vals[i + 1]) / 2
    if best is None:
        return fallback
    return float(min(max(best, 0.15 * mw), 0.55 * h))


def _model_spaces(text: str, chars) -> list[bool] | None:
    """인식 모델이 넣은 공백 위치 (글자 i 와 i+1 사이). 글자가 어긋나면 None."""
    seq = [c[0] for c in chars]
    out = [False] * (len(seq) - 1)
    j, pend = 0, False
    for ch in text:
        if ch == " ":
            pend = True
            continue
        if j < len(seq) and ch == seq[j]:
            if j > 0 and pend:
                out[j - 1] = True
            pend = False
            j += 1
        else:
            return None
    return out if j == len(seq) else None


def _is_hyphen(gray, ya: int, yb: int, xa: float, xb: float, h: float) -> bool:
    """두 글자 사이에 '가운데 높이의 짧은 가로획'(가사 하이픈)이 있는가.
    배경의 세로 줄무늬(모아레)는 한 행에서 차지하는 폭이 좁으므로 행별 잉크 비율로 걸러진다."""
    import numpy as np
    x0, x1 = int(max(0, xa) + 1), int(min(gray.shape[1], xb) - 1)
    if x1 - x0 < 3 or yb - ya < 4:
        return False
    band = gray[ya:yb, x0:x1].astype("float32")
    if band.size == 0:
        return False
    ink = _ink_mask(band)
    frac = ink.mean(axis=1)                       # 행마다 잉크가 차지하는 가로 비율
    rows = frac >= 0.35
    if not rows.any():
        return False
    first, last = int(np.argmax(rows)), int(len(rows) - np.argmax(rows[::-1]))
    thick = last - first
    if thick > 0.45 * (yb - ya) or thick < 0.03 * h:   # 세로로 꽉 찬 잉크 = 글자/음표
        return False
    mid = (yb - ya) / 2
    return abs((first + last) / 2 - mid) < 0.30 * (yb - ya)


_HYPHENS = "-–—―−"


def _line_extents(line: OcrLine, gray):
    """한 상자 안 글자들의 '잉크 좌우 끝'을 그 상자의 띠 안에서 구한다 (상자 여백·기울기 영향을 줄인다)."""
    import numpy as np
    chars = [c for c in (line.chars or []) if c[0].strip()]
    if not chars:
        return []
    h = line.h
    bx0 = int(max(0, line.x)); bx1 = int(min(gray.shape[1], line.x + line.w))
    by0 = int(max(0, line.y + 0.12 * h)); by1 = int(min(gray.shape[0], line.y + 0.88 * h))
    if bx1 - bx0 < 8 or by1 - by0 < 6:
        return [(float(c[1]), float(c[2])) for c in chars]
    solid = _ink_mask(gray[by0:by1, bx0:bx1]).mean(axis=0) >= 0.30
    out = []
    for c in chars:
        a = max(0, int(c[1]) - bx0); b = min(len(solid), int(c[2]) - bx0)
        if b <= a:
            out.append((float(c[1]), float(c[2])))
            continue
        idx = np.flatnonzero(solid[a:b])
        if len(idx):
            out.append((float(bx0 + a + idx[0]), float(bx0 + a + idx[-1])))
        else:
            out.append((float(c[1]), float(c[2])))
    return out


_HANGUL = re.compile(r"[가-힣]")
_WORDCH = re.compile(r"[가-힣A-Za-z0-9]")


def _letters(line: OcrLine) -> tuple[str, list[int], list[float]]:
    """줄의 (글자만 이은 문자열, 원래 글자 인덱스, 글자별 점수). 하이픈·기호는 뺀다."""
    s: list[str] = []; idx: list[int] = []; sc: list[float] = []
    for i, (ch, _a, _b) in enumerate(line.chars or []):
        if _WORDCH.match(ch):
            s.append(ch); idx.append(i)
            sc.append(line.char_scores[i] if line.char_scores and i < len(line.char_scores) else 1.0)
    return "".join(s), idx, sc


def _text_matches_chars(line: OcrLine) -> bool:
    """text 의 비공백 글자 수와 글자 상자 수가 맞을 때만 글자를 바꿀 수 있다 (띄어쓰기 보존)."""
    if not line.chars:
        return False
    return len([c for c in (line.text or "") if not c.isspace()]) == len(line.chars)


def _replace_char(line: OcrLine, i: int, new: str) -> None:
    """글자 상자 하나의 글자만 바꾸고, 공백 간격을 그대로 둔 채 text 를 다시 만든다."""
    ch, a, b = line.chars[i]
    line.chars[i] = (new, a, b)
    if line.char_scores and i < len(line.char_scores):
        line.char_scores[i] = 1.0                 # 확인된 글자 -> 다시 확인하지 않는다
    out = []
    k = 0
    for c in line.text or "":
        if c.isspace():
            out.append(c)
        else:
            out.append(new if k == i else c)
            k += 1
    line.text = "".join(out)


def _keeps_chars(old: str, new: str) -> bool:
    """재인식 결과가 기존 글자를 잃지 않았는가 (기존 글자열이 새 글자열의 부분 순서열이면 통과)."""
    a = "".join(ch for ch in (old or "") if ch.isalnum())
    b = "".join(ch for ch in (new or "") if ch.isalnum())
    if not a:
        return True
    it = iter(b)
    return all(ch in it for ch in a)


def _row_chars(row: list[OcrLine], gray):
    """줄 안 상자들의 [(글자, 잉크왼쪽, 잉크오른쪽, 상자, 모델공백앞)] (x 순)."""
    out = []
    for l in sorted(row, key=lambda l: l.x):
        chars = [c for c in (l.chars or []) if c[0].strip()]
        if not chars:
            continue
        ext = _line_extents(l, gray)
        spaces = _model_spaces(l.text or "", chars) or [False] * max(0, len(chars) - 1)
        for i, c in enumerate(chars):
            a, b = ext[i]
            out.append((c[0], a, b, l, bool(spaces[i - 1]) if i > 0 else False))
    return out


def _row_text(row: list[OcrLine], gray) -> str:
    """한 줄의 글자 상자들을 순서대로 잇고, 잉크 빈틈으로 띄어쓰기를 확정한다.
    - 줄 전체의 빈틈 분포로 '붙임/띄움' 경계를 한 번만 정한다.
    - 하이픈('-') 글자와 그 양옆은 붙여 쓴다 (음절 이어짐 표시이므로 뒤에서 지운다)."""
    import numpy as np
    parts = sorted(row, key=lambda l: l.x)
    if not any(l.chars for l in parts):
        return merge_plain(parts)
    entries = _row_chars(parts, gray)
    if len(entries) < 2:
        return merge_plain(parts)
    h = float(np.median([l.h for l in parts])) or 1.0
    gaps = [e2[1] - e1[2] for e1, e2 in zip(entries, entries[1:])]
    mw = float(np.median([e[2] - e[1] for e in entries])) or 1.0
    clean = [g for g, (a, b) in zip(gaps, zip(entries, entries[1:]))
             if a[0] not in _HYPHENS and b[0] not in _HYPHENS]      # 하이픈 옆 빈틈은 통계에서 뺀다
    boundary = _split_boundary(clean or gaps, mw, h)
    text = entries[0][0]
    model_spaced = any(e[4] for e in entries)            # 모델이 공백을 하나라도 판단했는가
    if not model_spaced:
        # 모델이 줄을 통째로 붙여 읽었는데 빈틈이 고르게 넓다면 자간이 넓은 글꼴(찬양 PPT '내 가 누 려왔던')이다.
        # 진짜 낱말 경계가 있으면 빈틈 폭이 크게 튀므로(최대/중간값 3배 이상) 그때만 띄어쓴다.
        vals = sorted(g for g in (clean or gaps) if g >= 0)
        q = float(vals[len(vals) // 4]) if vals else 0.0
        if vals and vals[-1] < 2.2 * q:
            boundary = float("inf")
    for i, (ch, _a, _b, owner, mspace) in enumerate(entries[1:], start=1):
        pch, _pa, _pb, powner, _ = entries[i - 1]
        gap = gaps[i - 1]
        if ch in _HYPHENS:                                     # 하이픈은 앞 음절에 붙인다 (뒤에서 지운다)
            text += ch
            continue
        space = gap > boundary
        if space and model_spaced and gap < 1.30 * boundary and not mspace:
            space = False                                     # 경계 바로 위는 모델이 붙여 쓴 대로 (글자 모양 때문에 생긴 큰 틈)
        if space and mspace and 0 < gap < 1.3 * mw:            # 모델도 여기서 끊어 읽었을 때만 하이픈으로 본다
            ya = int(max(0, owner.y + 0.25 * owner.h)); yb = int(min(gray.shape[0], owner.y + 0.75 * owner.h))
            if _is_hyphen(gray, ya, yb, _pb, _a, h):
                space = False
        text += (" " if space else "") + ch
    return text


def merge_plain(parts: list[OcrLine]) -> str:
    """글자 상자가 없을 때: 모델 글자를 이어 붙이고 상자 사이만 띄운다."""
    out = parts[0].text
    for prev, cur in zip(parts, parts[1:]):
        gap = (cur.ink0 or cur.x) - (prev.ink1 or prev.x1)
        sep = " " if gap > 0.12 * max(prev.h, cur.h) else ""
        out += sep + cur.text
    return out


def merge_rows_by_ink(lines: list[OcrLine], image, gap_h: float = 0.16, redo=None) -> list[OcrLine]:
    """같은 줄의 상자들을 한 줄로 합치고, 글자 상자의 실제 빈틈으로 띄어쓰기를 확정한다.
    하이픈('-')은 음절 이어짐 표시로 보고 붙여 쓴다.
    인식 모델은 띄어쓰기를 자주 빠뜨리거나 잘못 넣으므로 모델의 공백은 보조로만 쓴다."""
    import numpy as np
    from ocr_text import group_rows
    import cv2
    gray = image if image.ndim == 2 else np.dot(image[..., :3], [0.114, 0.587, 0.299])
    H, W = gray.shape[:2]
    k = 1.0
    if max(H, W) > 1400:                                  # 인식과 같은 작업 해상도로 맞춰 빈틈 비율을 일정하게
        k = 1400.0 / max(H, W)
        gray = cv2.resize(gray, (max(1, round(W * k)), max(1, round(H * k))), interpolation=cv2.INTER_AREA)
        lines = _scale_lines(lines, k)
        H, W = gray.shape[:2]
    if redo is not None:
        lines = _recover_gaps(lines, gray, redo)
    out: list[OcrLine] = []
    for r0 in group_rows(lines):                       # 한 줄이라도 아주 멀리 떨어진 상자(쪽번호 ↔ 워터마크 등)는 서로 다른 덩어리
        for row in split_clusters(r0, 3.5):
            row = prune_row_junk(row)                  # 음표 머리·기둥을 글자로 오인식한 상자는 뺀다
            if len(row) == 1 and not row[0].chars:
                out.append(row[0])
                continue
            x0 = min(l.x for l in row); x1 = max(l.x1 for l in row)
            y0 = min(l.y for l in row); y1 = max(l.y1 for l in row)
            h = y1 - y0
            text = _row_text(row, gray)
            conf = min(l.conf for l in row)
            cws = [l.cw for l in row if l.cw]
            i0 = min((l.ink0 for l in row if l.ink0), default=x0)
            i1 = max((l.ink1 for l in row if l.ink1), default=x1)
            out.append(OcrLine(text, x0, y0, x1 - x0, h, conf, i0, i1,
                               sorted(cws)[len(cws) // 2] if cws else 0.0, None, True))
    return _scale_lines(out, 1.0 / k) if k != 1.0 else out


def _scale_lines(lines: list[OcrLine], k: float) -> list[OcrLine]:
    """OCR 줄 좌표를 k 배로 (글자 상자 포함)."""
    out = []
    for l in lines:
        chars = [(c, a * k, b * k) for c, a, b in l.chars] if l.chars else None
        out.append(OcrLine(l.text, l.x * k, l.y * k, l.w * k, l.h * k, l.conf,
                           l.ink0 * k, l.ink1 * k, l.cw * k, chars, l.spaced))
    return out
