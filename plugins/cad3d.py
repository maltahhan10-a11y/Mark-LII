"""3D modelling beyond Blender: "model a phone stand", "make a 3D-printable
gear with 20 teeth", "design a desk lamp in OpenSCAD", "open it in FreeCAD".

Engines (auto picks the best one installed):
  build123d precise CAD inside JARVIS (core/cad.py): real solids with parameters
            -> .step, .stl and the script. Opens in Sketch Lab's 3D view, where
            the sizes can be changed and a dimensioned drawing put on the page
  builtin   always works: the model lays the object out from primitives
            (box, cylinder, cone, sphere, torus, tube, wedge) and JARVIS builds
            the mesh itself -> .obj (+ colours) and .stl
  openscad  precise CAD: the model writes OpenSCAD, rendered to .stl
  freecad   parametric CAD: FreeCAD Python (screened by the self-dev rails),
            exported to .step + .stl
Results land in ~/Documents/JARVIS/Models -- the Holo Desk's 3D MODEL display
shows the newest one -- and open in Blender / OpenSCAD / FreeCAD / Preview.
Installing OpenSCAD or FreeCAD (Homebrew) waits for your confirmation.
"""
import sys
import json
import math
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from core import cad

try:
    from plugins import _studio as S
except ImportError:
    import importlib.util as _u
    _s = _u.spec_from_file_location("plugins._studio", Path(__file__).with_name("_studio.py"))
    S = _u.module_from_spec(_s); _s.loader.exec_module(S)

APPS = {"openscad": ["/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD", "openscad"],
        "freecad": ["/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd", "/Applications/FreeCAD.app/Contents/MacOS/FreeCADCmd", "freecadcmd"],
        "blender": ["/Applications/Blender.app/Contents/MacOS/Blender", "blender"]}
if sys.platform == "win32":
    from core.opener import program as _program
    APPS = {"openscad": [_program("openscad", windows=("OpenSCAD*/openscad.com", "OpenSCAD*/openscad.exe"))],
            "freecad": [_program("freecadcmd", windows=("FreeCAD*/bin/freecadcmd.exe", "Programs/FreeCAD*/bin/freecadcmd.exe"))],
            "blender": [_program("blender", windows=("Blender Foundation/Blender*/blender.exe",))]}
    APPS = {k: [p for p in v if p] for k, v in APPS.items()}
WINGET = {"openscad": "OpenSCAD.OpenSCAD", "freecad": "FreeCAD.FreeCAD"}
CASKS = {"openscad": "openscad", "freecad": "freecad"}

PLUGIN = {
    "name": "model_3d",
    "description": (
        "3D MODELLING with CAD tools other than the Blender scene builder: action='create' (what, engine = auto | "
        "build123d | builtin | openscad | freecad, printable = true for 3D printing) makes a real .step/.stl model and shows it "
        "in Sketch Lab's 3D view; action='change' (what = 'make it 20 mm taller', 'add a cable slot') edits the last one; "
        "action='drawing' puts its dimensioned front/top/side views on the Sketch Lab page; "
        "action='open' (app = blender | openscad | freecad | preview) opens the last model there; action='engines' "
        "says what's installed; action='install' (engine) installs OpenSCAD/FreeCAD after the user confirms. For "
        "animated/rendered Blender scenes use the blender tool instead."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "create | change | drawing | open | engines | install"},
        "what": {"type": "STRING", "description": "the object to model, with sizes if known"},
        "engine": {"type": "STRING", "description": "auto | build123d | builtin | openscad | freecad"},
        "app": {"type": "STRING", "description": "blender | openscad | freecad | preview (for open)"},
        "printable": {"type": "BOOLEAN", "description": "make it a single solid suited to 3D printing"},
    }},
}
LAST: dict = {}
CAD: dict = {}                       # the last build123d model: script, parameters, views


def find(app: str) -> str | None:
    for c in APPS.get(app, []):
        if ("/" in c or "\\" in c) and Path(c).exists():
            return c
        if "/" not in c and shutil.which(c):
            return shutil.which(c)
    return None


# ── the built-in engine: primitives -> triangles ───────────────────────────
def _rot(rx, ry, rz):
    rx, ry, rz = (math.radians(a) for a in (rx, ry, rz))
    X = np.array([[1, 0, 0], [0, math.cos(rx), -math.sin(rx)], [0, math.sin(rx), math.cos(rx)]])
    Y = np.array([[math.cos(ry), 0, math.sin(ry)], [0, 1, 0], [-math.sin(ry), 0, math.cos(ry)]])
    Z = np.array([[math.cos(rz), -math.sin(rz), 0], [math.sin(rz), math.cos(rz), 0], [0, 0, 1]])
    return Z @ Y @ X


def _revolve(profile, seg):
    """A closed solid of revolution about Z from (r, z) points, bottom to top."""
    tris = []
    ang = [2 * math.pi * k / seg for k in range(seg)]
    ring = lambda r, z: [(r * math.cos(a), r * math.sin(a), z) for a in ang]
    rings = [ring(r, z) for r, z in profile]
    for a, b in zip(rings, rings[1:]):
        for k in range(seg):
            p0, p1, q0, q1 = a[k], a[(k + 1) % seg], b[k], b[(k + 1) % seg]
            tris += [(p0, p1, q1), (p0, q1, q0)]
    if profile[0][0] > 0:                                     # caps
        c = (0, 0, profile[0][1]); tris += [(c, rings[0][(k + 1) % seg], rings[0][k]) for k in range(seg)]
    if profile[-1][0] > 0:
        c = (0, 0, profile[-1][1]); tris += [(c, rings[-1][k], rings[-1][(k + 1) % seg]) for k in range(seg)]
    return tris


def primitive(p: dict, seg: int = 48) -> list:
    t, f = str(p.get("type", "box")).lower(), lambda k, d: float(p.get(k, d) or d)
    if t == "box" or t == "wedge":
        sx, sy, sz = [float(v) for v in (p.get("size") or [1, 1, 1])][:3]
        x, y, z = sx / 2, sy / 2, sz / 2
        v = [(-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z), (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)]
        if t == "wedge":                                       # a ramp: the top slopes down to the front
            v[4], v[5] = (-x, -y, -z), (x, -y, -z)
        faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
        return [tuple(v[i] for i in fc) for fc in faces]
    if t == "cylinder":
        r, h = f("radius", .5), f("height", 1)
        return _revolve([(r, -h / 2), (r, h / 2)], seg)
    if t == "cone":
        r1, r2, h = f("radius", .5), f("radius2", 0), f("height", 1)
        return _revolve([(r1, -h / 2), (max(r2, 0), h / 2)], seg)
    if t == "tube":
        ro, ri, h = f("radius", .5), f("inner_radius", .3), f("height", 1)
        return _revolve([(ri, h / 2), (ri, -h / 2), (ro, -h / 2), (ro, h / 2), (ri, h / 2)], seg)
    if t == "sphere":
        r, n = f("radius", .5), seg // 2
        return _revolve([(r * math.sin(math.pi * k / n), -r * math.cos(math.pi * k / n)) for k in range(n + 1)], seg)
    if t == "torus":
        R, r, n = f("radius", .5), f("tube", .15), 24
        prof = [(R + r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n)) for k in range(n + 1)]
        return _revolve(prof, seg)
    raise ValueError(f"unknown primitive {t}")


def mesh(parts: list[dict]) -> list[tuple[str, np.ndarray]]:
    """[(colour, triangles (n,3,3))] -- each part placed, turned and scaled."""
    out = []
    for p in parts[:400]:
        tri = np.array(primitive(p), dtype=float)
        tri *= np.array([float(s) for s in (p.get("scale") or [1, 1, 1])][:3])
        tri = tri @ _rot(*[float(a) for a in (p.get("rotation") or [0, 0, 0])][:3]).T
        tri += np.array([float(c) for c in (p.get("position") or [0, 0, 0])][:3])
        out.append((str(p.get("color") or "#b8c4d0"), tri))
    return out


def write_stl(groups, path: Path) -> int:
    tris = np.concatenate([t for _c, t in groups]) if groups else np.zeros((0, 3, 3))
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    with open(path, "wb") as fh:
        fh.write(b"JARVIS model_3d".ljust(80, b" ") + struct.pack("<I", len(tris)))
        for nv, t in zip(n, tris):
            fh.write(struct.pack("<12fH", *nv, *t[0], *t[1], *t[2], 0))
    return len(tris)


def write_obj(groups, path: Path) -> None:
    mtl, cols = path.with_suffix(".mtl"), {}
    lines, off = ["# JARVIS model_3d (Z up, millimetres)", f"mtllib {mtl.name}"], 1
    for k, (c, tris) in enumerate(groups):
        name = cols.setdefault(c, f"m{len(cols)}")
        lines += [f"o part{k}", f"usemtl {name}"] + [f"v {x:.5f} {y:.5f} {z:.5f}" for x, y, z in tris.reshape(-1, 3)]
        lines += [f"f {off + 3 * i} {off + 3 * i + 1} {off + 3 * i + 2}" for i in range(len(tris))]
        off += 3 * len(tris)
    path.write_text("\n".join(lines) + "\n")
    m = []
    for c, name in cols.items():
        h = c.lstrip("#")
        try:
            r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        except ValueError:
            r = g = b = .75
        m += [f"newmtl {name}", f"Kd {r:.3f} {g:.3f} {b:.3f}", "Ks 0.25 0.25 0.25", "Ns 60", ""]
    mtl.write_text("\n".join(m))


def plan_builtin(what: str, printable: bool) -> dict:
    return S.llm_json(
        "Lay out a 3D model from primitives. JSON only: {\"title\": \"...\", \"units\": \"mm\", \"parts\": [{\"name\": \"...\", "
        "\"type\": \"box|cylinder|cone|sphere|torus|tube|wedge\", \"size\": [x,y,z] (box/wedge), \"radius\": r, "
        "\"radius2\": r (cone top), \"inner_radius\": r (tube), \"tube\": r (torus), \"height\": h, \"position\": "
        "[x,y,z] (centre), \"rotation\": [rx,ry,rz] degrees, \"color\": \"#rrggbb\"}]}.\nZ is up; cylinders/cones/tubes "
        "run along Z. Use real proportions in millimetres; 5-120 parts; parts must touch/overlap where they join; "
        "use colours that suit the object." + (" It will be 3D printed: a flat base on z=0, no floating parts, walls >= 2 mm." if printable else "")
        + f"\nObject: {what}", "text", max_tokens=12000)


def build_builtin(what: str, printable: bool) -> dict:
    d = plan_builtin(what, printable)
    groups = mesh([p for p in d.get("parts") or [] if isinstance(p, dict)])
    if not groups:
        raise ValueError("the model laid out no parts")
    stl = S.out_path("Models", d.get("title") or what[:40], "stl")
    n = write_stl(groups, stl)
    obj = stl.with_suffix(".obj")
    write_obj(groups, obj)
    stl.with_suffix(".json").write_text(json.dumps(d, indent=1))
    return {"title": d.get("title") or what, "files": [stl, obj], "main": obj, "note": f"{len(groups)} parts, {n:,} triangles"}


# ── OpenSCAD / FreeCAD ─────────────────────────────────────────────────────
def build_openscad(what: str, printable: bool) -> dict:
    exe, err, code, title = find("openscad"), "", "", what[:40]
    for _ in range(3):
        d = S.llm_json("Write OpenSCAD for this object. JSON only: {\"title\": \"...\", \"code\": \"...\"}. Millimetres, "
                       "$fn=64, parametric variables at the top, a single manifold solid" + (", printable on a flat base" if printable else "")
                       + f".\nObject: {what}" + (f"\nThe last attempt failed:\n{err}\nCode:\n{code}" if err else ""), "code", max_tokens=8000)
        title, code = str(d.get("title") or title), S.strip_fences(str(d.get("code") or ""))
        scad = S.out_path("Models", title, "scad")
        scad.write_text(code)
        stl = scad.with_suffix(".stl")
        r = subprocess.run([exe, "-o", str(stl), str(scad)], capture_output=True, text=True, timeout=240)
        if r.returncode == 0 and stl.exists():
            return {"title": title, "files": [scad, stl], "main": stl, "note": "rendered with OpenSCAD"}
        err = (r.stderr or r.stdout)[-600:]
        scad.unlink(missing_ok=True)
    raise RuntimeError(f"OpenSCAD kept failing: {err[-160:]}")


def build_freecad(what: str, printable: bool) -> dict:
    from actions.self_dev import forbidden_in
    exe = find("freecad")
    d = S.llm_json("Write a FreeCAD (Part workbench) Python script for this object. JSON only: {\"title\": \"...\", "
                   "\"code\": \"...\"}. Build one Part shape named `shape` in millimetres; do NOT export, save, import os/sys/"
                   f"subprocess or touch files -- JARVIS adds the export.\nObject: {what}", "code", max_tokens=8000)
    title, code = str(d.get("title") or what[:40]), S.strip_fences(str(d.get("code") or ""))
    bad = forbidden_in(code) + (["file access"] if re.search(r"\bopen\(|\bos\.|\bsys\.|subprocess|shutil|pathlib", code) else [])
    if bad:
        raise RuntimeError(f"refused the generated FreeCAD script ({', '.join(sorted(set(bad)))})")
    step = S.out_path("Models", title, "step")
    stl = step.with_suffix(".stl")
    script = Path(tempfile.mkdtemp(prefix="jarvis-fc-")) / "build.py"
    script.write_text(f"import FreeCAD, Part, Mesh\n{code}\nshape.exportStep({str(step)!r})\n"
                      f"Mesh.Mesh(shape.tessellate(0.1)).write({str(stl)!r})\n")
    r = subprocess.run([exe, str(script)], capture_output=True, text=True, timeout=300)
    if not step.exists():
        raise RuntimeError(f"FreeCAD failed: {(r.stderr or r.stdout)[-160:]}")
    return {"title": title, "files": [step, stl], "main": stl, "note": "built in FreeCAD (STEP + STL)"}


# ── build123d: the default when it is installed ────────────────────────────
def _page(op: str, **kw) -> None:
    """Tell Sketch Lab's 3D view, if there is a hub to show it in."""
    try:
        from hub_sketch import request
        request("cad", do=op, **kw)
    except Exception:
        pass


def show(res: dict) -> None:
    _page("show", model={k: res.get(k) for k in ("title", "size", "volume", "faces", "solids", "mesh", "edges", "params", "files")},
          summary=cad.summary(res))


def build_b123d(what: str, printable: bool, before: str = "") -> dict:
    _page("busy", text="Working out the shape…")
    try:
        res = cad.make(what, S.llm_json, before=before, folder=S.OUT / "Models", printable=printable, say=lambda t: _page("busy", text=t))
    except Exception as exc:
        _page("failed", text=f"I couldn't build that: {str(exc)[:160]}")
        raise
    CAD.clear(); CAD.update(res)
    show(res)
    files = [Path(f) for f in res["files"]]
    return {"title": res["title"], "files": files, "main": next(f for f in files if f.suffix == ".stl"), "note": cad.summary(res)}


def resize(values: dict) -> dict:
    """New numbers for the last model's parameters: built again without asking the language model."""
    if not CAD.get("code"):
        raise RuntimeError("make a model first")
    res = cad.build(cad.with_params(CAD["code"], values), CAD["title"], S.OUT / "Models", views=True)
    CAD.clear(); CAD.update(res)
    LAST.update(title=res["title"], files=[Path(f) for f in res["files"]], main=next(Path(f) for f in res["files"] if f.endswith(".stl")))
    show(res)
    return res


def drawing() -> str:
    if not CAD.get("views"):
        return "Make a model first."
    from hub_sketch import request
    request("explain", image=None, question="", steps=[], blocks=[cad.figure(CAD)], answer="")
    return f"I've drawn {CAD['title']} on the Sketch Lab page with its sizes."


def open_in(app: str, path: Path) -> str:
    app = (app or "preview").lower()
    if app == "blender":
        exe = find("blender")
        if not exe:
            return "Blender isn't installed."
        op = "bpy.ops.wm.obj_import" if path.suffix == ".obj" else "bpy.ops.wm.stl_import"
        subprocess.Popen([exe, "--python-expr", f"import bpy; bpy.ops.wm.read_homefile(use_empty=True); {op}(filepath={str(path)!r})"])
        return f"Opening {path.name} in Blender."
    if app in ("openscad", "freecad"):
        if not find(app):
            return f"{app.title()} isn't installed -- say 'install {app}' and confirm, and I'll set it up."
        target = path.with_suffix(".scad") if app == "openscad" and path.with_suffix(".scad").exists() else path
        if sys.platform == "win32":
            exe = Path(find(app))
            window = exe.with_name("openscad.exe" if app == "openscad" else "FreeCAD.exe")
            subprocess.Popen([str(window if window.exists() else exe), str(target)])
        else:
            subprocess.Popen(["open", "-a", "OpenSCAD" if app == "openscad" else "FreeCAD", str(target)])
        return f"Opening {target.name} in {app.title()}."
    if sys.platform != "darwin":
        from core.opener import open_path
        return f"Showing {path.name}." if open_path(path) else f"Nothing here opens {path.suffix} files. It's at {path}."
    subprocess.Popen(["qlmanage", "-p", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"Showing {path.name} in Quick Look (drag to rotate)."


def run(parameters, player=None):
    p = parameters or {}
    action = str(p.get("action") or "create").lower()
    if action == "engines":
        have = [n for n in ("openscad", "freecad", "blender") if find(n)]
        return "3D engines: " + ("build123d (precise, with parameters), " if cad.available() else "") + "builtin (always)" + "".join(f", {n}" for n in have) + ". Not installed: " + (
            ", ".join(n for n in ("openscad", "freecad") if not find(n)) or "none") + "."
    if action == "install":
        eng = str(p.get("engine") or "openscad").lower()
        if eng not in CASKS:
            return "I can install openscad or freecad."
        if find(eng):
            return f"{eng.title()} is already installed."
        from core import confirm
        if sys.platform == "win32":
            cmd = ["winget", "install", "--id", WINGET[eng], "-e", "--silent", "--accept-package-agreements",
                   "--accept-source-agreements"]

            def install():
                subprocess.run(cmd, capture_output=True, timeout=1800)
                pattern = {"openscad": ("OpenSCAD*/openscad.com",), "freecad": ("FreeCAD*/bin/freecadcmd.exe",)}[eng]
                APPS[eng] = [p for p in [_program(eng, windows=pattern)] if p]
                return f"{eng.title()} installed." if find(eng) else f"Installing {eng} didn't finish."
            return confirm.request(f"install:{eng}", f"Install {eng.title()} (winget)", "Runs: " + " ".join(cmd), install)
        return confirm.request(f"install:{eng}", f"Install {eng.title()} (Homebrew)",
                               f"Runs: brew install --cask {CASKS[eng]}",
                               lambda: (subprocess.run(["brew", "install", "--cask", CASKS[eng]], capture_output=True, timeout=1800),
                                        f"{eng.title()} installed." if find(eng) else f"Installing {eng} didn't finish.")[1])
    if action == "open":
        if not LAST.get("main"):
            return "Make a model first."
        return open_in(str(p.get("app") or "preview"), LAST["main"])
    if action == "drawing":
        return drawing()
    what = str(p.get("what") or "").strip()
    if action == "change":
        if not CAD.get("code"):
            return "There is no model to change yet. Tell me what to make first."
        if not what:
            return "What should I change about it?"
        try:
            res = build_b123d(what, False, before=CAD["code"])
        except Exception as exc:
            return f"I couldn't change it: {str(exc)[:160]}. The model is as it was."
        LAST.update(res)
        return f"Changed “{res['title']}”. It is now {res['note']}."
    if not what:
        return "What should I model?"
    eng = str(p.get("engine") or "auto").lower()
    if eng == "auto":
        eng = "build123d" if cad.available() else "openscad" if find("openscad") else "builtin"
    if eng in ("openscad", "freecad") and not find(eng):
        return f"{eng.title()} isn't installed. I can use my built-in modeller instead, or install it if you confirm."
    try:
        res = {"build123d": build_b123d, "builtin": build_builtin, "openscad": build_openscad, "freecad": build_freecad}[eng](what, bool(p.get("printable")))
    except KeyError:
        return "Engines: build123d, builtin, openscad, freecad."
    except Exception as exc:
        return f"I couldn't model that: {str(exc)[:160]}"
    LAST.update(res)
    if eng == "build123d" and not p.get("app"):
        if player is not None and hasattr(player, "show_hub"):
            player.show_hub("sketch")
        names = ", ".join(str(q["name"]).replace("_", " ") for q in CAD.get("params", [])[:6])
        return (f"Modelled “{res['title']}”: {res['note']}. It's in Sketch Lab's 3D view" + (f", where you can change {names}" if names else "")
                + f". STEP and STL files are in {S.pretty(res['main'].parent)}.")
    open_in(str(p.get("app") or "preview"), res["main"])
    return (f"Modelled “{res['title']}” ({res['note']}) -- {', '.join(f.suffix.lstrip('.').upper() for f in res['files'])} in "
            f"{S.pretty(res['main'].parent)}; it's on the Holo Desk's 3D MODEL display too. Say 'open it in Blender' to edit.")
