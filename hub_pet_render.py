"""Pet panel transcript: messages -> styled HTML for a QTextBrowser.

Qt's own Markdown import ignores most styling (code blocks came out in the body
font), so the small subset models actually write is converted here: paragraphs,
bullets, numbered lists, headers, fenced and inline code, bold, italic, links.
Pure functions, no widgets.
"""
from __future__ import annotations

import html
import re

STATE_MARK = {"running": ("◌", "#00d4ff"), "done": ("✓", "#3ddc97"), "failed": ("✕", "#ff5c7a"),
              "refused": ("⊘", "#ffb347")}
SCROLL = ("QScrollBar:vertical { background: transparent; width: 6px; margin: 2px; }"
           "QScrollBar::handle:vertical { background: rgba(0,212,255,0.35); border-radius: 3px; min-height: 24px; }"
           "QScrollBar::add-line, QScrollBar::sub-line { height: 0; }"
           "QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }")


DARK = {"strong": "#ffffff", "code": "#bff4ff", "link": "#5ae4ff", "chip": "rgba(255,255,255,0.08)", "block": "rgba(0,0,0,0.45)"}


def md_html(md: str, look: dict | None = None) -> str:
    """The Markdown a model writes (paragraphs, lists, headers, fenced code) as styled HTML.
    `look` replaces the colours, which are the pet panel's (always dark), for a page that follows the theme."""
    from core.text_clean import strip_emoji
    k = {**DARK, **(look or {})}

    def _inline(t: str) -> str:
        """`code`, **bold**, *italic*, [links](url) on already-escaped text."""
        t = re.sub(r"`([^`]+)`", rf"<code style='font-family:JetBrains Mono,Menlo; background:{k['chip']};"
                   rf" color:{k['code']};'>&nbsp;\1&nbsp;</code>", t)
        t = re.sub(r"\*\*(.+?)\*\*", rf"<b style='color:{k['strong']}'>\1</b>", t)
        t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", t)
        return re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", rf"<a style='color:{k['link']}' href='\2'>\1</a>", t)
    md = strip_emoji(md)
    out, para, lst, code = [], [], None, None
    def flush():
        nonlocal para, lst
        if para:
            out.append("<p style='margin:0 0 7px 0'>" + "<br>".join(_inline(x) for x in para) + "</p>")
            para = []
        if lst:
            tag, items = lst
            out.append(f"<{tag} style='margin:0 0 7px 0; -qt-list-indent:1'>"
                       + "".join(f"<li style='margin-bottom:3px'>{_inline(i)}</li>" for i in items) + f"</{tag}>")
            lst = None
    for raw in (md or "").replace("\r", "").split("\n"):
        if code is not None:
            if raw.strip().startswith("```"):
                out.append("<pre style='font-family:JetBrains Mono,Menlo; font-size:9pt; background:" + k["block"] + ";"
                           " color:" + k["code"] + "; margin:2px 0 8px 0; padding:8px'>" + html.escape("\n".join(code)) + "</pre>")
                code = None
            else:
                code.append(raw)
            continue
        line = raw.rstrip()
        if line.strip().startswith("```"):
            flush(); code = []
            continue
        esc = html.escape(line)
        m_b = re.match(r"^\s*[-*•]\s+(.*)", esc)
        m_n = re.match(r"^\s*\d+[.)]\s+(.*)", esc)
        m_h = re.match(r"^(#{1,4})\s+(.*)", esc)
        if not line.strip():
            flush()
        elif m_h:
            flush(); out.append(f"<p style='margin:4px 0 5px 0; color:{k['strong']}'><b>{_inline(m_h.group(2))}</b></p>")
        elif m_b or m_n:
            tag = "ul" if m_b else "ol"
            if para or (lst and lst[0] != tag):
                flush()
            lst = lst or (tag, [])
            lst[1].append((m_b or m_n).group(1))
        else:
            if lst:
                flush()
            para.append(esc)
    if code is not None:
        out.append("<pre style='font-family:JetBrains Mono,Menlo; background:" + k["block"] + "'>"
                   + html.escape("\n".join(code)) + "</pre>")
    flush()
    return "".join(out)




def transcript_html(msgs: list[dict], busy_tail: bool, elapsed: float) -> str:
    out = []
    for m in msgs:
        r = m["role"]
        if r == "you":
            tag = (" <span style='color:#ffb347'>DO</span>" if m.get("mode") == "do" else "")
            body = "<br>".join(html.escape(x) for x in m["text"].split("\n"))
            out.append("<table width='100%' cellpadding='7' style='margin:2px 0 9px 0'><tr><td style='"
                       "background:rgba(0,212,255,0.10); border-left:2px solid #00d4ff'>"
                       f"<span style='color:#00d4ff; font-size:8pt'>YOU{tag}</span><br>"
                       f"<span style='color:#ffffff'>{body}</span></td></tr></table>")
        elif r == "jarvis" and m["text"]:
            out.append(md_html(m["text"]))
        elif r == "note":
            out.append(f"<p style='margin:0 0 5px 0; color:#7fb8c8'><i>{html.escape(m['text'])}</i></p>")
        elif r == "step":
            mark, col = STATE_MARK.get(m.get("state"), ("·", "#7fb8c8"))
            args = ", ".join(f"{k}={str(v)[:34]}" for k, v in list((m.get("args") or {}).items())[:3])
            res = (m.get("result") or "").strip().replace("\n", " ")
            line = (f"<span style='color:{col}'>{mark}</span>&nbsp; <span style='font-family:JetBrains Mono,Menlo;"
                    f" color:#bff4ff'>{html.escape(m.get('name') or '')}</span>"
                    f" <span style='color:#5ab8cc'>{html.escape(args)}</span>")
            if res and m.get("state") != "running":
                line += f"<br><span style='color:#7fa9b5'>&nbsp;&nbsp;&nbsp;&nbsp;→ {html.escape(res[:180])}</span>"
            out.append(f"<p style='margin:0 0 5px 0; font-size:9pt'>{line}</p>")
        elif r == "error":
            out.append(f"<p style='color:#ff5c7a; margin:0 0 6px 0'><b>Couldn't finish.</b> "
                       f"{html.escape(m['text'])}</p>")
    if busy_tail:
        dots = "." * (1 + int((elapsed) * 3) % 3)
        out.append(f"<p style='color:#00d4ff'><i>thinking{dots}</i></p>")
    return "".join(out)
