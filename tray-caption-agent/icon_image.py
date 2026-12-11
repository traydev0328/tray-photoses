"""트레이 아이콘 이미지 생성 (pystray 비의존)."""
from PIL import Image, ImageDraw

COLORS = {"ok": (46, 204, 113, 255), "idle": (140, 140, 140, 255), "error": (255, 77, 79, 255)}


def make_icon(level: str) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, 60, 60), 14, fill=(24, 24, 28, 255))
    d.rectangle((14, 38, 50, 46), fill=(255, 255, 255, 230))   # 자막 바 모양
    d.ellipse((24, 14, 40, 30), fill=COLORS[level])
    return img
