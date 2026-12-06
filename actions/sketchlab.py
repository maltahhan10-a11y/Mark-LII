"""Sketchlab from the voice side: solve, explain, check, draw -- and see the page.

Where JARVIS looks:
    page    the Sketchlab page itself, rendered by the page (ink, highlights,
            pasted/imported images, text) plus the exact typed text
    screen  the screen without JARVIS's own windows (the hub is excluded,
            which is why the page needs its own source)
    none    "draw me a graph of sin x" -- nothing to look at, just draw

`auto` picks: "screen" if the request says so, the page if it has content
and the user is on it (or talks about the page/board/drawing), else screen.

The model answers in blocks -- text, maths, plot, vectors, drawing, answer --
and figures are turned into ink by sketch_figures (safe maths evaluation,
real geometry), so JARVIS can draw graphs, vectors and blueprints, not just
write about them.
"""
from __future__ import annotations

import io
import json
import re

from core import models

_PAGE_WORDS = re.compile(r"\b(page|board|sketch\w*|drew|drawn|drawing|wrote|written|my work|this graph|diagram)\b", re.I)
_SCREEN_WORDS = re.compile(r"\b(screen|window|tab|browser|teams|website|pdf)\b", re.I)

_PROMPT = """You are JARVIS: a brilliant tutor, engineer and draughtsman, working with the user on a shared whiteboard page.
{source}
The user's request: "{ask}"

Do what they ask. Solve equations and problems with clear working, check their work and say what is wrong,
explain concepts, and DRAW whenever a picture helps or is asked for: graphs of functions, vectors, geometry,
blueprints and floor plans, circuits, flow diagrams.

Reply with JSON only:
{{"found": true,
  "box": [x0, y0, x1, y1],        // ONLY when working from a screenshot: the relevant region on a 0-1000 grid
  "question": "the task as you understood it, LaTeX in $...$",
  "blocks": [ ...in order... ],
  "summary": "1-2 sentences to say out loud"}}

Block types:
 {{"type": "text", "text": "one explanation line, may contain $inline LaTeX$"}}
 {{"type": "math", "latex": "a display equation, no $"}}
 {{"type": "plot", "title": "...", "functions": [{{"expr": "x^2 - 5*x + 6", "label": "f(x)"}}],
   "x": [xmin, xmax], "y": [ymin, ymax] (optional), "points": [{{"x": 2, "y": 0, "label": "root"}}]}}
 {{"type": "vectors", "title": "...", "vectors": [{{"from": [0, 0], "to": [3, 4], "label": "a"}}]}}
 {{"type": "drawing", "title": "...", "width": W, "height": H, "shapes": [
     {{"kind": "line|wall|arrow|dimension", "x1": 0, "y1": 0, "x2": 5, "y2": 0, "text": "for dimension"}},
     {{"kind": "rect", "x": 0, "y": 0, "w": 4, "h": 3}},
     {{"kind": "circle|arc", "cx": 2, "cy": 2, "r": 1, "start": 0, "end": 90}},
     {{"kind": "polygon|polyline", "points": [[0, 0], [1, 2]]}},
     {{"kind": "label", "x": 1, "y": 1, "text": "Kitchen"}} ]}}   // your own units, y grows DOWN; blueprints in metres with dimension lines
 {{"type": "answer", "latex": "the final answer"}}
Rules: "expr" uses x as the variable and ^ or * explicitly; 3-12 blocks; text lines under 140 characters.
If there is nothing to work on and nothing to draw, set found=false and explain in summary."""

_LOOK = """Attached is the user's Sketchlab whiteboard page{text}.
In 1-3 short spoken sentences, say what is on it: transcribe any equations or writing, and describe any
drawing, graph or diagram. Do not solve anything unless it is trivial. Reply with the sentences only."""


def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        out = json.loads(m.group(0)) if m else {}
        return out if isinstance(out, dict) else {}
    except Exception:
        return {}


def _open_hub(player) -> None:
    if player is not None:
        try:
            player.show_hub("sketch")
        except Exception:
            pass


def _jpeg_part(img):
    from google.genai import types as gtypes
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return gtypes.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg")


def clean_steps(raw) -> list[dict]:
    """Older answer shape (steps with text + math), still accepted."""
    steps = []
    for s in raw if isinstance(raw, list) else []:
        if isinstance(s, str):
            s = {"text": s}
        if not isinstance(s, dict):
            continue
        text = str(s.get("text") or "").strip()[:400]
        math = str(s.get("math") or "").strip().strip("$")[:400]
        if text or math:
            steps.append({"text": text, "math": math})
    return steps[:10]


def clean_blocks(raw) -> list[dict]:
    """Model blocks -> what the page draws. Figures become ink here."""
    import sketch_figures
    out = []
    for b in raw if isinstance(raw, list) else []:
        if not isinstance(b, dict):
            continue
        kind = str(b.get("type") or "").lower()
        if kind == "text" and str(b.get("text") or "").strip():
            out.append({"type": "text", "text": str(b["text"]).strip()[:400]})
        elif kind == "math" and str(b.get("latex") or "").strip():
            out.append({"type": "math", "latex": str(b["latex"]).strip().strip("$")[:500]})
        elif kind == "answer" and str(b.get("latex") or b.get("text") or "").strip():
            out.append({"type": "answer", "latex": str(b.get("latex") or b.get("text")).strip().strip("$")[:300]})
        elif kind in sketch_figures.BUILDERS:
            fig = sketch_figures.build(b)
            if fig:
                out.append(fig)
    return out[:14]


def _choose(ask: str, source: str, player) -> str:
    if source in ("page", "screen", "none"):
        return source
    if _SCREEN_WORDS.search(ask or ""):
        return "screen"
    on_sketch = False
    try:
        on_sketch = bool(player and player.hub_visible and player.hub_section == "sketch")
    except Exception:
        pass
    if on_sketch or _PAGE_WORDS.search(ask or ""):
        return "page"
    return "screen"


def work(ask: str = "", source: str = "auto", player=None) -> str:
    """Solve / explain / check / draw, looking at the page or the screen."""
    from hub_sketch import page_snapshot, request
    from sketch_store import crop_grid, grab_screen, to_data_url

    _open_hub(player)
    src = _choose(ask, source, player)
    snap = None
    if src == "page":
        request("status", text="Reading the page…", busy=True)
        snap = page_snapshot()
        if not snap or snap.get("empty"):
            src = "screen" if source == "auto" and not re.search(r"\bdraw|plot|graph|sketch\b", ask or "", re.I) else "none"
    contents, img, desc = [], None, ""
    if src == "page" and snap:
        if snap.get("image") is not None:
            contents.append(_jpeg_part(snap["image"]))
        desc = ("Attached: the user's Sketchlab page as it is now -- their handwriting, drawings, highlights and "
                "pasted images, plus anything you wrote earlier (in your colour)."
                + (f"\nText typed on the page, exactly:\n{snap['text'][:3000]}" if snap.get("text") else ""))
    elif src == "screen":
        request("status", text="Reading your screen…", busy=True)
        img = grab_screen()
        contents.append(_jpeg_part(img))
        desc = "Attached: a screenshot of the user's screen. Find the problem, question or thing they mean."
    else:
        desc = "There is nothing to look at: this is a request to write or draw from scratch."
    request("status", text="Working it out…", busy=True)
    contents.append(_PROMPT.format(source=desc, ask=ask or "Solve or explain what is there, step by step."))
    try:
        resp = models.call("code", contents if len(contents) > 1 else contents[0],
                           config_overrides={"response_mime_type": "application/json"})
        out = _json(getattr(resp, "text", "") or "")
    except Exception as exc:
        request("status", text="I couldn't reach the model.", busy=False)
        return f"I couldn't work on it: {str(exc).splitlines()[0][:120]}"
    if not out or not out.get("found", True):
        msg = str(out.get("summary") or "I couldn't find anything to work on.")
        request("status", text=msg, busy=False)
        return msg
    blocks = clean_blocks(out.get("blocks"))
    steps = clean_steps(out.get("steps")) if not blocks else []
    image = to_data_url(crop_grid(img, out.get("box") or [])) if img is not None else None
    request("explain", image=image, question=str(out.get("question") or "") if src != "page" else "",
            blocks=blocks, steps=steps, answer=str(out.get("answer") or "").strip("$"))
    where = {"page": "under your work on the page", "screen": "on the Sketchlab page", "none": "on the Sketchlab page"}[src]
    return str(out.get("summary") or "Done.") + f" [The full working is written {where}.]"


def explain(question: str = "", player=None) -> str:
    return work(question, "auto", player)


def look(player=None) -> str:
    from hub_sketch import page_snapshot
    snap = page_snapshot()
    if not snap:
        return "Sketchlab isn't open yet."
    if snap.get("empty") or snap.get("image") is None:
        return "The page is empty."
    text = f" (typed text on it: {snap['text'][:1500]})" if snap.get("text") else ""
    try:
        resp = models.call("vision", [_jpeg_part(snap["image"]), _LOOK.format(text=text)])
        return (getattr(resp, "text", "") or "").strip() or "I can't make it out."
    except Exception as exc:
        return f"I couldn't look at the page: {str(exc).splitlines()[0][:120]}"


def sketchlab(parameters: dict | None = None, player=None) -> str:
    from hub_sketch import request
    p = parameters or {}
    action = (p.get("action") or "open").strip().lower()
    ask = str(p.get("question") or p.get("text") or "").strip()
    if action in ("explain", "solve", "explain_screen", "check", "help"):
        return work(ask, str(p.get("source") or "auto").lower(), player)
    if action in ("draw", "graph", "plot", "diagram", "blueprint"):
        _open_hub(player)
        return work(ask or "Draw it.", str(p.get("source") or "none").lower(), player)
    if action in ("look", "see", "read", "describe"):
        _open_hub(player)
        return look(player)
    if action in ("write", "note", "add"):
        if not ask:
            return "What should I write?"
        _open_hub(player)
        request("write", text=ask, math=str(p.get("math") or "").strip("$"))
        return "Written on the page."
    if action in ("new_page", "page"):
        _open_hub(player)
        request("new_page", title=str(p.get("title") or ""))
        return "New page."
    if action in ("import", "import_screen", "snip"):
        _open_hub(player)
        request("import_screen")
        return "Pick the part of the screen to import."
    _open_hub(player)
    return "Sketchlab is open."
