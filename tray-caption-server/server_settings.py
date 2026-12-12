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
    "hotkeys_enabled": True,         # 프로그램 전역 단축키 (설정 > 단축키)
    "hotkeys": {"toggle_hide": "Ctrl+Alt+E", "toggle_freeze": "Ctrl+Alt+F", "approve": "Ctrl+Alt+A",
                "prev": "Ctrl+Alt+Left", "next": "Ctrl+Alt+Right"},
    "review_mode": "warn",           # off | warn | strict  (2단 검수)
    "log_level": "INFO",
}


def load_config(path: Path | None = None) -> dict:
    path = path or (app_dir() / "config.json")
    cfg = dict(DEFAULTS)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


CONFIG_KEYS = tuple(DEFAULTS)


def config_path() -> Path:
    return app_dir() / "config.json"


def save_config(cfg: dict, path: Path | None = None) -> None:
    """알려진 키만 원자적으로 저장 (저장 도중 전원이 꺼져도 config.json 이 깨지지 않게)."""
    from styles import atomic_write_json
    atomic_write_json(path or config_path(), {k: cfg[k] for k in CONFIG_KEYS if k in cfg})
