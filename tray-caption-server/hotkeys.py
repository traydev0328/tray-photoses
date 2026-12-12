"""프로그램 안에서 지정하는 전역 단축키 (Windows RegisterHotKey). 컨트롤 덱 화면이 없어도, 다른 프로그램이 앞에 있어도 동작한다.

조합 표기: "Ctrl+Alt+E", "F9", "E" (한 글자만 쓰면 그 키가 모든 프로그램에서 가로채지므로 주의), "Ctrl+Shift+Right".
서버/에이전트에 같은 파일을 둔다 (양쪽 폴더 복사본은 항상 동일해야 함 — tests 가 확인).
"""
from __future__ import annotations

import logging
import sys
import threading
from typing import Callable

log = logging.getLogger("tray-caption.hotkeys")

MODS = {"ctrl": 0x2, "control": 0x2, "alt": 0x1, "shift": 0x4, "win": 0x8}
NAMED = {"left": 0x25, "right": 0x27, "up": 0x26, "down": 0x28, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
         "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "insert": 0x2D, "delete": 0x2E, "backspace": 0x08,
         "pause": 0x13, "printscreen": 0x2C, "scrolllock": 0x91}
for i in range(1, 25):
    NAMED[f"f{i}"] = 0x6F + i
for i in range(10):
    NAMED[str(i)] = 0x30 + i
    NAMED[f"num{i}"] = 0x60 + i
for c in "abcdefghijklmnopqrstuvwxyz":
    NAMED[c] = ord(c.upper())
MOD_NOREPEAT = 0x4000


def parse_combo(text: str) -> tuple[int, int] | None:
    """'Ctrl+Alt+E' -> (수정키 비트마스크, 가상키 코드). 올바르지 않으면 None."""
    if not isinstance(text, str) or not text.strip() or len(text) > 40:
        return None
    mods, key = 0, None
    for part in [p.strip().lower() for p in text.split("+")]:
        if part in MODS:
            mods |= MODS[part]
        elif part in NAMED and key is None:
            key = NAMED[part]
        else:
            return None
    return (mods, key) if key is not None else None


def normalize(text: str) -> str:
    """보기 좋은 표기로 (Ctrl+Alt+E)."""
    c = parse_combo(text)
    if c is None:
        return ""
    names = {v: k for k, v in NAMED.items() if not k.startswith("num")}
    mods = [n for n, bit in (("Ctrl", 2), ("Alt", 1), ("Shift", 4), ("Win", 8)) if c[0] & bit]
    k = names.get(c[1], "?")
    return "+".join(mods + [k.upper() if len(k) == 1 else k.capitalize() if not k.startswith("f") or not k[1:].isdigit() else k.upper()])


def validate_bindings(raw: dict, allowed: set[str]) -> tuple[dict, list[str]]:
    out, errs, seen = {}, [], {}
    for act, combo in (raw or {}).items():
        if act not in allowed:
            errs.append(f"알 수 없는 동작: {act}")
            continue
        if combo in ("", None):
            continue                                    # 비워 두면 해제
        n = normalize(combo)
        if not n:
            errs.append(f"단축키 형식이 올바르지 않습니다: {combo}")
            continue
        if n in seen:
            errs.append(f"{n} 가 '{seen[n]}' 와 '{act}' 에 중복 지정되었습니다")
            continue
        seen[n] = act
        out[act] = n
    return out, errs


class HotkeyManager:
    """전용 스레드에서 RegisterHotKey + 메시지 루프. 다시 지정(rebind) 하면 스레드를 안전하게 재시작한다."""

    def __init__(self, on_action: Callable[[str], None]):
        self.on_action = on_action
        self.status: dict[str, str] = {}            # 동작 -> "ok" | 오류 설명
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._lock = threading.Lock()
        self.supported = sys.platform == "win32"

    def stop(self) -> None:
        with self._lock:
            t, tid = self._thread, self._tid
            self._thread = None
        if t and tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(tid, 0x0012, 0, 0)     # WM_QUIT
            t.join(timeout=2)

    def apply(self, bindings: dict[str, str], enabled: bool = True) -> dict[str, str]:
        """바인딩을 (재)등록하고 동작별 결과를 돌려준다."""
        self.stop()
        self.status = {}
        if not enabled or not bindings:
            return self.status
        if not self.supported:
            self.status = {a: "Windows 에서만 동작합니다" for a in bindings}
            return self.status
        ready = threading.Event()
        t = threading.Thread(target=self._loop, args=(dict(bindings), ready), daemon=True, name="hotkeys")
        with self._lock:
            self._thread = t
        t.start()
        ready.wait(3)
        return self.status

    def _loop(self, bindings: dict[str, str], ready: threading.Event) -> None:
        import ctypes
        from ctypes import wintypes
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = k.GetCurrentThreadId()
        ids: dict[int, str] = {}
        for n, (act, combo) in enumerate(bindings.items(), start=1):
            c = parse_combo(combo)
            if c and u.RegisterHotKey(None, n, c[0] | MOD_NOREPEAT, c[1]):
                ids[n] = act
                self.status[act] = "ok"
            else:
                err = ctypes.get_last_error() or k.GetLastError()
                self.status[act] = "다른 프로그램이 이미 사용 중이거나 지정할 수 없는 조합입니다" if err == 1409 or not c else f"등록 실패({err})"
        ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam in ids:        # WM_HOTKEY
                try:
                    self.on_action(ids[msg.wParam])
                except Exception:
                    log.exception("단축키 동작 실패")
        for n in ids:
            u.UnregisterHotKey(None, n)
