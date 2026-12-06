"""Doc studio: any document, designed, in any format.

"Make me a CV as a PDF", "write a cover letter for the Google internship in
Word", "an invoice for 3 hours of tutoring", "a newsletter about the science
fair", "a lab report on titration from these notes".

The model writes the document once as structured blocks (headings, text,
lists, tables, callouts, stats, columns, quotes, code, signatures); each
format is then rendered from those same blocks -- so a PDF and a .docx of
one document match. PDF goes through Chromium's printer, so it looks exactly
like the designed HTML.

Formats: pdf, docx, html, odt, md, txt.  Saved in ~/Documents/JARVIS/Documents.
"""
import re
from datetime import date
from pathlib import Path

try:
    from plugins import _studio as S
except ImportError:                                    # loaded by file path (tests)
    import importlib.util as _u
    _s = _u.spec_from_file_location("plugins._studio", Path(__file__).with_name("_studio.py"))
    S = _u.module_from_spec(_s); _s.loader.exec_module(S)

KINDS = ("report", "essay", "letter", "cover_letter", "resume", "invoice", "newsletter", "flyer", "minutes",
         "lab_report", "proposal", "notes", "ebook", "document")
FORMATS = ("pdf", "docx", "html", "odt", "md", "txt")
COVER = {"report", "proposal", "lab_report", "ebook"}

PLUGIN = {
    "name": "doc_studio",
    "description": (
        "Create a DESIGNED document in any format (pdf, docx, html, odt, md, txt): report, essay, letter, "
        "cover_letter, resume (CV), invoice, newsletter, flyer, minutes, lab_report, proposal, notes, ebook. "
        "brief = what it's about / who it's for; content = the user's own text to lay out (optional). "
        "theme: paper (formal), mono (clean), carbon/nebula/aurora/sunset/jarvis (bold, dark). Prefer this over "
        "create_document whenever they want a PDF or want it to look professionally designed. NOT for slide decks "
        "(make_presentation) or diagrams (make_diagram)."),
    "parameters": {"type": "OBJECT", "properties": {
        "kind": {"type": "STRING", "description": " | ".join(KINDS)},
        "format": {"type": "STRING", "description": "pdf (default) | docx | html | odt | md | txt"},
        "brief": {"type": "STRING", "description": "what to write, for whom, any details (names, dates, prices)"},
        "content": {"type": "STRING", "description": "the user's own text to use (optional)"},
        "title": {"type": "STRING", "description": "title (optional)"},
        "theme": {"type": "STRING", "description": "paper | mono | carbon | nebula | aurora | sunset | jarvis"},
        "pages": {"type": "INTEGER", "description": "rough length in pages (optional)"},
    }},
}

SCHEMA = """{"title": "...", "subtitle": "...", "author": "...", "blocks": [ ... ]}
Blocks (use what the document needs):
 {"t":"h1"|"h2"|"h3","text":"..."}   {"t":"p","text":"... **bold** *italic* ..."}
 {"t":"bullets","items":["..."]}     {"t":"numbered","items":["..."]}
 {"t":"table","head":["..."],"rows":[["..."]]}      {"t":"kv","items":[["Label","Value"]]}
 {"t":"callout","title":"...","text":"...","tone":"info|warn|success"}
 {"t":"stats","items":[{"value":"42%","label":"..."}]}     {"t":"quote","text":"...","by":"..."}
 {"t":"columns","cols":[{"title":"...","text":"...","items":["..."]}]}
 {"t":"code","lang":"python","text":"..."}   {"t":"divider"}   {"t":"pagebreak"}
 {"t":"signature","name":"...","role":"..."}"""

GUIDE = {
    "resume": "A one-page CV: name as title, a one-line headline as subtitle; kv for contact; h2 sections (Profile, "
              "Experience, Education, Skills, Projects); bullets with strong verbs and numbers.",
    "invoice": "Title 'Invoice', kv for invoice no / dates / from / bill to; a table of items (Item, Qty, Rate, "
               "Amount) with correct maths; a kv of Subtotal / Tax / Total; payment terms in a callout.",
    "letter": "A letter: kv for sender/date/recipient at the top, salutation, 3-5 paragraphs, closing and signature.",
    "cover_letter": "A one-page cover letter tailored to the role: hook, 2-3 paragraphs of evidence, a close, signature.",
    "newsletter": "A newsletter: a lead story, then columns of shorter items, a stats strip, dates in a table.",
    "flyer": "A one-page flyer: a huge h1, a punchy subtitle, stats or kv for when/where, 3-5 bullets, a call to action callout.",
    "minutes": "Meeting minutes: kv (date, attendees, chair), h2 per agenda item, decisions in callouts, an actions table (Action, Owner, Due).",
    "lab_report": "A lab report: Aim, Hypothesis, Materials, Method (numbered), Results (table), Analysis, Conclusion, Evaluation.",
    "essay": "An essay: introduction with a thesis, body paragraphs with evidence, conclusion; h2 for sections only if long.",
}


def plan(kind: str, brief: str, content: str, title: str, pages: int | None) -> dict:
    length = f"about {pages} page(s)" if pages else "the natural length for this kind of document"
    prompt = (f"Write a {kind.replace('_', ' ')} as JSON in this exact shape:\n{SCHEMA}\n\n"
              f"{GUIDE.get(kind, 'Use clear headings, short paragraphs, and tables/lists where they help.')}\n"
              f"Length: {length}. Today is {date.today():%d %B %Y}. Real, specific content -- no lorem ipsum, no "
              "placeholders like [Your Name] unless the detail is genuinely unknown.\n"
              + (f"Title: {title}\n" if title else "") + f"Brief: {brief}\n"
              + (f"Use this content (keep its facts and wording where sensible):\n{content[:12000]}\n" if content else ""))
    doc = S.llm_json(prompt, "text", max_tokens=24000)
    if not isinstance(doc, dict) or not doc.get("blocks"):
        raise ValueError("the model returned no document")
    return doc


# ── inline **bold** / *italic* ─────────────────────────────────────────────
_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*)")


def inline_html(s) -> str:
    out = []
    for part in _INLINE.split(str(s or "")):
        if part.startswith("**") and part.endswith("**"):
            out.append(f"<strong>{S.esc(part[2:-2])}</strong>")
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append(f"<em>{S.esc(part[1:-1])}</em>")
        else:
            out.append(S.esc(part))
    return "".join(out)


def plain(s) -> str:
    return re.sub(r"\*\*?([^*]+)\*\*?", r"\1", str(s or ""))


# ── HTML (and from it, PDF) ────────────────────────────────────────────────
def block_html(b: dict) -> str:
    t = b.get("t")
    if t in ("h1", "h2", "h3"):
        return f"<{t}>{inline_html(b.get('text'))}</{t}>"
    if t == "p":
        return f"<p>{inline_html(b.get('text'))}</p>"
    if t in ("bullets", "numbered"):
        tag = "ul" if t == "bullets" else "ol"
        return f"<{tag}>" + "".join(f"<li>{inline_html(i)}</li>" for i in b.get("items") or []) + f"</{tag}>"
    if t == "table":
        head = "".join(f"<th>{inline_html(h)}</th>" for h in b.get("head") or [])
        rows = "".join("<tr>" + "".join(f"<td>{inline_html(c)}</td>" for c in r) + "</tr>" for r in b.get("rows") or [])
        return f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"
    if t == "kv":
        return "<dl class='kv'>" + "".join(
            f"<div><dt>{inline_html(it[0] if it else '')}</dt><dd>{inline_html(it[1] if len(it) > 1 else '')}</dd></div>"
            for it in b.get("items") or []) + "</dl>"
    if t == "callout":
        return (f"<aside class='callout {S.esc(b.get('tone') or 'info')}'>" + (f"<b>{inline_html(b.get('title'))}</b>" if b.get("title") else "")
                + f"<p>{inline_html(b.get('text'))}</p></aside>")
    if t == "stats":
        return "<div class='stats'>" + "".join(f"<div><span>{S.esc(i.get('value'))}</span><small>{inline_html(i.get('label'))}</small></div>"
                                               for i in b.get("items") or []) + "</div>"
    if t == "quote":
        return f"<blockquote><p>{inline_html(b.get('text'))}</p>" + (f"<cite>{S.esc(b.get('by'))}</cite>" if b.get("by") else "") + "</blockquote>"
    if t == "columns":
        cols = []
        for c in b.get("cols") or []:
            inner = (f"<h3>{inline_html(c.get('title'))}</h3>" if c.get("title") else "") + (f"<p>{inline_html(c.get('text'))}</p>" if c.get("text") else "")
            inner += ("<ul>" + "".join(f"<li>{inline_html(i)}</li>" for i in c.get("items") or []) + "</ul>") if c.get("items") else ""
            cols.append(f"<div>{inner}</div>")
        return f"<div class='cols' style='--n:{max(1, len(cols))}'>" + "".join(cols) + "</div>"
    if t == "code":
        return f"<pre><code>{S.esc(b.get('text'))}</code></pre>"
    if t == "divider":
        return "<hr>"
    if t == "pagebreak":
        return "<div class='pb'></div>"
    if t == "signature":
        return f"<div class='sig'><i></i><b>{S.esc(b.get('name'))}</b><small>{S.esc(b.get('role'))}</small></div>"
    return f"<p>{inline_html(b.get('text', ''))}</p>" if b.get("text") else ""


def to_html(doc: dict, kind: str, theme_name: str) -> str:
    _n, t = S.theme(theme_name, "paper")
    title, sub = S.esc(doc.get("title")), inline_html(doc.get("subtitle"))
    cover = (f"<section class='cover'><div class='orb'></div><small>{S.esc(kind.replace('_', ' ').upper())}</small><h1>{title}</h1>"
             f"<p>{sub}</p><footer>{S.esc(doc.get('author') or '')}<br>{date.today():%d %B %Y}</footer></section>") if kind in COVER else ""
    head = "" if kind in COVER else f"<header class='mast'><h1>{title}</h1>" + (f"<p>{sub}</p>" if sub else "") + "</header>"
    body = "\n".join(block_html(b) for b in doc.get("blocks") or [] if isinstance(b, dict))
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title><style>
{S.font_css(t)}
@page{{size:A4;margin:15mm 0 16mm}} @page:first{{margin:0 0 16mm}}
:root{{--bg:{t['bg']};--bg2:{t['bg2']};--panel:{t['panel']};--text:{t['text']};--muted:{t['muted']};--a:{t['accent']};--b:{t['accent2']};
  --display:'{t['display']}',Georgia,serif;--body:'{t['body']}','Avenir Next','Helvetica Neue',sans-serif}}
*{{box-sizing:border-box;-webkit-print-color-adjust:exact;print-color-adjust:exact}}
html{{background:var(--bg)}}
body{{margin:0 auto;max-width:210mm;padding:20mm 19mm 0;background:var(--bg);color:var(--text);font:10.6pt/1.58 var(--body)}}
h1,h2,h3{{font-family:var(--display);line-height:1.15;margin:1.25em 0 .45em}}
h1{{font-size:24pt;letter-spacing:-.01em}} h2{{font-size:14.5pt;color:var(--a);padding-bottom:.25em;border-bottom:1.5px solid color-mix(in srgb,var(--a) 35%,transparent)}}
h3{{font-size:11.5pt;color:var(--b)}} p{{margin:.45em 0 .7em}} strong{{color:var(--a)}}
.mast{{margin:-20mm -19mm 8mm;padding:16mm 19mm 10mm;background:linear-gradient(120deg,var(--bg2),var(--bg));position:relative;overflow:hidden}}
.mast:after{{content:"";position:absolute;right:-40mm;top:-50mm;width:120mm;height:120mm;border-radius:50%;
  background:radial-gradient(circle,color-mix(in srgb,var(--a) 38%,transparent),transparent 68%)}}
.mast h1{{margin:0;font-size:26pt;position:relative;z-index:1}} .mast p{{margin:.3em 0 0;color:var(--muted);font-size:12pt;position:relative;z-index:1}}
.cover{{height:281mm;margin:-20mm -19mm 0;padding:40mm 22mm 24mm;display:flex;flex-direction:column;justify-content:flex-end;position:relative;overflow:hidden;
  background:radial-gradient(120% 80% at 85% 10%,color-mix(in srgb,var(--a) 35%,transparent),transparent 60%),
  radial-gradient(90% 70% at 0% 100%,color-mix(in srgb,var(--b) 30%,transparent),transparent 60%),var(--bg2);page-break-after:always}}
.cover .orb{{position:absolute;right:18mm;top:26mm;width:70mm;height:70mm;border-radius:50%;border:1.5px solid color-mix(in srgb,var(--a) 60%,transparent);
  box-shadow:0 0 0 9mm color-mix(in srgb,var(--a) 8%,transparent),0 0 0 18mm color-mix(in srgb,var(--a) 5%,transparent)}}
.cover small{{letter-spacing:.35em;color:var(--a);font-weight:700}} .cover h1{{font-size:38pt;margin:.2em 0 .25em}}
.cover p{{font-size:14pt;color:var(--muted);max-width:140mm}} .cover footer{{margin-top:18mm;color:var(--muted);font-size:10pt}}
ul,ol{{padding-left:1.25em;margin:.3em 0 .8em}} li{{margin:.22em 0}} li::marker{{color:var(--a)}}
table{{width:100%;border-collapse:collapse;margin:.6em 0 1em;font-size:9.6pt;break-inside:avoid}}
th{{text-align:left;background:color-mix(in srgb,var(--a) 16%,transparent);color:var(--text);padding:7px 9px;font-weight:700}}
td{{padding:6px 9px;border-bottom:1px solid color-mix(in srgb,var(--muted) 25%,transparent)}} tr:nth-child(even) td{{background:var(--panel)}}
.kv{{display:grid;grid-template-columns:repeat(auto-fill,minmax(52mm,1fr));gap:2mm 8mm;margin:.6em 0 1em}}
.kv div{{border-left:2px solid var(--a);padding-left:3mm}} .kv dt{{font-size:8pt;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}} .kv dd{{margin:0;font-weight:600}}
.callout{{margin:.8em 0;padding:4mm 5mm;border-radius:3mm;background:var(--panel);border-left:4px solid var(--a);break-inside:avoid}}
.callout.warn{{border-color:#f59e0b}} .callout.success{{border-color:#22c55e}} .callout b{{display:block;margin-bottom:.2em}} .callout p{{margin:0}}
.stats{{display:flex;gap:4mm;margin:.8em 0 1.1em}} .stats div{{flex:1;padding:4mm;border-radius:3mm;background:linear-gradient(150deg,color-mix(in srgb,var(--a) 18%,transparent),var(--panel))}}
.stats span{{display:block;font:700 22pt var(--display);color:var(--a)}} .stats small{{color:var(--muted)}}
blockquote{{margin:1em 0;padding:2mm 0 2mm 7mm;border-left:3px solid var(--b);font:italic 13pt/1.45 var(--display)}} blockquote cite{{display:block;font:normal 9pt var(--body);color:var(--muted);margin-top:.4em}}
.cols{{display:grid;grid-template-columns:repeat(var(--n),1fr);gap:7mm;margin:.6em 0}} .cols h3{{margin-top:.2em}}
pre{{background:var(--panel);padding:4mm;border-radius:2mm;font:8.8pt/1.5 'SF Mono',Menlo,monospace;white-space:pre-wrap;break-inside:avoid}}
hr{{border:0;height:1px;background:linear-gradient(90deg,var(--a),transparent);margin:1.4em 0}} .pb{{page-break-after:always}}
.sig{{margin-top:12mm}} .sig i{{display:block;width:55mm;border-top:1px solid var(--muted);margin-bottom:2mm}} .sig b{{display:block}} .sig small{{color:var(--muted)}}
body.kind-resume{{font-size:9.8pt}} body.kind-resume h2{{margin-top:.9em}} body.kind-flyer .mast{{padding:30mm 19mm 24mm}} body.kind-flyer .mast h1{{font-size:44pt}}
body.kind-essay{{line-height:1.85}} body.kind-letter .mast,body.kind-cover_letter .mast{{padding:11mm 19mm 7mm}}
</style></head><body class="kind-{S.esc(kind)}">{cover}{head}{body}</body></html>"""


# ── DOCX / ODT / MD / TXT ─────────────────────────────────────────────────
def to_docx(doc: dict, path: Path, theme_name: str) -> None:
    import docx
    from docx.enum.text import WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor
    _n, t = S.theme(theme_name, "paper")
    acc = t["accent"] if not t["dark"] else "#1e3a8a"             # dark themes print as ink on paper
    rgb = RGBColor.from_string(acc.lstrip("#").upper())
    d = docx.Document()
    st = d.styles["Normal"]; st.font.name = "Avenir Next"; st.font.size = Pt(10.5)
    for lvl in (1, 2, 3):
        h = d.styles[f"Heading {lvl}"]; h.font.color.rgb = rgb; h.font.name = "Avenir Next"

    def runs(par, text):
        for part in _INLINE.split(str(text or "")):
            if part.startswith("**") and part.endswith("**"):
                r = par.add_run(part[2:-2]); r.bold = True
            elif part.startswith("*") and part.endswith("*") and len(part) > 2:
                par.add_run(part[1:-1]).italic = True
            else:
                par.add_run(part)

    def shade(cell, hexcol):
        pr = cell._tc.get_or_add_tcPr(); sh = OxmlElement("w:shd")
        sh.set(qn("w:val"), "clear"); sh.set(qn("w:fill"), hexcol.lstrip("#")); pr.append(sh)
    d.add_heading(plain(doc.get("title")), 0)
    if doc.get("subtitle"):
        runs(d.add_paragraph(), doc["subtitle"])
    for b in doc.get("blocks") or []:
        t_ = b.get("t")
        if t_ in ("h1", "h2", "h3"):
            d.add_heading(plain(b.get("text")), int(t_[1]))
        elif t_ in ("bullets", "numbered"):
            for i in b.get("items") or []:
                runs(d.add_paragraph(style="List Bullet" if t_ == "bullets" else "List Number"), i)
        elif t_ in ("table", "kv"):
            head = b.get("head") or (["", ""] if t_ == "kv" else [])
            rows = b.get("rows") or b.get("items") or []
            cols = max([len(head)] + [len(r) for r in rows]) or 1
            tb = d.add_table(rows=0, cols=cols); tb.style = "Table Grid"
            if t_ == "table" and head:
                cells = tb.add_row().cells
                for i, h in enumerate(head):
                    cells[i].text = plain(h); cells[i].paragraphs[0].runs[0].bold = True; shade(cells[i], "E8EEF8")
            for r in rows:
                cells = tb.add_row().cells
                for i, c in enumerate(list(r)[:cols]):
                    cells[i].text = plain(c)
                if t_ == "kv":
                    cells[0].paragraphs[0].runs and setattr(cells[0].paragraphs[0].runs[0], "bold", True)
        elif t_ in ("callout", "quote"):
            tb = d.add_table(rows=1, cols=1); c = tb.rows[0].cells[0]; shade(c, "F3F1EC")
            p = c.paragraphs[0]
            if b.get("title"):
                p.add_run(plain(b["title"]) + "\n").bold = True
            runs(p, b.get("text")); p.italic = t_ == "quote"
            if b.get("by"):
                p.add_run(f"\n— {b['by']}")
        elif t_ == "stats":
            items = b.get("items") or []
            if items:
                tb = d.add_table(rows=2, cols=len(items))
                for i, it in enumerate(items):
                    r = tb.rows[0].cells[i].paragraphs[0].add_run(str(it.get("value"))); r.bold = True; r.font.size = Pt(20); r.font.color.rgb = rgb
                    tb.rows[1].cells[i].text = plain(it.get("label"))
        elif t_ == "columns":
            for c in b.get("cols") or []:
                if c.get("title"):
                    d.add_heading(plain(c["title"]), 3)
                if c.get("text"):
                    runs(d.add_paragraph(), c["text"])
                for i in c.get("items") or []:
                    runs(d.add_paragraph(style="List Bullet"), i)
        elif t_ == "code":
            r = d.add_paragraph().add_run(str(b.get("text") or "")); r.font.name = "Menlo"; r.font.size = Pt(9)
        elif t_ == "pagebreak":
            d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        elif t_ == "divider":
            d.add_paragraph("―" * 30)
        elif t_ == "signature":
            d.add_paragraph("\n\n______________________")
            d.add_paragraph(plain(b.get("name"))).runs[0].bold = True
            if b.get("role"):
                d.add_paragraph(plain(b["role"]))
        elif b.get("text"):
            runs(d.add_paragraph(), b["text"])
    d.save(str(path))


def to_markdown(doc: dict) -> str:
    out = [f"# {doc.get('title', '')}"] + ([f"*{plain(doc['subtitle'])}*"] if doc.get("subtitle") else [])
    for b in doc.get("blocks") or []:
        t = b.get("t")
        if t in ("h1", "h2", "h3"):
            out.append("#" * (int(t[1]) + 1) + " " + str(b.get("text")))
        elif t in ("bullets", "numbered"):
            out += [("- " if t == "bullets" else f"{i + 1}. ") + str(x) for i, x in enumerate(b.get("items") or [])]
        elif t == "table":
            h = b.get("head") or []
            out += ["| " + " | ".join(map(str, h)) + " |", "|" + "---|" * len(h)] + ["| " + " | ".join(map(str, r)) + " |" for r in b.get("rows") or []]
        elif t == "kv":
            out += [f"**{k}:** {v}" for k, v, *_ in [tuple(i) + ("",) for i in b.get("items") or []]]
        elif t in ("callout", "quote"):
            out.append("> " + (f"**{b['title']}** " if b.get("title") else "") + str(b.get("text")) + (f" — {b['by']}" if b.get("by") else ""))
        elif t == "stats":
            out.append(" · ".join(f"**{i.get('value')}** {i.get('label')}" for i in b.get("items") or []))
        elif t == "columns":
            for c in b.get("cols") or []:
                out += ([f"### {c['title']}"] if c.get("title") else []) + ([str(c["text"])] if c.get("text") else []) + [f"- {i}" for i in c.get("items") or []]
        elif t == "code":
            out.append(f"```{b.get('lang', '')}\n{b.get('text', '')}\n```")
        elif t in ("divider", "pagebreak"):
            out.append("---")
        elif t == "signature":
            out.append(f"\n{b.get('name', '')}  \n{b.get('role', '')}")
        elif b.get("text"):
            out.append(str(b["text"]))
        out.append("")
    return "\n".join(out).strip() + "\n"


def _odt(doc: dict, path: Path) -> None:
    from PyQt6.QtGui import QTextDocument, QTextDocumentWriter
    td = QTextDocument()
    td.setMarkdown(to_markdown(doc))
    w = QTextDocumentWriter(str(path), b"odf")
    if not w.write(td):
        raise RuntimeError("ODT writer failed")


def build(doc: dict, kind: str, fmt: str, theme_name: str) -> Path:
    title = plain(doc.get("title")) or kind.title()
    path = S.out_path("Documents", title, fmt)
    if fmt == "pdf":
        S.html_to_pdf(to_html(doc, kind, theme_name), path)
    elif fmt == "html":
        path.write_text(to_html(doc, kind, theme_name), encoding="utf-8")
    elif fmt == "docx":
        to_docx(doc, path, theme_name)
    elif fmt == "odt":
        _odt(doc, path)
    elif fmt == "md":
        path.write_text(to_markdown(doc), encoding="utf-8")
    else:
        path.write_text(re.sub(r"[*#>`|]+ ?", "", to_markdown(doc)), encoding="utf-8")
    return path


def run(parameters, player=None):
    p = parameters or {}
    kind = str(p.get("kind") or "document").lower().replace(" ", "_").replace("cv", "resume")
    kind = kind if kind in KINDS else "document"
    fmt = str(p.get("format") or "pdf").lower().lstrip(".")
    fmt = {"word": "docx", "doc": "docx", "markdown": "md", "text": "txt", "web": "html", "opendocument": "odt"}.get(fmt, fmt)
    if fmt not in FORMATS:
        return f"I can make {', '.join(FORMATS)} -- not {fmt}."
    brief, content = str(p.get("brief") or "").strip(), str(p.get("content") or "").strip()
    if not brief and not content:
        return "What should the document be about?"
    default_theme = {"resume": "mono", "flyer": "nebula", "newsletter": "aurora"}.get(kind, "paper")
    try:
        doc = plan(kind, brief, content, str(p.get("title") or ""), p.get("pages"))
        path = build(doc, kind, fmt, p.get("theme") or default_theme)
    except Exception as exc:
        return f"I couldn't make that document: {str(exc)[:160]}"
    S.open_file(path)
    return f"Made “{plain(doc.get('title'))}” ({kind.replace('_', ' ')}, {fmt.upper()}) -- saved at {S.pretty(path)} and opened it."

