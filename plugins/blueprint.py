"""Technical drawings: "draw a blueprint of a 80 by 40 bracket with four 5 mm
holes", "a flat plan of my bedroom 4 by 3.5 metres", "make the holes 6 mm".

The model writes a small parametric spec (core/blueprint.py describes it) and
JARVIS draws the sheet itself: plan, front and side views in third-angle
projection, an isometric, hidden edges dashed, centre lines, dimensions and an
A4 title block, in blueprint (cyan on navy) or paper (black on white). The
numbers are exact because nothing is drawn by the model. Because the spec is
saved beside the drawing, a change is an edit of one number and a redraw.
Files land in ~/Documents/JARVIS/Blueprints:
    <title>.png    <title>.svg    <title>.json (the spec, editable)
"""
import json
from pathlib import Path

try:
    from plugins import _studio as S
except ImportError:
    import importlib.util as _u
    _s = _u.spec_from_file_location("plugins._studio", Path(__file__).with_name("_studio.py"))
    S = _u.module_from_spec(_s); _s.loader.exec_module(S)

from core import blueprint as B

PLUGIN = {
    "name": "blueprint",
    "description": (
        "Dimensioned TECHNICAL DRAWINGS drawn exactly (not sketched): a part with plan / front / side views, an isometric, "
        "hidden edges, hole callouts and a title block, or a flat room / wiring plan. action='draw' (what = the part or "
        "room with its real sizes in mm; theme = blueprint | paper) draws it; action='change' (what = the edit, e.g. 'make the "
        "holes 6 mm', 'taller by 10') redraws the last drawing with the numbers changed; action='open' shows the last one. "
        "Use for 'blueprint of', 'technical drawing', 'draw a plan of', 'make the holes bigger'. For a rendered 3D model "
        "use model_3d; for flowcharts use make_diagram."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "draw | change | open"},
        "what": {"type": "STRING", "description": "the part or room, with sizes (for change: what to change)"},
        "theme": {"type": "STRING", "description": "blueprint | paper"},
        "title": {"type": "STRING", "description": "drawing title (optional)"},
    }},
}
LAST: dict = {}

_FORMAT = (
    "Reply with JSON only, a spec for a dimensioned drawing in millimetres.\n"
    "PART: {\"title\": \"..\", \"solids\": [{\"type\": \"box\", \"x\": 0, \"y\": 0, \"z\": 0, \"w\": 80, \"d\": 40, \"h\": 10}, "
    "{\"type\": \"cylinder\", \"x\": 40, \"y\": 20, \"z\": 10, \"r\": 8, \"h\": 15, \"axis\": \"z\"}], "
    "\"holes\": [{\"x\": 10, \"y\": 10, \"dia\": 5}, {\"x\": 70, \"y\": 30, \"dia\": 6, \"depth\": 6, \"from\": \"top\"}]}\n"
    "A box's x,y,z is its left-front-bottom corner (w across, d front-to-back, h up). A cylinder's x,y,z is the centre of its base. "
    "A hole's x,y,z is where it enters; it needs to lie inside a box; leave out depth for a through hole; axis z (default), y or x, "
    "from = top|bottom (z), front|back (y), left|right (x). Only boxes and cylinders; at most 40 solids and 60 holes.\n"
    "ROOM or FLAT PLAN: {\"kind\": \"plan\", \"title\": \"..\", \"walls\": [[x1,y1,x2,y2], ...], "
    "\"items\": [{\"x\": 0, \"y\": 0, \"w\": 900, \"d\": 2000, \"label\": \"Bed\"}]}\n"
    "Use real sizes. Do not invent features that were not asked for.")


def make(spec: dict, theme: str | None, title: str | None = None) -> dict:
    spec = dict(spec)
    if title:
        spec["title"] = title
    svg, clean = B.draw(spec, "paper" if str(theme or "").lower().startswith("pap") else "blueprint")
    base = S.out_path("Blueprints", clean["title"], "png")
    S.svg_to_png(svg, base, width=2400)
    base.with_suffix(".svg").write_text(svg, encoding="utf-8")
    base.with_suffix(".json").write_text(json.dumps(clean, indent=1), encoding="utf-8")
    return {"png": base, "spec": clean, "theme": theme}


def run(parameters, player=None):
    p = parameters or {}
    act = str(p.get("action") or "draw").lower()
    if act == "open":
        if not LAST.get("png"):
            return "I haven't drawn a blueprint yet."
        S.open_file(LAST["png"])
        return f"Opened “{LAST['spec']['title']}” again."
    what = str(p.get("what") or "").strip()
    if not what:
        return "What should I draw, and how big is it?"
    try:
        if act == "change":
            if not LAST.get("spec"):
                return "There is no drawing to change yet. Tell me what to draw first."
            raw = S.llm_json(f"{_FORMAT}\nThis is the current spec:\n{json.dumps(LAST['spec'])}\nApply this change and return the whole "
                             f"updated spec, touching nothing else: {what}", "text", max_tokens=6000)
            theme = p.get("theme") or LAST.get("theme")
        else:
            raw = S.llm_json(f"{_FORMAT}\nDraw: {what}", "text", max_tokens=6000)
            theme = p.get("theme")
        err = ""
        for _ in range(3):                                        # a bad number or a hole in mid-air goes back to the model
            try:
                res = make(raw, theme, p.get("title"))
                break
            except B.SpecError as exc:
                err = str(exc)
                raw = S.llm_json(f"{_FORMAT}\nYour spec was rejected: {err}\nHere it is:\n{json.dumps(raw)}\nFix it and return the whole spec.",
                                 "text", max_tokens=6000)
        else:
            return f"I couldn't get a drawing out of that: {err[:160]}"
    except Exception as exc:
        return f"I couldn't draw that: {str(exc)[:160]}"
    LAST.update(res)
    S.open_file(res["png"])
    s = res["spec"]
    if s["kind"] == "plan":
        what_ = f"{len(s['walls'])} walls and {len(s['items'])} items"
    else:
        X0, X1, Y0, Y1, Z0, Z1 = B.bounds(s)
        what_ = f"{X1 - X0:g} x {Y1 - Y0:g} x {Z1 - Z0:g} mm, {len(s['holes'])} holes"
    return (f"Drew “{s['title']}” ({what_}) -- PNG, SVG and the editable spec are in {S.pretty(res['png'].parent)}, and it's open. "
            f"Say what to change and I'll redraw it.")
