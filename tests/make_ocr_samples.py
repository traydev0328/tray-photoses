"""OCR 테스트용 슬라이드 이미지 생성: 사용자 예시(악보 + 엇갈린 큰 가사 + 로고/페이지/워터마크)를 흉내낸다."""
from __future__ import annotations

import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FD = "/usr/share/fonts/truetype/nanum/"
FALLBACK_FONT = "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf"   # 나눔이 없는 Linux 환경용 대체 글꼴


def fonts_available() -> bool:
    return Path(FD + "NanumBarunGothicBold.ttf").exists() or Path(FALLBACK_FONT).exists()


def font(name: str, size: int):
    p = Path(FD + name)
    return ImageFont.truetype(str(p) if p.exists() else FALLBACK_FONT, size)


def staff(d: ImageDraw.ImageDraw, x0, y0, x1, gap=12, notes=8):
    for k in range(5):
        d.line((x0, y0 + k * gap, x1, y0 + k * gap), fill=(30, 30, 30), width=2)
    step = (x1 - x0 - 120) / notes
    for n in range(notes):
        cx = x0 + 100 + n * step
        cy = y0 + (n % 4) * gap // 2 + 4
        d.ellipse((cx - 8, cy - 6, cx + 8, cy + 6), fill=(20, 20, 20))
        d.line((cx + 7, cy, cx + 7, cy - 40), fill=(20, 20, 20), width=3)
    d.line((x0 + 100, y0 - 40, x1 - 120, y0 - 40), fill=(20, 20, 20), width=6)       # 빔
    d.arc((x0 + 8, y0 - 30, x0 + 50, y0 + 70), 90, 330, fill=(20, 20, 20), width=4)   # 높은음자리표 비슷한 곡선
    d.line((x0 + 2, y0, x0 + 2, y0 + 4 * gap), fill=(20, 20, 20), width=3)


def make_hymn_slide(lines: list[str], stagger: bool = True, W=1920, H=1080, seed=1, fname="NanumBarunGothicBold.ttf",
                    size=92, spaced=False, dark=False, logo="은혜", page="1/12") -> Image.Image:
    rnd = random.Random(seed)
    im = Image.new("RGB", (W, H), (252, 252, 250))
    # 아래쪽 배경 사진 느낌 (손/빛)
    bgp = Image.new("RGB", (W, H // 3), (230, 222, 210))
    bd = ImageDraw.Draw(bgp)
    for _ in range(60):
        x, y, r = rnd.randint(0, W), rnd.randint(0, H // 3), rnd.randint(20, 90)
        c = rnd.randint(190, 245)
        bd.ellipse((x - r, y - r, x + r, y + r), fill=(c, c - 8, c - 25))
    im.paste(bgp.filter(ImageFilter.GaussianBlur(14)), (0, H - H // 3))
    d = ImageDraw.Draw(im)
    fg = (255, 255, 255) if dark else (10, 10, 10)
    if dark:
        d.rectangle((0, 0, W, H), fill=(15, 20, 40))
    y = int(H * 0.12)
    f = font(fname, size)
    for i, ln in enumerate(lines):
        text = ln if spaced else ln.replace(" ", "")
        if not dark:
            staff(d, 110 + (380 if stagger and i % 2 else 0), y, 110 + (380 if stagger and i % 2 else 0) + 1100, notes=8)
        tw = d.textlength(text, font=f)
        x = 190 + (360 if stagger and i % 2 else 0)
        d.text((x, y + 95), text, font=f, fill=fg)
        y += 330 if not dark else 250
    # 로고 / 페이지 / 워터마크
    d.ellipse((24, 22, 62, 60), outline=(40, 90, 170), width=6)
    d.text((72, 20), logo, font=font("NanumBarunGothicBold.ttf", 34), fill=(40, 60, 120) if not dark else (200, 220, 255))
    d.text((26, H - 56), page, font=font("NanumGothic.ttf", 28), fill=(90, 90, 90) if not dark else (200, 200, 200))
    d.text((W - 330, H - 70), "Grace of Jesus", font=font("NanumMyeongjo.ttf", 26), fill=(120, 110, 100))
    return im


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "ocr_samples"
    out.mkdir(exist_ok=True)
    make_hymn_slide(["내가 누려왔던 모든 것들이", "내가 지나왔던 모든 시간이"]).save(out / "hymn_example.png")
    print("saved")
