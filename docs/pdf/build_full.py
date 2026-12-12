"""총정리 PDF 빌드:  docs/pdf/full/*.html 을 순서대로 이어 붙이고, 코드 발췌 매크로를 실제 소스에서 채운 뒤 Chromium 으로 PDF 생성.

매크로
  {{src 경로 이름}}          파이썬 함수/클래스/메서드(Class.method)의 실제 소스 (ast 로 추출)
  {{file 경로}}              파일 전체
  {{file 경로 시작 끝}}      파일의 일부 줄 (1부터, 양 끝 포함)
실행:  CHROMIUM_PATH=<chrome> python docs/pdf/build_full.py
"""
import ast, asyncio, html, os, re, textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
SMALL = os.environ.get("TRAY_PDF_SMALL") == "1"   # 1이면 스크린샷을 JPEG 로 줄여 용량 축소(Drive 업로드용)
OUT = HERE.parent / ("TRAY_CAPTION_총정리본_small.pdf" if SMALL else "TRAY_CAPTION_총정리본.pdf")
sys_css = (HERE / "build_pdf.py").read_text(encoding="utf-8")
CSS = re.search(r'CSS = """(.*?)"""', sys_css, re.S).group(1)
CSS += """
pre.code{background:#f6f8fa;color:#1d232b;border:1px solid #d8dee6;font-size:7.6pt;line-height:1.42;page-break-inside:auto;padding:3mm}
.codehead{font-size:8.5pt;color:#16407a;font-weight:700;margin:4mm 0 0}
section.part{page-break-before:always;page-break-after:always;text-align:center;padding-top:75mm;margin:0}
section.part .pn{letter-spacing:.4em;color:#6ea8ff;font-weight:800;font-size:13pt}
section.part h1{font-size:30pt;margin:4mm 0;border:0}
section.part p{color:#556;font-size:12pt}
h2.ch{page-break-before:always;margin-top:0}
.toc2 ol{line-height:1.9;font-size:11.5pt;columns:1}
.toc2 .p{font-weight:800;color:#16407a;margin-top:4mm;list-style:none;margin-left:-6mm}
.callout{border-left:4px solid #6ea8ff;background:#f1f6ff;padding:2.5mm 4mm;margin:3mm 0}
.warn{border-left:4px solid #e5534b;background:#fff1f0;padding:2.5mm 4mm;margin:3mm 0}
.ok{border-left:4px solid #2da44e;background:#effaf1;padding:2.5mm 4mm;margin:3mm 0}
table.small{font-size:8.8pt}
.fig.n2,.fig.n3{display:grid;gap:4mm;align-items:start}.fig.n2{grid-template-columns:1fr 1fr}.fig.n3{grid-template-columns:1fr 1fr 1fr}.fig.n2 img,.fig.n3 img{width:100%}
.cols2{display:grid;grid-template-columns:1fr 1fr;gap:5mm}
"""

def src(path, name):
    text = (ROOT / path).read_text(encoding="utf-8")
    tree = ast.parse(text)
    parts = name.split(".")
    nodes = tree.body
    node = None
    for p in parts:
        node = next(n for n in nodes if getattr(n, "name", None) == p)
        nodes = getattr(node, "body", [])
    start = node.lineno
    if getattr(node, "decorator_list", None):
        start = min(d.lineno for d in node.decorator_list)
    code = "\n".join(text.splitlines()[start - 1:node.end_lineno])
    return block(textwrap.dedent(code), f"{path} · {name}")

def block(code, head):
    return f'<div class="codehead">{html.escape(head)}</div><pre class="code">{html.escape(code)}</pre>'

def fileinc(path, a=None, b=None):
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    sel = lines if a is None else lines[int(a) - 1:int(b)]
    head = path + ("" if a is None else f" · {a}~{b}행")
    return block("\n".join(sel), head)

_fig = [0]

def cap(text):
    _fig[0] += 1
    return f'<div class="cap">그림 {_fig[0]}. {text}</div>'

def figs(args, per):
    a = args.split("|")
    cells = "".join(f'<div><img src="{shot(a[i])}">{cap(a[i+1])}</div>' for i in range(0, len(a), 2))
    cls = "fig" if per == 1 else f"fig n{per}"
    return f'<div class="{cls}">{cells}</div>' if per > 1 else f'<div class="fig">{cells}</div>'

def dispatch(m):
    kind, arg = m.group(1), m.group(2).strip()
    if kind == "src":
        path, name = arg.split()
        return src(path, name)
    if kind == "file":
        parts = arg.split()
        return fileinc(*parts)
    if kind == "cap":
        return cap(arg)
    if kind == "fig":
        return figs(arg, 1)
    if kind == "fig2":
        return figs(arg, 2)
    if kind == "fig3":
        return figs(arg, 3)
    raise ValueError(kind)

def shot(name):
    if not SMALL:
        return "../screenshots/" + name
    import subprocess
    d = HERE / "_small"; d.mkdir(exist_ok=True)
    out = d / (Path(name).stem + ".jpg")
    if not out.exists():
        subprocess.run(["convert", str(HERE.parent / "screenshots" / name), "-resize", "1000x>", "-background", "white",
                        "-alpha", "remove", "-quality", "62", str(out)], check=True)
    return "_small/" + out.name


def expand(s):
    return re.sub(r"\{\{(src|file|fig3|fig2|fig|cap) ([^}]*)\}\}", dispatch, s)

async def main():
    from playwright.async_api import async_playwright
    body = expand("\n".join(p.read_text(encoding="utf-8") for p in sorted((HERE / "full").glob("*.html"))))
    page = f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>TRAY CAPTION 총정리본</title><style>{CSS}</style></head><body>{body}</body></html>"
    tmp = HERE / "_render_full.html"
    tmp.write_text(page, encoding="utf-8")
    async with async_playwright() as pw:
        br = await pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
        pg = await br.new_page()
        await pg.goto(tmp.as_uri())
        await pg.wait_for_load_state("networkidle")
        footer = "<div style=\"width:100%;font-size:8px;color:#889;padding:0 15mm;display:flex;justify-content:space-between\"><span>TRAY CAPTION 총정리본 · 원리 · 구조 · 사용 · 운영 · 개발</span><span><span class='pageNumber'></span> / <span class='totalPages'></span></span></div>"
        await pg.pdf(path=str(OUT), format="A4", print_background=True, display_header_footer=True,
                     header_template="<span></span>", footer_template=footer, outline=True, tagged=True,
                     margin={"top": "18mm", "bottom": "18mm", "left": "15mm", "right": "15mm"})
        await br.close()
    tmp.unlink()
    print("saved", OUT, OUT.stat().st_size // 1024, "KB")

asyncio.run(main())
