"""에이전트 설정 로더 + 로깅."""
import json
import logging
import logging.handlers
import sys
from pathlib import Path


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


DEFAULTS = {
    "server_url": "ws://127.0.0.1:8765/agent",   # 방송 PC 의 Tailscale IP 로 변경: ws://100.x.x.x:8765/agent
    "auth_token": "",
    "font_size_ratio": 0.8,          # 최대 폰트 크기의 80% 이상만 가사 본문
    "poll_interval_sec": 0.2,        # SlideIndex 폴링 주기
    "ppt_retry_sec": 5.0,            # PowerPoint 재연결 시도 간격
    "heartbeat_sec": 1.0,
    "manual_overrides": {},          # {"12": "텍스트", "파일명.pptx#3": "텍스트"}
    "log_level": "INFO",
}


def load_config(path: Path | None = None) -> dict:
    path = path or (app_dir() / "config.json")
    cfg = dict(DEFAULTS)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def setup_logging(level: str = "INFO") -> None:
    logs = app_dir() / "logs"
    logs.mkdir(exist_ok=True)
    handlers = [logging.handlers.RotatingFileHandler(
        logs / "agent.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
