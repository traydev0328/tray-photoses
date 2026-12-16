"""서버(/agent)로 가는 WebSocket 클라이언트: 하트비트 + 지수 백오프 자동 재연결 + 재연결 시 현재 상태 재전송."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import datetime
from typing import Callable
from urllib.parse import quote

from websockets.asyncio.client import connect

log = logging.getLogger("tray-caption-agent.ws")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


class WsClient(threading.Thread):
    @staticmethod
    def build_url(url: str, token: str = "") -> str:
        sep = "&" if "?" in url else "?"
        return url + (f"{sep}token={quote(token)}" if token else "")

    def reconfigure(self, url: str, token: str = "", heartbeat: float | None = None) -> None:
        """실행 중에 서버 주소/토큰을 바꾸고 즉시 새 주소로 재연결한다."""
        new = self.build_url(url, token)
        if heartbeat:
            self.heartbeat = heartbeat
        if new != self.url:
            self.url = new
            self.force_reconnect()

    def __init__(self, url: str, token: str = "", heartbeat: float = 1.0,
                 on_status: Callable[[bool], None] | None = None,
                 max_backoff: float = 15.0, on_command: Callable[[str], None] | None = None):
        super().__init__(daemon=True, name="ws-client")
        self.url = self.build_url(url, token)
        self.heartbeat = heartbeat
        self.on_status = on_status or (lambda c: None)
        self.max_backoff = max_backoff
        self.on_command = on_command or (lambda c: None)
        self.connected = False
        self.sent_count = 0
        self._last: dict | None = None
        self._deck: dict | None = None
        self._ws = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stopping: asyncio.Event | None = None
        self._ready = threading.Event()
        self._fast_retry = False

    # ---- 스레드 안전 API ----
    def send_update(self, payload: dict) -> None:
        payload = dict(payload, type="slide_update", timestamp=now_iso())
        self._last = payload
        if self._loop and self.connected:
            asyncio.run_coroutine_threadsafe(self._send(self._last), self._loop)

    def send_ctl(self, action: str) -> bool:
        """강단 PC 의 전역 단축키 → 서버에 동작 요청 (자막 끄기/고정/승인 등)."""
        if self._loop and self.connected:
            asyncio.run_coroutine_threadsafe(self._send({"type": "ctl", "action": action}), self._loop)
            return True
        return False

    def send_deck(self, deck: dict) -> None:
        """PPT 전체 가사 목록 (오버레이가 미리 렌더링). 재연결 시 다시 보낸다."""
        self._deck = dict(deck, type="deck")
        if self._loop and self.connected:
            asyncio.run_coroutine_threadsafe(self._send(self._deck), self._loop)

    def send_ai(self, kind: str, data: dict) -> bool:
        """AI 상태·로그를 서버로 보낸다(모바일 대시보드용). 연결이 없으면 조용히 False.

        kind: 'ai_status' | 'ai_log'. 방송 경로를 막지 않도록 예외를 삼키고, 재연결 때 다시 보내지 않는다
        (상태는 어차피 주기적으로 갱신된다).
        """
        if not (self._loop and self.connected):
            return False
        try:
            payload = dict(data or {}, type=kind, timestamp=now_iso())
            asyncio.run_coroutine_threadsafe(self._send(payload), self._loop)
            return True
        except Exception:                 # noqa: BLE001 - 진단용 부가 정보: 실패해도 방송에 영향 없음
            return False

    def force_reconnect(self) -> None:
        if self._loop:
            self._fast_retry = True
            self._loop.call_soon_threadsafe(self._kick.set)      # 백오프 대기 중이면 즉시 깨운다
            if self._ws:
                asyncio.run_coroutine_threadsafe(self._ws.close(), self._loop)

    def stop(self) -> None:
        if self._loop and self._stopping:
            async def _shutdown():
                self._stopping.set()
                if self._ws is not None:          # 열려 있는 연결도 닫아야 서버가 즉시 끊김을 감지한다
                    await self._ws.close()
            asyncio.run_coroutine_threadsafe(_shutdown(), self._loop)

    # ---- 내부 ----
    async def _send(self, payload: dict) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            await ws.send(json.dumps(payload, ensure_ascii=False))
            if payload.get("type") == "slide_update":
                self.sent_count += 1
        except Exception as e:
            log.warning("send 실패: %s", e)

    async def _heartbeat(self, ws) -> None:
        while True:
            await asyncio.sleep(self.heartbeat)
            await self._send({"type": "heartbeat", "timestamp": now_iso()})

    def _set_connected(self, c: bool) -> None:
        if c != self.connected:
            self.connected = c
            self.on_status(c)

    async def _main(self) -> None:
        self._stopping = asyncio.Event()
        self._kick = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._ready.set()
        backoff = 1.0
        while not self._stopping.is_set():
            try:
                async with connect(self.url, open_timeout=5, ping_interval=None, max_size=1_000_000, compression=None) as ws:
                    self._ws = ws
                    self._set_connected(True)
                    backoff = 1.0
                    log.info("서버 연결됨 %s", self.url.split("?")[0])
                    if self._last:                       # 재연결 후 현재 상태 즉시 재전송
                        await self._send(dict(self._last, timestamp=now_iso()))
                    if self._deck:
                        await self._send(self._deck)
                    hb = asyncio.create_task(self._heartbeat(ws))
                    try:
                        async for raw in ws:
                            try:
                                msg = json.loads(raw)
                            except ValueError:
                                continue
                            if msg.get("type") == "cmd" and isinstance(msg.get("cmd"), str):
                                self.on_command(msg["cmd"])
                                continue
                            if msg.get("type") == "reconnect":
                                log.info("서버가 재연결을 요청함")
                                self._fast_retry = True
                                await ws.close()
                                break
                    finally:
                        hb.cancel()
            except Exception as e:
                log.warning("서버 연결 실패/끊김: %s", e)
            finally:
                self._ws = None
                self._set_connected(False)
            if self._stopping.is_set():
                break
            delay = 0.2 if self._fast_retry else backoff
            self._fast_retry = False
            if delay == backoff:
                backoff = min(backoff * 2, self.max_backoff)   # 1,2,4,8,15 초 (지수 백오프)
            try:
                await asyncio.wait_for(self._wait_any(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            self._kick.clear()

    async def _wait_any(self) -> None:
        tasks = [asyncio.ensure_future(self._stopping.wait()), asyncio.ensure_future(self._kick.wait())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()

    def run(self) -> None:
        asyncio.run(self._main())

    def wait_ready(self, timeout: float = 3.0) -> bool:
        return self._ready.wait(timeout)
