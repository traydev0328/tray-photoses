"""설정 화면을 '앱 창'처럼 연다: Edge/Chrome 의 --app 모드(주소창 없는 창) → 실패하면 기본 브라우저."""
import os
import shutil
import subprocess
import sys
import webbrowser


def _candidates():
    if sys.platform.startswith("win"):
        for env in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
            base = os.environ.get(env)
            if base:
                yield os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
                yield os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")
    for name in ("msedge", "google-chrome", "chromium", "chrome"):
        p = shutil.which(name)
        if p:
            yield p


def open_window(url: str) -> None:
    for exe in _candidates():
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, f"--app={url}", "--window-size=1280,860"],
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return
            except OSError:
                continue
    webbrowser.open(url)
