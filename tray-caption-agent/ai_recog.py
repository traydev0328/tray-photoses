"""AI 재인식 (선택 기능): 1단 검수에서 '의심' 으로 걸린 슬라이드만 Gemini 에 다시 읽혀 오인식("고추"→"고주")을 바로잡는다.

원칙
- 기본 경로는 로컬 OCR. AI 는 의심 슬라이드에만, 하루 상한(ai_daily_cap) 안에서만, 결과는 이미지 해시로 저장해 재사용한다.
- 키/한도/네트워크 문제가 생기면 조용히 포기하고 로컬 결과로 계속 방송한다 (예외를 밖으로 던지지 않는다).
- 키는 로그/상태 API 에 절대 출력하지 않는다 (mask()).
- 구독 로그인은 쓰지 않는다. Google AI Studio API 키만 사용.
"""
from __future__ import annotations

import base64
import http.client
import io
import json
import logging
import os
import re
import threading
import time
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path

log = logging.getLogger("tray-caption-agent.ai")

HOST = "generativelanguage.googleapis.com"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACKS = ["gemini-3.1-flash-lite", "gemini-3.5-flash"]
KEY_FILE = "gemini_key.txt"          # exe 옆에 이 파일(키 한 줄)을 두면 자동 인식
BUNDLED_KEY = "ai_default.key"       # 빌드할 때 GitHub Secret 에서 넣는 기본 키 (선택)

PROMPT = (
    "이 슬라이드 이미지에서 찬송가/예배 가사 본문만 그대로 옮겨 적으세요.\n"
    "- 로고, 쪽번호(1/12 등), 워터마크, 악보, 제목 표시줄은 제외합니다.\n"
    "- 슬라이드에 보이는 줄바꿈을 그대로 지키고, 띄어쓰기는 한국어 맞춤법에 맞게 적으세요.\n"
    "- 보이지 않는 글자를 지어내지 마세요. 설명, 번호, 따옴표 없이 가사 글자만 출력하세요.")


def mask(key: str) -> str:
    return "" if not key else (key[:4] + "…" + key[-3:] if len(key) > 10 else "…")


def norm(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", s or "")


def resolve_key(cfg: dict, dirs: list[Path]) -> tuple[str, str]:
    """(키, 출처). 우선순위: 설정 화면에 입력 > 환경변수 TRAY_GEMINI_KEY > gemini_key.txt > 설치 파일에 포함된 기본 키."""
    k = str(cfg.get("ai_api_key") or "").strip()
    if k:
        return k, "설정"
    k = os.environ.get("TRAY_GEMINI_KEY", "").strip()
    if k:
        return k, "환경변수"
    for d in dirs:
        for name, src in ((KEY_FILE, "gemini_key.txt"), (BUNDLED_KEY, "설치 파일")):
            try:
                k = (Path(d) / name).read_text(encoding="utf-8").strip().splitlines()[0].strip()
            except (OSError, IndexError):
                continue
            if k:
                return k, src
    return "", ""


class AiError(Exception):
    """kind: quota(한도) | auth(키) | busy(과부하) | gone(모델 없음) | bad(요청 오류) | net(네트워크)"""

    def __init__(self, kind: str, msg: str = ""):
        super().__init__(f"{kind}: {msg}")
        self.kind = kind


class GeminiClient:
    """generateContent 호출. 연결을 재사용(keep-alive)해서 매 호출의 TLS 핸드셰이크(수백 ms)를 아낀다."""

    def __init__(self, key: str, timeout: float = 12.0, host: str = HOST, port: int = 443, tls: bool = True):
        self.key, self.timeout, self.host, self.port, self.tls = key, timeout, host, port, tls
        self._conn = None
        self._lock = threading.Lock()

    def _connect(self):
        cls = http.client.HTTPSConnection if self.tls else http.client.HTTPConnection
        self._conn = cls(self.host, self.port, timeout=self.timeout)

    def close(self) -> None:
        with self._lock:
            if self._conn:
                try:
                    self._conn.close()
                except Exception:      # noqa: BLE001
                    pass
                self._conn = None

    def generate(self, model: str, jpeg: bytes, prompt: str) -> str:
        body = json.dumps({"contents": [{"parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 600}}).encode()
        headers = {"Content-Type": "application/json", "x-goog-api-key": self.key}
        path = f"/v1beta/models/{model}:generateContent"
        with self._lock:
            for attempt in (0, 1):
                try:
                    if self._conn is None:
                        self._connect()
                    self._conn.request("POST", path, body, headers)
                    r = self._conn.getresponse()
                    data = r.read()
                    break
                except (OSError, http.client.HTTPException) as e:     # 끊긴 keep-alive → 한 번 다시 연결
                    self._conn = None
                    if attempt == 1:
                        raise AiError("net", type(e).__name__) from None
        if r.status != 200:
            msg = ""
            try:
                msg = json.loads(data).get("error", {}).get("message", "")[:120]
            except ValueError:
                pass
            kind = {429: "quota", 401: "auth", 403: "auth", 404: "gone", 500: "busy", 502: "busy", 503: "busy",
                    504: "busy"}.get(r.status, "bad")
            raise AiError(kind, f"HTTP {r.status} {msg}")
        try:
            d = json.loads(data)
            return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
        except (ValueError, KeyError, IndexError, TypeError):
            raise AiError("bad", "응답에 글자가 없음") from None


class AiUsage:
    """하루 호출 수 (날짜가 바뀌면 0). 파일에 저장해서 재시작해도 유지."""

    def __init__(self, path: Path | None):
        self.path = path
        self._lock = threading.Lock()
        self.day, self.count, self.total_ms, self.ok = date.today().isoformat(), 0, 0.0, 0
        try:
            if path and path.exists():
                d = json.loads(path.read_text(encoding="utf-8"))
                if d.get("day") == self.day:
                    self.count = int(d.get("count", 0))
        except (OSError, ValueError):
            pass

    def _roll(self) -> None:
        today = date.today().isoformat()
        if today != self.day:
            self.day, self.count = today, 0

    def used(self) -> int:
        with self._lock:
            self._roll()
            return self.count

    def add(self, ms: float = 0.0, ok: bool = True) -> None:
        with self._lock:
            self._roll()
            self.count += 1
            if ok:
                self.ok += 1
                self.total_ms += ms
            if self.path:
                try:
                    self.path.write_text(json.dumps({"day": self.day, "count": self.count}), encoding="utf-8")
                except OSError:
                    pass


def prep_jpeg(png: str | bytes, width: int = 1280, quality: int = 85) -> bytes:
    """슬라이드 이미지를 가로 1280 JPEG 로: 전송량이 1/5 이하라 응답이 빠르고, 글자 인식에는 충분하다."""
    from PIL import Image
    im = Image.open(io.BytesIO(png) if isinstance(png, bytes) else png).convert("RGB")
    if im.width > width:
        im = im.resize((width, max(1, round(im.height * width / im.width))), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=quality)
    return b.getvalue()


def clean(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t).strip()
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines()]
    lines = [ln for ln in lines if ln and not re.fullmatch(r"\d+\s*/\s*\d+", ln)]
    return "\n".join(lines)[:600]


def plausible(ai: str, draft: str) -> bool:
    """AI 가 엉뚱한 글을 지어낸 경우 걸러낸다: 로컬 초안이 있으면 최소한 어느 정도는 닮아야 한다."""
    a, d = norm(ai), norm(draft)
    if len(a) < 2:
        return False
    if len(d) < 4:
        return True
    return SequenceMatcher(None, a, d).ratio() >= 0.3


class AiRecognizer:
    def __init__(self, cfg: dict, usage_path: Path | None = None, key_dirs: list[Path] | None = None,
                 client_factory=None):
        self.cfg = cfg
        self.key_dirs = key_dirs or []
        self.usage = AiUsage(usage_path)
        self._factory = client_factory or (lambda key, timeout: GeminiClient(key, timeout))
        self._client = None
        self._client_key = ""
        self._blocked_until = 0.0
        self._blocked_why = ""
        self._model_down: dict[str, float] = {}
        self.last_error = ""
        self.last_ms: float | None = None
        self.calls = self.hits = self.rejected = 0
        self._lock = threading.Lock()

    # ---- 상태 ----
    @property
    def model(self) -> str:
        return str(self.cfg.get("ai_model") or DEFAULT_MODEL)

    def key(self) -> tuple[str, str]:
        return resolve_key(self.cfg, self.key_dirs)

    def cap(self) -> int:
        return int(self.cfg.get("ai_daily_cap", 180))

    def available(self) -> bool:
        if not self.cfg.get("ai_enabled", True):
            return False
        if not self.key()[0]:
            return False
        if time.time() < self._blocked_until:
            return False
        return self.usage.used() < self.cap()

    def reset_block(self) -> None:
        self._blocked_until, self._blocked_why = 0.0, ""

    def status(self) -> dict:
        k, src = self.key()
        why = ""
        if not self.cfg.get("ai_enabled", True):
            why = "꺼짐"
        elif not k:
            why = "API 키 없음"
        elif time.time() < self._blocked_until:
            why = self._blocked_why
        elif self.usage.used() >= self.cap():
            why = "오늘 호출 상한에 도달 (로컬 인식만 사용)"
        return {"enabled": bool(self.cfg.get("ai_enabled", True)), "has_key": bool(k), "key_source": src,
                "key_masked": mask(k), "model": self.model, "used_today": self.usage.used(), "cap": self.cap(),
                "active": self.available(), "why_inactive": why, "last_error": self.last_error,
                "last_ms": None if self.last_ms is None else round(self.last_ms),
                "calls": self.calls, "cache_hits": self.hits, "rejected": self.rejected}

    # ---- 호출 ----
    def _get_client(self):
        k = self.key()[0]
        if self._client is None or self._client_key != k:
            if self._client is not None and hasattr(self._client, "close"):
                self._client.close()
            self._client = self._factory(k, float(self.cfg.get("ai_timeout", 12.0)))
            self._client_key = k
        return self._client

    def models(self) -> list[str]:
        fb = self.cfg.get("ai_fallback_models", DEFAULT_FALLBACKS)
        out, now = [], time.time()
        for m in [self.model] + [m for m in (fb if isinstance(fb, list) else []) if isinstance(m, str)]:
            if m not in out and self._model_down.get(m, 0) < now:
                out.append(m)
        return out

    def ask(self, jpeg: bytes, draft: str = "") -> str | None:
        """이미지 → 가사 문자열. 실패/보류는 None (예외 없음)."""
        if not self.available():
            return None
        prompt = PROMPT
        if norm(draft):
            prompt += f"\n\n(참고용 1차 인식 초안이며 틀린 글자가 있을 수 있습니다. 이미지가 우선입니다)\n{draft}"
        client = self._get_client()
        for m in self.models():
            t0 = time.perf_counter()
            try:
                raw = client.generate(m, jpeg, prompt)
            except AiError as e:
                self.last_error = f"{m}: {e}"
                log.warning("AI 호출 실패 (%s): %s", m, e)
                self.usage.add(ok=False)
                if e.kind == "auth":
                    self._blocked_until, self._blocked_why = time.time() + 3600, "API 키가 거부됨 (키 확인 필요)"
                    return None
                if e.kind == "quota":
                    self._model_down[m] = time.time() + 600       # 이 모델만 10분 쉬고 다른 모델 시도
                    continue
                if e.kind in ("busy", "gone", "net"):
                    self._model_down[m] = time.time() + (60 if e.kind != "gone" else 3600)
                    continue
                return None
            ms = (time.perf_counter() - t0) * 1000
            self.usage.add(ms)
            self.calls += 1
            self.last_ms, self.last_error = ms, ""
            text = clean(raw)
            if not plausible(text, draft):
                self.rejected += 1
                log.info("AI 결과 폐기(초안과 너무 다름): %r", text[:40])
                return None
            return text
        if not self.models():       # 모든 모델이 한도/과부하 → 잠시 AI 중단
            self._blocked_until, self._blocked_why = time.time() + 600, "모든 모델이 한도/과부하 (10분 뒤 재시도)"
        return None
