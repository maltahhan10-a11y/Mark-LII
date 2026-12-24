"""Dimensioned technical drawings from a small parametric spec.

The model never draws lines. It writes a spec -- boxes, cylinders, holes, or
walls and fittings for a flat plan -- and this module draws the sheet: three
views in third-angle projection (plan, front, right side) plus an isometric,
hidden edges dashed, centre lines, overall and hole dimensions, and an A4
title block, in a blueprint theme (cyan on navy) or paper (black on white).
Changing a number in the spec and drawing again redraws every view and every
dimension, so "make the holes 5 mm" is an edit, not a redraw by hand.

Part spec (millimetres; x across, y front-to-back, z up):
  {"title": "Bracket", "solids": [{"type": "box", "x": 0, "y": 0, "z": 0, "w": 80, "d": 40, "h": 10},
                                    {"type": "cylinder", "x": 40, "y": 20, "z": 10, "r": 8, "h": 15, "axis": "z"}],
   "holes": [{"x": 10, "y": 10, "dia": 5}, {"x": 70, "y": 30, "dia": 6, "depth": 6, "from": "top"}]}
A box's x/y/z is its left-front-bottom corner; a cylinder's x/y/z is the centre of its base.
Holes are drilled into the first box that contains them, along "axis" (default z) from the
face named in "from" (top, bottom, front, back, left, right), through unless "depth" is given.
Flat plan spec: {"kind": "plan", "title": "Study", "walls": [[0,0,4000,0], ...], "items": [{"x":..,"y":..,"w":..,"d":..,"label":".."}]}
"""
from __future__ import annotations

import math
from datetime import date

SHEET_W, SHEET_H = 297.0, 210.0
BORDER = 7.0
TITLE_W, TITLE_H = 92.0, 30.0
SCALES = (50, 20, 10, 5, 2, 1, .5, .2, .1, .05, .02, .01, .005)
LIMITS = {"solids": 40, "holes": 60, "walls": 200, "items": 100}
THEMES = {
    "blueprint": {"bg": "#061a2e", "grid": "#0b2c4a", "grid2": "#0e3a60", "line": "#38dcff", "hidden": "#5aa6c4", "dim": "#a6ecff",
                  "text": "#d4f6ff", "fill": "#0a2a46", "accent": "#ffb454"},
    "paper": {"bg": "#ffffff", "grid": "#ffffff", "grid2": "#ffffff", "line": "#111111", "hidden": "#777777", "dim": "#222222",
              "text": "#111111", "fill": "#f4f4f4", "accent": "#b00020"},
}


class SpecError(ValueError):
    """The spec cannot be drawn; the message says what to fix."""


def _num(v, name: str, low: float | None = None) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise SpecError(f"{name} must be a number, got {v!r}")
    if not math.isfinite(f) or abs(f) > 1e6:
        raise SpecError(f"{name} is out of range ({v!r})")
    if low is not None and f < low:
        raise SpecError(f"{name} must be at least {low:g}, got {f:g}")
    return f


def validate(spec: dict) -> dict:
    """A clean copy of the spec, or SpecError."""
    if not isinstance(spec, dict):
        raise SpecError("the spec must be an object")
    if str(spec.get("kind") or "part").lower() == "plan":
        walls = [[_num(c, "wall coordinate") for c in w] for w in (spec.get("walls") or []) if isinstance(w, (list, tuple)) and len(w) == 4]
        items = []
        for it in (spec.get("items") or []):
            if isinstance(it, dict):
                items.append({"x": _num(it.get("x", 0), "item x"), "y": _num(it.get("y", 0), "item y"),
                              "w": _num(it.get("w", 0), "item w", .001), "d": _num(it.get("d", 0), "item d", .001),
                              "label": str(it.get("label") or "")[:30]})
        if not walls and not items:
            raise SpecError("a plan needs walls or items")
        if len(walls) > LIMITS["walls"] or len(items) > LIMITS["items"]:
            raise SpecError("too many walls or items")
        return {**_meta(spec), "kind": "plan", "walls": walls, "items": items}
    solids = []
    for i, s in enumerate(spec.get("solids") or []):
        if not isinstance(s, dict):
            continue
        kind = str(s.get("type") or "box").lower()
        base = {"type": kind, "x": _num(s.get("x", 0), f"solid {i} x"), "y": _num(s.get("y", 0), f"solid {i} y"),
                "z": _num(s.get("z", 0), f"solid {i} z")}
        if kind == "box":
            base.update(w=_num(s.get("w"), f"solid {i} w", .001), d=_num(s.get("d"), f"solid {i} d", .001), h=_num(s.get("h"), f"solid {i} h", .001))
        elif kind == "cylinder":
            axis = str(s.get("axis") or "z").lower()
            if axis not in "xyz" or len(axis) != 1:
                raise SpecError(f"solid {i} axis must be x, y or z")
            base.update(r=_num(s.get("r"), f"solid {i} r", .001), h=_num(s.get("h"), f"solid {i} h", .001), axis=axis)
        else:
            raise SpecError(f"solid {i} type must be box or cylinder, got {kind!r}")
        solids.append(base)
    if not solids:
        raise SpecError("the part needs at least one solid")
    holes = []
    for i, h in enumerate(spec.get("holes") or []):
        if not isinstance(h, dict):
            continue
        axis = str(h.get("axis") or "z").lower()
        if axis not in ("x", "y", "z"):
            raise SpecError(f"hole {i} axis must be x, y or z")
        face = str(h.get("from") or {"z": "top", "y": "front", "x": "left"}[axis]).lower()
        if face not in {"z": ("top", "bottom"), "y": ("front", "back"), "x": ("left", "right")}[axis]:
            raise SpecError(f"hole {i}: a hole along {axis} starts from its own faces, not {face!r}")
        holes.append({"x": _num(h.get("x", 0), f"hole {i} x"), "y": _num(h.get("y", 0), f"hole {i} y"), "z": _num(h.get("z", 0), f"hole {i} z"),
                      "dia": _num(h.get("dia"), f"hole {i} dia", .01), "axis": axis, "from": face,
                      "depth": None if h.get("depth") in (None, "", "through") else _num(h.get("depth"), f"hole {i} depth", .01)})
    if len(solids) > LIMITS["solids"] or len(holes) > LIMITS["holes"]:
        raise SpecError("too many solids or holes")
    out = {**_meta(spec), "kind": "part", "solids": solids, "holes": holes}
    for h in out["holes"]:
        if _host(out, h) is None:
            raise SpecError(f"hole at ({h['x']:g}, {h['y']:g}, {h['z']:g}) is not inside any box")
    return out


def _meta(spec: dict) -> dict:
    return {"title": str(spec.get("title") or "Untitled")[:40], "designer": str(spec.get("designer") or "JARVIS")[:24],
            "drawing_no": str(spec.get("drawing_no") or "JV-001")[:16], "units": "mm"}


def box_of(s: dict) -> tuple[float, float, float, float, float, float]:
    """(x0, x1, y0, y1, z0, z1) of a solid."""
    if s["type"] == "box":
        return s["x"], s["x"] + s["w"], s["y"], s["y"] + s["d"], s["z"], s["z"] + s["h"]
    r, h, a = s["r"], s["h"], s["axis"]
    if a == "z":
        return s["x"] - r, s["x"] + r, s["y"] - r, s["y"] + r, s["z"], s["z"] + h
    if a == "x":
        return s["x"], s["x"] + h, s["y"] - r, s["y"] + r, s["z"] - r, s["z"] + r
    return s["x"] - r, s["x"] + r, s["y"], s["y"] + h, s["z"] - r, s["z"] + r


def _host(spec: dict, h: dict):
    for s in spec["solids"]:
        if s["type"] != "box":
            continue
        x0, x1, y0, y1, z0, z1 = box_of(s)
        a = h["axis"]
        px, py, pz = h["x"], h["y"], h["z"]
        if (a == "z" and x0 <= px <= x1 and y0 <= py <= y1) or (a == "y" and x0 <= px <= x1 and z0 <= pz <= z1) \
                or (a == "x" and y0 <= py <= y1 and z0 <= pz <= z1):
            return s
    return None


def hole_span(spec: dict, h: dict) -> tuple[float, float]:
    """(start, end) of the hole along its axis, in model units."""
    x0, x1, y0, y1, z0, z1 = box_of(_host(spec, h))
    lo, hi = {"z": (z0, z1), "y": (y0, y1), "x": (x0, x1)}[h["axis"]]
    from_high = h["from"] in ("top", "back", "right")
    depth = (hi - lo) if h["depth"] is None else min(h["depth"], hi - lo)
    return (hi - depth, hi) if from_high else (lo, lo + depth)


def bounds(spec: dict) -> tuple[float, float, float, float, float, float]:
    bs = [box_of(s) for s in spec["solids"]]
    return (min(b[0] for b in bs), max(b[1] for b in bs), min(b[2] for b in bs), max(b[3] for b in bs),
            min(b[4] for b in bs), max(b[5] for b in bs))


def pick_scale(span_w: float, span_h: float, avail_w: float, avail_h: float) -> float:
    """The largest standard scale (drawing mm per model mm) at which the views fit."""
    for s in SCALES:
        if span_w * s <= avail_w and span_h * s <= avail_h:
            return s
    return SCALES[-1]


def scale_label(s: float) -> str:
    return f"{s:g}:1" if s >= 1 else f"1:{round(1 / s):g}"


# ── drawing ─────────────────────────────────────────────────────────────────
class _Sheet:
    def __init__(self, theme: str):
        self.t = THEMES.get(theme) or THEMES["blueprint"]
        self.out: list[str] = []

    def add(self, s: str) -> None:
        self.out.append(s)

    def line(self, x1, y1, x2, y2, kind="line", w=.5):
        dash = {"hidden": ' stroke-dasharray="2.2 1.2"', "centre": ' stroke-dasharray="6 1.2 1 1.2"'}.get(kind, "")
        col = self.t["hidden" if kind == "hidden" else "dim" if kind in ("dim", "centre") else "line"]
        self.add(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{col}" stroke-width="{w if kind not in ("hidden", "dim", "centre") else .25}"{dash}/>')

    def rect(self, x, y, w, h, kind="line"):
        col = self.t["hidden" if kind == "hidden" else "line"]
        dash = ' stroke-dasharray="2.2 1.2"' if kind == "hidden" else ""
        fill = self.t["fill"] if kind == "line" else "none"
        self.add(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}" stroke="{col}" stroke-width="{.5 if kind == "line" else .25}"{dash}/>')

    def circle(self, cx, cy, r, kind="line"):
        col = self.t["hidden" if kind == "hidden" else "line"]
        fill = self.t["bg"] if kind == "hole" else (self.t["fill"] if kind == "line" else "none")
        self.add(f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}" stroke="{col}" stroke-width=".5"/>')

    def text(self, x, y, s, size=3.2, anchor="middle", colour=None, weight="400", rot=0):
        tr = f' transform="rotate({rot} {x:.2f} {y:.2f})"' if rot else ""
        s = s.replace("&", "&amp;").replace("<", "&lt;")
        self.add(f'<text x="{x:.2f}" y="{y:.2f}" font-family="JetBrains Mono, Menlo, monospace" font-size="{size}" text-anchor="{anchor}" '
                 f'fill="{colour or self.t["text"]}" font-weight="{weight}"{tr}>{s}</text>')

    def arrow(self, x, y, dx, dy):
        n = math.hypot(dx, dy) or 1
        dx, dy = dx / n, dy / n
        a = [(x, y), (x - dx * 2.4 - dy * .8, y - dy * 2.4 + dx * .8), (x - dx * 2.4 + dy * .8, y - dy * 2.4 - dx * .8)]
        self.add(f'<polygon points="{" ".join(f"{p:.2f},{q:.2f}" for p, q in a)}" fill="{self.t["dim"]}"/>')

    def dim_h(self, x1, x2, y_obj, y_dim, label, ext_from=None):
        """Horizontal dimension between x1 and x2, drawn at y_dim, extension lines from y_obj."""
        for x in (x1, x2):
            self.line(x, y_obj + (1.2 if y_dim > y_obj else -1.2), x, y_dim + (1.5 if y_dim > y_obj else -1.5), "dim")
        self.line(x1, y_dim, x2, y_dim, "dim")
        self.arrow(x1, y_dim, 1, 0), self.arrow(x2, y_dim, -1, 0)
        self.text((x1 + x2) / 2, y_dim - 1.1, label, 3, colour=self.t["dim"])

    def dim_v(self, y1, y2, x_obj, x_dim, label):
        for y in (y1, y2):
            self.line(x_obj + (1.2 if x_dim > x_obj else -1.2), y, x_dim + (1.5 if x_dim > x_obj else -1.5), y, "dim")
        self.line(x_dim, y1, x_dim, y2, "dim")
        self.arrow(x_dim, y1, 0, 1), self.arrow(x_dim, y2, 0, -1)
        self.text(x_dim - 1.1, (y1 + y2) / 2, label, 3, colour=self.t["dim"], rot=-90)

    def frame(self, meta: dict, scale: str, sheet_note: str = ""):
        t = self.t
        grid = []
        if t["grid"] != t["bg"]:
            for i in range(0, 298, 5):
                grid.append(f'<line x1="{i}" y1="0" x2="{i}" y2="{SHEET_H}" stroke="{t["grid2"] if i % 25 == 0 else t["grid"]}" stroke-width="{.18 if i % 25 == 0 else .1}"/>')
            for j in range(0, 211, 5):
                grid.append(f'<line x1="0" y1="{j}" x2="{SHEET_W}" y2="{j}" stroke="{t["grid2"] if j % 25 == 0 else t["grid"]}" stroke-width="{.18 if j % 25 == 0 else .1}"/>')
        head = [f'<rect width="{SHEET_W}" height="{SHEET_H}" fill="{t["bg"]}"/>', *grid,
                f'<rect x="{BORDER}" y="{BORDER}" width="{SHEET_W - 2 * BORDER}" height="{SHEET_H - 2 * BORDER}" fill="none" stroke="{t["line"]}" stroke-width=".7"/>']
        x0, y0 = SHEET_W - BORDER - TITLE_W, SHEET_H - BORDER - TITLE_H
        tb = [f'<rect x="{x0}" y="{y0}" width="{TITLE_W}" height="{TITLE_H}" fill="{t["bg"]}" stroke="{t["line"]}" stroke-width=".5"/>',
              f'<line x1="{x0}" y1="{y0 + 12}" x2="{x0 + TITLE_W}" y2="{y0 + 12}" stroke="{t["line"]}" stroke-width=".3"/>',
              f'<line x1="{x0 + 46}" y1="{y0 + 12}" x2="{x0 + 46}" y2="{y0 + TITLE_H}" stroke="{t["line"]}" stroke-width=".3"/>']
        self.out = head + self.out + tb
        self.text(x0 + 3, y0 + 8, meta["title"].upper(), 5, "start", weight="700")
        rows = [("DRG NO", meta["drawing_no"]), ("SCALE", scale), ("UNITS", meta["units"])]
        rows2 = [("DESIGNER", meta["designer"]), ("DATE", date.today().isoformat()), ("SHEET", "1 / 1")]
        for i, (k, v) in enumerate(rows):
            self.text(x0 + 3, y0 + 17 + i * 5, f"{k} {v}", 2.7, "start", colour=t["dim"])
        for i, (k, v) in enumerate(rows2):
            self.text(x0 + 49, y0 + 17 + i * 5, f"{k} {v}", 2.7, "start", colour=t["dim"])
        if sheet_note:
            self.text(BORDER + 3, SHEET_H - BORDER - 3, sheet_note, 2.6, "start", colour=t["dim"])

    def svg(self) -> str:
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SHEET_W} {SHEET_H}" width="{SHEET_W}mm" height="{SHEET_H}mm">'
                + "".join(self.out) + "</svg>")


def _group_holes(spec: dict) -> list[tuple[dict, int]]:
    """Identical holes (same diameter, depth and axis) collapse into one callout: "4x D5"."""
    seen: dict[tuple, list] = {}
    for h in spec["holes"]:
        seen.setdefault((round(h["dia"], 3), h["depth"], h["axis"], h["from"]), []).append(h)
    return [(max(v, key=lambda h: (h["x"], h["y"], h["z"])), len(v)) for v in seen.values()]   # the callout points at the right-most one


def draw_part(spec: dict, theme: str = "blueprint") -> str:
    sp = validate(spec) if "kind" not in spec or spec.get("kind") != "part" else spec
    X0, X1, Y0, Y1, Z0, Z1 = bounds(sp)
    W, D, H = X1 - X0, Y1 - Y0, Z1 - Z0
    sh = _Sheet(theme)
    gap, pad = 24.0, 16.0
    xs = sorted({round(h["x"] - X0, 3) for h in sp["holes"] if h["axis"] == "z" and h["x"] - X0 > 1e-6})[:3]   # where the holes are from the left edge
    rows = 5 + 4.5 * len(xs) if xs else 0                                                                       # room above the plan for those dimensions
    aw = SHEET_W - 2 * BORDER - 2 * pad - 14
    ah = SHEET_H - 2 * BORDER - 2 * pad - TITLE_H - 6 - rows
    s = pick_scale(W + D, D + H, aw - gap, ah - gap)
    left, top = BORDER + pad + 12, BORDER + pad + rows
    fx0, fy0 = left, top + D * s + gap                     # front view origin (top-left)
    px0, py0 = fx0, top                                    # plan above it
    sx0 = fx0 + W * s + gap                                # side view to its right

    def fX(x): return fx0 + (x - X0) * s
    def fY(z): return fy0 + (Z1 - z) * s
    def pY(y): return py0 + (Y1 - y) * s
    def sX(y): return sx0 + (y - Y0) * s

    # solids: outlines in each view (back to front is irrelevant for outlines; fills are flat)
    for so in sp["solids"]:
        x0, x1, y0, y1, z0, z1 = box_of(so)
        if so["type"] == "box":
            sh.rect(fX(x0), fY(z1), (x1 - x0) * s, (z1 - z0) * s)
            sh.rect(px0 + (x0 - X0) * s, pY(y1), (x1 - x0) * s, (y1 - y0) * s)
            sh.rect(sX(y0), fY(z1), (y1 - y0) * s, (z1 - z0) * s)
        else:
            a, r = so["axis"], so["r"]
            if a == "z":
                sh.circle(px0 + (so["x"] - X0) * s, pY(so["y"]), r * s)
                sh.rect(fX(x0), fY(z1), 2 * r * s, (z1 - z0) * s); sh.rect(sX(y0), fY(z1), 2 * r * s, (z1 - z0) * s)
                sh.line(px0 + (so["x"] - X0) * s, pY(y1) - 3, px0 + (so["x"] - X0) * s, pY(y0) + 3, "centre")
            elif a == "y":
                sh.circle(fX(so["x"]), fY(so["z"]), r * s)
                sh.rect(px0 + (x0 - X0) * s, pY(y1), 2 * r * s, (y1 - y0) * s); sh.rect(sX(y0), fY(z1), (y1 - y0) * s, 2 * r * s)
            else:
                sh.circle(sX(so["y"]), fY(so["z"]), r * s)
                sh.rect(fX(x0), fY(z1), (x1 - x0) * s, 2 * r * s); sh.rect(px0 + (x0 - X0) * s, pY(y1), (x1 - x0) * s, 2 * r * s)
    # holes: a circle where we look along them, dashed walls and a centre line in the other views
    for h in sp["holes"]:
        r, a = h["dia"] / 2, h["axis"]
        lo, hi = hole_span(sp, h)
        if a == "z":
            cx, cy = px0 + (h["x"] - X0) * s, pY(h["y"])
            sh.circle(cx, cy, r * s, "hole"); sh.line(cx - r * s - 2, cy, cx + r * s + 2, cy, "centre"); sh.line(cx, cy - r * s - 2, cx, cy + r * s + 2, "centre")
            for xv in (h["x"] - r, h["x"] + r):
                sh.line(fX(xv), fY(hi), fX(xv), fY(lo), "hidden")
            for yv in (h["y"] - r, h["y"] + r):
                sh.line(sX(yv), fY(hi), sX(yv), fY(lo), "hidden")
            sh.line(fX(h["x"]), fY(hi) - 2, fX(h["x"]), fY(lo) + 2, "centre"); sh.line(sX(h["y"]), fY(hi) - 2, sX(h["y"]), fY(lo) + 2, "centre")
        elif a == "y":
            cx, cy = fX(h["x"]), fY(h["z"])
            sh.circle(cx, cy, r * s, "hole"); sh.line(cx - r * s - 2, cy, cx + r * s + 2, cy, "centre"); sh.line(cx, cy - r * s - 2, cx, cy + r * s + 2, "centre")
            for xv in (h["x"] - r, h["x"] + r):
                sh.line(px0 + (xv - X0) * s, pY(hi), px0 + (xv - X0) * s, pY(lo), "hidden")
            for zv in (h["z"] - r, h["z"] + r):
                sh.line(sX(lo), fY(zv), sX(hi), fY(zv), "hidden")
        else:
            cx, cy = sX(h["y"]), fY(h["z"])
            sh.circle(cx, cy, r * s, "hole"); sh.line(cx - r * s - 2, cy, cx + r * s + 2, cy, "centre"); sh.line(cx, cy - r * s - 2, cx, cy + r * s + 2, "centre")
            for yv in (h["y"] - r, h["y"] + r):
                sh.line(px0 + (lo - X0) * s, pY(yv), px0 + (hi - X0) * s, pY(yv), "hidden")
            for zv in (h["z"] - r, h["z"] + r):
                sh.line(fX(lo), fY(zv), fX(hi), fY(zv), "hidden")
    # dimensions
    sh.dim_h(fX(X0), fX(X1), fY(Z0), fY(Z0) + 9, f"{W:g}")
    sh.dim_v(fY(Z1), fY(Z0), fX(X0), fX(X0) - 9, f"{H:g}")
    sh.dim_v(pY(Y1), pY(Y0), px0, px0 - 9, f"{D:g}")
    sh.dim_h(sX(Y0), sX(Y1), fY(Z0), fY(Z0) + 9, f"{D:g}")
    for i, (h, n) in enumerate(_group_holes(sp)):
        lead = f"{n}x " if n > 1 else ""
        dep = "" if h["depth"] is None else f" x{h['depth']:g}"
        look = {"z": (px0 + (h["x"] - X0) * s, pY(h["y"])), "y": (fX(h["x"]), fY(h["z"])), "x": (sX(h["y"]), fY(h["z"]))}[h["axis"]]
        ang = math.radians(35 + 40 * i)
        r = h["dia"] / 2 * s
        ex, ey = look[0] + math.cos(ang) * r, look[1] - math.sin(ang) * r
        tx, ty = look[0] + math.cos(ang) * (r + 9), look[1] - math.sin(ang) * (r + 9)
        sh.line(ex, ey, tx, ty, "dim"); sh.line(tx, ty, tx + 5, ty, "dim"); sh.text(tx + 6, ty + 1, f"{lead}D{h['dia']:g}{dep}", 3, "start", sh.t["accent"], "700")
    for i, off in enumerate(xs):
        sh.dim_h(px0, px0 + off * s, pY(Y1) - 0.5, pY(Y1) - 5 - 4.5 * i, f"{off:g}")
    # isometric, when there is room beside the plan view
    ix0, iy0 = fx0 + W * s + gap + 4, top
    iw, ih = SHEET_W - BORDER - pad - ix0, (fy0 - gap * .6) - top
    if iw > 45 and ih > 40:
        _iso(sh, sp, ix0, iy0, iw, ih)
    sh.frame(sp, scale_label(s), "THIRD ANGLE PROJECTION   PLAN / FRONT / RIGHT   HIDDEN EDGES DASHED")
    return sh.svg()


def _iso(sh: _Sheet, sp: dict, x0: float, y0: float, w: float, h: float) -> None:
    c, sn = math.cos(math.radians(30)), math.sin(math.radians(30))
    P = lambda x, y, z: ((x - y) * c, (x + y) * sn - z)       # noqa: E731
    X0, X1, Y0, Y1, Z0, Z1 = bounds(sp)
    corners = [P(x, y, z) for x in (X0, X1) for y in (Y0, Y1) for z in (Z0, Z1)]
    mnx, mxx = min(p[0] for p in corners), max(p[0] for p in corners)
    mny, mxy = min(p[1] for p in corners), max(p[1] for p in corners)
    k = min((w - 6) / max(mxx - mnx, 1e-6), (h - 12) / max(mxy - mny, 1e-6))
    ox, oy = x0 + (w - (mxx - mnx) * k) / 2 - mnx * k, y0 + 8 + (h - 12 - (mxy - mny) * k) / 2 - mny * k
    Q = lambda x, y, z: tuple(f"{v:.2f}" for v in (ox + P(x, y, z)[0] * k, oy + P(x, y, z)[1] * k))   # noqa: E731
    poly = lambda pts, fill: sh.add(f'<polygon points="{" ".join(",".join(Q(*p)) for p in pts)}" fill="{fill}" stroke="{sh.t["line"]}" stroke-width=".35" stroke-linejoin="round"/>')   # noqa: E731
    shade = (sh.t["fill"], sh.t["bg"], sh.t["grid2"] if sh.t["grid2"] != sh.t["bg"] else "#dddddd")
    for so in sorted(sp["solids"], key=lambda s: sum(box_of(s)[0::2]) + sum(box_of(s)[1::2])):
        a, b, c0, d, e, f = box_of(so)
        if so["type"] == "cylinder" and so["axis"] == "z":
            r, cx, cy, z0, z1 = so["r"], so["x"], so["y"], so["z"], so["z"] + so["h"]
            ring = [(cx + r * math.cos(t), cy + r * math.sin(t)) for t in (i * math.tau / 36 for i in range(36))]
            front = sorted(range(36), key=lambda i: ring[i][0] + ring[i][1])[18:]
            sh.add(f'<polygon points="{" ".join(",".join(Q(ring[i][0], ring[i][1], z1)) + " " for i in sorted(front)) + " ".join(",".join(Q(ring[i][0], ring[i][1], z0)) for i in sorted(front, reverse=True))}" fill="{shade[1]}" stroke="none"/>')
            poly([(x, y, z1) for x, y in ring], shade[0])
            for i in (min(front, key=lambda i: ring[i][0] - ring[i][1]), max(front, key=lambda i: ring[i][0] - ring[i][1])):
                sh.add(f'<line x1="{Q(ring[i][0], ring[i][1], z1)[0]}" y1="{Q(ring[i][0], ring[i][1], z1)[1]}" x2="{Q(ring[i][0], ring[i][1], z0)[0]}" y2="{Q(ring[i][0], ring[i][1], z0)[1]}" stroke="{sh.t["line"]}" stroke-width=".35"/>')
            continue
        poly([(a, d, e), (b, d, e), (b, d, f), (a, d, f)], shade[1])      # +y face
        poly([(b, c0, e), (b, d, e), (b, d, f), (b, c0, f)], shade[2])    # +x face
        poly([(a, c0, f), (b, c0, f), (b, d, f), (a, d, f)], shade[0])    # top
    for h_ in sp["holes"]:
        if h_["axis"] == "z" and h_["from"] == "top":
            lo, hi = hole_span(sp, h_)
            ring = [(h_["x"] + h_["dia"] / 2 * math.cos(t), h_["y"] + h_["dia"] / 2 * math.sin(t)) for t in (i * math.tau / 24 for i in range(24))]
            sh.add(f'<polygon points="{" ".join(",".join(Q(x, y, hi)) for x, y in ring)}" fill="{sh.t["bg"]}" stroke="{sh.t["line"]}" stroke-width=".3"/>')
    sh.text(x0 + w / 2, y0 + 3, "ISOMETRIC", 2.6, colour=sh.t["dim"])


def draw_plan(spec: dict, theme: str = "blueprint") -> str:
    sp = validate(spec) if spec.get("kind") != "plan" or "units" not in spec else spec
    sh = _Sheet(theme)
    xs = [c for w in sp["walls"] for c in (w[0], w[2])] + [it["x"] + e for it in sp["items"] for e in (0, it["w"])]
    ys = [c for w in sp["walls"] for c in (w[1], w[3])] + [it["y"] + e for it in sp["items"] for e in (0, it["d"])]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    W, D = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
    pad = 24.0
    s = pick_scale(W, D, SHEET_W - 2 * BORDER - 2 * pad - 10, SHEET_H - 2 * BORDER - 2 * pad - TITLE_H - 4)
    ox, oy = BORDER + pad + 8, BORDER + pad
    X = lambda x: ox + (x - x0) * s     # noqa: E731
    Y = lambda y: oy + (y1 - y) * s     # noqa: E731
    for it in sp["items"]:
        sh.rect(X(it["x"]), Y(it["y"] + it["d"]), it["w"] * s, it["d"] * s)
        if it["label"]:
            sh.text(X(it["x"]) + it["w"] * s / 2, Y(it["y"]) - it["d"] * s / 2 + 1, it["label"], min(3.2, max(1.8, it["w"] * s / max(len(it["label"]), 1) * 1.5)))
    cx, cy = (X(x0) + X(x1)) / 2, (Y(y0) + Y(y1)) / 2
    for wl in sp["walls"]:
        sh.add(f'<line x1="{X(wl[0]):.2f}" y1="{Y(wl[1]):.2f}" x2="{X(wl[2]):.2f}" y2="{Y(wl[3]):.2f}" stroke="{sh.t["line"]}" stroke-width="1.6" stroke-linecap="square"/>')
        length = math.hypot(wl[2] - wl[0], wl[3] - wl[1])
        mx, my = (X(wl[0]) + X(wl[2])) / 2, (Y(wl[1]) + Y(wl[3])) / 2
        horiz = abs(wl[3] - wl[1]) < abs(wl[2] - wl[0])
        if length * s > 12 and abs(length - (W if horiz else D)) > 1e-6:           # the overall sizes are dimensioned below and left
            out_ = 1 if (my < cy if horiz else mx < cx) else -1                      # label on the outside of the room, not among its furniture
            sh.text(mx, my - 3.4 * out_, f"{length:g}", 2.8, colour=sh.t["dim"]) if horiz else sh.text(mx - 3.4 * out_, my, f"{length:g}", 2.8, colour=sh.t["dim"], rot=-90)
    sh.dim_h(X(x0), X(x1), Y(y0), Y(y0) + 10, f"{W:g}")
    sh.dim_v(Y(y1), Y(y0), X(x0), X(x0) - 10, f"{D:g}")
    sh.frame(sp, scale_label(s), "PLAN VIEW   NORTH IS UP")
    return sh.svg()


def draw(spec: dict, theme: str = "blueprint") -> tuple[str, dict]:
    """(svg, the cleaned spec) for either kind of drawing."""
    sp = validate(spec)
    return (draw_plan if sp["kind"] == "plan" else draw_part)(sp, theme), sp


def to_png(svg: str, path, width: int = 2400) -> None:
    """Render the sheet to PNG with Qt (no browser needed)."""
    from PyQt6.QtCore import QByteArray, Qt
    from PyQt6.QtGui import QImage, QPainter
    from PyQt6.QtSvg import QSvgRenderer
    r = QSvgRenderer(QByteArray(svg.encode()))
    img = QImage(width, int(width * SHEET_H / SHEET_W), QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    r.render(p)
    p.end()
    img.save(str(path))
