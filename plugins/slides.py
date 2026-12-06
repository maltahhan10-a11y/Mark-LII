"""Presentations, designed: "make me a pitch deck for my app", "a 10-slide
presentation on black holes for my physics class", "turn these notes into slides".

The model plans the deck as content + a layout per slide (title, section,
agenda, bullets, split, stats, quote, timeline, compare, chart, image, closing);
two renderers draw it:

  * HTML (plugins/web/deck.html): a self-contained, animated deck to present
    from -- living gradient background, staggered reveals, depth transitions,
    count-up numbers, drawn charts; arrows/space to move, F full screen, N notes.
  * PowerPoint (.pptx), designed to match, fully editable in Keynote/PowerPoint.
  * PDF, one slide a page, from the HTML.

Themes: nebula, aurora, sunset, carbon, jarvis (dark) · paper, mono (light).
Saved in ~/Documents/JARVIS/Presentations.
"""
import json
import re
from pathlib import Path

try:
    from plugins import _studio as S
except ImportError:
    import importlib.util as _u
    _s = _u.spec_from_file_location("plugins._studio", Path(__file__).with_name("_studio.py"))
    S = _u.module_from_spec(_s); _s.loader.exec_module(S)

TEMPLATE = Path(__file__).resolve().parent / "web" / "deck.html"
LAYOUTS = ("title", "section", "agenda", "bullets", "split", "stats", "quote", "timeline", "compare", "chart", "image", "closing")
ICONS = ("rocket", "chart", "bulb", "shield", "globe", "users", "code", "heart", "leaf", "bolt", "target", "star", "book",
         "cpu", "cloud", "flag", "gear", "trophy", "money", "atom")

PLUGIN = {
    "name": "make_presentation",
    "description": (
        "Design a PRESENTATION / slide deck / pitch deck with striking visuals: an animated HTML deck to present "
        "from plus an editable PowerPoint (and PDF). topic = what it's about; content = the user's notes to turn "
        "into slides (optional); slides = how many (default 8-10); theme = nebula | aurora | sunset | carbon | "
        "jarvis | paper | mono; images = true to generate pictures for a few slides (uses image quota). Use this, "
        "not create_document, for any presentation."),
    "parameters": {"type": "OBJECT", "properties": {
        "topic": {"type": "STRING", "description": "what the deck is about, audience, purpose"},
        "content": {"type": "STRING", "description": "notes / text to build it from (optional)"},
        "slides": {"type": "INTEGER", "description": "number of slides (optional)"},
        "theme": {"type": "STRING", "description": "nebula | aurora | sunset | carbon | jarvis | paper | mono"},
        "formats": {"type": "STRING", "description": "html,pptx (default) | pdf | all"},
        "images": {"type": "BOOLEAN", "description": "generate images for a few slides"},
        "author": {"type": "STRING", "description": "name for the title slide (optional)"},
    }},
}


def plan(topic: str, content: str, n: int, theme_hint: str = "") -> dict:
    prompt = f"""Design a {n}-slide presentation. Return JSON only:
{{"title": "...", "theme": "nebula|aurora|sunset|carbon|jarvis|paper|mono", "slides": [ ... ]}}
Each slide: {{"layout": one of {list(LAYOUTS)}, "title": "...", "kicker": "2-4 word eyebrow", "notes": "what to say (2-3 sentences)", ...}}
Per layout add: title/closing/section: "subtitle"; agenda/bullets: "bullets" (3-5, max 12 words each);
split: "text" (1-2 sentences) and/or "bullets", "icon" one of {list(ICONS)}, optional "image_prompt";
stats: "stats" [{{"value": "87%", "label": "..."}}] (2-4, real or clearly-sourced figures);
quote: "quote", "by"; timeline: "steps" [{{"when": "...", "what": "..."}}] (3-5);
compare: "columns" [{{"title": "...", "items": ["..."]}}] (2-3); chart: "chart" {{"type": "bar|line|donut", "labels": [...], "values": [numbers], "unit": "%"}};
image: "text", "image_prompt". Wrap ONE key phrase per title in **double asterisks** to highlight it.
Rules: open with "title", end with "closing"; vary layouts (never the same layout 3 times in a row); one idea per slide;
punchy, specific, true content (no lorem, no placeholders). Pick the theme that suits the topic{(' -- the user wants ' + theme_hint) if theme_hint else ''}.
Topic: {topic}
""" + (f"Build it from these notes:\n{content[:12000]}\n" if content else "")
    deck = S.llm_json(prompt, "text", max_tokens=20000)
    slides = [s for s in deck.get("slides") or [] if isinstance(s, dict)]
    if not slides:
        raise ValueError("the model returned no slides")
    for s in slides:
        if s.get("layout") not in LAYOUTS:
            s["layout"] = "bullets"
        if s.get("icon") not in ICONS:
            s["icon"] = "star"
    deck["slides"] = slides
    return deck


def add_images(deck: dict, folder: Path, limit: int = 3) -> int:
    """Generate pictures for the slides that asked for one (split / image)."""
    import base64
    from core import models
    made = 0
    for i, s in enumerate(deck["slides"]):
        if made >= limit or not s.get("image_prompt") or s["layout"] not in ("split", "image"):
            continue
        try:
            r = models.call("image", f"{s['image_prompt']}. Cinematic, high detail, no text, 16:9.",
                            config_overrides={"response_modalities": ["IMAGE", "TEXT"]})
            for cand in getattr(r, "candidates", None) or []:
                for part in getattr(getattr(cand, "content", None), "parts", None) or []:
                    data = getattr(getattr(part, "inline_data", None), "data", None)
                    if data:
                        img = folder / f"slide{i + 1}.png"
                        img.write_bytes(base64.b64decode(data) if isinstance(data, str) else data)
                        s["image"] = img.name
                        made += 1
                        raise StopIteration
        except StopIteration:
            continue
        except Exception as exc:
            print(f"[slides] image for slide {i + 1}: {exc}")
            break                                         # quota or outage: stop asking
    return made


# ── HTML ───────────────────────────────────────────────────────────────────
def to_html(deck: dict, theme_name: str) -> str:
    _n, t = S.theme(theme_name or deck.get("theme"), "nebula")
    edge = "rgba(255,255,255,.12)" if t["dark"] else "rgba(0,0,0,.1)"
    line = "rgba(255,255,255,.05)" if t["dark"] else "rgba(0,0,0,.05)"
    vars_ = (f"--bg:{t['bg']};--bg2:{t['bg2']};--panel:{t['panel']};--edge:{edge};--line:{line};--text:{t['text']};"
             f"--muted:{t['muted']};--a:{t['accent']};--b:{t['accent2']};--display:'{t['display']}';--body:'{t['body']}';"
             f"--blend:{'screen' if t['dark'] else 'multiply'}")
    data = json.dumps(deck, ensure_ascii=False).replace("</", "<\\/")
    return (TEMPLATE.read_text(encoding="utf-8").replace("/*TITLE*/", S.esc(re.sub(r"\*", "", deck.get("title", "Deck"))))
            .replace("/*FONTS*/", S.font_css(t)).replace("/*VARS*/", vars_).replace("/*DECK_JSON*/", data))


# ── PowerPoint ─────────────────────────────────────────────────────────────
def to_pptx(deck: dict, theme_name: str, path: Path, img_dir: Path | None = None) -> None:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Emu, Pt
    _n, t = S.theme(theme_name or deck.get("theme"), "nebula")
    C = lambda h: RGBColor.from_string(h.lstrip("#")[:6].upper())
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)          # 16:9
    W, H = prs.slide_width, prs.slide_height
    IN = 914400
    plain = lambda s: re.sub(r"\*\*(.+?)\*\*", r"\1", str(s or ""))

    def text(sl, x, y, w, h, s, size, color, bold=False, font=None, align=None):
        tb = sl.shapes.add_textbox(Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
        tf = tb.text_frame; tf.word_wrap = True
        parts = re.split(r"(\*\*.+?\*\*)", str(s or ""))
        p = tf.paragraphs[0]
        if align is not None:
            p.alignment = align
        for part in parts:
            if not part:
                continue
            r = p.add_run(); r.text = part.strip("*") if part.startswith("**") else part
            r.font.size, r.font.bold, r.font.name = Pt(size), bold or part.startswith("**"), font or t["body"]
            r.font.color.rgb = C(t["accent"]) if part.startswith("**") else C(color)
        return tb

    def card(sl, x, y, w, h):
        sh = sl.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
        sh.adjustments[0] = .08
        sh.fill.solid(); sh.fill.fore_color.rgb = C(t["bg2"]); sh.line.color.rgb = C(t["accent"]); sh.line.width = Pt(.75)
        sh.shadow.inherit = False
        return sh

    for i, s in enumerate(deck["slides"]):
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        bg = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, W, H)          # the gradient ground
        bg.line.fill.background(); bg.fill.gradient(); bg.fill.gradient_angle = 135
        stops = bg.fill.gradient_stops; stops[0].color.rgb = C(t["bg2"]); stops[1].color.rgb = C(t["bg"])
        glow = sl.shapes.add_shape(MSO_SHAPE.OVAL, Emu(int(W * .62)), Emu(int(-H * .3)), Emu(int(W * .55)), Emu(int(W * .55)))
        glow.fill.background(); glow.line.color.rgb = C(t["accent"]); glow.line.width = Pt(1.25)
        ring = sl.shapes.add_shape(MSO_SHAPE.OVAL, Emu(int(W * .7)), Emu(int(-H * .12)), Emu(int(W * .38)), Emu(int(W * .38)))
        ring.fill.background(); ring.line.color.rgb = C(t["accent2"]); ring.line.width = Pt(.5); ring.line.dash_style = 4
        L, mx = s["layout"], IN * .9
        if s.get("kicker"):
            text(sl, mx, IN * .75, W * .7, IN * .4, str(s["kicker"]).upper(), 12, t["accent"], True)
        if L in ("title", "closing", "section"):
            text(sl, mx, H * .3, W * .78, H * .35, s.get("title") or ("Thank you" if L == "closing" else ""), 54 if L != "section" else 46,
                 t["text"], True, t["display"])
            if s.get("subtitle"):
                text(sl, mx, H * .64, W * .7, H * .2, plain(s["subtitle"]), 20, t["muted"])
            if L == "section":
                text(sl, W * .72, H * .52, W * .25, H * .45, str(s.get("number") or i).zfill(2), 140, t["accent"], True, t["display"])
        else:
            text(sl, mx, IN * 1.1, W * .85, IN * 1.2, s.get("title"), 34, t["text"], True, t["display"])
            top, area_w = IN * 2.4, W - 2 * mx
            if L in ("bullets", "agenda") or (L == "split" and s.get("bullets")):
                bw = area_w * (.58 if L == "split" else 1)
                for k, b in enumerate((s.get("bullets") or [])[:6]):
                    dot = sl.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Emu(int(mx)), Emu(int(top + k * IN * .72)), Emu(int(IN * .38)), Emu(int(IN * .38)))
                    dot.fill.solid(); dot.fill.fore_color.rgb = C(t["accent"]); dot.line.fill.background()
                    dot.text_frame.text = str(k + 1); dot.text_frame.paragraphs[0].runs[0].font.size = Pt(12)
                    dot.text_frame.paragraphs[0].runs[0].font.color.rgb = C(t["bg"])
                    text(sl, mx + IN * .6, top + k * IN * .72 - IN * .05, bw - IN * .6, IN * .6, b, 18, t["text"])
            if L == "split":
                if s.get("text") and not s.get("bullets"):
                    text(sl, mx, top, area_w * .55, H * .4, plain(s["text"]), 20, t["muted"])
                vx = mx + area_w * .62
                card(sl, vx, top - IN * .2, area_w * .38, area_w * .38 * .75)
                img = (img_dir / s["image"]) if img_dir and s.get("image") else None
                if img and img.exists():
                    sl.shapes.add_picture(str(img), Emu(int(vx)), Emu(int(top - IN * .2)), Emu(int(area_w * .38)))
            elif L == "stats":
                st = (s.get("stats") or [])[:4]
                cw = (area_w - IN * .3 * (len(st) - 1)) / max(1, len(st))
                for k, x in enumerate(st):
                    card(sl, mx + k * (cw + IN * .3), top, cw, H * .42)
                    text(sl, mx + k * (cw + IN * .3) + IN * .3, top + IN * .35, cw - IN * .5, IN * 1.2, x.get("value"), 46, t["accent"], True, t["display"])
                    text(sl, mx + k * (cw + IN * .3) + IN * .3, top + IN * 1.55, cw - IN * .5, IN * 1, plain(x.get("label")), 15, t["muted"])
            elif L == "quote":
                text(sl, mx, top, area_w * .85, H * .4, "“" + plain(s.get("quote") or s.get("title")) + "”", 32, t["text"], True, t["display"])
                if s.get("by"):
                    text(sl, mx, top + H * .42, area_w, IN * .5, "— " + str(s["by"]), 16, t["accent"], True)
            elif L == "timeline":
                steps = (s.get("steps") or [])[:5]
                line = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(int(mx)), Emu(int(top + IN * .3)), Emu(int(area_w)), Emu(int(IN * .05)))
                line.fill.solid(); line.fill.fore_color.rgb = C(t["accent"]); line.line.fill.background()
                cw = area_w / max(1, len(steps))
                for k, x in enumerate(steps):
                    o = sl.shapes.add_shape(MSO_SHAPE.OVAL, Emu(int(mx + k * cw)), Emu(int(top + IN * .17)), Emu(int(IN * .3)), Emu(int(IN * .3)))
                    o.fill.solid(); o.fill.fore_color.rgb = C(t["bg"]); o.line.color.rgb = C(t["accent"]); o.line.width = Pt(3)
                    text(sl, mx + k * cw, top + IN * .7, cw - IN * .2, IN * .5, x.get("when"), 18, t["accent"], True, t["display"])
                    text(sl, mx + k * cw, top + IN * 1.2, cw - IN * .2, IN * 1.6, plain(x.get("what")), 14, t["muted"])
            elif L == "compare":
                cols = (s.get("columns") or [])[:3]
                cw = (area_w - IN * .3 * (len(cols) - 1)) / max(1, len(cols))
                for k, c in enumerate(cols):
                    x0 = mx + k * (cw + IN * .3)
                    card(sl, x0, top, cw, H * .5)
                    text(sl, x0 + IN * .3, top + IN * .25, cw - IN * .5, IN * .6, plain(c.get("title")), 22, t["accent"], True, t["display"])
                    text(sl, x0 + IN * .3, top + IN * .95, cw - IN * .5, H * .36, "\n".join("•  " + plain(it) for it in c.get("items") or []), 14, t["text"])
            elif L == "chart":
                ch = s.get("chart") or {}
                cd = CategoryChartData(); cd.categories = [str(x) for x in ch.get("labels") or []]
                try:
                    cd.add_series("", [float(v) for v in ch.get("values") or []])
                    kind = {"line": XL_CHART_TYPE.LINE_MARKERS, "donut": XL_CHART_TYPE.DOUGHNUT}.get(ch.get("type"), XL_CHART_TYPE.COLUMN_CLUSTERED)
                    gf = sl.shapes.add_chart(kind, Emu(int(mx)), Emu(int(top)), Emu(int(area_w)), Emu(int(H * .55)), cd)
                    c = gf.chart; c.has_legend = ch.get("type") == "donut"
                    c.font.size = Pt(12); c.font.color.rgb = C(t["muted"])
                    if ch.get("type") == "donut":
                        for k, pt in enumerate(c.plots[0].series[0].points):
                            pt.format.fill.solid(); pt.format.fill.fore_color.rgb = C([t["accent"], t["accent2"], t["muted"], t["bg2"]][k % 4])
                    else:
                        ser = c.plots[0].series[0]
                        if ch.get("type") == "line":
                            ser.format.line.color.rgb = C(t["accent"]); ser.format.line.width = Pt(3.5)
                        else:
                            ser.format.fill.solid(); ser.format.fill.fore_color.rgb = C(t["accent"])
                except (ValueError, TypeError):
                    pass
            elif L == "image":
                img = (img_dir / s["image"]) if img_dir and s.get("image") else None
                if img and img.exists():
                    pic = sl.shapes.add_picture(str(img), 0, 0, W)
                    sl.shapes._spTree.remove(pic._element); sl.shapes._spTree.insert(3, pic._element)   # behind the text
                if s.get("text"):
                    text(sl, mx, top, area_w * .5, H * .4, plain(s["text"]), 20, t["text"])
        text(sl, W - IN * 1.4, H - IN * .55, IN * 1, IN * .35, f"{i + 1:02d}", 10, t["muted"], True)
        if s.get("notes"):
            sl.notes_slide.notes_text_frame.text = str(s["notes"])
    prs.save(str(path))


def build(deck: dict, theme_name: str, formats: set[str], images: bool = False) -> dict:
    title = re.sub(r"\*", "", deck.get("title") or "Presentation")
    folder = S.out_path("Presentations", title, "deck").with_suffix("")   # one folder per deck
    folder.mkdir(parents=True, exist_ok=True)
    out, name = {}, S.safe_name(title)
    if images:
        out["images"] = add_images(deck, folder)
    theme_name = S.theme(theme_name or deck.get("theme"), "nebula")[0]
    html = to_html(deck, theme_name)
    if "html" in formats or "pdf" in formats:
        (folder / f"{name}.html").write_text(html, encoding="utf-8")
        out["html"] = folder / f"{name}.html"
    if "pptx" in formats:
        to_pptx(deck, theme_name, folder / f"{name}.pptx", folder)
        out["pptx"] = folder / f"{name}.pptx"
    if "pdf" in formats:
        S.html_to_pdf(html, folder / f"{name}.pdf",
                      size_mm=(508, 285.75), settle_ms=900)
        out["pdf"] = folder / f"{name}.pdf"
    out["folder"], out["theme"], out["slides"] = folder, theme_name, len(deck["slides"])
    return out


def run(parameters, player=None):
    p = parameters or {}
    topic, content = str(p.get("topic") or "").strip(), str(p.get("content") or "").strip()
    if not topic and not content:
        return "What's the presentation about?"
    fm = str(p.get("formats") or "html,pptx").lower()
    formats = {"html", "pptx", "pdf"} if "all" in fm else {f for f in ("html", "pptx", "pdf") if f in fm} or {"html", "pptx"}
    n = max(3, min(25, int(p.get("slides") or 9)))
    try:
        deck = plan(topic or content[:200], content, n, str(p.get("theme") or ""))
        if p.get("author"):
            deck["author"] = str(p["author"])
        res = build(deck, str(p.get("theme") or ""), formats, bool(p.get("images")))
    except Exception as exc:
        return f"I couldn't build that deck: {str(exc)[:160]}"
    S.open_file(res.get("html") or res.get("pptx") or res.get("pdf"))
    made = ", ".join(k.upper() for k in ("html", "pptx", "pdf") if k in res)
    return (f"Designed “{re.sub(r'[*]', '', deck.get('title', ''))}” -- {res['slides']} slides, {res['theme']} theme ({made}) "
            f"in {S.pretty(res['folder'])}. The HTML deck is open: arrow keys to move, F for full screen, N for notes"
            + (f"; {res['images']} slides have generated images." if res.get("images") else "."))
