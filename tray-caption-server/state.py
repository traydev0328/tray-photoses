"""서버 상태 관리: 현재 가사 / 연결 상태 / 수신 시각 / 패킷 통계."""
from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timezone


class CaptionState:
    def __init__(self, heartbeat_timeout: float = 5.0):
        self.heartbeat_timeout = heartbeat_timeout
        self.current = ""
        self.prev = ""
        self.next = ""
        self.slide_index = None
        self.agent_connected = False
        self.hidden = False
        self.raw_current = ""               # 에이전트가 보낸 원문 (검수 해시 기준)
        self.override_text: str | None = None
        self.frozen = False                 # 고정: 슬라이드가 바뀌어도 화면 자막은 그대로
        self.frozen_text = ""
        self.review: dict = {"status": "ok", "hash": "", "flags": [], "held": False}
        self.last_received_iso: str | None = None
        self.latency_ms: float | None = None
        self.packets_total = 0
        self._last_agent_msg = 0.0          # monotonic
        self._recent = deque(maxlen=2000)   # 최근 수신 monotonic 시각 (초당 수신율 계산)

    # ---- 에이전트 이벤트 ----
    def mark_agent_alive(self) -> None:
        self._last_agent_msg = time.monotonic()
        self.agent_connected = True

    def mark_agent_gone(self) -> None:
        # freeze: current 는 건드리지 않는다.
        self.agent_connected = False

    def check_timeout(self) -> bool:
        """하트비트 타임아웃이면 connected=False 로 바꾸고 True 반환(상태가 바뀐 경우만)."""
        if self.agent_connected and time.monotonic() - self._last_agent_msg > self.heartbeat_timeout:
            self.agent_connected = False
            return True
        return False

    def apply_slide_update(self, msg: dict) -> None:
        self.current = self.raw_current = str(msg.get("current", ""))
        self.prev = str(msg.get("prev", ""))
        self.next = str(msg.get("next", ""))
        self.slide_index = msg.get("slide_index")
        self.override_text = None  # 새 슬라이드가 오면 수동 교체는 해제
        self.packets_total += 1
        now_m = time.monotonic()
        self._recent.append(now_m)
        now = datetime.now(timezone.utc)
        self.last_received_iso = now.astimezone().isoformat(timespec="milliseconds")
        self.latency_ms = None
        ts = msg.get("timestamp")
        if ts:
            try:
                sent = datetime.fromisoformat(ts)
                if sent.tzinfo is None:
                    sent = sent.astimezone()
                # 두 PC 시계가 어긋나면 음수가 나올 수 있음 -> 0 으로 보정 (모니터에 안내)
                self.latency_ms = max(0.0, (now - sent).total_seconds() * 1000.0)
            except ValueError:
                pass

    # ---- 파생 값 ----
    def rate_per_sec(self, window: float = 5.0) -> float:
        now = time.monotonic()
        n = sum(1 for t in self._recent if now - t <= window)
        return round(n / window, 2)

    @property
    def displayed(self) -> str:
        if self.override_text is not None:
            return self.override_text
        if self.frozen:
            return self.frozen_text
        if self.review.get("held"):
            return ""                       # 검수 대기 중인 슬라이드는 송출하지 않는다
        return self.current

    def snapshot(self) -> dict:
        return {
            "type": "state",
            "current": self.displayed,
            "agent_current": self.current,
            "prev": self.prev,
            "next": self.next,
            "slide_index": self.slide_index,
            "connected": self.agent_connected,
            "hidden": self.hidden,
            "overridden": self.override_text is not None,
            "frozen": self.frozen,
            "review": self.review,
            "last_received": self.last_received_iso,
            "latency_ms": None if self.latency_ms is None else round(self.latency_ms, 1),
            "packets_total": self.packets_total,
            "rate_per_sec": self.rate_per_sec(),
            "server_time": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        }
