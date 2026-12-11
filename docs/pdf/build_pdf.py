"""docs/pdf/body.html -> docs/TRAY_CAPTION_완전본.pdf  (Chromium 렌더링)
실행: CHROMIUM_PATH=<chrome 경로> python docs/pdf/build_pdf.py
"""
import asyncio, os
from pathlib import Path
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "TRAY_CAPTION_완전본.pdf"
CSS = """
@page { size: A4; margin: 18mm 15mm 18mm 15mm; }
*{box-sizing:border-box}
body{font-family:'Pretendard','Noto Sans KR','Malgun Gothic','NanumGothic',sans-serif;color:#1d232b;font-size:10.5pt;line-height:1.65;margin:0}
section{margin-top:9mm}
section.toc,section.cover+section{page-break-before:always}
section.cover{margin-top:0}
h2,h3{page-break-after:avoid}
h2+p,h3+p{break-after:avoid}
section.cover{page-break-before:avoid;text-align:center;padding-top:40mm}
.brand{letter-spacing:.5em;color:#6ea8ff;font-weight:800;font-size:14pt}
.cover h1{font-size:40pt;margin:6mm 0 2mm;border:0;letter-spacing:.04em}
.cover .sub{font-size:15pt;margin:2mm 0;color:#333}.cover .sub2{font-size:13pt;color:#6ea8ff;font-weight:700}
.coverart{width:150mm;margin:14mm auto 10mm;display:block}.meta{color:#667;margin-top:14mm;font-size:10pt}
h2{font-size:19pt;margin:0 0 5mm;padding-bottom:2mm;border-bottom:3px solid #6ea8ff}
h2.noh{border-color:#6ea8ff}
h3{font-size:12.5pt;margin:7mm 0 2mm;color:#16407a}
table{border-collapse:collapse;width:100%;margin:3mm 0 4mm;font-size:9.8pt;page-break-inside:avoid}
th,td{border:1px solid #cfd6e0;padding:2mm 3mm;vertical-align:top;text-align:left}
th{background:#eef3fa;font-weight:700}tr.hl td{background:#f0fbf3}
table.kv th{width:28mm;white-space:nowrap}
code{background:#eef1f5;padding:.2mm 1.2mm;border-radius:2px;font-family:'D2Coding','NanumGothicCoding',monospace;font-size:9pt}
pre{background:#12161c;color:#e6e9ee;padding:4mm;border-radius:3mm;font-family:'D2Coding','NanumGothicCoding',monospace;font-size:8.6pt;line-height:1.5;white-space:pre-wrap;page-break-inside:avoid}
.note{background:#fff8e1;border-left:4px solid #f5a623;padding:2.5mm 4mm;margin:3mm 0}
.fig{margin:4mm 0;text-align:center;page-break-inside:avoid}
.fig svg{width:100%;height:auto;border:1px solid #e1e6ee;border-radius:2mm;background:#fff}
.fig img{width:86%;border:1px solid #d9dfe8;border-radius:2mm}.fig img.narrow{width:70%}
.fig .cap{font-size:9pt;color:#5a6575;margin-top:1.5mm}
.fig.two img{width:100%}
.fig.two{display:flex;gap:4mm}.fig.two>div{flex:1}
.toc ol{font-size:13pt;line-height:2.2;margin-top:10mm}
ul.check{list-style:none;padding-left:0;break-inside:avoid}
h3:has(+ul.check){break-after:avoid}
td:first-child,th:first-child{white-space:nowrap}ul.check li:before{content:"☐ ";font-size:12pt}
li{margin:.6mm 0}
"""

async def main():
    body = (HERE / "body.html").read_text(encoding="utf-8")
    html = f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>TRAY CAPTION 완전본</title><style>{CSS}</style></head><body>{body}</body></html>"
    tmp = HERE / "_render.html"
    tmp.write_text(html, encoding="utf-8")
    async with async_playwright() as pw:
        br = await pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
        pg = await br.new_page()
        await pg.goto(tmp.as_uri())
        await pg.wait_for_load_state("networkidle")
        await pg.pdf(path=str(OUT), format="A4", print_background=True, display_header_footer=True,
                     header_template="<span></span>",
                     footer_template="<div style=\"width:100%;font-size:8px;color:#889;padding:0 15mm;display:flex;justify-content:space-between\"><span>TRAY CAPTION 원리·구조·사용설명서</span><span><span class='pageNumber'></span> / <span class='totalPages'></span></span></div>",
                     margin={"top": "18mm", "bottom": "18mm", "left": "15mm", "right": "15mm"})
        await br.close()
    tmp.unlink()
    print("saved", OUT, OUT.stat().st_size // 1024, "KB")

asyncio.run(main())
