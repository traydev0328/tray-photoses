"""시스템 트레이 아이콘: 초록=정상 / 회색=미연결 / 빨강=오류."""
from __future__ import annotations

import os
import sys
import subprocess
import threading
import time
from typing import Callable

import pystray

from agent_settings import app_dir
from icon_image import make_icon

def _open(path):
    if sys.platform.startswith("win"):
        os.startfile(path)                      # noqa
    else:
        subprocess.Popen(["xdg-open", str(path)])


class TrayIcon:
    def __init__(self, get_status: Callable[[], tuple[str, str]], on_reconnect: Callable[[], None],
                 on_quit: Callable[[], None], on_settings: Callable[[], None] | None = None):
        self.get_status = get_status
        self.icon = pystray.Icon("tray-caption-agent", make_icon("idle"), "TRAY CAPTION Agent")
        self.icon.menu = pystray.Menu(
            pystray.MenuItem(lambda _: self.get_status()[1], None, enabled=False),
            pystray.MenuItem("설정 열기 (서버 주소·인식·시작)", lambda: on_settings and on_settings(), default=True),
            pystray.MenuItem("서버 재연결", lambda: on_reconnect()),
            pystray.MenuItem("로그 폴더 열기", lambda: _open(app_dir() / "logs")),
            pystray.MenuItem("종료", lambda: (on_quit(), self.icon.stop())),
        )
        self._stop = False

    def _refresh(self):
        last = None
        while not self._stop:
            time.sleep(0.5)
            level, text = self.get_status()
            if (level, text) != last:
                self.icon.icon = make_icon(level)
                self.icon.title = "TRAY CAPTION · " + text
                self.icon.update_menu()
                last = (level, text)

    def run(self):
        threading.Thread(target=self._refresh, daemon=True).start()
        self.icon.run()
        self._stop = True
