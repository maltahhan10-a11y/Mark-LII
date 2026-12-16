"""Runs build123d, in a process of its own. Started by core/cad.py, never imported by JARVIS.

build123d brings the OpenCascade kernel: 380 MB and 1.6 s to import. Here it
costs that only while something is being modelled, and a kernel crash on a bad
shape ends this process, not JARVIS.

One JSON job per line on stdin, one JSON answer per line on stdout:
    {"code": "...", "stl": path, "step": path, "views": true}
 -> {"ok": true, "size": [x, y, z], "volume": mm3, "faces": n, "mesh": {...}, "edges": [...], "views": {...}}
"""
from __future__ import annotations

import base64
import json
import math
import sys


def _b64(values, code: str) -> str:
    from array import array
    return base64.b64encode(array(code, values).tobytes()).decode()


def _polyline(edge, tol: float, centre) -> list[float]:
    """Points along an edge: two for a line, enough for the curve to look round otherwise."""
    from build123d import GeomType
    n = 2 if edge.geom_type == GeomType.LINE else max(8, min(64, int(edge.length / max(tol * 6, 1e-6)) + 8))
    out = []
    for k in range(n):
        p = edge.position_at(k / (n - 1))
        out += [round(p.X - centre[0], 4), round(p.Y - centre[1], 4), round(p.Z - centre[2], 4)]
    return out


def _views(part, size) -> dict:
    """Front, top, right and isometric outlines, visible and hidden, as 2D polylines in millimetres."""
    from build123d import GeomType
    far = 10 * max(*size, 1.0)
    c = part.bounding_box().center()
    out = {}
    for name, eye, up in (("front", (0, -1, 0), (0, 0, 1)), ("top", (0, 0, 1), (0, 1, 0)), ("right", (1, 0, 0), (0, 0, 1)),
                          ("iso", (1, -1, .8), (0, 0, 1))):
        n = math.sqrt(sum(v * v for v in eye))
        at = tuple(a + far * v / n for a, v in zip((c.X, c.Y, c.Z), eye))
        seen, hidden = part.project_to_viewport(at, up, (c.X, c.Y, c.Z))
        lines = lambda es: [[[round(v, 3) for v in (p.X, p.Y)] for p in                                     # noqa: E731
                             (e.position_at(k / (m - 1)) for k in range(m))]
                            for e in es for m in [2 if e.geom_type == GeomType.LINE else 24]]
        out[name] = {"seen": lines(seen), "hidden": lines(hidden) if name != "iso" else []}
    return out


def build(job: dict) -> dict:
    import build123d as b
    ns: dict = {"__name__": "model", "math": math}
    exec(compile(job["code"], "model.py", "exec"), ns)          # noqa: S102  (checked by cad.refuse, and this process is sandboxed)
    part = ns.get("part") or ns.get("result") or ns.get("model")
    if part is None:
        parts = [v for v in ns.values() if isinstance(v, (b.BuildPart, b.Part, b.Compound, b.Solid))]
        part = parts[-1] if parts else None
    if isinstance(part, b.BuildPart):
        part = part.part
    if part is None or not getattr(part, "solids", lambda: [])():
        raise ValueError("the script did not leave a solid named `part`")
    if not part.is_valid:
        raise ValueError("the shape is not a valid solid (faces cross or leave a gap)")
    bb = part.bounding_box()
    size = [round(v, 2) for v in (bb.size.X, bb.size.Y, bb.size.Z)]
    centre = (bb.center().X, bb.center().Y, bb.min.Z)             # stands on the ground, centred
    tol = max(max(size) / 900, .01)
    verts, tris = part.tessellate(tol, .25)
    out = {"ok": True, "size": size, "volume": round(part.volume, 1), "area": round(part.area, 1), "faces": len(part.faces()),
           "solids": len(part.solids()), "triangles": len(tris),
           "mesh": {"p": _b64([c for v in verts for c in (v.X - centre[0], v.Y - centre[1], v.Z - centre[2])], "f"),
                    "i": _b64([i for t in tris for i in t], "I")},
           "edges": [_polyline(e, tol, centre) for e in part.edges()[:4000] if e.length > 1e-6]}
    if job.get("stl"):
        b.export_stl(part, job["stl"], tolerance=tol, angular_tolerance=.15)
    if job.get("step"):
        b.export_step(part, job["step"])
    if job.get("views"):
        out["views"] = _views(part, size)
    return out


def main() -> None:
    real, sys.stdout = sys.stdout, sys.stderr                       # a print() in the model must not break the protocol
    print(json.dumps({"ready": True}), file=real, flush=True)
    for line in sys.stdin:
        try:
            res = build(json.loads(line))
        except BaseException as exc:                                # noqa: BLE001  (whatever the model's script did)
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            at = exc.__traceback__
            row = None
            while at is not None:
                if at.tb_frame.f_code.co_filename == "model.py":
                    row = at.tb_lineno
                at = at.tb_next
            res = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}" + (f" (line {row})" if row else "")}
        print(json.dumps(res), file=real, flush=True)


if __name__ == "__main__":
    main()
