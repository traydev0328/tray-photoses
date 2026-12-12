"""OCR 엔진: RapidOCR(PP-OCRv5, 한국어 인식 모델) + ONNX Runtime. 무료·오프라인·CPU 전용.

모델 파일(약 18MB)은 exe 에 포함(models/)되며, 없으면 첫 사용 때 한 번 내려받아 설치 폴더의 models/ 에 저장한다.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import urllib.request
from pathlib import Path

from agent_settings import app_dir, resource_dir
from ocr_text import OcrLine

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

    name = "rapidocr-ppocrv5-ko-v2"

    def __init__(self, limit_side: int = 1280, threads: int = 0, fast_side: int = 0):
        self.limit_side = limit_side
        self.fast_side = fast_side
        self.threads = threads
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
        # 1단계: 큰 가사용 빠른 패스(긴 변 fast_side 로 축소) -> 결과가 부실하면 2단계: 원본 해상도(limit_side)로 정밀 재인식
        h, w = image.shape[:2]
        if self.fast_side and max(h, w) > self.fast_side:
            import cv2
            k = self.fast_side / max(h, w)
            small = cv2.resize(image, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA)
            out = self._run(small, 1 / k)
            if self._good(out):
                return self._finish(out, image, 1.0)
        return self._finish(self._run(image, 1.0), image)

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
        if "".join(c[0] for c in chars) != "".join(fallback.split()):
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
            ink = (0.0, 0.0, 0.0); chs = None
            try:
                if wr and n < len(wr) and wr[n]:
                    chars = [(c[0], min(p[0] for p in c[2]) * scale, max(p[0] for p in c[2]) * scale) for c in wr[n]]
                    txt = self.respace(chars, txt)
                    chs = chars
                    ink = (min(c[1] for c in chars), max(c[2] for c in chars),
                           sorted(c[2] - c[1] for c in chars)[len(chars) // 2])
            except Exception:
                log.debug("띄어쓰기 복원 실패", exc_info=True)
            out.append(OcrLine(txt, float(min(xs)), float(min(ys)), float(max(xs) - min(xs)), float(max(ys) - min(ys)), float(sc), *map(float, ink), chars=chs))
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

    # ---- 줄 단위 후처리: 잉크(글자 획)의 실제 빈틈으로 띄어쓰기 확정 ----
    def _finish(self, lines: list[OcrLine], image, scale: float = 1.0) -> list[OcrLine]:
        try:
            return merge_rows_by_ink(lines, image, redo=self._redo_crop)
        except Exception:
            log.debug("잉크 기반 띄어쓰기 실패", exc_info=True)
            return lines


def _recover_gaps(lines, gray, redo):
    """같은 줄의 두 상자 사이에 글자 크기 이상으로 벌어진 구간에 글자 획이 있으면, 검출기가 놓친 낱말로 보고 그 구간만 다시 인식한다."""
    import numpy as np
    from ocr_text import group_rows
    H, W = gray.shape[:2]
    extra = []
    for row in group_rows(lines):
        row = sorted(row, key=lambda l: l.x)
        h = max(l.h for l in row)
        spans = [(int(prev.x + prev.w), int(cur.x), min(prev.y, cur.y), max(prev.y + prev.h, cur.y + cur.h), 0.6)
                 for prev, cur in zip(row, row[1:])]
        if h >= 20:                                              # 줄 양끝 바깥에 놓친 낱말이 있는지도 본다 (최대 글자 높이의 2.5배 폭)
            f, l_ = row[0], row[-1]
            spans.append((int(f.x - 2.5 * h), int(f.x), f.y, f.y + f.h, 0.0))
            spans.append((int(l_.x + l_.w), int(l_.x + l_.w + 2.5 * h), l_.y, l_.y + l_.h, 0.0))
        for a, b, ya, yb, minw in spans:
            a, b = max(0, a), min(W, b)
            if b - a < max(minw * h, 0.5 * h):
                continue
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
                if l.conf >= 0.6 and len(l.text.strip()) >= 1 and l.h >= 0.6 * h:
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


def merge_rows_by_ink(lines: list[OcrLine], image, gap_h: float = 0.16, redo=None) -> list[OcrLine]:
    """같은 줄의 상자들을 한 줄로 합치고, 글자 상자 중심 사이에 잉크가 비어 있는 틈(줄 높이의 gap_h 배 이상)이 있으면 공백을 넣는다.
    인식 모델은 띄어쓰기를 자주 빠뜨리거나 잘못 넣으므로 모델의 공백은 쓰지 않는다."""
    import numpy as np
    from ocr_text import group_rows
    gray = image if image.ndim == 2 else np.dot(image[..., :3], [0.114, 0.587, 0.299])
    H, W = gray.shape[:2]
    if redo is not None:
        lines = _recover_gaps(lines, gray, redo)
    out: list[OcrLine] = []
    rows = []
    for r0 in group_rows(lines):                       # 한 줄이라도 아주 멀리 떨어진 상자(쪽번호 ↔ 워터마크 등)는 서로 다른 덩어리
        r0 = sorted(r0, key=lambda l: l.x); cur = [r0[0]]
        for prev, nx in zip(r0, r0[1:]):
            if nx.x - (prev.x + prev.w) > 3.5 * max(prev.h, nx.h):
                rows.append(cur); cur = []
            cur.append(nx)
        rows.append(cur)
    for row in rows:
        if any(not l.chars for l in row):
            out.extend(row); continue
        x0 = min(l.x for l in row); x1 = max(l.x + l.w for l in row)
        y0 = min(l.y for l in row); y1 = max(l.y + l.h for l in row)
        h = y1 - y0
        chars = sorted((c for l in row for c in l.chars if c[0].strip()), key=lambda c: (c[1] + c[2]) / 2)
        if len(chars) < 2:
            out.extend(row); continue
        ya, yb = int(max(0, y0 + 0.1 * h)), int(min(H, y1 - 0.1 * h))
        xa, xb = int(max(0, x0)), int(min(W, x1 + 1))
        if yb - ya < 4 or xb - xa < 4:
            out.extend(row); continue
        ink = _ink_mask(gray[ya:yb, xa:xb])
        col = ink.sum(axis=0) >= max(1, 0.04 * (yb - ya))          # 이 열에 글자 획이 있는가
        text = chars[0][0]
        for prev, cur in zip(chars, chars[1:]):
            cp, cc = int((prev[1] + prev[2]) / 2) - xa, int((cur[1] + cur[2]) / 2) - xa
            cp, cc = max(0, cp), min(len(col) - 1, cc)
            gap, best = 0, 0
            for v in col[cp:cc + 1]:
                gap = 0 if v else gap + 1
                best = max(best, gap)
            text += (" " if best > gap_h * h else "") + cur[0]
        conf = min(l.conf for l in row)
        out.append(OcrLine(text, x0, y0, x1 - x0, h, conf, min(c[1] for c in chars), max(c[2] for c in chars),
                           sorted(c[2] - c[1] for c in chars)[len(chars) // 2], None, True))
    return out
