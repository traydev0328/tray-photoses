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
from agent_settings import load_config, setup_logging
from ws_client import WsClient

log = logging.getLogger("tray-caption-agent")


class AgentApp:
    def __init__(self, cfg: dict, backend_factory):
        self.cfg = cfg
        self.ppt_status, self.ppt_detail = "no_powerpoint", "PowerPoint 대기"
        self.ws = WsClient(cfg["server_url"], cfg.get("auth_token", ""), cfg["heartbeat_sec"],
                           on_status=lambda c: None)
        self.watcher = PptWatcher(backend_factory, cfg, self._on_snapshot, self._on_ppt_status)

    def _on_snapshot(self, snap: dict) -> None:
        log.info("slide #%s -> %r", snap["slide_index"], snap["current"][:30])
        self.ws.send_update(snap)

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

    def start(self):
        self.ws.start()
        self.ws.wait_ready()
        self.watcher.start()

    def stop(self):
        self.watcher.stop()
        self.ws.stop()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-tray", action="store_true")
    ap.add_argument("--demo", metavar="PPTX", help="PowerPoint 대신 pptx 파일로 슬라이드쇼를 흉내냄")
    ap.add_argument("--interval", type=float, default=3.0, help="--demo 슬라이드 자동 넘김 간격(초)")
    ap.add_argument("--server", help="config.json 의 server_url 덮어쓰기")
    args = ap.parse_args()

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
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            app.stop()
        return

    from tray_icon import TrayIcon
    TrayIcon(app.status, app.ws.force_reconnect, app.stop).run()


if __name__ == "__main__":
    main()
