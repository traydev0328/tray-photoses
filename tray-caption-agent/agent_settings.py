"""에이전트 설정 로더 + 로깅."""
import json
import logging
import re
import logging.handlers
import sys
from pathlib import Path


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_dir() -> Path:
    """ui/ 폴더 위치 (PyInstaller onefile 은 _MEIPASS)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", app_dir()))
    return Path(__file__).resolve().parent


DEFAULTS = {
    "server_url": "ws://127.0.0.1:8765/agent",   # 방송 PC 의 Tailscale IP 로 변경: ws://100.x.x.x:8765/agent
    "auth_token": "",
    "font_size_ratio": 0.8,          # 최대 폰트 크기의 80% 이상만 가사 본문
    "poll_interval_sec": 0.05,       # 슬라이드쇼 중 SlideIndex 폴링 주기 (짧을수록 전환 반영이 빠름)
    "ppt_retry_sec": 5.0,            # PowerPoint 재연결 시도 간격
    "heartbeat_sec": 1.0,
    "manual_overrides": {},          # {"12": "텍스트", "파일명.pptx#3": "텍스트"}
    "ocr_mode": "auto",              # auto: PPT 글자가 없는 이미지 슬라이드만 / always: 그림 있는 슬라이드 항상 / off
    "ocr_height_ratio": 0.7,         # OCR 줄 높이가 가장 큰 줄의 이 비율 이상일 때만 가사 (로고/쪽번호 제외)
    "ocr_min_conf": 0.5,             # 인식 신뢰도 하한
    "ocr_text_min_pt": 28,           # 이 크기(pt)보다 작은 PPT 글자만 있으면 이미지 가사로 본다
    "ocr_use_dict": True,            # 같은 PPT 의 글자 가사 + 사용자 사전으로 OCR 오인식 교정
    "ocr_use_corrector": True,       # 사전 스냅 뒤에 한국어 교정기(korean_corrector)로 띄어쓰기·한 글자 오타 교정
    "ocr_snap_ratio": 0.84,          # 교정 유사도 기준 (낮을수록 더 많이 고침)
    "ocr_export_width": 1920,        # OCR 에 쓰는 슬라이드 이미지 가로 해상도(px)
    "ocr_det_side": 1280,            # 검출/인식에 쓰는 긴 변 길이(px). 크면 정확↑ 느림
    "ocr_recover": True,             # 악보 가사 누락 복구: 의심 줄 재인식 + 놓친 줄 구제
    "ocr_music_prep": True,          # 악보 슬라이드 전용 전처리(오선지·음표 분리)
    "ocr_min_side": 0,               # 0=자동 확대 없음. 아주 작게 내보낸 슬라이드만 키우고 싶을 때 900~1200
    "ai_enabled": True,              # AI 재인식: 1단 검수에서 의심된 슬라이드만 Gemini 로 다시 읽음 (API 키가 있을 때만 동작)
    "ai_model": "gemini-3.5-flash-lite",
    "ai_fallback_models": ["gemini-3.1-flash-lite", "gemini-3.5-flash"],   # 과부하/한도일 때 순서대로 시도
    "ai_daily_cap": 180,             # 하루 최대 호출 수 (Google 무료 한도 500/일 중 여유를 남김)
    "ai_timeout": 12.0,
    "ai_api_key": "",                # 비어 있으면 TRAY_GEMINI_KEY / gemini_key.txt / 설치 파일 기본 키 순으로 찾음
    "ai_correct_enabled": True,      # v1.3: 모든 OCR 가사에 AI 띄어쓰기·맞춤법 교정 (키가 없으면 자동으로 오프라인 교정기)
    "ai_correct_provider": "tray",   # tray(TRAY Router·1순위, 기본 모델 tray-hard) | hari(HARI 무료 체인·2순위 폴백) | auto | groq | gemini | openai
    "ai_correct_use_builtin": True,  # HARI 앱 키(2순위 폴백) 사용
    "ai_correct_hari_key": "",       # 비우면 내장 앱 키(권장). 다른 HARI 서버를 쓸 때만 입력
    "ai_correct_hari_url": "",       # 비어 있으면 https://hari.ai-trak-tray.workers.dev/api/v1
    "ai_correct_tray_key": "",       # 비우면 TRAY_ROUTER_API_KEY 환경변수 / tray_router_key.txt / ai_correct_api_key 순으로 찾음
    "ai_correct_tray_url": "",       # 비어 있으면 https://tray-router.ai-trak-tray.workers.dev/v1
    "ai_correct_model": "",          # 비어 있으면 프로바이더 기본 모델 (TRAY Router = tray-hard)
    "ai_correct_api_key": "",        # 직접 쓸 때만: 설정 화면 키 / TRAY_ROUTER_API_KEY / TRAY_GROQ_KEY / TRAY_GEMINI_KEY / *_key.txt
    "ai_correct_timeout": 50.0,      # 호출당 제한 시간(초). tray-hard 체인(라우터 예산 45초) + 여유 5초
    "ai_correct_daily_cap": 400,      # 하루 최대 호출 수
    "ai_correct_cache_ttl_min": 360,  # 같은 가사 캐시 유지 시간(분) — 그 동안은 호출 0회
    "ai_correct_cache_size": 512,     # 메모리 캐시 항목 수 (LRU)
    "ai_correct_base_url": "",        # openai 호환 엔드포인트 주소 (예: 다른 무료 API)
    "hotkeys_enabled": True,         # 전역 단축키 (설정 > 단축키). 같은 PC 에 서버가 있으면 서버가 처리
    "hotkeys": {"toggle_hide": "Ctrl+Alt+E", "toggle_freeze": "Ctrl+Alt+F", "approve": "Ctrl+Alt+A",
                "prev": "Ctrl+Alt+Left", "next": "Ctrl+Alt+Right"},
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


def save_config(cfg: dict, path: Path | None = None) -> None:
    """알려진 키만 원자적으로 저장."""
    import os
    import tempfile
    path = path or (app_dir() / "config.json")
    data = {k: cfg[k] for k in CONFIG_KEYS if k in cfg}
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def validate_config(raw: dict, current: dict) -> tuple[dict, list[str]]:
    from urllib.parse import urlparse
    new, errs = dict(current), []

    def num(key, lo, hi, label):
        if key in raw:
            v = raw[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                errs.append(f"{label}은(는) {lo}~{hi} 사이여야 합니다")
            else:
                new[key] = float(v)

    if "server_url" in raw:
        u = raw["server_url"]
        try:
            pr = urlparse(u)
            ok = pr.scheme in ("ws", "wss") and bool(pr.hostname) and (pr.port is None or 1 <= pr.port <= 65535)
        except ValueError:
            ok = False
        if ok and isinstance(u, str) and len(u) <= 300:
            new["server_url"] = u
        else:
            errs.append("서버 주소가 올바르지 않습니다 (예: ws://100.64.0.5:8765/agent)")
    if "auth_token" in raw:
        t = raw["auth_token"]
        if isinstance(t, str) and len(t) <= 64 and not any(c.isspace() or c in '&?#"\'<>' for c in t):
            new["auth_token"] = t
        else:
            errs.append("토큰은 공백/특수문자 없이 64자 이하여야 합니다")
    num("font_size_ratio", 0.3, 1.0, "가사 폰트 비율")
    num("poll_interval_sec", 0.05, 2.0, "폴링 주기")
    num("ppt_retry_sec", 1.0, 60.0, "PowerPoint 재시도 간격")
    num("heartbeat_sec", 0.5, 10.0, "하트비트 간격")
    num("ocr_height_ratio", 0.2, 1.0, "OCR 글자 높이 비율")
    num("ocr_min_conf", 0.1, 0.95, "OCR 신뢰도 하한")
    num("ocr_text_min_pt", 8, 120, "이미지 가사 판정 글자 크기")
    if "ocr_export_width" in raw:
        v = raw["ocr_export_width"]
        if isinstance(v, int) and not isinstance(v, bool) and 640 <= v <= 2560:
            new["ocr_export_width"] = v
        else:
            errs.append("OCR 이미지 가로 해상도는 640~2560 사이 정수여야 합니다")
    num("ocr_snap_ratio", 0.6, 0.98, "가사 사전 교정 기준")
    num("ocr_det_side", 640, 2560, "OCR 검출 해상도")
    num("ocr_min_side", 0, 2560, "OCR 최소 확대 크기")
    for k, label in (("ocr_recover", "가사 누락 복구"), ("ocr_music_prep", "악보 전용 전처리"),
                     ("ocr_use_corrector", "한국어 교정기")):
        if k in raw:
            if isinstance(raw[k], bool):
                new[k] = raw[k]
            else:
                errs.append(f"{k} 는 true/false 여야 합니다")
    if "ocr_use_dict" in raw:
        if isinstance(raw["ocr_use_dict"], bool):
            new["ocr_use_dict"] = raw["ocr_use_dict"]
        else:
            errs.append("ocr_use_dict 는 true/false 여야 합니다")
    if "ai_enabled" in raw:
        if isinstance(raw["ai_enabled"], bool):
            new["ai_enabled"] = raw["ai_enabled"]
        else:
            errs.append("ai_enabled 는 true/false 여야 합니다")
    if "ai_model" in raw:
        m = raw["ai_model"]
        if isinstance(m, str) and re.fullmatch(r"[A-Za-z0-9._-]{3,60}", m):
            new["ai_model"] = m
        else:
            errs.append("AI 모델 이름이 올바르지 않습니다 (예: gemini-3.5-flash-lite)")
    if "ai_daily_cap" in raw:
        v = raw["ai_daily_cap"]
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 5000:
            new["ai_daily_cap"] = v
        else:
            errs.append("AI 하루 호출 상한은 0~5000 사이 정수여야 합니다")
    if "ai_api_key" in raw:
        k = raw["ai_api_key"]
        if isinstance(k, str) and len(k) <= 200 and not any(c.isspace() for c in k):
            new["ai_api_key"] = k
        else:
            errs.append("API 키는 공백 없이 200자 이하여야 합니다")
    # ---- v1.3 AI 교정기 ----
    if "ai_correct_enabled" in raw:
        if isinstance(raw["ai_correct_enabled"], bool):
            new["ai_correct_enabled"] = raw["ai_correct_enabled"]
        else:
            errs.append("ai_correct_enabled 는 true/false 여야 합니다")
    if "ai_correct_provider" in raw:
        p = raw["ai_correct_provider"]
        if isinstance(p, str) and p in ("tray", "hari", "auto", "groq", "gemini", "openai"):
            new["ai_correct_provider"] = p
        else:
            errs.append("AI 교정 프로바이더는 tray / hari / auto / groq / gemini / openai 중 하나여야 합니다")
    if "ai_correct_use_builtin" in raw:
        if isinstance(raw["ai_correct_use_builtin"], bool):
            new["ai_correct_use_builtin"] = raw["ai_correct_use_builtin"]
        else:
            errs.append("ai_correct_use_builtin 는 true/false 여야 합니다")
    if "ai_correct_hari_key" in raw:
        k = raw["ai_correct_hari_key"]
        if isinstance(k, str) and len(k) <= 200 and not any(c.isspace() for c in k):
            new["ai_correct_hari_key"] = k
        else:
            errs.append("HARI 앱 키는 공백 없이 200자 이하여야 합니다")
    if "ai_correct_hari_url" in raw:
        u = raw["ai_correct_hari_url"]
        if isinstance(u, str) and len(u) <= 300 and (u == "" or (urlparse(u).scheme in ("http", "https") and bool(urlparse(u).hostname))):
            new["ai_correct_hari_url"] = u
        else:
            errs.append("HARI 서버 주소는 http(s):// 로 시작해야 합니다")
    if "ai_correct_tray_key" in raw:
        k = raw["ai_correct_tray_key"]
        if isinstance(k, str) and len(k) <= 200 and not any(c.isspace() for c in k):
            new["ai_correct_tray_key"] = k
        else:
            errs.append("TRAY Router 키는 공백 없이 200자 이하여야 합니다")
    if "ai_correct_tray_url" in raw:
        u = raw["ai_correct_tray_url"]
        if isinstance(u, str) and len(u) <= 300 and (u == "" or (urlparse(u).scheme in ("http", "https") and bool(urlparse(u).hostname))):
            new["ai_correct_tray_url"] = u
        else:
            errs.append("TRAY Router 주소는 http(s):// 로 시작해야 합니다")
    if "ai_correct_model" in raw:
        m = raw["ai_correct_model"]
        if isinstance(m, str) and (m == "" or re.fullmatch(r"[A-Za-z0-9._:/\-]{3,60}", m)):
            new["ai_correct_model"] = m
        else:
            errs.append("AI 교정 모델 이름이 올바르지 않습니다 (예: llama-3.1-8b-instant)")
    if "ai_correct_api_key" in raw:
        k = raw["ai_correct_api_key"]
        if isinstance(k, str) and len(k) <= 200 and not any(c.isspace() for c in k):
            new["ai_correct_api_key"] = k
        else:
            errs.append("AI 교정 API 키는 공백 없이 200자 이하여야 합니다")
    num("ai_correct_timeout", 0.3, 120.0, "AI 교정 제한 시간")
    if "ai_correct_daily_cap" in raw:
        v = raw["ai_correct_daily_cap"]
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 5000:
            new["ai_correct_daily_cap"] = v
        else:
            errs.append("AI 교정 하루 상한은 0~5000 사이 정수여야 합니다")
    num("ai_correct_cache_ttl_min", 1.0, 10080.0, "AI 교정 캐시 유지 시간")
    if "ai_correct_cache_size" in raw:
        v = raw["ai_correct_cache_size"]
        if isinstance(v, int) and not isinstance(v, bool) and 16 <= v <= 20000:
            new["ai_correct_cache_size"] = v
        else:
            errs.append("AI 교정 캐시 크기는 16~20000 사이 정수여야 합니다")
    if "ai_correct_base_url" in raw:
        u = raw["ai_correct_base_url"]
        if isinstance(u, str) and len(u) <= 300:
            if u == "" or (urlparse(u).scheme in ("http", "https") and bool(urlparse(u).hostname)):
                new["ai_correct_base_url"] = u
            else:
                errs.append("AI 교정 서버 주소는 http(s):// 로 시작해야 합니다")
        else:
            errs.append("AI 교정 서버 주소가 너무 깁니다 (300자 이하)")
    if "ocr_mode" in raw:
        if raw["ocr_mode"] in ("auto", "always", "off"):
            new["ocr_mode"] = raw["ocr_mode"]
        else:
            errs.append("ocr_mode 는 auto / always / off 중 하나여야 합니다")
    if "log_level" in raw:
        if raw["log_level"] in ("DEBUG", "INFO", "WARNING", "ERROR"):
            new["log_level"] = raw["log_level"]
        else:
            errs.append("log_level 이 올바르지 않습니다")
    if "manual_overrides" in raw:
        mo = raw["manual_overrides"]
        if isinstance(mo, dict) and len(mo) <= 500 and all(
                isinstance(k, str) and isinstance(v, str) and len(k) <= 200 and len(v) <= 2000 for k, v in mo.items()):
            new["manual_overrides"] = mo
        else:
            errs.append("수동 교체 목록 형식이 올바르지 않습니다")
    return new, errs


def setup_logging(level: str = "INFO") -> None:
    logs = app_dir() / "logs"
    logs.mkdir(exist_ok=True)
    handlers = [logging.handlers.RotatingFileHandler(
        logs / "agent.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)


def atomic_write_text(path: Path, text: str) -> None:
    import os
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="dict.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
