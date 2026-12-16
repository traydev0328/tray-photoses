"""이미지 가사 슬라이드의 OCR 사전 준비.

핵심 아이디어: OCR 은 슬라이드를 넘길 때 하는 것이 아니라 **PPT 를 열었을 때** 전부 미리 해 둔다.
  - DeckPrepper : (PowerPoint 스레드에서만 호출) 열려 있는 모든 프레젠테이션을 훑어 OCR 이 필요한 슬라이드를 찾고
                  슬라이드 이미지를 내보내 작업 큐에 넣는다. 현재/앞뒤 슬라이드를 먼저, 나머지는 순서대로.
  - OcrPrep     : (별도 작업 스레드) 큐를 처리해 결과를 메모리 + 디스크(ocr_cache.json)에 저장하고 알린다.
슬라이드 전환 시에는 이미 저장된 결과를 읽기만 하므로 지연이 OCR 속도와 무관하다.
"""
from __future__ import annotations

import itertools
import json
import logging
import os
import queue
import re
import tempfile
import threading
import time
from pathlib import Path

from ocr_text import OcrLine, apply_korean_correction, review_flags, select_lyrics, select_rows
from text_extractor import extract_lyrics

log = logging.getLogger("tray-caption-agent.ocr")
CACHE_MAX = 3000
# OCR 파이프라인 판(ocr_text/ocr_engine 의 글자 필터·확인 로직)이 바뀌면 올린다.
# 캐시 키에 들어가므로, 이전 판이 만들어 둔(환각 글자가 섞인) 결과는 자동으로 버려지고 다시 읽는다.
PIPELINE_VERSION = "ocr-1.4"


def need_ocr(mode: str, info: dict, shapes: list, ratio: float, text_min_pt: float) -> bool:
    """이 슬라이드를 OCR 해야 하는가?
    off: 안 함 / always: 의미 있는 그림이 있으면 함 /
    auto: (그림이 크거나 글자 상자가 하나도 안 잡히는데 도형은 있음) 이면서 PPT 글자가 없거나 너무 작을 때(로고·쪽번호 수준)."""
    if mode == "off":
        return False
    pic = info.get("pic_frac", 0.0)
    if mode == "always":
        return pic >= 0.05
    text = extract_lyrics(shapes, ratio)
    sizes = [s.font_size for s in shapes if s.font_size]
    maxpt = max(sizes) if sizes else 0.0
    weak = (not text) or (maxpt and maxpt < text_min_pt)
    return bool(weak and (pic >= 0.15 or info.get("shapes", 0) > 0 and not text))


def _norm(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", s or "")


def _lower_priority() -> None:
    """OCR 스레드를 '보통 이하' 우선순위로: 방송 중 PowerPoint/OBS 가 항상 먼저 CPU 를 받게 한다 (Windows 만)."""
    import sys
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetThreadPriority(k.GetCurrentThread(), -1)       # THREAD_PRIORITY_BELOW_NORMAL
    except Exception:
        pass


class OcrPrep:
    def __init__(self, cfg: dict, on_ready=lambda key, idx: None, engine=None, cache_path: Path | None = None,
                 ai=None, corrector=None):
        self.cfg = cfg
        self.ai = ai                                    # AiRecognizer | None (선택 기능)
        self._ai_text: dict[tuple[str, int], str] = {}
        self._aq: queue.Queue = queue.Queue()
        self._ai_pending: set[tuple[str, int]] = set()
        self.on_ready = on_ready
        # v1.3: 모든 OCR 가사에 AI 띄어쓰기·맞춤법 교정 (키가 없거나 실패하면 korean_corrector 로 자동 백업)
        if corrector is None and cfg.get("ai_correct_enabled", True):
            from ai_corrector import AiCorrector
            corrector = AiCorrector(cfg, dirs=[Path(__file__).resolve().parent],
                                    usage_path=Path(__file__).resolve().parent / "ai_correct_usage.json",
                                    on_done=lambda tag: self.on_ready(*tag))
        self.corrector = corrector
        if corrector is not None:
            corrector.on_done = lambda tag: self.on_ready(*tag)
        self.engine = engine
        from lyric_dict import LyricDict
        self.dictionary = LyricDict(float(cfg.get("ocr_snap_ratio", 0.84)))      # 가사 사전(같은 PPT 글자 + 사용자 사전)
        self.cache_path = cache_path
        self._res: dict[tuple[str, int], tuple[list[OcrLine], int, int]] = {}
        self._disk: dict[str, dict] = {}
        self._q: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = itertools.count()
        self._queued: set[tuple[str, int]] = set()
        self._lock = threading.Lock()
        self._halt = threading.Event()
        self._dirty = False
        self.state = "idle"            # idle | loading | working | ready | error
        self.message = ""
        self.done = self.failed = 0
        self.last_ms: float | None = None
        self.times: list[float] = []
        self._load_disk()
        self._thread = threading.Thread(target=self._run, daemon=True, name="ocr-worker")
        self._thread.start()
        if self.ai is not None:
            threading.Thread(target=self._ai_run, daemon=True, name="ai-worker").start()

    # ---- 디스크 캐시 ----
    def _load_disk(self) -> None:
        if self.cache_path and self.cache_path.exists():
            try:
                self._disk = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._disk = {}

    def _save_disk(self) -> None:
        if not self.cache_path or not self._dirty:
            return
        if len(self._disk) > CACHE_MAX:
            for k in sorted(self._disk, key=lambda k: self._disk[k].get("t", 0))[: len(self._disk) - CACHE_MAX]:
                del self._disk[k]
        try:
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._disk, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.cache_path)
            self._dirty = False
        except OSError as e:
            log.warning("OCR 캐시 저장 실패: %s", e)

    def cached(self, cache_key: str):
        e = self._disk.get(cache_key)
        if not e:
            return None
        if e.get("v") != PIPELINE_VERSION:            # 예전 파이프라인이 만든 결과 -> 버리고 다시 읽는다
            self._disk.pop(cache_key, None)
            return None
        return [OcrLine.from_json(v) for v in e["lines"]], e["w"], e["h"]

    # ---- 결과 접근 ----
    def put(self, key: str, idx: int, lines, w: int, h: int) -> None:
        with self._lock:
            self._res[(key, idx)] = (lines, w, h)

    def get(self, key: str, idx: int):
        return self._res.get((key, idx))

    def _local_text(self, lines, w, h) -> str:
        return select_lyrics(lines, h, float(self.cfg.get("ocr_height_ratio", 0.7)),
                             float(self.cfg.get("ocr_min_conf", 0.5)), image_w=w)

    def lyrics(self, key: str, idx: int) -> str | None:
        """저장된 OCR 결과를 현재 설정(높이 비율/신뢰도)으로 가사 문자열로 변환. 아직 준비 안 됐으면 None.
        AI 재인식 결과가 있으면 그 글자를 쓴다 (글자가 로컬 OCR 과 같으면 로컬의 잉크 간격 띄어쓰기를 유지).
        v1.3: 그 글자에 AI 띄어쓰기·맞춤법 교정을 적용한다 — 캐시에 결과가 있으면 즉시, 없으면
        로컬 교정기 결과로 먼저 내보내고 AI 결과가 도착하면 이 슬라이드를 다시 읽어 갱신한다."""
        r = self.get(key, idx)
        if r is None:
            return None
        lines, w, h = r
        text = self._local_text(lines, w, h)
        # AI 재인식(그림 다시 읽기) 글자는 글자 자체가 더 믿을 만하므로 교정보다 먼저 자리를 잡는다
        ai = self._ai_text.get((key, idx))
        if ai and self.cfg.get("ai_enabled", True) and _norm(ai) != _norm(text):
            text = ai
        text = self.correct_text(text, (key, idx))
        return self.dictionary.snap(text) if self.cfg.get("ocr_use_dict", True) else text

    def correct_text(self, text: str, tag=None) -> str:
        """가사 문자열의 띄어쓰기·맞춤법을 다듬는다 (v1.3).

        AI 교정기가 켜져 있으면 AI 를 우선 쓰고(같은 글자는 캐시로 호출 0회), 꺼져 있거나
        키가 없으면 기존 한국어 교정기(korean_corrector)만 쓴다. 어느 쪽이든 예외는 없다.
        """
        if self.cfg.get("ocr_use_corrector", True):
            local = apply_korean_correction(text, only_sparse=True)
        else:
            local = text
        corr = self.corrector
        if corr is None or not self.cfg.get("ai_correct_enabled", True):
            return local
        return corr.correct(text, tag=tag, local=local)

    def flags(self, key: str, idx: int) -> list[str] | None:
        """1단 자동 검수 의심 사유 (OCR 슬라이드만). 아직 준비 안 됐으면 None.
        AI 가 로컬과 같은 글자를 읽었으면 의심 해제, 다르게 읽었으면 'AI 가 고침' 으로 표시해 사람이 확인하게 한다."""
        r = self.get(key, idx)
        if r is None:
            return None
        lines, w, h = r
        rows = select_rows(lines, h, float(self.cfg.get("ocr_height_ratio", 0.7)),
                           float(self.cfg.get("ocr_min_conf", 0.5)), image_w=w)
        fl = review_flags(rows, float(self.cfg.get("review_min_conf", 0.9)))
        ai = self._ai_text.get((key, idx))
        if ai and self.cfg.get("ai_enabled", True):
            return [] if _norm(ai) == _norm(self._local_text(lines, w, h)) else ["AI 재인식으로 고침 (확인 필요)"]
        return fl

    def forget(self, key: str) -> None:
        with self._lock:
            for k in [k for k in self._res if k[0] == key]:
                del self._res[k]
            for k in [k for k in self._ai_text if k[0] == key]:
                del self._ai_text[k]

    def pending(self) -> int:
        return len(self._queued)

    # ---- 작업 ----
    def submit(self, key: str, idx: int, png: str, cache_key: str, prio: int) -> None:
        if (key, idx) in self._queued:
            return
        self._queued.add((key, idx))
        self._q.put((prio, next(self._seq), key, idx, png, cache_key))

    def warm_up(self, delay: float = 2.0) -> None:
        """프로그램 시작 직후(PPT 를 열기 전) 엔진을 미리 불러오고 더미 이미지로 한 번 돌려 둔다 -> 첫 PPT 를 열 때 모델 로드 대기가 없다."""
        def go():
            if self._halt.wait(delay) or self.engine is None or self.cfg.get("ocr_mode", "auto") == "off":
                return
            try:
                self.state = "loading"
                self.engine.load()
                import numpy as np
                self.engine.recognize(np.full((96, 320, 3), 255, dtype="uint8"))
                if self.state == "loading":
                    self.state = "ready"
                log.info("OCR 엔진 예열 완료")
            except Exception as e:      # noqa: BLE001
                self.state, self.message = "error", f"{type(e).__name__}: {e}"
                log.warning("OCR 예열 실패: %s", e)
        threading.Thread(target=go, daemon=True, name="ocr-warmup").start()

    def reprioritize(self, key: str, idx: int, png: str, cache_key: str) -> None:
        """이미 큐에 있어도 급한 우선순위로 다시 넣는다 (중복 처리는 결과 존재 검사로 건너뜀)."""
        self._q.put((-1, next(self._seq), key, idx, png, cache_key))
        self._queued.add((key, idx))

    def _run(self) -> None:
        _lower_priority()
        while not self._halt.is_set():
            try:
                prio, _, key, idx, png, ck = self._q.get(timeout=0.5)
            except queue.Empty:
                if self.state == "working":
                    self.state = "ready"
                self._save_disk()
                continue
            if (key, idx) in self._res and not self._res_stale(key, idx):
                self._queued.discard((key, idx)); self._rm(png)
                continue
            try:
                if self.engine is None:
                    raise RuntimeError("OCR 엔진이 없습니다")
                if not getattr(self.engine, "loaded", True):
                    self.state = "loading"                # 첫 작업: 모델 로드(수 초) 중
                self.engine.load()
                t0 = time.perf_counter()
                self.state = "working"
                import hashlib
                with open(png, "rb") as fh:
                    md5 = hashlib.md5(fh.read()).hexdigest()
                hk = "h:" + md5 + "|" + getattr(self.engine, "name", "x") + "|" + PIPELINE_VERSION
                hit = self.cached(hk)                         # 다른 PPT/다른 슬라이드라도 그림이 똑같으면 OCR 생략
                if hit:
                    lines, w, h = hit
                else:
                    lines = self.engine.recognize(png)
                    from PIL import Image
                    with Image.open(png) as im:
                        w, h = im.size
                    self._disk[hk] = {"lines": [l.to_json() for l in lines], "w": w, "h": h, "t": time.time(),
                                      "v": PIPELINE_VERSION}
                dt = (time.perf_counter() - t0) * 1000
                self.last_ms = dt
                self.times = (self.times + [dt])[-50:]
                self.put(key, idx, lines, w, h)
                self._disk[ck] = {"lines": [l.to_json() for l in lines], "w": w, "h": h, "t": time.time(),
                                  "v": PIPELINE_VERSION}
                self._dirty = True
                self.done += 1
                log.info("OCR 완료 #%d (%.0fms, %d줄) -> %r", idx, dt, len(lines),
                         (self.lyrics(key, idx) or "")[:30])
                self.on_ready(key, idx)
                self._maybe_ai(key, idx, png, md5, ck)
            except Exception as e:      # noqa: BLE001
                self.failed += 1
                self.state, self.message = "error", f"{type(e).__name__}: {e}"
                log.exception("OCR 실패 #%s", idx)
            finally:
                self._queued.discard((key, idx))
                self._rm(png)

    # ---- AI 재인식 (선택) ----
    def _ai_ckey(self, md5: str) -> str:
        return f"a:{md5}|{self.ai.model}"

    def restore_ai(self, key: str, idx: int, ck: str) -> None:
        """이전 실행에서 AI 가 고친 결과가 저장돼 있으면 (OCR 캐시 적중 경로에서도) 바로 적용."""
        e = self._disk.get("ai|" + ck)
        if e and e.get("text"):
            self._ai_text[(key, idx)] = e["text"]

    def _maybe_ai(self, key: str, idx: int, png: str, md5: str, ck: str) -> None:
        """로컬 OCR 직후 호출. 캐시에 있으면 즉시 적용, 없고 '의심' 슬라이드면 AI 대기열에 넣는다 (방송 경로는 막지 않음)."""
        ai = self.ai
        if ai is None or not self.cfg.get("ai_enabled", True):
            return
        hit = self._disk.get(self._ai_ckey(md5))
        if hit and hit.get("text"):
            self._ai_text[(key, idx)] = hit["text"]
            self._disk["ai|" + ck] = {"text": hit["text"], "t": time.time()}
            self._dirty = True
            ai.hits += 1
            self.on_ready(key, idx)
            return
        if not ai.available() or (key, idx) in self._ai_pending:
            return
        fl = self.flags(key, idx)
        if not fl:
            return
        try:
            from ai_recog import prep_jpeg
            jpeg = prep_jpeg(png)
        except Exception:      # noqa: BLE001
            log.exception("AI 용 이미지 준비 실패")
            return
        r = self.get(key, idx)
        draft = self._local_text(*r) if r else ""
        self._ai_pending.add((key, idx))
        self._aq.put((key, idx, md5, ck, jpeg, draft))

    def _ai_run(self) -> None:
        _lower_priority()
        while not self._halt.is_set():
            try:
                key, idx, md5, ck, jpeg, draft = self._aq.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                text = self.ai.ask(jpeg, draft)
                if text:
                    self._ai_text[(key, idx)] = text
                    now = time.time()
                    self._disk[self._ai_ckey(md5)] = {"text": text, "t": now}
                    self._disk["ai|" + ck] = {"text": text, "t": now}
                    self._dirty = True
                    log.info("AI 재인식 #%d (%.0fms): %r -> %r", idx, self.ai.last_ms or 0, draft[:20], text[:20])
                    self.on_ready(key, idx)
            except Exception:      # noqa: BLE001
                log.exception("AI 재인식 처리 실패 #%s", idx)
            finally:
                self._ai_pending.discard((key, idx))

    def _res_stale(self, key, idx) -> bool:
        return False

    @staticmethod
    def _rm(png):
        try:
            os.unlink(png)
        except OSError:
            pass

    def stop(self) -> None:
        self._halt.set()
        if self.corrector is not None:
            try:
                self.corrector.stop()
            except Exception:      # noqa: BLE001
                pass
        self._save_disk()

    def status(self) -> dict:
        avg = sum(self.times) / len(self.times) if self.times else None
        return {"state": self.state, "message": self.message, "done": self.done, "failed": self.failed,
                "queued": len(self._queued), "avg_ms": None if avg is None else round(avg),
                "engine": getattr(self.engine, "name", None),
                "ai_done": len(self._ai_text), "ai_queued": len(self._ai_pending),
                "correct": self.corrector.status() if self.corrector is not None else None}


class DeckPrepper:
    """PowerPoint 스레드 전용. step() 을 감시 루프에서 자주 호출하면 열려 있는 모든 PPT 를 조금씩 준비한다."""

    def __init__(self, ocr: OcrPrep, cfg: dict):
        self.ocr = ocr
        self.cfg = cfg
        self.decks: dict[str, dict] = {}
        self._last_scan = 0.0
        self._tmp = Path(tempfile.gettempdir()) / "traycaption_ocr"
        self._tmp.mkdir(exist_ok=True)

    # ---- 판정 (extract 에서도 사용) ----
    def decide(self, backend, key: str, i: int, shapes=None) -> bool:
        deck = self.decks.get(key)
        if deck is not None and i in deck["need"]:
            return deck["need"][i]
        info = backend.slide_info(i, key if key else None)
        shapes = shapes if shapes is not None else backend.slide_shapes(i, key if key else None)
        need = need_ocr(self.cfg.get("ocr_mode", "auto"), info, shapes, float(self.cfg["font_size_ratio"]),
                        float(self.cfg.get("ocr_text_min_pt", 28)))
        if deck is not None:
            deck["need"][i] = need
            deck["info"][i] = info
        return need

    def _cache_key(self, deck: dict, key: str, i: int) -> str:
        info = deck["info"].get(i) or {}
        eng = getattr(self.ocr.engine, "name", "x")
        return (f"{key}|{deck['mtime']}|{info.get('id', i)}|{self.cfg.get('ocr_export_width', 1280)}"
                f"|{eng}|{PIPELINE_VERSION}")

    def _deck(self, d: dict) -> dict:
        deck = self.decks.get(d["key"])
        if deck and (deck["count"] != d["count"] or deck["mtime"] != d["mtime"]):
            self.ocr.forget(d["key"])
            deck = None
        if deck is None:
            deck = {"count": d["count"], "mtime": d["mtime"], "name": d["name"], "need": {}, "info": {},
                    "exported": set(), "scan": 0, "order": None}
            self.decks[d["key"]] = deck
        return deck

    def want(self, backend, key: str, i: int) -> None:
        """슬라이드쇼에서 곧 필요한 슬라이드 -> 가장 급하게 처리."""
        deck = self.decks.get(key)
        if deck is None or i in deck["exported"]:
            return
        self._export(backend, key, deck, i, urgent=True)

    def _export(self, backend, key, deck, i, urgent=False) -> None:
        ck = self._cache_key(deck, key, i)
        hit = self.ocr.cached(ck) if deck["mtime"] else None
        if hit:                                             # 이전에 처리한 파일 -> 내보내기 없이 즉시 사용
            lines, w, h = hit
            self.ocr.put(key, i, lines, w, h)
            self.ocr.restore_ai(key, i, ck)
            deck["exported"].add(i)
            self.ocr.on_ready(key, i)
            return
        png = str(self._tmp / f"s{abs(hash((key, i, time.time_ns()))) % 10**12}.png")
        try:
            backend.export_png(i, png, int(self.cfg.get("ocr_export_width", 1280)), key)
        except Exception:
            log.exception("슬라이드 이미지 내보내기 실패 #%s", i)
            deck["exported"].add(i)
            return
        deck["exported"].add(i)
        if urgent:
            self.ocr.reprioritize(key, i, png, ck)
        else:
            self.ocr.submit(key, i, png, ck, 1 + i)

    def step(self, backend, focus: tuple[str, int] | None, idle: bool) -> None:
        if self.cfg.get("ocr_mode", "auto") == "off" or self.ocr.engine is None:
            return
        now = time.monotonic()
        if now - self._last_scan > 1.0:                     # 열린 프레젠테이션 목록은 1초에 한 번만 확인
            self._last_scan = now
            try:
                listed = backend.presentations()
            except Exception:
                return
            keys = {d["key"] for d in listed}
            for k in [k for k in self.decks if k not in keys]:
                self.ocr.forget(k); del self.decks[k]
            self._list = listed
        for d in getattr(self, "_list", []):
            deck = self._deck(d)
            key = d["key"]
            n = deck["count"]
            if deck["order"] is None:
                deck["order"] = list(range(1, n + 1))
            if focus and focus[0] == key:                   # 슬라이드쇼 중이면 현재/다음/이전을 맨 앞으로
                pos = focus[1]
                first = [i for i in (pos, pos + 1, pos - 1) if 1 <= i <= n]
                deck["order"] = first + [i for i in deck["order"] if i not in first]
                deck["scan"] = 0
            show = focus is not None                             # 슬라이드쇼 중이면 전환이 최우선: 한 번에 15ms 만 사용
            t_end = time.monotonic() + (0.015 if show else 0.4)   # 쇼 전(PPT 막 열었을 때)에는 한꺼번에 몰아서 처리
            exported = 0
            for i in deck["order"]:
                if time.monotonic() > t_end and exported:
                    break
                if i in deck["exported"] or (i in deck["need"] and not deck["need"][i]):
                    continue
                urgent = bool(focus and focus[0] == key and abs(i - focus[1]) <= 1)
                if not urgent and not idle:
                    break
                try:
                    if backend.is_hidden(i, key) and not urgent:
                        deck["need"][i] = False
                        continue
                    if self.decide(backend, key, i):
                        if exported and not urgent and show:
                            break                            # 쇼 중에는 내보내기를 한 번에 한 장 (전환 지연 최소화)
                        self._export(backend, key, deck, i, urgent)
                        exported += 1
                except Exception:
                    log.exception("OCR 준비 중 오류 #%s", i)
                    deck["need"][i] = False

    def progress(self) -> list[dict]:
        out = []
        for key, deck in self.decks.items():
            need = [i for i, v in deck["need"].items() if v]
            done = [i for i in need if self.ocr.get(key, i) is not None]
            out.append({"key": key, "name": deck["name"], "slides": deck["count"], "scanned": len(deck["need"]),
                        "ocr_slides": len(need), "ocr_done": len(done),
                        "complete": len(deck["need"]) >= deck["count"] and len(done) == len(need)})
        return out
