"""Turn the model's figure descriptions into ink for the Sketchlab page.

The model describes WHAT to draw (a function to plot, vectors, a floor plan);
this module does the geometry and hands the page plain primitives:

    {"type": "figure", "w": 900, "h": 560,
     "paths":  [{"pts": [[x, y], ...], "c": "#hex", "w": 2.5}],
     "labels": [{"x": .., "y": .., "text": "..", "c": "#hex", "size": 22}]}

in figure pixels (y down), which the page animates as strokes. Functions are
evaluated here with a locked-down evaluator -- the expression is parsed to an
AST and only arithmetic, x, pi, e and a short list of maths functions are
allowed -- so a formula from the model can never run code.
"""
from __future__ import annotations

import ast
import math
import re

import numpy as np

W, H = 900, 560
AXIS, GRID, INK = "#8fb7c9", "#27414f", "#e8f4ff"
PALETTE = ["#00d4ff", "#ffd23f", "#ff6b6b", "#7cff6b", "#b18cff", "#ff9f1c"]

_FUNCS = {"sin": np.sin, "cos": np.cos, "tan": np.tan, "asin": np.arcsin, "acos": np.arccos,
          "atan": np.arctan, "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh, "exp": np.exp,
          "log": np.log, "ln": np.log, "log10": np.log10, "log2": np.log2, "sqrt": np.sqrt,
          "abs": np.abs, "floor": np.floor, "ceil": np.ceil, "sign": np.sign}
_CONSTS = {"pi": math.pi, "e": math.e}
_OPS = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide,
        ast.Pow: np.power, ast.Mod: np.mod}


def _normalise(expr: str) -> str:
    s = str(expr or "").strip()
    s = re.sub(r"^\s*[a-zA-Z]\s*(\(\s*x\s*\))?\s*=\s*", "", s)          # "y = ..." / "f(x) = ..."
    s = s.replace("^", "**").replace("×", "*").replace("·", "*").replace("−", "-")
    s = re.sub(r"(\d)\s*([a-zA-Z(])", r"\1*\2", s)                      # 2x, 3(x+1), 2sin(x)
    s = re.sub(r"\)\s*([a-zA-Z0-9(])", r")*\1", s)                      # (x+1)(x-1), (x)2
    s = re.sub(r"\bx\s*\(", "x*(", s)                                   # x(x+1)
    return s


def safe_eval(expr: str, x: np.ndarray) -> np.ndarray:
    """Evaluate f(x) over an array. Raises ValueError for anything not maths."""
    tree = ast.parse(_normalise(expr), mode="eval")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return np.full_like(x, float(n.value))
        if isinstance(n, ast.Name):
            if n.id == "x":
                return x
            if n.id in _CONSTS:
                return np.full_like(x, _CONSTS[n.id])
            raise ValueError(f"unknown name {n.id!r}")
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS
                and len(n.args) == 1 and not n.keywords):
            return _FUNCS[n.func.id](ev(n.args[0]))
        raise ValueError(f"not allowed in a formula: {type(n).__name__}")

    with np.errstate(all="ignore"):
        out = ev(tree)
    return np.asarray(out, dtype=np.float64) * np.ones_like(x)


# ── axes ────────────────────────────────────────────────────────────────────

class _Frame:
    """Data -> figure pixels, with a margin for tick labels."""

    def __init__(self, xr, yr, w=W, h=H, pad=48):
        self.x0, self.x1 = map(float, xr)
        self.y0, self.y1 = map(float, yr)
        if self.x1 <= self.x0:
            self.x1 = self.x0 + 1
        if self.y1 <= self.y0:
            self.y1 = self.y0 + 1
        self.w, self.h, self.pad = w, h, pad

    def px(self, x, y):
        X = self.pad + (x - self.x0) / (self.x1 - self.x0) * (self.w - 2 * self.pad)
        Y = self.h - self.pad - (y - self.y0) / (self.y1 - self.y0) * (self.h - 2 * self.pad)
        return [round(float(X), 1), round(float(Y), 1)]


def _nice_step(span: float) -> float:
    raw = span / 8
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _axes(fr: _Frame, paths: list, labels: list, xlabel="x", ylabel="y", equal=False):
    for lo, hi, horiz in ((fr.x0, fr.x1, True), (fr.y0, fr.y1, False)):
        step = _nice_step(hi - lo)
        v = math.ceil(lo / step) * step
        while v <= hi + 1e-9:
            if abs(v) > 1e-12:
                a, b = ((fr.px(v, fr.y0), fr.px(v, fr.y1)) if horiz else (fr.px(fr.x0, v), fr.px(fr.x1, v)))
                paths.append({"pts": [a, b], "c": GRID, "w": 1})
                ax_y = min(max(0.0, fr.y0), fr.y1) if horiz else 0
                ax_x = 0 if horiz else min(max(0.0, fr.x0), fr.x1)
                p = fr.px(v, ax_y) if horiz else fr.px(ax_x, v)
                txt = f"{v:g}"
                labels.append({"x": p[0] - 6 if horiz else p[0] - 8 - 8 * len(txt), "y": p[1] + (6 if horiz else -12),
                               "text": txt, "c": AXIS, "size": 15})
            v += step
    zy = min(max(0.0, fr.y0), fr.y1)
    zx = min(max(0.0, fr.x0), fr.x1)
    paths.append({"pts": [fr.px(fr.x0, zy), fr.px(fr.x1, zy)], "c": AXIS, "w": 2})
    paths.append({"pts": [fr.px(zx, fr.y0), fr.px(zx, fr.y1)], "c": AXIS, "w": 2})
    end = fr.px(fr.x1, zy)
    labels.append({"x": end[0] - 14, "y": end[1] + 8, "text": xlabel, "c": AXIS, "size": 20})
    top = fr.px(zx, fr.y1)
    labels.append({"x": top[0] + 8, "y": top[1] - 4, "text": ylabel, "c": AXIS, "size": 20})


def _arrow(a, b, c, w=3.0, head=16.0):
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    l = [b[0] - head * math.cos(ang - 0.4), b[1] - head * math.sin(ang - 0.4)]
    r = [b[0] - head * math.cos(ang + 0.4), b[1] - head * math.sin(ang + 0.4)]
    return [{"pts": [a, b], "c": c, "w": w}, {"pts": [l, b, r], "c": c, "w": w}]


# ── figure kinds ────────────────────────────────────────────────────────────

def plot(block: dict) -> dict:
    xr = block.get("x") or [-10, 10]
    xs = np.linspace(float(xr[0]), float(xr[1]), 400)
    curves, ys_all = [], []
    for i, f in enumerate(block.get("functions") or []):
        expr = f.get("expr") if isinstance(f, dict) else f
        try:
            ys = safe_eval(expr, xs)
        except Exception:
            continue
        curves.append((f if isinstance(f, dict) else {"expr": expr}, ys, PALETTE[i % len(PALETTE)]))
        ys_all.append(ys[np.isfinite(ys)])
    yr = block.get("y")
    if not yr:
        vals = np.concatenate(ys_all) if ys_all and any(v.size for v in ys_all) else np.array([-1.0, 1.0])
        lo, hi = np.percentile(vals, [2, 98]) if vals.size > 10 else (vals.min(), vals.max())
        span = max(hi - lo, 1e-6)
        yr = [lo - 0.12 * span, hi + 0.12 * span]
    fr = _Frame(xr, yr)
    paths, labels = [], []
    _axes(fr, paths, labels)
    for meta, ys, col in curves:
        seg = []
        for x, y in zip(xs, ys):
            if not np.isfinite(y) or y < fr.y0 - (fr.y1 - fr.y0) or y > fr.y1 + (fr.y1 - fr.y0):
                if len(seg) > 1:
                    paths.append({"pts": seg, "c": col, "w": 3})
                seg = []
                continue
            p = fr.px(x, min(max(y, fr.y0), fr.y1))
            if seg and abs(p[1] - seg[-1][1]) > fr.h * 0.8:             # an asymptote, not a line
                if len(seg) > 1:
                    paths.append({"pts": seg, "c": col, "w": 3})
                seg = []
            seg.append(p)
        if len(seg) > 1:
            paths.append({"pts": seg, "c": col, "w": 3})
        name = meta.get("label") or meta.get("expr")
        if name:
            labels.append({"x": fr.w - fr.pad - 200, "y": fr.pad + 26 * len([l for l in labels if l.get("legend")]),
                           "text": str(name)[:40], "c": col, "size": 18, "legend": True})
    for p in block.get("points") or []:
        try:
            q = fr.px(float(p["x"]), float(p["y"]))
        except Exception:
            continue
        r = 6
        paths.append({"pts": [[q[0] + r * math.cos(t), q[1] + r * math.sin(t)] for t in np.linspace(0, 2 * math.pi, 14)],
                      "c": "#ffffff", "w": 2.5})
        if p.get("label"):
            labels.append({"x": q[0] + 9, "y": q[1] - 26, "text": str(p["label"])[:30], "c": "#ffffff", "size": 17})
    return {"type": "figure", "w": fr.w, "h": fr.h, "paths": paths, "labels": labels,
            "title": str(block.get("title") or "")}


def vectors(block: dict) -> dict:
    vs = block.get("vectors") or []
    pts = [(0.0, 0.0)]
    for v in vs:
        a = v.get("from") or [0, 0]
        b = v.get("to") or [0, 0]
        pts += [tuple(map(float, a)), tuple(map(float, b))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0) * 1.25
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    xr = block.get("x") or [cx - span / 2 * W / H, cx + span / 2 * W / H]
    yr = block.get("y") or [cy - span / 2, cy + span / 2]
    fr = _Frame(xr, yr)
    paths, labels = [], []
    _axes(fr, paths, labels)
    for i, v in enumerate(vs):
        try:
            a = fr.px(*map(float, v.get("from") or [0, 0]))
            b = fr.px(*map(float, v.get("to")))
        except Exception:
            continue
        col = v.get("color") or PALETTE[i % len(PALETTE)]
        paths += _arrow(a, b, col)
        if v.get("label"):
            labels.append({"x": (a[0] + b[0]) / 2 + 10, "y": (a[1] + b[1]) / 2 - 30, "text": str(v["label"])[:30],
                           "c": col, "size": 22})
    return {"type": "figure", "w": fr.w, "h": fr.h, "paths": paths, "labels": labels,
            "title": str(block.get("title") or "")}


def drawing(block: dict) -> dict:
    """Diagrams and blueprints: shapes in the model's own units, fitted to the figure."""
    shapes = block.get("shapes") or []
    uw, uh = float(block.get("width") or 100), float(block.get("height") or 60)
    k = min((W - 60) / uw, (H - 60) / uh)
    ox, oy = (W - uw * k) / 2, (H - uh * k) / 2
    P = lambda x, y: [round(ox + float(x) * k, 1), round(oy + float(y) * k, 1)]
    paths, labels = [], []
    for s in shapes:
        kind = str(s.get("kind") or "line").lower()
        c = s.get("color") or INK
        w = float(s.get("width") or 2.5)
        try:
            if kind in ("line", "wall"):
                paths.append({"pts": [P(s["x1"], s["y1"]), P(s["x2"], s["y2"])], "c": c, "w": w * (2 if kind == "wall" else 1)})
            elif kind == "arrow":
                paths += _arrow(P(s["x1"], s["y1"]), P(s["x2"], s["y2"]), c, w)
            elif kind in ("rect", "box"):
                x, y, ww, hh = (float(s[q]) for q in ("x", "y", "w", "h"))
                paths.append({"pts": [P(x, y), P(x + ww, y), P(x + ww, y + hh), P(x, y + hh), P(x, y)], "c": c, "w": w})
            elif kind in ("circle", "arc"):
                cx, cy, r = float(s["cx"]), float(s["cy"]), float(s["r"])
                a0 = math.radians(float(s.get("start", 0))); a1 = math.radians(float(s.get("end", 360)))
                ts = np.linspace(a0, a1, 40)
                paths.append({"pts": [P(cx + r * math.cos(t), cy + r * math.sin(t)) for t in ts], "c": c, "w": w})
            elif kind in ("polyline", "polygon"):
                pts = [P(px, py) for px, py in s["points"]]
                if kind == "polygon" and pts:
                    pts.append(pts[0])
                paths.append({"pts": pts, "c": c, "w": w})
            elif kind in ("text", "label"):
                q = P(s["x"], s["y"])
                labels.append({"x": q[0], "y": q[1] - 12, "text": str(s.get("text", ""))[:60], "c": c,
                               "size": float(s.get("size") or 20)})
            elif kind == "dimension":                         # blueprint measurement line
                a, b = P(s["x1"], s["y1"]), P(s["x2"], s["y2"])
                paths += _arrow(a, b, "#8fb7c9", 1.5, 10) + _arrow(b, a, "#8fb7c9", 1.5, 10)
                labels.append({"x": (a[0] + b[0]) / 2 - 20, "y": (a[1] + b[1]) / 2 - 26,
                               "text": str(s.get("text", ""))[:30], "c": "#8fb7c9", "size": 17})
        except (KeyError, TypeError, ValueError):
            continue
    return {"type": "figure", "w": W, "h": H, "paths": paths, "labels": labels, "title": str(block.get("title") or "")}


BUILDERS = {"plot": plot, "graph": plot, "vectors": vectors, "drawing": drawing, "diagram": drawing,
            "blueprint": drawing}


def build(block: dict) -> dict | None:
    fn = BUILDERS.get(str(block.get("type") or "").lower())
    if fn is None:
        return None
    try:
        fig = fn(block)
    except Exception as exc:
        print(f"[Sketch] figure failed: {exc}")
        return None
    return fig if fig["paths"] else None
