"""AI 한국어 교정 (v1.3) — 모든 OCR 가사에 띄어쓰기·맞춤법 교정, 실패하면 로컬 교정기로 자동 백업.

v1.2 의 ``ai_recog`` 는 '의심' 슬라이드의 **그림**을 다시 읽는 기능이었고, 이 모듈은 그와 별개로
**글자(텍스트)** 를 교정한다. 악보 OCR 은 같은 글자를 박자에 맞춰 붙이거나 끊고, 모음·받침이 비슷한
글자로 읽는 일이 있어 AI 가 문맥으로 바로잡으면 정확도가 올라간다.

설계 원칙 (예배 중 무중단)
-------------------------
1. **방송 경로는 AI 를 기다리지 않는다.** ``correct()`` 는 지금 당장 쓸 수 있는 최선(캐시에 AI 결과가
   있으면 그것, 없으면 로컬 교정기 결과)을 즉시 돌려주고, AI 요청은 뒤 작업 스레드가 처리한다.
   결과가 도착하면 ``on_done(tag)`` 로 알려 화면·자막이 갱신된다.
2. **어떤 오류에서도 로컬 결과로 계속한다.** 키 없음·오프라인·타임아웃·한도 초과(429)·키 거부·
   과부하 등은 예외를 밖으로 던지지 않고 ``korean_corrector`` 결과를 쓴다.
3. **같은 글자는 한 번만.** 정규화한 글자(줄 수 포함)를 키로 하는 인메모리 LRU+TTL 캐시에 담아
   반복되는 가사 프레임은 호출 0회·0ms 로 돌려준다. 실패도 짧게 기억해 같은 오류를 반복 호출하지 않는다.
4. **과도한 변형은 버린다.** 길이 급변, 줄 수 변화, 숫자·영문 낱말 추가, 원문과의 유사도 급락,
   설명문/코드블록 같은 출력은 AI 결과로 인정하지 않고 로컬 교정기 결과를 쓴다.

프로바이더
----------
- ``groq``  : Groq OpenAI 호환 ``/openai/v1/chat/completions`` (무료 등급)
- ``gemini``: Google ``generativelanguage.googleapis.com`` ``generateContent`` (무료 등급)
- ``openai``: 그 밖의 OpenAI 호환 엔드포인트 (``ai_correct_base_url`` 로 주소 지정)
- ``auto``  : 설정한 키의 모양(``gsk_``/``AIza``/``sk-``)과 키를 찾은 위치로 정한다.

키는 화면·로그·``/api/config`` 에 나오지 않는다(마스킹). 표준 라이브러리만 쓴다.

    >>> corr = AiCorrector({"ai_correct_enabled": False})
    >>> corr.correct("겸손히 내 마음 드림니다")      # 키가 없거나 꺼져 있으면 로컬 교정기 결과
    '겸손히 내 마음 드립니다'
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import threading
import time
from collections import OrderedDict
from datetime import date
from difflib import SequenceMatcher
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import urlparse

log = logging.getLogger("tray-caption-agent.correct")

__all__ = ["AiCorrector", "CorrectorError", "ChatClient", "resolve_provider_key",
           "sanitize", "plausible", "local_correct", "mask", "PROVIDERS", "DEFAULT_MODELS"]

PROVIDERS = ("auto", "hari", "groq", "gemini", "openai")

# HARI 무료 AI 라우터 (https://hari.ai-trak-tray.workers.dev) — 사용자의 무료 AI 체인을
# 서버에서 돌려 교정문만 돌려준다. 앱에 기본으로 들어가는 '앱 키'는 비밀 키가 아니라
# 공용 앱 식별자다(서버가 IP·하루 상한·글자 수로 남용을 막는다). 키를 바꾸려면
# 워커 시크릿 CAPTION_APP_KEY 와 아래 값을 함께 바꾸고 새로 빌드하면 된다.
HARI_BASE = "https://hari.ai-trak-tray.workers.dev/api/v1"
HARI_APP_KEY = "cap_WHUEDH6ywI0MKs0GBdkAPVVxLd3EAgbF"
HARI_MODEL_LABEL = "HARI 무료 체인"

DEFAULT_MODELS = {"hari": "free-chain",
                  "groq": "llama-3.1-8b-instant",
                  "gemini": "gemini-3.5-flash-lite",
                  "openai": "gpt-4o-mini"}
DEFAULT_FALLBACKS = {"hari": [],
                     "groq": ["openai/gpt-oss-20b", "llama-3.3-70b-versatile"],
                     "gemini": ["gemini-3.1-flash-lite", "gemini-3.5-flash"],
                     "openai": []}
DEFAULT_BASE = {"hari": HARI_BASE,
                "groq": "https://api.groq.com/openai/v1",
                "gemini": "https://generativelanguage.googleapis.com/v1beta",
                "openai": "https://api.openai.com/v1"}
ENV_KEYS = {"hari": ("TRAY_HARI_KEY", "HARI_CAPTION_KEY"),
            "groq": ("TRAY_GROQ_KEY", "GROQ_API_KEY"),
            "gemini": ("TRAY_GEMINI_KEY", "GEMINI_API_KEY"),
            "openai": ("TRAY_OPENAI_KEY", "OPENAI_API_KEY")}
KEY_FILES = {"hari": ("hari_key.txt",),
             "groq": ("groq_key.txt",),
             "gemini": ("gemini_key.txt", "ai_default.key"),
             "openai": ("openai_key.txt",)}
PROVIDER_LABEL = {"hari": "HARI 무료 AI (라우터)", "groq": "Groq", "gemini": "Google Gemini",
                  "openai": "OpenAI 호환", "": "없음"}

MAX_TEXT = 600          # 이보다 긴 글자는 교정하지 않는다 (가사 한 장은 보통 200자 이하)
MIN_HANGUL = 2
FAIL_TTL = 120.0        # 실패한 글자는 2분간 다시 호출하지 않는다

SYSTEM_PROMPT = (
    "너는 한국어 예배 찬양 가사의 교정기다. 입력은 악보 슬라이드를 글자 인식(OCR)한 결과라서\n"
    "① 노래 박자에 맞춰 띄어쓰기가 붙거나 끊겼고 ② 모음·받침이 비슷한 다른 글자로 잘못 읽힌 곳이 있다.\n"
    "다음 규칙만 지켜 교정한다.\n"
    "1. 한국어 띄어쓰기와 맞춤법만 고친다.\n"
    "2. 글자 인식 오류(모음/받침이 깨진 글자)만 바로잡는다. 예: 드림니다→드립니다, 듣아난→돋아난\n"
    "3. 낱말을 새로 넣거나 빼지 않는다. 뜻·표현·문체를 바꾸지 않는다. 줄을 합치거나 나누지 않는다.\n"
    "4. 줄 수와 줄 순서를 그대로 유지한다.\n"
    "5. 설명·인사·번호·따옴표·코드블록 없이 교정된 가사 글자만 출력한다.\n"
    "6. 확실하지 않은 곳은 원문 그대로 둔다. 원문에 없는 내용을 지어내지 않는다.\n"
    "\n"
    "예시\n"
    "입력: 겸손히내마음드림니다\n"
    "출력: 겸손히 내 마음 드립니다\n"
    "입력: 구름사이로듣아난햇살\n"
    "출력: 구름 사이로 돋아난 햇살"
)

USER_TEMPLATE = "다음 가사를 교정하세요. 교정된 가사만 출력합니다.\n<<<\n{text}\n>>>"


def mask(key: str) -> str:
    """키를 화면·로그에 보여 줄 짧은 꼴로. 전체 값은 절대 돌려주지 않는다."""
    if not key:
        return ""
    return key[:4] + "…" + key[-3:] if len(key) > 10 else "…"


def _squash(s: str) -> str:
    """비교용: 한글·영문·숫자만 남긴다 (띄어쓰기·문장부호 차이를 무시)."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", s or "")


def _has_hangul(s: str) -> bool:
    return bool(re.search(r"[가-힣]", s or ""))


def guess_provider(key: str) -> str:
    """키 모양으로 프로바이더를 짐작한다 (auto 모드, 설정에 직접 넣은 키)."""
    k = (key or "").strip()
    if k.startswith("gsk_"):
        return "groq"
    if k.startswith("AIza"):
        return "gemini"
    if k.startswith("sk-"):
        return "openai"
    return "groq"                     # OpenAI 호환 엔드포인트가 가장 흔하다


def local_correct(text: str) -> str:
    """오프라인 백업: korean_corrector 로 띄어쓰기가 무너진 줄만 다듬는다.

    이미 바르게 띄어 쓴 줄까지 다시 나누면 오히려 틀릴 수 있어(``모두 다 함께`` → ``모두다 함께``),
    ``ocr_text.apply_korean_correction(only_sparse=True)`` 와 같은 규칙을 쓴다.
    어떤 이유로든 교정기를 못 쓰면 원문을 그대로 돌려준다 (교정 실패가 가사를 잃게 해서는 안 된다).
    """
    if not text:
        return text
    try:
        from ocr_text import apply_korean_correction
        return apply_korean_correction(text, only_sparse=True)
    except Exception:                 # noqa: BLE001 - 보조 단계
        return text


# ---------------------------------------------------------------------------
# 응답 정리·검증
# ---------------------------------------------------------------------------
_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
_LABEL = re.compile(r"^\s*(?:교정(?:된)?|수정(?:된)?|출력|답변|결과)\s*(?:가사|텍스트|문장|결과)?\s*[:：]\s*")
_QUOTE_PAIRS = {('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』")}


def sanitize(raw: str) -> str:
    """모델 응답에서 가사 글자만 남긴다 (코드블록·라벨·감싼 따옴표 제거, 줄 다듬기)."""
    t = (raw or "").strip()
    t = _FENCE.sub("", t).strip()
    t = _LABEL.sub("", t).strip()
    if len(t) >= 2 and (t[0], t[-1]) in _QUOTE_PAIRS:
        t = t[1:-1].strip()
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines()]
    # 빈 줄은 한 줄까지만 남기고 앞뒤는 지운다
    out: list[str] = []
    for ln in lines:
        if not ln and (not out or not out[-1]):
            continue
        out.append(ln)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)[:MAX_TEXT]


def plausible(ai: str, src: str) -> bool:
    """AI 교정 결과가 '원문을 다듬은 것'인지 확인한다. 아니면 로컬 결과를 쓴다.

    - 글자 수가 크게 달라지지 않는다 (임의 추가·삭제·요약 방지)
    - 줄 수와 순서가 그대로다
    - 숫자와 영문 낱말이 새로 생기지 않는다 (번역·설명 방지)
    - 원문과의 유사도가 충분하다
    - 설명문·마크다운·코드블록 흔적이 없다
    """
    a, d = _squash(ai), _squash(src)
    if len(a) < MIN_HANGUL or len(d) < MIN_HANGUL:
        return False
    if not _has_hangul(a):
        return False
    if abs(len(a) - len(d)) > max(3, int(0.15 * len(d))):
        return False
    if SequenceMatcher(None, a, d).ratio() < 0.72:
        return False
    ai_lines = [ln for ln in (ai or "").splitlines() if ln.strip()]
    src_lines = [ln for ln in (src or "").splitlines() if ln.strip()]
    if len(ai_lines) != len(src_lines):
        return False
    if sorted(re.findall(r"\d", a)) != sorted(re.findall(r"\d", d)):
        return False
    if set(re.findall(r"[A-Za-z]+", (ai or "").lower())) - set(re.findall(r"[A-Za-z]+", (src or "").lower())):
        return False
    if re.search(r"```|\*\*|^#{1,6}\s", ai or "", re.M):
        return False
    return True


# ---------------------------------------------------------------------------
# HTTP 클라이언트 (표준 라이브러리, keep-alive)
# ---------------------------------------------------------------------------
class CorrectorError(Exception):
    """kind: quota(한도) | auth(키) | busy(과부하) | gone(모델 없음) | bad(요청/응답) | net(네트워크)"""

    def __init__(self, kind: str, msg: str = ""):
        super().__init__(f"{kind}: {msg}")
        self.kind = kind


class _Transport:
    """호스트 하나에 연결을 유지(keep-alive)해 호출마다 TLS 핸드셰이크(수백 ms)를 아낀다."""

    def __init__(self, base_url: str, timeout: float):
        p = urlparse(base_url)
        self.scheme = (p.scheme or "https").lower()
        self.host = p.hostname or ""
        self.port = p.port or (443 if self.scheme == "https" else 80)
        self.prefix = (p.path or "").rstrip("/")
        self.timeout = timeout
        self._conn = None
        self._lock = threading.Lock()

    def post(self, path: str, body: bytes, headers: dict) -> tuple[int, bytes]:
        cls = HTTPSConnection if self.scheme == "https" else HTTPConnection
        url = self.prefix + path
        with self._lock:
            last: Exception | None = None
            for _attempt in (0, 1):           # 끊긴 keep-alive 연결이면 한 번만 다시 연결
                try:
                    if self._conn is None:
                        self._conn = cls(self.host, self.port, timeout=self.timeout)
                    self._conn.request("POST", url, body, headers)
                    r = self._conn.getresponse()
                    return r.status, r.read()
                except (OSError, HTTPException) as e:
                    last = e
                    try:
                        if self._conn is not None:
                            self._conn.close()
                    except Exception:         # noqa: BLE001
                        pass
                    self._conn = None
            raise CorrectorError("net", type(last).__name__ if last else "network")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:             # noqa: BLE001
                    pass
                self._conn = None


def _status_kind(status: int) -> str:
    return {429: "quota", 401: "auth", 403: "auth", 404: "gone", 408: "net",
            500: "busy", 502: "busy", 503: "busy", 504: "busy"}.get(status, "bad")


def _error_message(data: bytes) -> str:
    try:
        d = json.loads(data or b"{}")
        err = d.get("error")
        if isinstance(err, dict):
            return str(err.get("message", ""))[:120]
        return str(err or "")[:120]
    except (ValueError, TypeError):
        return ""


class ChatClient:
    """OpenAI 호환 chat/completions 와 Gemini generateContent 를 같은 메서드로 부른다.

    ``base_url`` 을 주면 그 주소로 보낸다 (테스트에서는 127.0.0.1 의 가짜 서버).
    """

    def __init__(self, provider: str, key: str, timeout: float = 2.0, base_url: str = "",
                 transport_factory=None):
        self.provider = provider
        self.key = key
        self.timeout = timeout
        self.base_url = (base_url or DEFAULT_BASE.get(provider, "")).rstrip("/")
        self._factory = transport_factory or (lambda url, t: _Transport(url, t))
        self._transport = None

    def _t(self):
        if self._transport is None:
            self._transport = self._factory(self.base_url, self.timeout)
        return self._transport

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    def correct(self, model: str, text: str) -> str:
        if not self.key:
            raise CorrectorError("auth", "키 없음")
        if self.provider == "gemini":
            return self._gemini(model, text)
        return self._openai(model, text)

    # -- OpenAI 호환 (Groq 등) ------------------------------------------------
    def _openai(self, model: str, text: str) -> str:
        body = json.dumps({
            "model": model,
            "temperature": 0,
            "max_tokens": 400,
            "stream": False,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": USER_TEMPLATE.format(text=text)}],
        }, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"}
        status, data = self._t().post("/chat/completions", body, headers)
        if status != 200:
            raise CorrectorError(_status_kind(status), f"HTTP {status} {_error_message(data)}")
        try:
            d = json.loads(data)
            msg = d["choices"][0]["message"]
            content = msg.get("content")
            if isinstance(content, list):          # 일부 벤더는 조각 목록으로 준다
                content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
            return str(content or "")
        except (ValueError, KeyError, IndexError, TypeError):
            raise CorrectorError("bad", "응답에 글자가 없음") from None

    # -- Gemini ---------------------------------------------------------------
    def _gemini(self, model: str, text: str) -> str:
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": USER_TEMPLATE.format(text=text)}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 400},
        }, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "x-goog-api-key": self.key}
        status, data = self._t().post(f"/models/{model}:generateContent", body, headers)
        if status != 200:
            raise CorrectorError(_status_kind(status), f"HTTP {status} {_error_message(data)}")
        try:
            d = json.loads(data)
            return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
        except (ValueError, KeyError, IndexError, TypeError):
            raise CorrectorError("bad", "응답에 글자가 없음") from None


class HariCaptionClient:
    """HARI 무료 AI 라우터의 자막 교정 엔드포인트(POST /caption/correct) 호출.

    HARI 워커가 자기 무료 체인(Workers AI·Groq·Gemini·Z.ai·Kilo·OVH·Pollinations)을
    서버에서 돌려 **교정된 가사만** 돌려준다. 그래서 이 PC 에는 다른 API 키가 필요 없다.
    요청에는 예산(x-budget-ms)을 실어 보내고, 워커는 그 안에서만 모델을 시도한다.
    """

    def __init__(self, key: str, timeout: float = 2.8, base_url: str = "", transport_factory=None):
        self.key = key
        self.timeout = timeout
        self.base_url = (base_url or HARI_BASE).rstrip("/")
        self._factory = transport_factory or (lambda url, t: _Transport(url, t))
        self._transport = None
        self.last_provider = ""
        self.last_model = ""
        self.served_cached = False

    def _t(self):
        if self._transport is None:
            self._transport = self._factory(self.base_url, self.timeout)
        return self._transport

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    def correct(self, model: str, text: str) -> str:
        if not self.key:
            raise CorrectorError("auth", "앱 키 없음")
        budget = int(max(600.0, min(4000.0, (self.timeout - 0.4) * 1000.0)))
        body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "x-hari-app-key": self.key,
                   "x-budget-ms": str(budget)}
        status, data = self._t().post("/caption/correct", body, headers)
        if status in (401, 403):
            raise CorrectorError("auth", f"HTTP {status} {_error_message(data)}")
        if status == 429:
            raise CorrectorError("quota", f"HTTP 429 {_error_message(data)}")
        if status >= 500:
            raise CorrectorError("busy", f"HTTP {status}")
        if status != 200:
            raise CorrectorError("bad", f"HTTP {status} {_error_message(data)}")
        try:
            d = json.loads(data)
        except ValueError:
            raise CorrectorError("bad", "응답이 JSON 이 아님") from None
        if not isinstance(d, dict):
            raise CorrectorError("bad", "응답 형식 오류")
        if not d.get("ok"):
            code = str(d.get("code") or "")
            kind = {"unauthorized": "auth", "not_configured": "auth", "rate_limited": "quota",
                    "caption_cap": "quota", "no_answer": "busy", "text_too_long": "bad"}.get(code, "bad")
            raise CorrectorError(kind, f"{code or 'error'}: {str(d.get('error') or '')[:80]}")
        self.last_provider = str(d.get("provider") or "")
        self.last_model = str(d.get("model") or "")
        self.served_cached = bool(d.get("cached"))
        return str(d.get("text") or "")


# ---------------------------------------------------------------------------
# 키·프로바이더 결정
# ---------------------------------------------------------------------------
def resolve_provider_key(cfg: dict, dirs: list[Path] | None = None) -> tuple[str, str, str]:
    """(프로바이더, 키, 출처). 못 찾으면 ("", "", "").

    우선순위: 설정 화면 키 > 환경변수 > 설치 폴더의 키 파일.
    ``ai_correct_provider`` 가 auto 면 키 모양(``gsk_``/``AIza``/``sk-``)과 찾은 위치로 정한다.
    """
    dirs = [Path(d) for d in (dirs or [])]
    cfgd = cfg or {}
    want = str(cfgd.get("ai_correct_provider") or "auto").lower()
    if want not in PROVIDERS:
        want = "auto"
    builtin = bool(cfgd.get("ai_correct_use_builtin", False))
    cfg_key = str(cfgd.get("ai_correct_api_key") or "").strip()
    if cfg_key:
        prov = guess_provider(cfg_key) if want == "auto" else want
        return prov, cfg_key, "설정"
    order = [want] if want != "auto" else ["hari", "groq", "gemini", "openai"]
    for prov in order:
        if prov == "hari":
            v = str(cfgd.get("ai_correct_hari_key") or "").strip()
            if v:
                return "hari", v, "설정"
        for env in ENV_KEYS.get(prov, ()):
            v = os.environ.get(env, "").strip()
            if v:
                return prov, v, "환경변수"
        for d in dirs:
            for fn in KEY_FILES.get(prov, ()):
                try:
                    v = (Path(d) / fn).read_text(encoding="utf-8").strip().splitlines()[0].strip()
                except (OSError, IndexError):
                    continue
                if v:
                    return prov, v, fn
        if prov == "hari" and builtin and HARI_APP_KEY:
            return "hari", HARI_APP_KEY, "내장"     # 설치 직후 키 입력 없이 바로 동작
    return "", "", ""


class _DailyUsage:
    """하루 호출 수 (날짜가 바뀌면 0). 파일이 있으면 재시작해도 유지."""

    def __init__(self, path: Path | None):
        self.path = path
        self._lock = threading.Lock()
        self.day, self.count = date.today().isoformat(), 0
        try:
            if path and Path(path).exists():
                d = json.loads(Path(path).read_text(encoding="utf-8"))
                if d.get("day") == self.day:
                    self.count = int(d.get("count", 0))
        except (OSError, ValueError, TypeError):
            pass

    def _roll(self) -> None:
        today = date.today().isoformat()
        if today != self.day:
            self.day, self.count = today, 0

    def used(self) -> int:
        with self._lock:
            self._roll()
            return self.count

    def add(self) -> None:
        with self._lock:
            self._roll()
            self.count += 1
            if self.path:
                try:
                    Path(self.path).write_text(json.dumps({"day": self.day, "count": self.count}),
                                               encoding="utf-8")
                except OSError:
                    pass


# ---------------------------------------------------------------------------
# 교정기
# ---------------------------------------------------------------------------
class AiCorrector:
    """모든 OCR 가사에 AI 교정을 적용하고, 어떤 실패에서도 로컬 교정기로 계속한다.

    ``cfg`` 는 에이전트 설정 dict(같은 객체를 계속 공유하므로 설정 화면에서 바꾸면 즉시 반영).
    ``client_factory(provider, key)`` 는 테스트/대체 클라이언트를 넣는 자리다.
    """

    def __init__(self, cfg: dict | None = None, dirs: list[Path] | None = None,
                 usage_path: Path | str | None = None, client_factory=None,
                 fallback=None, on_done=None, start: bool = True):
        self.cfg = cfg if cfg is not None else {}
        self.dirs = [Path(d) for d in (dirs or [])]
        self.usage = _DailyUsage(Path(usage_path) if usage_path else None)
        self._factory = client_factory
        self._fallback = fallback or local_correct
        self.on_done = on_done
        self._cache: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._fail: dict[str, float] = {}
        self._waiters: dict[str, set] = {}
        self._inflight: set[str] = set()
        self._q: queue.Queue = queue.Queue(maxsize=32)
        self._lock = threading.RLock()
        self._halt = threading.Event()
        self._clients: dict[tuple[str, str], ChatClient] = {}
        self._resolve_cache: tuple[float, tuple[str, str, str]] = (0.0, ("", "", ""))
        self._blocked_until, self._blocked_why = 0.0, ""
        self._model_down: dict[str, float] = {}
        self.calls = self.ok = self.rejected = self.hits = self.dropped = 0
        self.last_error = ""
        self.last_ms: float | None = None
        self.last_route = ""          # 마지막으로 실제 답한 제공자/모델 (HARI 는 서버가 고른 것)
        self._thread = None
        if start:
            self._thread = threading.Thread(target=self._run, daemon=True, name="ai-correct")
            self._thread.start()

    # ---- 설정 값 ----
    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("ai_correct_enabled", True))

    @property
    def provider_want(self) -> str:
        p = str(self.cfg.get("ai_correct_provider") or "auto").lower()
        return p if p in PROVIDERS else "auto"

    @property
    def timeout(self) -> float:
        try:
            return max(0.3, min(15.0, float(self.cfg.get("ai_correct_timeout", 2.0))))
        except (TypeError, ValueError):
            return 2.0

    @property
    def cap(self) -> int:
        try:
            return max(0, int(self.cfg.get("ai_correct_daily_cap", 400)))
        except (TypeError, ValueError):
            return 400

    @property
    def ttl(self) -> float:
        try:
            return max(1.0, float(self.cfg.get("ai_correct_cache_ttl_min", 360))) * 60.0
        except (TypeError, ValueError):
            return 360 * 60.0

    @property
    def max_cache(self) -> int:
        try:
            return max(16, min(20000, int(self.cfg.get("ai_correct_cache_size", 512))))
        except (TypeError, ValueError):
            return 512

    def resolve(self) -> tuple[str, str, str]:
        """(프로바이더, 키, 출처). 파일을 매 호출 읽지 않도록 5초간 기억한다."""
        t, v = self._resolve_cache
        if time.time() - t < 5.0:
            return v
        v = resolve_provider_key(self.cfg, self.dirs)
        self._resolve_cache = (time.time(), v)
        return v

    def model_for(self, provider: str) -> str:
        m = str(self.cfg.get("ai_correct_model") or "").strip()
        return m or DEFAULT_MODELS.get(provider, "")

    def models(self, provider: str) -> list[str]:
        out, now = [], time.time()
        main = self.model_for(provider)
        fb = self.cfg.get("ai_correct_fallback_models")
        if not isinstance(fb, list):
            fb = DEFAULT_FALLBACKS.get(provider, [])     # 설정에 없을 때만 프로바이더 기본값
        for m in [main] + [x for x in fb if isinstance(x, str)]:
            if m and m not in out and self._model_down.get(m, 0.0) < now:
                out.append(m)
        return out

    # ---- 상태 ----
    def why_inactive(self) -> str:
        if not self.enabled:
            return "꺼짐"
        prov, key, _ = self.resolve()
        if not key:
            return "API 키 없음"
        if time.time() < self._blocked_until:
            return self._blocked_why or "잠시 쉬는 중"
        if self.usage.used() >= self.cap:
            return "오늘 호출 상한에 도달 (오프라인 교정기로 방송)"
        if not self.models(prov):
            return "모든 모델이 한도/과부하 (잠시 뒤 재시도)"
        return ""

    def available(self) -> bool:
        return not self.why_inactive()

    def reset_block(self) -> None:
        self._blocked_until, self._blocked_why = 0.0, ""
        self._model_down.clear()
        self._resolve_cache = (0.0, ("", "", ""))

    def status(self) -> dict:
        prov, key, src = self.resolve()
        return {"enabled": self.enabled, "provider": prov or self.provider_want,
                "provider_label": PROVIDER_LABEL.get(prov, prov or "없음"),
                # HARI 는 서버가 모델을 고르므로 앱의 모델 칸은 비워 둔다(최근 응답은 last_route 에)
                "model": "" if prov in ("", "hari") else self.model_for(prov),
                "has_key": bool(key), "key_source": src, "key_masked": mask(key),
                "active": self.available(), "why_inactive": self.why_inactive(),
                "used_today": self.usage.used(), "cap": self.cap,
                "cache_hits": self.hits, "cache_size": len(self._cache),
                "calls": self.calls, "corrected": self.ok, "rejected": self.rejected,
                "pending": len(self._inflight), "dropped": self.dropped,
                "last_ms": None if self.last_ms is None else round(self.last_ms),
                "last_route": self.last_route,
                "last_error": self.last_error, "timeout": self.timeout,
                "cache_ttl_min": round(self.ttl / 60.0)}

    # ---- 캐시 ----
    def _cache_key(self, text: str) -> str:
        prov, _key, _src = self.resolve()
        model = self.model_for(prov) if prov else ""
        nlines = len([ln for ln in text.splitlines() if ln.strip()])
        return f"{prov}|{model}|{nlines}|{_squash(text)}"

    def _cache_get(self, key: str) -> str | None:
        with self._lock:
            hit = self._cache.get(key)
            if hit is None:
                return None
            text, ts = hit
            if time.time() - ts > self.ttl:
                self._cache.pop(key, None)
                return None
            self._cache.move_to_end(key)
            return text

    def _cache_put(self, key: str, text: str) -> None:
        with self._lock:
            self._cache[key] = (text, time.time())
            self._cache.move_to_end(key)
            while len(self._cache) > self.max_cache:
                self._cache.popitem(last=False)

    def clear_cache(self) -> int:
        with self._lock:
            n = len(self._cache)
            self._cache.clear()
            self._fail.clear()
        return n

    # ---- 공개 API ----
    def correct(self, text: str, tag=None, local: str | None = None) -> str:
        """지금 바로 쓸 수 있는 최선의 교정문을 **기다리지 않고** 돌려준다.

        캐시에 AI 결과가 있으면 그것(호출 0회), 없으면 ``local``(기본: korean_corrector 결과)을
        돌려주고 AI 요청은 뒤에서 처리한다. 결과가 오면 ``on_done(tag)`` 로 알린다.
        어떤 예외도 밖으로 던지지 않는다.
        """
        try:
            base = local if local is not None else self._safe_local(text)
            t = (text or "").strip()
            if not t or not self.enabled or not self._worth(t):
                return base
            key = self._cache_key(t)
            hit = self._cache_get(key)
            if hit is not None:
                self.hits += 1
                return hit
            if not self.available():
                return base
            self._submit(t, key, tag)
            return base
        except Exception:                # noqa: BLE001 - 교정기는 보조 단계: 방송을 멈추지 않는다
            log.exception("AI 교정 처리 실패")
            return local if local is not None else (text or "")

    def correct_blocking(self, text: str, tag=None, local: str | None = None,
                         wait: float | None = None) -> str:
        """설정 화면 시험·준비 단계용: 결과가 올 때까지(최대 ``wait`` 초) 기다린다."""
        base = local if local is not None else self._safe_local(text)
        t = (text or "").strip()
        if not t or not self.enabled or not self._worth(t):
            return base
        key = self._cache_key(t)
        hit = self._cache_get(key)
        if hit is not None:
            self.hits += 1
            return hit
        if not self.available():
            return base
        self._submit(t, key, tag)
        deadline = time.time() + (self.timeout + 1.0 if wait is None else max(0.0, wait))
        while time.time() < deadline:
            hit = self._cache_get(key)
            if hit is not None:
                return hit
            with self._lock:
                if key in self._fail:
                    return base
            time.sleep(0.03)
        return base

    def _safe_local(self, text: str) -> str:
        try:
            return self._fallback(text or "")
        except Exception:                # noqa: BLE001
            return text or ""

    @staticmethod
    def _worth(t: str) -> bool:
        return MIN_HANGUL <= len(_squash(t)) <= MAX_TEXT and _has_hangul(t)

    # ---- 대기자(결과가 오면 알릴 곳) ----
    def _add_waiter(self, key: str, tag) -> None:
        if tag is None:
            return
        with self._lock:
            self._waiters.setdefault(key, set()).add(tag)

    def _notify(self, key: str) -> None:
        with self._lock:
            tags = self._waiters.pop(key, set())
        for tag in tags:
            try:
                if self.on_done is not None:
                    self.on_done(tag)
            except Exception:            # noqa: BLE001
                log.exception("교정 완료 알림 실패")

    # ---- 작업 제출 ----
    def _submit(self, text: str, key: str, tag) -> None:
        self._add_waiter(key, tag)
        with self._lock:
            if key in self._inflight:
                return
            fail_until = self._fail.get(key, 0.0)
            if fail_until > time.time():
                return
            self._fail.pop(key, None)
            self._inflight.add(key)
        try:
            self._q.put_nowait((text, key))
        except queue.Full:
            with self._lock:
                self._inflight.discard(key)
            self.dropped += 1

    def pending(self) -> int:
        return len(self._inflight)

    def _run(self) -> None:
        while not self._halt.is_set():
            try:
                text, key = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if not self.available():
                    continue
                out = self._ask(text)
                if out is None:
                    with self._lock:
                        self._fail[key] = time.time() + FAIL_TTL
                    continue
                self._cache_put(key, out)
                self.ok += 1
                self._notify(key)
            except Exception:            # noqa: BLE001 - 작업 스레드는 절대 죽지 않는다
                log.exception("AI 교정 작업 실패")
                with self._lock:
                    self._fail[key] = time.time() + FAIL_TTL
            finally:
                with self._lock:
                    self._inflight.discard(key)
                try:
                    self._q.task_done()
                except ValueError:
                    pass

    # ---- 실제 호출 ----
    def _client(self, provider: str, key: str) -> ChatClient:
        ck = (provider, key)
        c = self._clients.get(ck)
        if c is not None:
            return c
        for old in list(self._clients):
            try:
                self._clients.pop(old).close()
            except Exception:            # noqa: BLE001
                pass
        if self._factory is not None:
            c = self._factory(provider, key)
        elif provider == "hari":
            base = str(self.cfg.get("ai_correct_hari_url") or self.cfg.get("ai_correct_base_url") or "")
            c = HariCaptionClient(key, timeout=self.timeout, base_url=base)
        else:
            base = str(self.cfg.get("ai_correct_base_url") or "")
            c = ChatClient(provider, key, timeout=self.timeout, base_url=base)
        self._clients[ck] = c
        return c

    def _ask(self, text: str) -> str | None:
        """프로바이더 호출 → 정리 → 검증. 실패/보류는 None (예외 없음)."""
        prov, key, _src = self.resolve()
        if not prov or not key:
            return None
        client = self._client(prov, key)
        for model in self.models(prov):
            if self.usage.used() >= self.cap:
                return None
            t0 = time.perf_counter()
            try:
                raw = client.correct(model, text)
            except CorrectorError as e:
                self.usage.add()
                self.last_error = f"{model}: {e}"
                log.warning("AI 교정 실패 (%s): %s", model, e)
                if e.kind == "auth":
                    self._blocked_until = time.time() + 1800
                    self._blocked_why = "API 키가 거부됨 (키 확인 필요)"
                    return None
                if e.kind == "quota":
                    self._model_down[model] = time.time() + 600
                    continue
                if e.kind in ("busy", "gone", "net"):
                    self._model_down[model] = time.time() + (3600 if e.kind == "gone" else 60)
                    continue
                return None
            ms = (time.perf_counter() - t0) * 1000
            self.usage.add()
            self.calls += 1
            self.last_ms, self.last_error = ms, ""
            self.last_route = " · ".join(x for x in (getattr(client, "last_provider", ""),
                                                    getattr(client, "last_model", "")) if x) or model
            out = sanitize(raw)
            if not plausible(out, text):
                self.rejected += 1
                log.info("AI 교정 결과 폐기(원문과 너무 다름): %r", (out or "")[:40])
                return None
            return out
        return None

    # ---- 종료 ----
    def stop(self) -> None:
        self._halt.set()
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for c in clients:
            try:
                c.close()
            except Exception:            # noqa: BLE001
                pass

    close = stop


if __name__ == "__main__":                # 간단한 수동 확인용
    import sys as _sys
    c = AiCorrector({"ai_correct_enabled": True},
                    usage_path=None, start=False)
    _sys.stderr.write(c.status().__str__() + "\n")
    args = _sys.argv[1:]
    lines = args or ["겸손히내마음드림니다", "구름사이로듣아난햇살"]
    for ln in lines:
        print(c.correct(ln))
