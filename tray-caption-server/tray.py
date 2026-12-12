"""서버 트레이 아이콘 (Windows). 초록=에이전트 연결 / 회색=대기 / 우클릭 메뉴."""
import os
import threading
import time

import pystray
from PIL import Image, ImageDraw

from appwindow import open_window
from server_settings import app_dir


def _icon(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, 60, 60), 14, fill=(24, 24, 28, 255))
    d.ellipse((18, 18, 46, 46), fill=color)
    return img


def run_tray(app, url):
    hub = app["hub"]
    icon = pystray.Icon("tray-caption-server", _icon((120, 120, 120, 255)), "TRAY CAPTION Server")

    def status_text(_=None):
        return "강단 에이전트: 연결됨" if hub.state.agent_connected else "강단 에이전트: 대기/끊김 (자막 유지 중)"

    icon.menu = pystray.Menu(
        pystray.MenuItem(status_text, None, enabled=False),
        pystray.MenuItem("설정 열기 (디자인·연결·서버)", lambda: open_window(url + "/settings"), default=True),
        pystray.MenuItem("컨트롤 덱 열기 (자막 끄기·검수)", lambda: open_window(url + "/deck")),
        pystray.MenuItem("모니터 열기", lambda: open_window(url + "/monitor")),
        pystray.MenuItem("오버레이 주소 복사용 열기", lambda: webbrowser.open(url + "/overlay")),
        pystray.MenuItem("로그 폴더 열기", lambda: os.startfile(app_dir() / "logs")),
        pystray.MenuItem("종료", lambda: icon.stop()),
    )

    def refresh():
        last = None
        while True:
            time.sleep(1)
            c = hub.state.agent_connected
            if c != last:
                icon.icon = _icon((46, 204, 113, 255) if c else (120, 120, 120, 255))
                icon.update_menu()
                last = c

    threading.Thread(target=refresh, daemon=True).start()
    icon.run()
