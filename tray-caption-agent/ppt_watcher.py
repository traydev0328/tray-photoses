"""PowerPoint 감시: COM 이벤트 후킹 + 0.2초 폴링 백업.

Backend 인터페이스(duck typing):
    connect() / close()
    presentation_name() -> str
    slide_count() -> int
    slideshow_position() -> int | None   # 슬라이드쇼 중이 아니면 None, 아니면 현재 슬라이드 번호(1부터)
    slide_shapes(i) -> list[ShapeText]
    is_hidden(i) -> bool
    pump() -> None                       # COM 메시지 펌프 (이벤트 수신용)
    set_event_callback(cb)
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from cache import SlideCache
from text_extractor import ShapeText, extract_lyrics, resolve_override

log = logging.getLogger("tray-caption-agent.ppt")


# --------------------------------------------------------------------------- COM (Windows)
class ComBackend:
    """실제 PowerPoint (pywin32). Windows + PowerPoint 설치 환경에서만 동작."""

    def __init__(self):
        self.app = None
        self._cb: Callable[[], None] = lambda: None
        self._events = None

    def set_event_callback(self, cb):
        self._cb = cb

    def connect(self):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()                      # 이 스레드에서 COM 사용
        self.app = win32com.client.GetActiveObject("PowerPoint.Application")
        backend = self

        class _Events:
            def OnSlideShowNextSlide(self, Wn): backend._cb()
            def OnSlideShowBegin(self, Wn): backend._cb()
            def OnSlideShowEnd(self, Pres): backend._cb()
            def OnSlideShowNextBuild(self, Wn): backend._cb()

        try:
            self._events = win32com.client.WithEvents(self.app, _Events)
        except Exception:                             # 이벤트 실패해도 폴링이 보정한다
            log.exception("PowerPoint 이벤트 후킹 실패 -> 폴링만 사용")
        log.info("PowerPoint 연결됨")

    def close(self):
        self._events = None
        self.app = None
        try:
            import pythoncom
            pythoncom.CoUninitialize()
        except Exception:
            pass

    def pump(self):
        import pythoncom
        pythoncom.PumpWaitingMessages()

    def _show(self):
        if self.app.SlideShowWindows.Count == 0:
            return None
        return self.app.SlideShowWindows(1)

    def presentation_name(self):
        w = self._show()
        return w.Presentation.Name if w else ""

    def slide_count(self):
        w = self._show()
        return w.Presentation.Slides.Count if w else 0

    def slideshow_position(self):
        w = self._show()
        if not w:
            return None
        return int(w.View.Slide.SlideIndex)

    def is_hidden(self, i):
        w = self._show()
        try:
            return bool(w.Presentation.Slides(i).SlideShowTransition.Hidden)
        except Exception:
            return False

    def slide_shapes(self, i):
        w = self._show()
        out: list[ShapeText] = []
        if not w:
            return out
        self._collect(w.Presentation.Slides(i).Shapes, out)
        return out

    def _collect(self, shapes, out):
        for k in range(1, shapes.Count + 1):
            shp = shapes(k)
            try:
                if not shp.Visible:
                    continue
                if shp.Type == 6:                      # msoGroup
                    self._collect(shp.GroupItems, out)
                    continue
                if not shp.HasTextFrame or not shp.TextFrame.HasText:
                    continue
                tr = shp.TextFrame.TextRange
                size = None
                runs = tr.Runs()
                for r in range(1, runs.Count + 1):
                    s = tr.Runs(r)
                    if s.Text.strip():
                        fs = float(s.Font.Size)
                        size = fs if size is None else max(size, fs)
                if size is None:
                    size = float(tr.Font.Size)
                out.append(ShapeText(tr.Text, size, float(shp.Top), float(shp.Left)))
            except Exception:
                log.exception("도형 읽기 실패 (건너뜀)")


# --------------------------------------------------------------------------- python-pptx (테스트/데모)
class PptxBackend:
    """.pptx 파일을 읽어 슬라이드쇼를 흉내낸다. 단위/통합 테스트와 --demo 모드용 (PowerPoint 불필요)."""

    def __init__(self, path: str):
        from pptx import Presentation
        self.path = path
        self.prs = Presentation(path)
        self.position: int | None = None
        self._cb = lambda: None
        self.connected = True

    def set_event_callback(self, cb): self._cb = cb
    def connect(self): self.connected = True
    def close(self): self.connected = False
    def pump(self): pass
    def presentation_name(self): return self.path.split("/")[-1]
    def slide_count(self): return len(self.prs.slides)
    def slideshow_position(self): return self.position
    def is_hidden(self, i): return self.prs.slides[i - 1]._element.get("show") == "0"

    def goto(self, i: int | None):
        self.position = i
        self._cb()

    def slide_shapes(self, i):
        out: list[ShapeText] = []
        self._collect(self.prs.slides[i - 1].shapes, out)
        return out

    def _collect(self, shapes, out):
        for shp in shapes:
            if shp.shape_type == 6:
                self._collect(shp.shapes, out)
                continue
            if not getattr(shp, "has_text_frame", False) or not shp.text_frame.text.strip():
                continue
            size = None
            for p in shp.text_frame.paragraphs:
                for r in p.runs:
                    if r.text.strip() and r.font.size is not None:
                        pt = r.font.size.pt
                        size = pt if size is None else max(size, pt)
            paras = "\n".join(p.text for p in shp.text_frame.paragraphs)
            out.append(ShapeText(paras, size, (shp.top or 0) / 12700.0, (shp.left or 0) / 12700.0))


# --------------------------------------------------------------------------- Watcher
class PptWatcher(threading.Thread):
    """백엔드를 감시하다가 슬라이드/텍스트가 바뀌면 on_snapshot(dict) 호출.

    status: 'no_powerpoint' | 'no_slideshow' | 'tracking' | 'error'
    """

    def __init__(self, backend_factory: Callable[[], object], cfg: dict,
                 on_snapshot: Callable[[dict], None], on_status: Callable[[str, str], None]):
        super().__init__(daemon=True, name="ppt-watcher")
        self.factory = backend_factory
        self.cfg = cfg
        self.on_snapshot = on_snapshot
        self.on_status = on_status
        self._halt = threading.Event()
        self._wake = threading.Event()
        self.backend = None
        self.cache: SlideCache | None = None
        self._last_key = None
        self._status = None
        self.snapshot_count = 0

    def stop(self):
        self._halt.set()
        self._wake.set()

    def poke(self):
        self._wake.set()

    def _set_status(self, s: str, detail: str = ""):
        if s != self._status:
            self._status = s
            log.info("status: %s %s", s, detail)
            self.on_status(s, detail)

    def _build_cache(self):
        b = self.backend
        pres = b.presentation_name()
        ratio = self.cfg["font_size_ratio"]
        overrides = self.cfg.get("manual_overrides", {})

        def extract(i):
            ov = resolve_override(overrides, pres, i)
            if ov is not None:
                return ov
            return extract_lyrics(b.slide_shapes(i), ratio)

        self.cache = SlideCache(extract, b.slide_count, b.is_hidden)

    def reload_config(self) -> None:
        """설정(폰트 비율/수동 교체 등)이 바뀌면 캐시를 다시 만들고 현재 슬라이드를 다시 전송한다."""
        self._reload = True
        self.poke()

    def run(self):
        self._reload = getattr(self, "_reload", False)
        while not self._halt.is_set():
            poll = float(self.cfg["poll_interval_sec"])      # 매 반복마다 읽어서 설정 변경이 즉시 반영됨
            retry = float(self.cfg["ppt_retry_sec"])
            if self._reload:
                self._reload = False
                if self.backend is not None:
                    self._build_cache()
                    self._last_key = None
            if self.backend is None:
                try:
                    b = self.factory()
                    b.set_event_callback(self.poke)
                    b.connect()
                    self.backend = b
                    self._last_key = None
                    self._set_status("no_slideshow", "PowerPoint 연결됨")
                except Exception as e:
                    self.backend = None
                    self._set_status("no_powerpoint", str(e))
                    self._halt.wait(retry)
                    continue
            try:
                self.backend.pump()
                self._tick()
            except Exception as e:
                log.exception("감시 오류 (PowerPoint 종료됐을 수 있음) -> 재연결")
                try:
                    self.backend.close()
                except Exception:
                    pass
                self.backend, self.cache = None, None
                self._set_status("error", str(e))
                self._halt.wait(retry)
                continue
            self._wake.wait(poll)       # 이벤트가 오면 즉시 깨어남, 아니면 poll 주기로 폴링
            self._wake.clear()
        if self.backend:
            try:
                self.backend.close()
            except Exception:
                pass

    def _tick(self):
        b = self.backend
        pos = b.slideshow_position()
        if pos is None:
            self._set_status("no_slideshow", "슬라이드쇼 아님 (대기)")
            self._last_key = None
            if self.cache:
                self.cache.invalidate()
            return
        pres = b.presentation_name()
        if self.cache is None or self._last_key is None or self._last_key[0] != pres:
            self._build_cache()
        self._set_status("tracking", f"{pres} #{pos}")
        prev, cur, nxt = self.cache.triplet(pos)
        key = (pres, pos, cur, nxt, prev)
        if key == self._last_key:
            return
        self._last_key = key
        self.snapshot_count += 1
        self.on_snapshot({"current": cur, "prev": prev, "next": nxt,
                          "slide_index": pos, "presentation": pres})
