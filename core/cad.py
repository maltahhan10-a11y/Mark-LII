"""Precise 3D models from plain words, with build123d: real solids, STEP and STL files.

make("a phone stand 80 mm wide") asks the model for a short build123d script,
checks it, builds it in a separate sandboxed process (core/cad_worker.py) and
hands back the files, the sizes, a mesh to look at and the numbers at the top of
the script, which can then be changed without asking the model again.

The script comes from a language model, so it is treated as untrusted:
refuse() allows build123d and arithmetic and nothing else, and the process that
runs it has no network and can write only to its own folder.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

WORKER = Path(__file__).with_name("cad_worker.py")
IDLE_S = 120.0                       # the worker goes this long after its last job: its 380 MB are only for modelling
TIMEOUT_S = 90.0
_OK_IMPORTS = {"build123d", "math"}
_NO_NAMES = {"open", "exec", "eval", "compile", "input", "breakpoint", "globals", "locals", "vars", "getattr", "setattr", "delattr",
             "memoryview", "help", "exit", "quit"}
# build123d can read and write files itself; the files are core/cad.py's job.
_NO_CALLS = re.compile(r"^(export_|import_|Mesher|ExportSVG|ExportDXF|pack$|show)")

HOWTO = """Write a build123d (Python, algebra or builder mode) script for this object. JSON only: {"title": "...", "code": "..."}.
Rules:
- Start with `from build123d import *`. Import nothing else (`import math` is allowed). No files, no prints, no exports.
- Millimetres. First the parameters, one per line, plain numbers with a short comment: `width = 80  # overall width`. At most 12 of
  them, with names a person understands. Everything else is computed from them.
- End with one solid (or a Compound of solids) named `part`, standing on z = 0, Z up.
- Join overlapping shapes into a single valid solid. Fillet or chamfer edges where a real object would have them, but pick the edges
  by position or axis, and keep radii well under the thinnest wall.
- Prefer simple, robust operations: Box, Cylinder, extrude, revolve, Hole, GridLocations, PolarLocations, mirror, offset."""


class CadError(RuntimeError):
    pass


def available() -> bool:
    from importlib.util import find_spec
    return find_spec("build123d") is not None


def refuse(code: str) -> str:
    """Why this script will not be run; "" when it is build123d and arithmetic only."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"it is not valid Python ({exc.msg}, line {exc.lineno})"
    for n in ast.walk(tree):
        if isinstance(n, ast.Import) and any(a.name not in _OK_IMPORTS for a in n.names):
            return f"it imports {n.names[0].name}"
        if isinstance(n, ast.ImportFrom) and (n.module not in _OK_IMPORTS or n.level):
            return f"it imports from {n.module}"
        if isinstance(n, ast.Name) and (n.id in _NO_NAMES or n.id.startswith("__")):
            return f"it uses {n.id}"
        if isinstance(n, ast.Attribute) and n.attr.startswith("_"):
            return f"it reaches into {n.attr}"
        if isinstance(n, ast.Call):
            name = n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else ""
            if _NO_CALLS.match(name):
                return f"it calls {name}"
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "__" in n.value:
            return "it hides a name in text"
    return ""


def params(code: str) -> list[dict]:
    """The numbers at the top of the script: [{"name", "value", "note"}], in order."""
    out, lines = [], code.split("\n")
    for n in ast.parse(code).body:
        if isinstance(n, (ast.Import, ast.ImportFrom)) or isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
            continue
        v = n.value if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) else None
        neg = isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.USub)
        c = v.operand if neg else v
        if not isinstance(c, ast.Constant) or isinstance(c.value, bool) or not isinstance(c.value, (int, float)):
            if out:
                break                                             # the parameters are one block; what follows is geometry
            continue
        m = re.search(r"#\s*(.+)$", lines[n.lineno - 1])
        out.append({"name": n.targets[0].id, "value": -c.value if neg else c.value, "note": (m.group(1).strip() if m else "")[:60]})
    return out[:16]


def with_params(code: str, values: dict) -> str:
    """The script with some of its top numbers replaced. Unknown names and non-numbers are ignored."""
    known = {p["name"] for p in params(code)}
    for name, v in values.items():
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if name in known and abs(v) < 1e5:
            code = re.sub(rf"(?m)^({re.escape(name)}\s*=\s*)-?[\d.eE+-]+", lambda m: f"{m.group(1)}{v:g}", code, count=1)
    return code


# ── the worker ──────────────────────────────────────────────────────────────
class _Worker:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.box = Path(tempfile.mkdtemp(prefix="jarvis-cad-"))
        self.used = 0.0

    def _argv(self) -> list[str]:
        argv = [sys.executable, "-I", str(WORKER)]
        if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists():
            box = os.path.realpath(self.box)
            # Homebrew's python re-launches itself from inside its framework, so that folder may run too.
            rules = (f'(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath "{box}") (literal "/dev/null"))'
                     f'(deny process-exec)(allow process-exec (literal "{sys.executable}") (literal "{os.path.realpath(sys.executable)}")'
                     f' (subpath "{os.path.realpath(sys.base_prefix)}"))')
            argv = ["/usr/bin/sandbox-exec", "-p", rules, *argv]
        return argv

    def _start(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "SYSTEMDRIVE", "USERPROFILE",
                                                            "LOCALAPPDATA", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS")}       # no keys or tokens
        self.proc = subprocess.Popen(self._argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                     env={**env, "TMPDIR": str(self.box), "TEMP": str(self.box), "TMP": str(self.box), "PYTHONDONTWRITEBYTECODE": "1"}, cwd=self.box)
        self._read(60)                                            # {"ready": true}

    def _read(self, timeout: float) -> dict:
        got: list[str] = []
        t = threading.Thread(target=lambda: got.append(self.proc.stdout.readline()), daemon=True)
        t.start(); t.join(timeout)
        if not got:
            self.stop()
            raise CadError(f"the shape took longer than {timeout:.0f} seconds")
        if not got[0]:
            self.stop()
            raise CadError("the geometry kernel gave up on that shape")
        return json.loads(got[0])

    def run(self, job: dict, timeout: float = TIMEOUT_S) -> dict:
        with self.lock:
            self._start()
            self.proc.stdin.write(json.dumps(job) + "\n"); self.proc.stdin.flush()
            try:
                return self._read(timeout)
            finally:
                self.used = time.monotonic()
                t = threading.Timer(IDLE_S + 1, self._retire)
                t.daemon = True
                t.start()

    def _retire(self) -> None:
        if self.lock.acquire(blocking=False):
            try:
                if time.monotonic() - self.used >= IDLE_S:
                    self.stop()
            finally:
                self.lock.release()

    def stop(self) -> None:
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            p.kill()
            p.wait(5)


_worker: _Worker | None = None


def worker() -> _Worker:
    global _worker
    if _worker is None:
        _worker = _Worker()
        import atexit
        atexit.register(lambda: (_worker.stop(), shutil.rmtree(_worker.box, ignore_errors=True)))
    return _worker


def build(code: str, title: str = "Model", folder: Path | None = None, views: bool = False) -> dict:
    """Run a checked script. Returns the worker's answer plus title, code, params and, with `folder`, the saved files."""
    why = refuse(code)
    if why:
        raise CadError(f"I won't run that script: {why}")
    w = worker()
    stl, step = w.box / "model.stl", w.box / "model.step"
    for f in (stl, step):
        f.unlink(missing_ok=True)
    res = w.run({"code": code, "views": views, **({"stl": str(stl), "step": str(step)} if folder else {})})
    if not res.get("ok"):
        raise CadError(res.get("error") or "it could not be built")
    res.update(title=title, code=code, params=params(code), files=[])
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"\s+", " ", re.sub(r"[^\w\- &'()]+", "", title)).strip()[:60] or "Model"
        for src in (step, stl):
            if src.exists():
                dst = folder / f"{name}{src.suffix}"
                shutil.move(str(src), dst); res["files"].append(str(dst))
        py = folder / f"{name}.py"
        py.write_text(code + "\n", encoding="utf-8"); res["files"].append(str(py))
    return res


def make(what: str, llm_json, before: str = "", folder: Path | None = None, printable: bool = False, tries: int = 3, say=lambda _t: None) -> dict:
    """Plain words -> a model. `before` is the script being changed. Failed attempts go back to the model with the reason."""
    err, code, title = "", "", what[:40]
    for k in range(tries):
        ask = HOWTO + (" It will be 3D printed: flat base, walls of 2 mm or more, nothing floating." if printable else "")
        ask += f"\n\nChange the script below like this: {what}\nKeep everything else, and its title if it still fits.\n\n{before}" if before else f"\n\nObject: {what}"
        if err:
            ask += f"\n\nYour last attempt failed: {err}\nIts code:\n{code}\nFix that and keep it simpler."
        d = llm_json(ask, "code", max_tokens=8000)
        title = str(d.get("title") or title)[:60]
        code = re.sub(r"^```\w*\n|\n?```$", "", str(d.get("code") or "").strip())
        say("Building the solid…" if not k else f"Trying another way ({k + 1} of {tries})…")
        try:
            return build(code, title, folder, views=True)
        except CadError as exc:
            err = str(exc)
    raise CadError(err)


def summary(res: dict) -> str:
    x, y, z = (f"{v:g}" for v in res["size"])
    cm3 = res["volume"] / 1000
    return f"{x} × {y} × {z} mm, {cm3:.1f} cm³" + (f", {res['solids']} pieces" if res.get("solids", 1) > 1 else "")


_VIEW_AT = {"front": (0, 1), "top": (0, 0), "right": (1, 1), "iso": (1, 0)}


def figure(res: dict, ink: str = "#e9ebee", dim: str = "#8f98a4") -> dict:
    """The four views as a Sketch Lab figure: real ink strokes, hidden edges dashed, three overall sizes."""
    X, Y, Z = res["size"]
    w = [X + 0.0, max(Y, X * .9, Y * .9)]
    cell = max(X, Y, Z) * 1.45
    k = 520 / cell
    paths, labels = [], []
    for name, (cx, cy) in _VIEW_AT.items():
        v = res.get("views", {}).get(name)
        if not v:
            continue
        ox, oy = 600 * cx + 290, 560 * cy + 270
        pts = [p for ln in v["seen"] for p in ln] or [[0, 0]]
        mx, my = (min(p[0] for p in pts) + max(p[0] for p in pts)) / 2, (min(p[1] for p in pts) + max(p[1] for p in pts)) / 2
        at = lambda p: [round(ox + (p[0] - mx) * k, 1), round(oy - (p[1] - my) * k, 1)]                       # noqa: E731
        for ln in v["seen"]:
            paths.append({"c": ink, "w": 2.4, "pts": [at(p) for p in ln]})
        for ln in v["hidden"]:
            for a, b in _dashes([at(p) for p in ln]):
                paths.append({"c": dim, "w": 1.2, "pts": [a, b]})
        lo, hi = oy + (max(p[1] for p in pts) - my) * k, ox + (max(p[0] for p in pts) - mx) * k
        labels.append({"x": ox - 34, "y": oy + (max(p[1] for p in pts) - min(p[1] for p in pts)) * k / 2 + 14, "text": name.capitalize() if name != "iso" else "", "c": dim, "size": 17})
        if name in ("front", "right"):
            across = X if name == "front" else Y
            y0 = lo - (max(p[1] for p in pts) - min(p[1] for p in pts)) * k - 26
            half = across * k / 2
            paths += [{"c": dim, "w": 1.2, "pts": [[ox - half, y0], [ox + half, y0]]}] + \
                     [{"c": dim, "w": 1.2, "pts": [[ox + s * half, y0 - 6], [ox + s * half, y0 + 6]]} for s in (-1, 1)]
            labels.append({"x": ox - 26, "y": y0 - 34, "text": f"{across:g}", "c": ink, "size": 18})
        if name == "front":
            x0 = hi + 26
            half = Z * k / 2
            paths += [{"c": dim, "w": 1.2, "pts": [[x0, oy - half], [x0, oy + half]]}] + \
                     [{"c": dim, "w": 1.2, "pts": [[x0 - 6, oy + s * half], [x0 + 6, oy + s * half]]} for s in (-1, 1)]
            labels.append({"x": x0 + 10, "y": oy - 14, "text": f"{Z:g}", "c": ink, "size": 18})
    del w
    return {"type": "figure", "w": 1190, "h": 1110, "title": f"{res['title']}, {summary(res)}", "paths": paths, "labels": [l for l in labels if l["text"]]}


def _dashes(pts, on: float = 7.0, off: float = 6.0):
    """A polyline cut into dashes (pairs of points)."""
    out, carry, draw = [], 0.0, True
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        d = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** .5
        t = 0.0
        while d > 0 and t < d:
            step = min((on if draw else off) - carry, d - t)
            if draw and step > .5:
                out.append(([round(x0 + (x1 - x0) * t / d, 1), round(y0 + (y1 - y0) * t / d, 1)],
                            [round(x0 + (x1 - x0) * (t + step) / d, 1), round(y0 + (y1 - y0) * (t + step) / d, 1)]))
            t += step; carry += step
            if carry >= (on if draw else off) - 1e-6:
                carry, draw = 0.0, not draw
    return out[:400]
