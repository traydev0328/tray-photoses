"""Tailscale 감지 / 상태 조회 / (Windows) 자동 설치 도우미. 서버·에이전트 공용(동일 파일 복사본)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request

MSI_URL = "https://pkgs.tailscale.com/stable/tailscale-setup-latest-amd64.msi"
DOWNLOAD_PAGE = "https://tailscale.com/download"
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_tailscale() -> str | None:
    p = shutil.which("tailscale")
    if p:
        return p
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env)
        if base:
            c = os.path.join(base, "Tailscale", "tailscale.exe")
            if os.path.exists(c):
                return c
    mac = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    return mac if os.path.exists(mac) else None


def _run(exe: str, *args: str, timeout: float = 4.0) -> str | None:
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout,
                           creationflags=_NOWIN, encoding="utf-8", errors="replace")
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def parse_status(text: str) -> dict:
    """`tailscale status --json` 출력 → 요약 dict (테스트 가능하도록 분리)."""
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return {"state": "unknown", "ips": [], "self": None, "peers": []}
    me = d.get("Self") or {}
    peers = []
    for p in (d.get("Peer") or {}).values():
        ips = [i for i in p.get("TailscaleIPs", []) if "." in i]
        if not ips:
            continue
        peers.append({"name": (p.get("HostName") or p.get("DNSName") or "").strip(), "ip": ips[0],
                      "online": bool(p.get("Online")), "os": p.get("OS", "")})
    peers.sort(key=lambda x: (not x["online"], x["name"].lower()))
    ips = [i for i in me.get("TailscaleIPs", []) if "." in i]
    return {"state": d.get("BackendState", "unknown"), "ips": ips,
            "self": (me.get("HostName") or None), "peers": peers}


def status() -> dict:
    exe = find_tailscale()
    if not exe:
        return {"installed": False, "state": "not_installed", "ips": [], "self": None, "peers": [],
                "install": install_status()}
    out = _run(exe, "status", "--json")
    info = parse_status(out) if out else {"state": "stopped", "ips": [], "self": None, "peers": []}
    if not info["ips"]:
        ip = _run(exe, "ip", "-4")
        if ip:
            info["ips"] = [l.strip() for l in ip.splitlines() if l.strip()]
    info.update(installed=True, install=install_status())
    return info


# ---- Windows 자동 설치 (UAC 승인 필요) ----
_inst = {"phase": "idle", "message": ""}      # idle | downloading | installing | done | error


def install_status() -> dict:
    return dict(_inst)


def start_install() -> bool:
    if not sys.platform.startswith("win"):
        _inst.update(phase="error", message="자동 설치는 Windows 에서만 지원합니다. " + DOWNLOAD_PAGE)
        return False
    if _inst["phase"] in ("downloading", "installing"):
        return False
    threading.Thread(target=_install_worker, daemon=True).start()
    return True


def _install_worker() -> None:
    try:
        _inst.update(phase="downloading", message="Tailscale 설치 파일을 내려받는 중…")
        path = os.path.join(tempfile.gettempdir(), "tailscale-setup.msi")
        with urllib.request.urlopen(MSI_URL, timeout=30) as r, open(path, "wb") as f:
            shutil.copyfileobj(r, f)
        _inst.update(phase="installing", message="설치 중… (관리자 권한 확인 창이 뜨면 '예'를 눌러 주세요)")
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "msiexec.exe",
                                                 f'/i "{path}" /passive /norestart', None, 1)
        if rc <= 32:
            raise RuntimeError("관리자 권한 요청이 거부되었거나 실행하지 못했습니다")
        _inst.update(phase="done", message="설치 창이 실행되었습니다. 끝나면 Tailscale 에 로그인하세요.")
    except Exception as e:      # noqa: BLE001
        _inst.update(phase="error", message=f"자동 설치 실패: {e} · 수동 설치: {DOWNLOAD_PAGE}")
