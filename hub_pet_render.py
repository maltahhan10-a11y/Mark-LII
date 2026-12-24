"""Pet panel transcript: messages -> styled HTML for a QTextBrowser.

Qt's own Markdown import ignores most styling (code blocks came out in the body
font), so the small subset models actually write is converted here: paragraphs,
bullets, numbered lists, headers, fenced and inline code, bold, italic, links.
Pure functions, no widgets.
"""
from __future__ import annotations

import html
import re

STATE = {"running": ("Working", "PRI"), "done": ("Done", "GREEN"), "failed": ("Failed", "RED"), "refused": ("Refused", "ACC2")}
MONO = "JetBrains Mono,Cascadia Mono,Consolas,Menlo"


def _look() -> dict:
    """The transcript in the app's own colours, light or dark."""
    from theme import C
    return {"strong": C.WHITE, "code": C.WHITE, "link": C.PRI, "chip": C.PANEL2, "block": C.PANEL2}


def md_html(md: str, look: dict | None = None) -> str:
    """The Markdown a model writes (paragraphs, lists, headers, fenced code) as styled HTML.
    `look` replaces the theme's colours."""
    from core.text_clean import strip_emoji
    k = {**_look(), **(look or {})}

    def _inline(t: str) -> str:
        """`code`, **bold**, *italic*, [links](url) on already-escaped text."""
        t = re.sub(r"`([^`]+)`", rf"<code style='font-family:{MONO}; background:{k['chip']};"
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
                out.append(f"<pre style='font-family:{MONO}; font-size:9pt; background:" + k["block"] + ";"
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
        out.append(f"<pre style='font-family:{MONO}; background:" + k["block"] + "'>"
                   + html.escape("\n".join(code)) + "</pre>")
    flush()
    return "".join(out)


def transcript_html(msgs: list[dict], busy_tail: bool, elapsed: float) -> str:
    from theme import C
    out = []
    for m in msgs:
        r = m["role"]
        if r == "you":
            tag = " (do it)" if m.get("mode") == "do" else ""
            body = "<br>".join(html.escape(x) for x in m["text"].split("\n"))
            out.append(f"<table width='100%' cellpadding='8' style='margin:2px 0 9px 0'><tr><td style='background:{C.PRI_GHO}'>"
                       f"<span style='color:{C.TEXT_MED}'>You{tag}</span><br><span style='color:{C.WHITE}'>{body}</span></td></tr></table>")
        elif r == "jarvis" and m["text"]:
            out.append(md_html(m["text"]))
        elif r == "note":
            out.append(f"<p style='margin:0 0 5px 0; color:{C.TEXT_MED}'><i>{html.escape(m['text'])}</i></p>")
        elif r == "step":
            word, col = STATE.get(m.get("state"), ("", "TEXT_MED"))
            args = ", ".join(f"{k}={str(v)[:34]}" for k, v in list((m.get("args") or {}).items())[:3])
            res = (m.get("result") or "").strip().replace("\n", " ")
            line = (f"<span style='color:{getattr(C, col)}'>{word}</span>&nbsp; "
                    f"<span style='color:{C.WHITE}'>{html.escape((m.get('name') or '').replace('_', ' '))}</span>"
                    f" <span style='color:{C.TEXT_DIM}'>{html.escape(args)}</span>")
            if res and m.get("state") != "running":
                line += f"<br><span style='color:{C.TEXT_MED}'>{html.escape(res[:180])}</span>"
            out.append(f"<p style='margin:0 0 6px 0'>{line}</p>")
        elif r == "error":
            out.append(f"<p style='color:{C.RED}; margin:0 0 6px 0'><b>Couldn't finish.</b> {html.escape(m['text'])}</p>")
    if busy_tail:
        out.append(f"<p style='color:{C.TEXT_MED}'><i>Thinking{'.' * (1 + int(elapsed * 3) % 3)}</i></p>")
    return "".join(out)
