"""설정 로더 (exe 로 빌드되어도 exe 옆의 config.json 을 읽는다)."""
import json
import sys
from pathlib import Path


def app_dir() -> Path:
    """실행 파일(또는 소스) 위치. PyInstaller onefile 에서도 exe 옆 폴더를 가리킨다."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_dir() -> Path:
    """정적 파일(static/)이 들어있는 위치. PyInstaller onefile 은 임시 폴더(_MEIPASS)에 풀린다."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", app_dir()))
    return Path(__file__).resolve().parent


DEFAULTS = {
    "host": "0.0.0.0",
    "port": 8765,
    "heartbeat_timeout_sec": 5.0,
    "auth_token": "",
    "allow_remote_override": False,
    "log_level": "INFO",
}


def load_config(path: Path | None = None) -> dict:
    path = path or (app_dir() / "config.json")
    cfg = dict(DEFAULTS)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg
