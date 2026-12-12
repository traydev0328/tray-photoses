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
import time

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

    def _pres(self, key=None):
        """key=None 이면 슬라이드쇼 중인 프레젠테이션, 아니면 FullName 이 key 인 열려 있는 프레젠테이션."""
        if key is None:
            w = self._show()
            return w.Presentation if w else None
        for k in range(1, self.app.Presentations.Count + 1):
            p = self.app.Presentations(k)
            if p.FullName == key:
                return p
        return None

    def presentation_name(self):
        w = self._show()
        return w.Presentation.Name if w else ""

    def presentation_key(self):
        w = self._show()
        return w.Presentation.FullName if w else ""

    def presentations(self):
        """열려 있는 모든 프레젠테이션 (슬라이드쇼 여부와 무관) -> OCR 사전 준비용."""
        import os
        out = []
        for k in range(1, self.app.Presentations.Count + 1):
            p = self.app.Presentations(k)
            try:
                mt = os.stat(p.FullName).st_mtime_ns
            except OSError:
                mt = 0
            out.append({"key": p.FullName, "name": p.Name, "count": int(p.Slides.Count), "mtime": mt})
        return out

    def slide_info(self, i, key=None):
        pres = self._pres(key)
        sl = pres.Slides(i)
        sw, sh = float(pres.PageSetup.SlideWidth), float(pres.PageSetup.SlideHeight)
        acc = {"area": 0.0, "n": 0}

        def walk(shapes):
            for k in range(1, shapes.Count + 1):
                shp = shapes(k)
                try:
                    if not shp.Visible:
                        continue
                    acc["n"] += 1
                    if shp.Type == 6:
                        walk(shp.GroupItems)
                        continue
                    is_pic = shp.Type in (11, 13)
                    if not is_pic and shp.Type == 14:                        # 그림 자리표시자
                        try:
                            is_pic = shp.PlaceholderFormat.ContainedType == 13
                        except Exception:
                            pass
                    if not is_pic:
                        try:
                            is_pic = shp.Fill.Visible and shp.Fill.Type == 6   # 그림으로 채운 도형
                        except Exception:
                            pass
                    if is_pic:
                        acc["area"] += max(0.0, min(float(shp.Width), sw)) * max(0.0, min(float(shp.Height), sh))
                except Exception:
                    log.exception("도형 검사 실패 (건너뜀)")
        walk(sl.Shapes)
        try:
            bg = sl.Background.Fill if not sl.FollowMasterBackground else pres.SlideMaster.Background.Fill
            if bg.Type == 6:
                acc["area"] = sw * sh
        except Exception:
            pass
        return {"id": int(sl.SlideID), "pic_frac": min(1.0, acc["area"] / (sw * sh)), "shapes": acc["n"]}

    def export_png(self, i, path, width, key=None):
        pres = self._pres(key)
        sw, sh = float(pres.PageSetup.SlideWidth), float(pres.PageSetup.SlideHeight)
        height = int(round(width * sh / sw))
        pres.Slides(i).Export(path, "PNG", int(width), height)
        return int(width), height

    def step(self, cmd: str) -> bool:
        """컨트롤 덱 명령: next / prev / first / last (슬라이드쇼 중일 때만)."""
        w = self._show()
        if not w:
            return False
        v = w.View
        {"next": v.Next, "prev": v.Previous, "first": v.First, "last": v.Last}[cmd]()
        return True

    def slide_count(self):
        w = self._show()
        return w.Presentation.Slides.Count if w else 0

    def slideshow_position(self):
        w = self._show()
        if not w:
            return None
        return int(w.View.Slide.SlideIndex)

    def is_hidden(self, i, key=None):
        pres = self._pres(key)
        try:
            return bool(pres.Slides(i).SlideShowTransition.Hidden)
        except Exception:
            return False

    def slide_shapes(self, i, key=None):
        pres = self._pres(key)
        out: list[ShapeText] = []
        if not pres:
            return out
        self._collect(pres.Slides(i).Shapes, out)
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
    def presentation_key(self): return self.path
    def slide_count(self): return len(self.prs.slides)
    def slideshow_position(self): return self.position
    def is_hidden(self, i, key=None): return self.prs.slides[i - 1]._element.get("show") == "0"

    def presentations(self):
        import os
        try:
            mt = os.stat(self.path).st_mtime_ns
        except OSError:
            mt = 0
        return [{"key": self.path, "name": self.presentation_name(), "count": len(self.prs.slides), "mtime": mt}]

    def _pictures(self, shapes, out):
        for shp in shapes:
            if shp.shape_type == 6:
                self._pictures(shp.shapes, out)
            elif shp.shape_type == 13:
                out.append(shp)

    def slide_info(self, i, key=None):
        sl = self.prs.slides[i - 1]
        pics: list = []
        self._pictures(sl.shapes, pics)
        sw, sh = self.prs.slide_width, self.prs.slide_height
        area = sum(min(p.width, sw) * min(p.height, sh) for p in pics)
        return {"id": int(sl.slide_id), "pic_frac": min(1.0, area / (sw * sh)), "shapes": len(sl.shapes)}

    def export_png(self, i, path, width, key=None):
        """테스트/데모용 '렌더링': 그림 도형을 제 위치에 합성한다 (글자 도형은 그리지 않음 -> 이미지 가사 슬라이드 전용)."""
        import io
        from PIL import Image
        sw, sh = self.prs.slide_width, self.prs.slide_height
        height = int(round(width * sh / sw))
        canvas = Image.new("RGB", (int(width), height), (255, 255, 255))
        pics: list = []
        self._pictures(self.prs.slides[i - 1].shapes, pics)
        for p in pics:
            im = Image.open(io.BytesIO(p.image.blob)).convert("RGB")
            w, h = max(1, int(p.width * width / sw)), max(1, int(p.height * width / sw))
            canvas.paste(im.resize((w, h)), (int((p.left or 0) * width / sw), int((p.top or 0) * width / sw)))
        canvas.save(path)
        return int(width), height

    def goto(self, i: int | None):
        self.position = i
        self._cb()

    def step(self, cmd: str) -> bool:
        n = self.slide_count()
        if self.position is None or not n:
            return False
        self.goto({"next": min(n, self.position + 1), "prev": max(1, self.position - 1), "first": 1, "last": n}[cmd])
        return True

    def slide_shapes(self, i, key=None):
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
                 on_snapshot: Callable[[dict], None], on_status: Callable[[str, str], None], ocr=None,
                 on_deck: Callable[[dict], None] | None = None):
        super().__init__(daemon=True, name="ppt-watcher")
        self.ocr = ocr                                   # OcrPrep | None
        self.prepper = None
        if ocr is not None:
            from ocr_prep import DeckPrepper
            self.prepper = DeckPrepper(ocr, cfg)
            ocr.on_ready = self._ocr_ready
        self._dirty_slides: set[int] = set()
        from collections import deque
        self._cmds = deque(maxlen=20)
        self.on_deck = on_deck                           # 전체 가사 목록(미리 렌더링용) 전달
        self._deck_pub: dict = {}
        self._dict_scan: dict[str, dict] = {}            # 덱별 사전 만들기 진행 상황
        self._deck_sent = None
        self._last_change = 0.0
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

    def command(self, cmd: str) -> None:
        """다른 스레드(웹소켓)에서 호출: PowerPoint(COM)는 감시 스레드에서만 만져야 하므로 큐에 넣고 깨운다."""
        if cmd in ("next", "prev", "first", "last"):
            self._cmds.append(cmd)
            self.poke()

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

        key = b.presentation_key() if hasattr(b, "presentation_key") else ""
        use_ocr = self.prepper is not None and self.cfg.get("ocr_mode", "auto") != "off"

        def extract(i):
            ov = resolve_override(overrides, pres, i)
            if ov is not None:
                return ov
            shapes = b.slide_shapes(i)
            text = extract_lyrics(shapes, ratio)
            if use_ocr:
                try:
                    if self.prepper.decide(b, key, i, shapes):          # 이미지 가사 슬라이드
                        got = self.ocr.lyrics(key, i)
                        if got:
                            return got                                   # 사전 준비된 OCR 결과 (즉시)
                        if got is None:
                            self.prepper.want(b, key, i)                 # 아직이면 이 슬라이드를 최우선으로 처리
                except Exception:
                    log.exception("OCR 결과 조회 실패 (PPT 텍스트로 대체)")
            return text

        self.cache = SlideCache(extract, b.slide_count, b.is_hidden)

    def reload_config(self) -> None:
        """설정(폰트 비율/수동 교체/OCR 등)이 바뀌면 캐시를 다시 만들고 현재 슬라이드를 다시 전송한다."""
        self._reload = True
        self._deck_pub = {}
        if self.prepper:
            self.prepper.decks.clear()      # 판정을 다시 한다 (OCR 결과는 메모리/디스크 캐시에서 즉시 복원)
        self.poke()

    def _ocr_ready(self, key: str, idx: int) -> None:
        """OCR 작업 스레드에서 호출됨: 해당 슬라이드를 다시 읽도록 표시하고 감시 루프를 깨운다."""
        self._dirty_slides.add(idx)
        self._deck_pub.get("texts", {}).pop(idx, None)     # 전체 목록에서도 다시 읽는다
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
                while self._cmds:
                    c = self._cmds.popleft()
                    try:
                        if hasattr(self.backend, "step") and not self.backend.step(c):
                            log.info("명령 %s 무시됨 (슬라이드쇼 아님)", c)
                    except Exception:
                        log.exception("컨트롤 덱 명령 실패: %s", c)
                self._tick()
                self._prep()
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
            if self._status == "no_slideshow" and (self.ocr is None or self.ocr.pending() == 0):
                poll = max(poll, 1.0)   # 슬라이드쇼도 없고 OCR 할 일도 없으면 느긋하게 (시작/전환은 COM 이벤트가 즉시 깨운다)
            self._wake.wait(poll)       # 이벤트가 오면 즉시 깨어남, 아니면 poll 주기로 폴링
            self._wake.clear()
        if self.backend:
            try:
                self.backend.close()
            except Exception:
                pass

    def _prep(self):
        """열려 있는 모든 PPT 의 OCR 사전 준비를 조금씩 진행 (슬라이드 전환 직후 1초는 쉰다)."""
        if not self.prepper or self._wake.is_set():
            return
        b = self.backend
        pos = b.slideshow_position()
        focus = (b.presentation_key(), pos) if pos is not None else None
        idle = pos is None or time.monotonic() - self._last_change > 1.0
        self.prepper.step(b, focus, idle)
        dict_ready = self._scan_dict(b) if idle or focus is None else True
        if self.on_deck and idle and dict_ready:
            try:
                self._publish_deck(b, focus)
            except Exception:
                log.exception("전체 가사 목록 준비 실패")

    def _deck_text(self, b, key: str, name: str, i: int, use_ocr: bool):
        """한 슬라이드의 최종 자막 텍스트. OCR 결과를 아직 못 받았으면 None (나중에 다시 시도)."""
        ov = resolve_override(self.cfg.get("manual_overrides", {}), name, i)
        if ov is not None:
            return ov
        k = key or None
        shapes = b.slide_shapes(i, k)
        text = extract_lyrics(shapes, self.cfg["font_size_ratio"])
        if use_ocr and self.prepper.decide(b, key, i, shapes):
            return self.ocr.lyrics(key, i)             # None = 아직 인식 중
        return text

    def _flags(self, b, key: str, i: int) -> list[str]:
        """OCR 로 읽은 슬라이드의 1단(자동) 검수 의심 사유. 일반 텍스트 슬라이드는 항상 통과."""
        if self.ocr is None or self.prepper is None or self.cfg.get("ocr_mode", "auto") == "off":
            return []
        try:
            if resolve_override(self.cfg.get("manual_overrides", {}), b.presentation_name(), i) is not None:
                return []
            if not self.prepper.decide(b, key, i):
                return []
            return self.ocr.flags(key, i) or []
        except Exception:
            return []

    def _scan_dict(self, b) -> bool:
        """같은 PPT 의 모든 글자 가사 줄을 가사 사전에 모은다 (OCR 오인식 교정용). 끝났으면 True."""
        if self.ocr is None or not self.cfg.get("ocr_use_dict", True):
            return True
        listed = getattr(self.prepper, "_list", [])
        all_done = True
        t_end = time.monotonic() + 0.02
        for d in listed:
            sc = self._dict_scan.setdefault(d["key"], {"i": 1, "count": d["count"], "mtime": d["mtime"], "added": 0, "done": False})
            if sc["count"] != d["count"] or sc["mtime"] != d["mtime"]:
                sc.update(i=1, count=d["count"], mtime=d["mtime"], added=0, done=False)
            if sc["done"]:
                continue
            all_done = False
            while sc["i"] <= sc["count"] and time.monotonic() < t_end:
                try:
                    shapes = b.slide_shapes(sc["i"], d["key"] or None)
                    sc["added"] += self.ocr.dictionary.add([s.text for s in shapes if s.text and s.text.strip()])
                except Exception:
                    pass
                sc["i"] += 1
            if sc["i"] > sc["count"]:
                sc["done"] = True
                if sc["added"]:
                    log.info("가사 사전: %s 에서 %d줄 추가 (전체 %d줄)", d["name"], sc["added"], len(self.ocr.dictionary))
                    self._dict_changed()
            break
        return all_done

    def _dict_changed(self) -> None:
        """사전이 늘었으니 이미 만든 가사 캐시를 버리고 현재 슬라이드/전체 목록을 다시 계산한다."""
        self._reload = True
        self._deck_pub = {}
        self.poke()

    def reload_user_dict(self, text: str) -> int:
        d = self.ocr.dictionary
        d._lines = {k: v for k, v in d._lines.items() if k not in d._user}
        d._user.clear()
        n = d.add(text.splitlines(), user=True)
        self._dict_changed()
        return n

    def _publish_deck(self, b, focus) -> None:
        """PPT 를 열면 모든 슬라이드의 최종 가사를 한 번에 모아 서버(→ 오버레이)로 보내 미리 렌더링하게 한다."""
        listed = getattr(self.prepper, "_list", [])
        if focus:
            key = focus[0]
        elif listed:
            key = listed[0]["key"]
        else:
            return
        d = next((x for x in listed if x["key"] == key), None)
        if d is None:
            return
        pub = self._deck_pub
        if pub.get("key") != key or pub.get("mtime") != d["mtime"] or pub.get("count") != d["count"]:
            pub = self._deck_pub = {"key": key, "mtime": d["mtime"], "count": d["count"], "texts": {}}
        use_ocr = self.cfg.get("ocr_mode", "auto") != "off"
        t_end = time.monotonic() + 0.03                 # 한 번에 30ms 이하로 나눠서 모은다 (COM 읽기)
        for i in range(1, d["count"] + 1):
            if i in pub["texts"]:
                continue
            if time.monotonic() > t_end:
                return
            t = self._deck_text(b, key, d["name"], i, use_ocr)
            if t is None:
                continue
            pub["texts"][i] = t
            pub.setdefault("flags", {})[i] = self._flags(b, key, i)
        if len(pub["texts"]) < d["count"]:
            return
        slides = [pub["texts"][i] for i in range(1, d["count"] + 1)]
        sig = (key, tuple(slides), tuple(tuple(pub.get("flags", {}).get(i, [])) for i in range(1, d["count"] + 1)))
        if sig != self._deck_sent:
            self._deck_sent = sig
            flags = [pub.get("flags", {}).get(i, []) for i in range(1, d["count"] + 1)]
            self.on_deck({"key": key, "name": d["name"], "slides": slides, "flags": flags})

    def _tick(self):
        b = self.backend
        if self._dirty_slides and self.cache:
            for i in list(self._dirty_slides):
                self.cache.drop(i)
            self._dirty_slides.clear()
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
        self._last_change = time.monotonic()
        self.snapshot_count += 1
        try:
            fl = self._flags(b, b.presentation_key() if hasattr(b, "presentation_key") else "", pos)
        except Exception:
            fl = []
        self.on_snapshot({"current": cur, "prev": prev, "next": nxt,
                          "slide_index": pos, "presentation": pres, "review": {"flags": fl}})
