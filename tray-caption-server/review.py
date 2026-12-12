"""2단 검수 + 컨트롤 덱 서버 로직.

1단(자동): 에이전트가 OCR 슬라이드에 신뢰도/복구/잡문자 등의 의심 사유(flags)를 붙여 보낸다.
2단(사람): 의심 슬라이드는 컨트롤 덱에서 운영자가 '승인' 하거나 '수정' 해야 한다.
  - review_mode=off    : 검수 없음
  - review_mode=warn   : 의심 슬라이드도 그대로 송출하되 컨트롤 덱에 경고 (기본)
  - review_mode=strict : 의심 + 미승인 슬라이드는 송출하지 않고(자막 비움) 승인/수정을 기다린다
승인/수정은 가사 글자 해시(공백 무시)로 저장하므로, 같은 곡을 다시 열면 이미 검수한 슬라이드는 다시 묻지 않는다 (수정본도 자동 적용).
"""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path

REVIEW_MODES = ("off", "warn", "strict")


def text_hash(text: str) -> str:
    return hashlib.sha1("".join((text or "").split()).encode("utf-8")).hexdigest()[:12]


class ReviewStore:
    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self.approved: set[str] = set()
        self.corrections: dict[str, str] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            import json
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.approved = set(map(str, d.get("approved", [])))
            self.corrections = {str(k): str(v) for k, v in d.get("corrections", {}).items()}
        except Exception:
            pass

    def _save(self) -> None:
        if not self.path:
            return
        from styles import atomic_write_json
        try:
            atomic_write_json(self.path, {"approved": sorted(self.approved)[-5000:],
                                          "corrections": dict(list(self.corrections.items())[-2000:])})
        except OSError:
            pass

    def approve(self, h: str) -> None:
        with self._lock:
            self.approved.add(h)
            self._save()

    def correct(self, h: str, text: str) -> None:
        with self._lock:
            self.corrections[h] = text
            self.approved.add(h)
            self._save()

    def forget(self, h: str) -> None:
        with self._lock:
            self.approved.discard(h)
            self.corrections.pop(h, None)
            self._save()

    def judge(self, text: str, flags: list[str], mode: str) -> dict:
        """-> {status, hash, text, flags, held}.  status: ok | flag | approved | corrected"""
        h = text_hash(text)
        if h in self.corrections:
            return {"status": "corrected", "hash": h, "text": self.corrections[h], "flags": flags, "held": False}
        if h in self.approved:
            return {"status": "approved", "hash": h, "text": text, "flags": flags, "held": False}
        if mode != "off" and flags:
            return {"status": "flag", "hash": h, "text": text, "flags": flags, "held": mode == "strict"}
        return {"status": "ok", "hash": h, "text": text, "flags": flags, "held": False}
