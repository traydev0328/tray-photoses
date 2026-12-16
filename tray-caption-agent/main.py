"""TRAY CAPTION Agent (강단 PC) 진입점.

  python main.py                       # 실제 PowerPoint(COM) 감시 + 트레이 아이콘
  python main.py --no-tray             # 트레이 없이 콘솔 실행
  python main.py --demo 찬양.pptx --interval 3   # PowerPoint 없이 pptx 를 읽어 슬라이드쇼 흉내 (테스트/시연)
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading
import time

from ppt_watcher import ComBackend, PptWatcher, PptxBackend
from agent_settings import app_dir, load_config, setup_logging
from ws_client import WsClient

log = logging.getLogger("tray-caption-agent")


class AgentApp:
    def __init__(self, cfg: dict, backend_factory):
        self.cfg = cfg
        self.ppt_status, self.ppt_detail = "no_powerpoint", "PowerPoint 대기"
        self.ws = WsClient(cfg["server_url"], cfg.get("auth_token", ""), cfg["heartbeat_sec"],
                           on_status=lambda c: None,
                           on_command=lambda c: self.watcher.command(c))
        from ocr_engine import RapidOcrEngine
        from ocr_prep import OcrPrep
        # 이미지 가사 OCR: 엔진은 첫 작업 때 로드되므로 OCR 을 안 쓰면 비용이 없다
        from ai_recog import AiRecognizer
        from ai_corrector import AiCorrector
        from agent_settings import resource_dir
        self.ai = AiRecognizer(cfg, usage_path=app_dir() / "ai_usage.json", key_dirs=[app_dir(), resource_dir()])
        # v1.3: 모든 OCR 가사에 AI 띄어쓰기·맞춤법 교정 (키가 없거나 실패하면 오프라인 교정기로 자동 백업)
        self.corrector = AiCorrector(cfg, dirs=[app_dir(), resource_dir()],
                                    usage_path=app_dir() / "ai_correct_usage.json")
        self.ocr = OcrPrep(cfg, engine=RapidOcrEngine(limit_side=int(cfg.get("ocr_det_side", 1280)),
                                                      recover=bool(cfg.get("ocr_recover", True)),
                                                      music_prep=bool(cfg.get("ocr_music_prep", True)),
                                                      min_side=int(cfg.get("ocr_min_side", 0))),
                           cache_path=app_dir() / "ocr_cache.json", ai=self.ai, corrector=self.corrector)
        self.watcher = PptWatcher(backend_factory, cfg, self._on_snapshot, self._on_ppt_status, ocr=self.ocr,
                                  on_deck=self._on_deck)
        self.last_snapshot: dict | None = None
        self._ai_sent = 0.0
        self.dict_path = app_dir() / "lyrics_dict.txt"
        try:
            if self.dict_path.exists():
                self.ocr.dictionary.add(self.dict_path.read_text(encoding="utf-8").splitlines(), user=True)
        except OSError:
            pass
        from hotkeys import HotkeyManager
        self.hk = HotkeyManager(self._on_hotkey)

    def apply_config(self, new: dict) -> None:
        """설정 GUI 에서 저장한 값을 재시작 없이 반영 (같은 dict 를 감시 스레드도 공유하므로 제자리 갱신)."""
        old_url = (self.cfg["server_url"], self.cfg.get("auth_token", ""))
        self.cfg.update(new)
        self.ws.reconfigure(self.cfg["server_url"], self.cfg.get("auth_token", ""), self.cfg["heartbeat_sec"])
        self.ai.reset_block()                       # 키/모델을 고쳤다면 즉시 다시 시도
        self.corrector.reset_block()                # AI 교정기도 키를 고쳤다면 바로 다시 시도
        self.watcher.reload_config()
        if old_url != (self.cfg["server_url"], self.cfg.get("auth_token", "")):
            log.info("서버 주소 변경 -> 재연결")

    def _on_snapshot(self, snap: dict) -> None:
        prev = self.last_snapshot or {}
        self.last_snapshot = snap
        log.info("slide #%s -> %r", snap["slide_index"], snap["current"][:30])
        self.ws.send_update(snap)
        # 같은 슬라이드의 글자가 바뀌었으면(= AI 교정이 도착) 교정 전/후를 대시보드에 남긴다
        if prev.get("slide_index") == snap.get("slide_index") and prev.get("current") != snap.get("current"):
            self.ws.send_ai("ai_log", {"slide": snap.get("slide_index"),
                                       "before": prev.get("current", ""), "after": snap.get("current", "")})
        self._ai_report()

    def _ai_report(self, force: bool = False) -> None:
        """AI 교정 상태를 서버로 알린다(모바일 대시보드). 5초에 한 번만, 실패해도 방송은 그대로."""
        try:
            now = time.time()
            if not force and now - getattr(self, "_ai_sent", 0.0) < 5.0:
                return
            self._ai_sent = now
            st = self.corrector.status()
            self.ws.send_ai("ai_status", {k: st.get(k) for k in (
                "provider", "provider_label", "model", "active", "why_inactive", "used_today", "cap",
                "cache_hits", "cache_size", "last_ms", "last_route", "last_error", "corrected", "rejected")})
        except Exception:      # noqa: BLE001 - 진단용 정보: 실패해도 무시
            pass

    def _on_deck(self, deck: dict) -> None:
        log.info("전체 가사 %d장 준비 완료 (%s)", len(deck["slides"]), deck["name"])
        self.ws.send_deck(deck)

    def _on_ppt_status(self, status: str, detail: str) -> None:
        self.ppt_status, self.ppt_detail = status, detail

    def status(self) -> tuple[str, str]:
        """(트레이 색상 레벨, 설명). 정상=ok(초록) / 미연결=idle(회색) / 오류=error(빨강)"""
        if self.ppt_status == "error":
            return "error", f"오류: {self.ppt_detail[:60]}"
        if self.ppt_status == "no_powerpoint":
            return "idle", "PowerPoint 를 찾는 중 (5초마다 재시도)"
        if not self.ws.connected:
            return "idle", "서버 미연결 (자동 재연결 중)"
        if self.ppt_status == "no_slideshow":
            return "ok", "연결됨 · 슬라이드쇼 대기 중"
        return "ok", f"연결됨 · {self.ppt_detail}"

    HK_ACTIONS = {"toggle_hide": "자막 끄기/켜기", "toggle_freeze": "자막 고정/해제", "approve": "현재 가사 승인",
                  "prev": "이전 슬라이드", "next": "다음 슬라이드", "first": "처음 슬라이드", "last": "마지막 슬라이드",
                  "reload_overlay": "오버레이 새로고침"}

    def _on_hotkey(self, action: str) -> None:
        if action in ("next", "prev", "first", "last"):
            self.watcher.command(action)                 # 이 PC 의 PowerPoint 를 직접 넘김
        elif not self.ws.send_ctl(action):
            log.warning("단축키 %s: 서버에 연결되어 있지 않아 무시됨", action)

    def hotkeys_local_server(self) -> bool:
        from urllib.parse import urlparse
        host = (urlparse(self.cfg.get("server_url", "")).hostname or "").lower()
        return host in ("localhost", "127.0.0.1", "::1")

    def apply_hotkeys(self) -> None:
        """같은 PC 에 서버가 있으면(1대 모드) 서버가 같은 단축키를 처리하므로 여기서는 등록하지 않는다 (중복 충돌 방지)."""
        if self.hotkeys_local_server():
            self.hk.apply({}, False)
            self.hk.status = {}
            return
        self.hk.apply(self.cfg.get("hotkeys", {}), bool(self.cfg.get("hotkeys_enabled", True)))

    def start(self):
        self.ws.start()
        self.ws.wait_ready()
        self.watcher.start()
        threading.Thread(target=self.apply_hotkeys, daemon=True, name="hotkeys-init").start()
        self.ocr.warm_up()

    def stop(self):
        self.hk.stop()
        self.watcher.stop()
        self.ocr.stop()
        self.corrector.stop()
        self.ws.stop()


def ocr_selftest(image: str, out: str | None) -> int:
    """exe/설치본에서 OCR 이 실제로 동작하는지 확인 (모델 파일 위치, onnxruntime, rapidocr 데이터 파일)."""
    import json
    import time
    res = {"ok": False}
    try:
        from ocr_engine import RapidOcrEngine, find_model
        from ocr_text import apply_korean_correction, select_lyrics
        res["models"] = {k: str(find_model(k)) for k in ("det", "rec")}
        eng = RapidOcrEngine()
        t0 = time.perf_counter()
        eng.load()
        res["load_ms"] = round((time.perf_counter() - t0) * 1000)
        if image:
            t0 = time.perf_counter()
            lines = eng.recognize(image)
            res["ocr_ms"] = round((time.perf_counter() - t0) * 1000)
            res["lines"] = [l.to_json() for l in lines]
            res["text"] = select_lyrics(lines, max((l.y + l.h for l in lines), default=1080))
            # 띄어쓰기가 무너진 줄을 한국어 교정기(ko_vocab.json 동봉 여부까지)로 되살리는지 확인
            res["text_corrected"] = apply_korean_correction(res["text"], only_sparse=True)
            # v1.3 AI 교정기 모듈/키 상태 (exe 안에서 import 되는지 확인, 네트워크는 부르지 않음)
            try:
                from ai_corrector import AiCorrector
                c = AiCorrector(load_config(), start=False)
                res["ai_correct"] = c.status()
                c.stop()
            except Exception as e:      # noqa: BLE001
                res["ai_correct"] = {"error": f"{type(e).__name__}: {e}"}
        else:
            import numpy as np
            eng.recognize(np.full((360, 640, 3), 255, dtype=np.uint8))
        res["ok"] = True
    except Exception as e:      # noqa: BLE001
        res["error"] = f"{type(e).__name__}: {e}"
    txt = json.dumps(res, ensure_ascii=False, indent=2)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(txt)
    elif sys.stdout is not None:
        print(txt)
    return 0 if res["ok"] else 1


def already_running(ui_port: int) -> bool:
    """같은 PC 에서 이미 에이전트가 떠 있는지 설정 서버로 확인 (중복 실행 방지, '설정 열기' 바로가기 지원)."""
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{ui_port}/api/status", timeout=1) as r:
            return "server_url" in json.loads(r.read().decode("utf-8"))
    except Exception:
        return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-tray", action="store_true")
    ap.add_argument("--demo", metavar="PPTX", help="PowerPoint 대신 pptx 파일로 슬라이드쇼를 흉내냄")
    ap.add_argument("--interval", type=float, default=3.0, help="--demo 슬라이드 자동 넘김 간격(초)")
    ap.add_argument("--server", help="config.json 의 server_url 덮어쓰기")
    ap.add_argument("--ocr-selftest", nargs="?", const="", metavar="IMAGE",
                    help="OCR 엔진/모델이 정상 로드되는지 검사하고 종료 (IMAGE 가 있으면 그 이미지를 인식)")
    ap.add_argument("--selftest-out", help="--ocr-selftest 결과(JSON)를 저장할 파일 (창 없는 exe 용)")
    ap.add_argument("--open-settings", action="store_true", help="시작하면서 설정 화면을 연다 (설치 직후 등)")
    ap.add_argument("--ui-port", type=int, default=8766, help="설정 화면 포트 (기본 8766)")
    ap.add_argument("--background", action="store_true", help="창 없이 트레이로만 시작 (Windows 시작 시 자동 실행용)")
    args = ap.parse_args()
    # 바로가기/더블클릭으로 실행하면 항상 설정 '홈'을 연다. 자동 실행(--background)만 조용히 트레이로 시작.
    if sys.platform.startswith("win") and not args.background and not args.no_tray and not args.demo:
        args.open_settings = True

    if args.ocr_selftest is not None:
        sys.exit(ocr_selftest(args.ocr_selftest, args.selftest_out))
    if not args.demo and already_running(args.ui_port):
        if args.open_settings:
            from appwindow import open_window
            open_window(f"http://127.0.0.1:{args.ui_port}")
        return
    cfg = load_config()
    if args.server:
        cfg["server_url"] = args.server
    setup_logging(cfg["log_level"])

    demo_backend = None
    if args.demo:
        demo_backend = PptxBackend(args.demo)
        factory = lambda: demo_backend
    else:
        factory = ComBackend

    app = AgentApp(cfg, factory)
    app.start()

    from settings_server import SettingsServer
    ui = SettingsServer(app, args.ui_port)
    try:
        ui.start()
    except OSError as e:
        log.warning("설정 화면을 시작하지 못했습니다: %s", e)
        ui = None
    if ui and args.open_settings and not args.no_tray:
        from appwindow import open_window
        open_window(ui.url)

    if demo_backend:
        def advance():
            n = demo_backend.slide_count()
            demo_backend.goto(1)
            i = 1
            while True:
                time.sleep(args.interval)
                i = i % n + 1
                demo_backend.goto(i)
        threading.Thread(target=advance, daemon=True).start()

    if args.no_tray:
        if ui:
            print(f"설정 화면: {ui.url}")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            app.stop()
        return

    from appwindow import open_window
    from tray_icon import TrayIcon
    TrayIcon(app.status, app.ws.force_reconnect, app.stop,
             on_settings=(lambda: open_window(ui.url)) if ui else None).run()


if __name__ == "__main__":
    main()
