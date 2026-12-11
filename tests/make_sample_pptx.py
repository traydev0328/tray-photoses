"""테스트/시연용 찬양 PPT 생성: 큰 가사 + 작은 미리보기 + 로고/페이지 텍스트."""
import sys
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Emu, Pt

SONG = [
    "주의 은혜 이곳에 가득해\n우린 서네 주님과 함께",
    "이 땅 위에 주의 나라가\n임하길 우리 기도하네",
    "할렐루야 할렐루야\n영광 받으소서 주님",
    "내 영혼이 주를 찬양해\n나의 모든 것 드리리",
    "주의 사랑 변함없으니\n우리 노래 멈추지 않네",
]


def build(path: str, hide_index: int | None = None) -> None:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)   # 16:9
    blank = prs.slide_layouts[6]
    for i, lyric in enumerate(SONG):
        s = prs.slides.add_slide(blank)
        bg = s.background.fill
        bg.solid(); bg.fore_color.rgb = RGBColor(0x10, 0x18, 0x2A)

        def box(text, size, top, left=Emu(600000), w=Emu(10992000), h=Emu(1800000), bold=False):
            tb = s.shapes.add_textbox(left, top, w, h)
            tf = tb.text_frame; tf.word_wrap = True
            lines = text.split("\n")
            for k, ln in enumerate(lines):
                p = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
                r = p.add_run(); r.text = ln
                r.font.size = Pt(size); r.font.bold = bold
                r.font.color.rgb = RGBColor(255, 255, 255)

        box(lyric, 54, Emu(2200000), bold=True)                                # 가사 본문
        if i + 1 < len(SONG):
            box("다음: " + SONG[i + 1].split("\n")[0], 18, Emu(5600000))       # 작은 미리보기 (제외 대상)
        box("TRAY CHURCH", 14, Emu(300000), w=Emu(3000000), h=Emu(400000))      # 로고 (제외 대상)
        box(f"{i + 1} / {len(SONG)}", 12, Emu(6300000), left=Emu(10800000), w=Emu(1200000), h=Emu(400000))
        if hide_index is not None and i == hide_index:
            s._element.set("show", "0")
    prs.save(path)


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "sample_worship.pptx")
