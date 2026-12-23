"""Diagrams: "draw a flowchart of how photosynthesis works", "a mind map of my
history essay", "a sequence diagram of logging in", "a Gantt chart for the
science project", "an ER diagram for a library database".

The model writes Mermaid; JARVIS renders it locally (Mermaid is bundled, so
it works offline) in the chosen theme, checks it parsed -- handing any error
back to the model to fix, twice at most -- and saves:
    <title>.png   crisp, to drop anywhere       <title>.pdf   vector
    <title>.svg   for the web                   <title>.mmd   the source, editable
in ~/Documents/JARVIS/Diagrams.
"""
import sys
import json
import re
import tempfile
from pathlib import Path

try:
    from plugins import _studio as S
except ImportError:
    import importlib.util as _u
    _s = _u.spec_from_file_location("plugins._studio", Path(__file__).with_name("_studio.py"))
    S = _u.module_from_spec(_s); _s.loader.exec_module(S)

MERMAID = Path(__file__).resolve().parent / "web" / "vendor" / "mermaid.min.js"
TYPES = {"flowchart": "flowchart TD", "sequence": "sequenceDiagram", "class": "classDiagram", "state": "stateDiagram-v2",
         "er": "erDiagram", "gantt": "gantt", "pie": "pie", "mindmap": "mindmap", "timeline": "timeline",
         "journey": "journey", "quadrant": "quadrantChart", "git": "gitGraph"}

PLUGIN = {
    "name": "make_diagram",
    "description": (
        "Create a DIAGRAM as an image (PNG + PDF + SVG): flowchart, sequence, class, state, er (database), gantt, pie, "
        "mindmap, timeline, journey, quadrant, git. what = what to diagram (or the user's notes); type optional (auto "
        "picks); theme = jarvis | nebula | aurora | sunset | carbon (dark) | paper | mono (light). Use for any "
        "'draw/make a diagram / flowchart / mind map / chart of a process'."),
    "parameters": {"type": "OBJECT", "properties": {
        "what": {"type": "STRING", "description": "what the diagram should show"},
        "type": {"type": "STRING", "description": " | ".join(TYPES) + " | auto"},
        "title": {"type": "STRING", "description": "title (optional)"},
        "theme": {"type": "STRING", "description": "jarvis | nebula | aurora | sunset | carbon | paper | mono"},
    }},
}


def write_code(what: str, kind: str, error: str = "", previous: str = "") -> tuple[str, str]:
    head = TYPES.get(kind, "")
    fix = (f"\nYour previous code failed to parse with: {error}\nPrevious code:\n{previous}\nFix it." if error else "")
    d = S.llm_json(
        "Write a Mermaid v10.9 diagram. JSON only: {\"title\": \"...\", \"code\": \"<mermaid source>\"}.\n"
        + (f"It must start with `{head}`.\n" if head else "Choose the best diagram type for it.\n")
        + "Rules: no %%{init}%% block, no classDef/style/linkStyle lines (theming is automatic), no HTML tags; put "
        "labels with spaces or punctuation in double quotes (e.g. A[\"Light reaction (thylakoid)\"]); short labels "
        "(max ~6 words); at most ~35 nodes; real, specific content.\n"
        f"Diagram: {what}{fix}", "text", max_tokens=6000)
    code = S.strip_fences(str(d.get("code") or ""))
    code = re.sub(r"^%%\{.*?\}%%\s*", "", code, flags=re.S)
    return str(d.get("title") or what[:50]), code


def _mix(a: str, b: str, k: float) -> str:
    x, y = (tuple(int(h.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) for h in (a, b))
    return "#" + "".join(f"{round(p + (q - p) * k):02x}" for p, q in zip(x, y))


def _scale(t: dict) -> dict:
    """Mind maps, timelines and git graphs colour each branch from cScale0..11."""
    ramp = [t["accent"], t["accent2"], _mix(t["accent"], t["accent2"], .5), _mix(t["accent"], t["bg"], .35),
            _mix(t["accent2"], t["bg"], .35), _mix(t["accent"], t["text"], .3)]
    label = t["bg"] if t["dark"] else "#ffffff"
    out = {}
    for i in range(12):
        out[f"cScale{i}"] = out[f"git{i % 8}"] = ramp[i % len(ramp)]
        out[f"cScaleLabel{i}"] = label
    return out


def _palette(t: dict) -> dict:
    return {**_scale(t), "background": t["bg"], "primaryColor": t["bg2"], "primaryTextColor": t["text"], "primaryBorderColor": t["accent"],
            "secondaryColor": t["bg2"], "secondaryTextColor": t["text"], "secondaryBorderColor": t["accent2"],
            "tertiaryColor": t["bg"], "tertiaryTextColor": t["text"], "tertiaryBorderColor": t["muted"],
            "lineColor": t["accent2"], "textColor": t["text"], "mainBkg": t["bg2"], "nodeBorder": t["accent"],
            "clusterBkg": t["bg"], "clusterBorder": t["muted"], "titleColor": t["text"], "edgeLabelBackground": t["bg"],
            "actorBkg": t["bg2"], "actorBorder": t["accent"], "actorTextColor": t["text"], "signalColor": t["text"],
            "signalTextColor": t["text"], "noteBkgColor": t["bg2"], "noteTextColor": t["text"], "noteBorderColor": t["accent2"],
            "pie1": t["accent"], "pie2": t["accent2"], "pie3": t["muted"], "pie4": t["bg2"],
            "pieTitleTextColor": t["text"], "pieLegendTextColor": t["text"], "pieStrokeColor": t["bg"],
            "fontFamily": f"{t['body']}, Avenir Next, Helvetica Neue, sans-serif", "fontSize": "17px",
            "darkMode": bool(t["dark"])}


def render_svg(code: str, t: dict) -> dict:
    """Mermaid -> {svg, w, h} or {error}, in a headless page."""
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>body{{margin:0;background:{t['bg']}}}</style>
<script src="{MERMAID.as_uri()}"></script></head><body><div id="d"></div><script>
mermaid.initialize({{startOnLoad: false, securityLevel: "strict", theme: "base", themeVariables: {json.dumps(_palette(t))},
  flowchart: {{htmlLabels: false, curve: "basis", padding: 18}}, sequence: {{useMaxWidth: false}}, gantt: {{useMaxWidth: false}}}});
(async () => {{
  try {{ const {{svg}} = await mermaid.render("g", {json.dumps(code)});
    document.getElementById("d").innerHTML = svg; const r = document.querySelector("#d svg").getBoundingClientRect();
    window.__out = {{svg, w: r.width, h: r.height}};
  }} catch (e) {{ window.__out = {{error: String((e && e.message) || e).slice(0, 400)}}; }}
}})();
</script></body></html>"""
    f = Path(tempfile.mkdtemp(prefix="jarvis-mmd-")) / "r.html"
    f.write_text(html, encoding="utf-8")
    out = S.page_eval(f, "window.__out", "window.__out", timeout=25)
    return out or {"error": "the renderer didn't answer"}


def poster_html(svg: str, title: str, t: dict, w: float, h: float) -> tuple[str, float, float]:
    """The diagram on a themed sheet with a title and a soft glow."""
    W, H = max(w, 600) + 160, h + 230
    svg = re.sub(r'(<svg[^>]*?)\s(width|height)="[^"]*"', r"\1", svg, count=2)
    svg = re.sub(r'max-width:\s*[\d.]+px;?', "", svg, count=1)
    page = f"""<!doctype html><html><head><meta charset="utf-8"><style>{S.font_css(t)}
@page{{size:{W}px {H}px;margin:0}} *{{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
html,body{{margin:0;width:{W}px;height:{H}px;overflow:hidden;background:{t['bg']}}}
body{{background:radial-gradient(80% 60% at 85% 0%,{t['bg2']},transparent 70%),radial-gradient(60% 50% at 0% 100%,color-mix(in srgb,{t['accent2']} 14%,transparent),transparent 70%),{t['bg']};
  font-family:'{t['body']}','Avenir Next',sans-serif;color:{t['text']}}}
.grid{{position:absolute;inset:0;background-image:linear-gradient({'rgba(255,255,255,.04)' if t['dark'] else 'rgba(0,0,0,.04)'} 1px,transparent 1px),
  linear-gradient(90deg,{'rgba(255,255,255,.04)' if t['dark'] else 'rgba(0,0,0,.04)'} 1px,transparent 1px);background-size:40px 40px}}
h1{{position:absolute;left:80px;top:46px;margin:0;font:800 38px '{t['display']}','Avenir Next',sans-serif;letter-spacing:-.01em}}
h1:before{{content:"";display:block;width:56px;height:4px;border-radius:4px;margin-bottom:16px;background:linear-gradient(90deg,{t['accent']},{t['accent2']})}}
.d{{position:absolute;left:80px;top:150px;width:{w}px;height:{h}px}} .d svg{{width:{w}px;height:{h}px}}
.d svg .node rect,.d svg .node polygon,.d svg .node circle,.d svg .node path,.d svg rect.actor,.d svg .mindmap-node{{filter:drop-shadow(0 0 8px color-mix(in srgb,{t['accent']} 45%,transparent))}}
</style></head><body><div class="grid"></div><h1>{S.esc(title)}</h1><div class="d">{svg}</div></body></html>"""
    return page, W, H


def pdf_to_png(pdf: Path, png: Path, w: float, h: float, scale: float = 2.0) -> None:
    if sys.platform != "darwin":
        from core import pdf as pages
        return pages.page_png(pdf, png, w * scale, h * scale)
    import Quartz
    from AppKit import NSBitmapImageRep, NSPNGFileType
    from Foundation import NSURL
    doc = Quartz.PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(pdf)))
    img = doc.pageAtIndex_(0).thumbnailOfSize_forBox_((w * scale, h * scale), Quartz.kPDFDisplayBoxMediaBox)
    rep = NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
    rep.representationUsingType_properties_(NSPNGFileType, None).writeToFile_atomically_(str(png), True)


def make(code: str, title: str, theme_name: str) -> dict:
    _n, t = S.theme(theme_name, "jarvis")
    r = render_svg(code, t)
    if r.get("error"):
        return r
    base = S.out_path("Diagrams", title, "png")
    stem = base.with_suffix("")
    vb = re.search(r'viewBox="[-\d.]+ [-\d.]+ ([\d.]+) ([\d.]+)"', r["svg"])   # the natural size
    w, h = (float(vb.group(1)), float(vb.group(2))) if vb else (float(r.get("w") or 800), float(r.get("h") or 600))
    k = min(1.0, 1800 / max(w, 1)) if w > 1800 else (1.4 if w < 700 else 1.0)          # readable, never huge
    page, W, H = poster_html(r["svg"], title, t, w * k, h * k)
    pdf = stem.with_suffix(".pdf")
    S.html_to_pdf(page, pdf, size_mm=(W * 0.264583, H * 0.264583), settle_ms=300)
    pdf_to_png(pdf, base, W, H)
    stem.with_suffix(".svg").write_text(r["svg"], encoding="utf-8")
    stem.with_suffix(".mmd").write_text(code + "\n", encoding="utf-8")
    return {"png": base, "pdf": pdf, "w": W, "h": H}


def run(parameters, player=None):
    p = parameters or {}
    what = str(p.get("what") or "").strip()
    if not what:
        return "What should the diagram show?"
    kind = str(p.get("type") or "auto").lower().replace(" ", "")
    kind = {"flow": "flowchart", "mind": "mindmap", "mind_map": "mindmap", "database": "er", "erd": "er",
            "sequence_diagram": "sequence"}.get(kind, kind)
    try:
        title, code = write_code(what, kind)
        title = str(p.get("title") or title)
        res, tries = make(code, title, p.get("theme")), 0
        while res.get("error") and tries < 2:                      # let the model fix its own syntax
            tries += 1
            _t, code = write_code(what, kind, res["error"], code)
            res = make(code, title, p.get("theme"))
        if res.get("error"):
            return f"I couldn't get that diagram to render: {res['error'][:140]}"
    except Exception as exc:
        return f"I couldn't make that diagram: {str(exc)[:160]}"
    S.open_file(res["png"])
    return f"Drew “{title}” -- saved as PNG, PDF, SVG and editable Mermaid in {S.pretty(res['png'].parent)}, and opened it."
