"""자막 디자인(스타일) 모델: 기본값 / 내장 프리셋 / 검증(sanitize) / 저장소(style.json)."""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from pathlib import Path

DEFAULT_STYLE: dict = {
    # 배치
    "position": "bottom",        # top | center | bottom
    "offset_vh": 0.0,            # 가장자리에서 띄우는 거리(화면 높이 %)
    "align": "center",           # left | center | right  (글자 정렬 + fit 모드일 때 박스 위치)
    "mode": "full",              # full(가로 꽉 찬 바) | fit(글자 크기에 맞는 박스)
    "width_vw": 100,             # 박스 최대 너비(화면 너비 %)
    "max_height_vh": 38,         # 박스 최대 높이: 넘치면 글자 자동 축소
    # 박스
    "bg_color": "#000000",
    "bg_opacity": 0.78,
    "bg_gradient": True,        # 위로 갈수록 투명해지는 그라데이션
    "radius_vw": 0.0,
    "pad_x_vw": 6.0,
    "pad_y_vh": 2.2,
    "min_height_vh": 16.0,
    "blur_px": 0,                # 박스 뒤 배경 블러(backdrop-filter)
    "border_color": "#ffffff",
    "border_opacity": 0.0,
    "border_px": 0,
    "accent_color": "#6ea8ff",   # 왼쪽 강조선
    "accent_px": 0,
    # 글자
    "font_family": "Pretendard, 'Noto Sans KR', 'Malgun Gothic', 'Apple SD Gothic Neo', NanumGothic, sans-serif",
    "font_size_vw": 4.6,
    "font_weight": 800,
    "text_color": "#ffffff",
    "line_height": 1.35,
    "letter_spacing_em": -0.01,
    "stroke_color": "#000000",
    "stroke_px": 2.2,
    "shadow_color": "#000000",
    "shadow_opacity": 0.7,
    "shadow_blur_px": 10.0,
    "shadow_y_px": 3.0,
    "glow_color": "#00e5ff",
    "glow_px": 0.0,
    "auto_shrink": True,
    "min_scale": 0.45,           # 자동 축소 하한
    # 애니메이션
    "anim": "fade",              # none | fade | slide | zoom | blur
    "anim_ms": 300,
    # 다음 줄 미리보기
    "show_next": False,
    "next_size_ratio": 0.55,
    "next_opacity": 0.65,
}

# 필드별 검증 규칙: ("num", min, max) / ("enum", [...]) / ("color",) / ("bool",) / ("str", maxlen)
RULES: dict = {
    "position": ("enum", ["top", "center", "bottom"]),
    "offset_vh": ("num", 0, 45), "align": ("enum", ["left", "center", "right"]),
    "mode": ("enum", ["full", "fit"]), "width_vw": ("num", 20, 100), "max_height_vh": ("num", 8, 90),
    "bg_color": ("color",), "bg_opacity": ("num", 0, 1), "bg_gradient": ("bool",),
    "radius_vw": ("num", 0, 6), "pad_x_vw": ("num", 0, 20), "pad_y_vh": ("num", 0, 10),
    "min_height_vh": ("num", 0, 60), "blur_px": ("num", 0, 40),
    "border_color": ("color",), "border_opacity": ("num", 0, 1), "border_px": ("num", 0, 12),
    "accent_color": ("color",), "accent_px": ("num", 0, 40),
    "font_family": ("str", 200), "font_size_vw": ("num", 1.0, 12), "font_weight": ("num", 100, 900),
    "text_color": ("color",), "line_height": ("num", 0.9, 2.4), "letter_spacing_em": ("num", -0.1, 0.4),
    "stroke_color": ("color",), "stroke_px": ("num", 0, 14),
    "shadow_color": ("color",), "shadow_opacity": ("num", 0, 1), "shadow_blur_px": ("num", 0, 60),
    "shadow_y_px": ("num", -30, 40), "glow_color": ("color",), "glow_px": ("num", 0, 60),
    "auto_shrink": ("bool",), "min_scale": ("num", 0.2, 1),
    "anim": ("enum", ["none", "fade", "slide", "zoom", "blur"]), "anim_ms": ("num", 0, 2000),
    "show_next": ("bool",), "next_size_ratio": ("num", 0.3, 1), "next_opacity": ("num", 0, 1),
}

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_FONT_BAD = re.compile(r"[;{}<>\\\n\r]|url\s*\(|@import", re.I)   # CSS 주입 방지


def sanitize_style(raw: dict | None, base: dict | None = None) -> dict:
    """알 수 없는 키는 버리고, 값은 범위/형식 검사 후 보정. 잘못된 값은 base(기본값)로 대체."""
    out = copy.deepcopy(base if base is not None else DEFAULT_STYLE)
    if not isinstance(raw, dict):
        return out
    for k, rule in RULES.items():
        if k not in raw:
            continue
        v = raw[k]
        kind = rule[0]
        if kind == "num":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            v = max(rule[1], min(rule[2], float(v)))
            out[k] = int(v) if k in ("font_weight", "anim_ms", "blur_px") else round(v, 3)
        elif kind == "enum":
            if v in rule[1]:
                out[k] = v
        elif kind == "color":
            if isinstance(v, str) and _HEX.match(v):
                out[k] = v.lower()
        elif kind == "bool":
            if isinstance(v, bool):
                out[k] = v
        elif kind == "str":
            if isinstance(v, str) and v.strip() and len(v) <= rule[1] and not _FONT_BAD.search(v):
                out[k] = v.strip()
    return out


def _p(**kw) -> dict:
    return sanitize_style(kw)


PRESETS: dict[str, dict] = {
    "classic": {"label": "클래식 바 (기본)", "desc": "기본값. 하단 가로 전체 + 아래에서 위로 옅어지는 어두운 바, 큰 굵은 글씨, 얇은 외곽선", "style": _p()},
    "clean_white": {"label": "클린 화이트", "desc": "밝고 깔끔한 흰 박스 + 진한 글씨", "style": _p(
        mode="fit", width_vw=86, bg_color="#ffffff", bg_opacity=0.92, radius_vw=1.2, pad_x_vw=3.2,
        pad_y_vh=1.8, min_height_vh=9, text_color="#14181f", font_weight=700, shadow_opacity=0,
        border_color="#000000", border_opacity=0.08, border_px=1, anim="slide", anim_ms=350, offset_vh=5)},
    "cinema": {"label": "시네마 자막", "desc": "박스 없이 외곽선 글씨 (영화 자막 느낌)", "style": _p(
        bg_opacity=0, min_height_vh=0, font_weight=700, stroke_px=3, shadow_opacity=0.8,
        shadow_blur_px=6, font_size_vw=3.1, offset_vh=6, pad_y_vh=0.4)},
    "glass": {"label": "글라스", "desc": "유리처럼 배경이 비치는 둥근 알약 박스", "style": _p(
        mode="fit", width_vw=80, bg_color="#101820", bg_opacity=0.38, blur_px=18, radius_vw=2.6,
        pad_x_vw=3.6, pad_y_vh=2.0, min_height_vh=9, border_opacity=0.28, border_px=1,
        anim="zoom", anim_ms=380, offset_vh=6, font_weight=700)},
    "neon": {"label": "네온", "desc": "어두운 박스 + 청록 네온 글로우", "style": _p(
        mode="fit", width_vw=84, bg_color="#05070d", bg_opacity=0.72, radius_vw=0.8, text_color="#e8fdff",
        glow_color="#00e5ff", glow_px=18, shadow_opacity=0, border_color="#00e5ff", border_opacity=0.8,
        border_px=2, anim="blur", anim_ms=420, font_weight=800, offset_vh=6)},
    "lower_third": {"label": "로어 서드", "desc": "좌하단 박스 + 강조선 (방송 뉴스 스타일)", "style": _p(
        mode="fit", align="left", width_vw=62, bg_color="#0b1b33", bg_opacity=0.88, accent_px=10,
        accent_color="#ffb703", radius_vw=0.3, pad_x_vw=2.6, font_size_vw=2.8, font_weight=700,
        anim="slide", anim_ms=320, offset_vh=6, min_height_vh=8)},
    "gradient": {"label": "그라데이션 페이드", "desc": "하단에서 부드럽게 어두워지는 배경, 큰 글씨", "style": _p(
        bg_gradient=True, bg_opacity=0.85, min_height_vh=22, font_size_vw=3.8, offset_vh=0,
        pad_y_vh=3, shadow_opacity=0.6, anim="fade", anim_ms=450)},
    "karaoke": {"label": "노래방 노랑", "desc": "박스 없이 큼직한 노란 글씨 + 검은 외곽선", "style": _p(
        bg_opacity=0, min_height_vh=0, text_color="#ffe14d", font_size_vw=4.2, font_weight=900,
        stroke_px=5, shadow_opacity=0.7, anim="zoom", anim_ms=260, offset_vh=7)},
    "big_center": {"label": "중앙 대형", "desc": "화면 중앙에 크게 (가사 단독 장면용)", "style": _p(
        position="center", offset_vh=0, bg_opacity=0, min_height_vh=0, font_size_vw=5.4,
        stroke_px=4, shadow_opacity=0.8, shadow_blur_px=14, max_height_vh=60, anim="fade", anim_ms=500)},
    "next_preview": {"label": "다음 줄 미리보기", "desc": "현재 줄 아래에 다음 가사를 흐리게 함께 표시", "style": _p(
        mode="fit", width_vw=82, bg_opacity=0.62, radius_vw=1.0, show_next=True, pad_y_vh=2, offset_vh=5)},
}


def atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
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


class StyleStore:
    """현재 적용 중인 스타일 + 사용자 프리셋. style.json 에 저장된다."""

    MAX_USER = 30

    def __init__(self, path: Path | None = None):
        self.path = path
        self.active: dict = copy.deepcopy(DEFAULT_STYLE)
        self.active_preset: str | None = "classic"
        self.user: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.active = sanitize_style(data.get("active"))
        self.active_preset = data.get("active_preset")
        for name, st in (data.get("user_presets") or {}).items():
            if isinstance(name, str) and name.strip():
                self.user[name.strip()[:40]] = sanitize_style(st)

    def save(self) -> None:
        if self.path:
            atomic_write_json(self.path, {"active": self.active, "active_preset": self.active_preset,
                                          "user_presets": self.user})

    def set_active(self, style: dict, preset: str | None = None) -> dict:
        self.active = sanitize_style(style, base=self.active if preset is None else None)
        self.active_preset = preset
        self.save()
        return self.active

    def apply_preset(self, name: str) -> dict | None:
        if name in PRESETS:
            return self.set_active(PRESETS[name]["style"], name)
        if name in self.user:
            return self.set_active(self.user[name], "user:" + name)
        return None

    def save_user(self, name: str, style: dict | None = None) -> str | None:
        name = (name or "").strip()[:40]
        if not name or name in PRESETS or (name not in self.user and len(self.user) >= self.MAX_USER):
            return None
        self.user[name] = sanitize_style(style) if style is not None else copy.deepcopy(self.active)
        self.save()
        return name

    def delete_user(self, name: str) -> bool:
        if name in self.user:
            del self.user[name]
            self.save()
            return True
        return False

    def to_dict(self) -> dict:
        return {
            "active": self.active, "active_preset": self.active_preset, "default": DEFAULT_STYLE,
            "presets": [{"id": k, "label": v["label"], "desc": v["desc"], "style": v["style"]}
                        for k, v in PRESETS.items()],
            "user_presets": [{"id": k, "label": k, "style": v} for k, v in self.user.items()],
        }
