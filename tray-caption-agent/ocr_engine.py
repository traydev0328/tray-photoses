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

    name = "rapidocr-ppocrv5-ko"

    def __init__(self, limit_side: int = 1280, threads: int = 0, fast_side: int = 960):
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
                return out
        return self._run(image, 1.0)

    @staticmethod
    def _good(lines: list[OcrLine]) -> bool:
        """가사로 쓸 만한 줄(신뢰도 0.8 이상, 3자 이상)이 있고 전체 평균 신뢰도가 낮지 않으면 빠른 패스 결과를 신뢰."""
        solid = [l for l in lines if l.conf >= 0.8 and len(l.text) >= 3]
        return bool(solid) and all(l.conf >= 0.6 for l in solid)

    def _run(self, image, scale: float) -> list[OcrLine]:
        r = self._eng(image)
        if r is None or r.boxes is None or r.txts is None:
            return []
        out = []
        for box, txt, sc in zip(r.boxes, r.txts, r.scores):
            xs, ys = [p[0] * scale for p in box], [p[1] * scale for p in box]
            out.append(OcrLine(str(txt), float(min(xs)), float(min(ys)), float(max(xs) - min(xs)), float(max(ys) - min(ys)), float(sc)))
        return out
