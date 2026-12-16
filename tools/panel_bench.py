"""What the hub's panels cost: open them one after another, then go back to the first.

    venv/bin/python tools/panel_bench.py [--json out.json] [--settle 4]

Uses the real window on the real GPU at 1% opacity (see ui_shots.build) with the
camera, microphone and network session stubbed. For each stage it reports the
memory macOS charges to JARVIS and its Chromium helpers together (physical
footprint, what Activity Monitor shows) and their combined CPU.

    --isolated   also time the alternative: one panel in a Python process of its own
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
TOUR = ("globe", "sketch", "camera", "command", "skills", "planner", "telemetry", "tasks")


def family(pid: int) -> list[int]:
    import psutil
    p = psutil.Process(pid)
    return [pid] + [c.pid for c in p.children(recursive=True)]


def _mb(text: str) -> float:
    m = re.match(r"([\d.]+)([KMGB]?)", text)
    return float(m.group(1)) * {"K": 1 / 1024, "M": 1, "G": 1024, "B": 1 / 1048576, "": 1 / 1048576}[m.group(2)] if m else 0.0


def cost(pids: list[int], seconds: float, pump) -> dict:
    """Footprint (MB) and mean CPU (% of one core) of these processes over `seconds`, while the app keeps running."""
    import psutil
    procs = []
    for p in pids:
        try:
            q = psutil.Process(p); t = q.cpu_times(); procs.append((q, t.user + t.system))
        except psutil.Error:
            pass
    t0 = time.monotonic()
    pump(seconds)
    cpu, dt = 0.0, time.monotonic() - t0
    for q, before in procs:
        try:
            t = q.cpu_times(); cpu += t.user + t.system - before
        except psutil.Error:
            pass
    args = [x for p in pids for x in ("-pid", str(p))]
    top = subprocess.Popen(["top", "-l", "1", *args, "-stats", "pid,mem,command"], stdout=subprocess.PIPE, text=True)
    while top.poll() is None:
        pump(0.05)
    rows = [l.split(None, 2) for l in top.stdout.read().splitlines() if re.match(r"\s*\d+\s+[\d.]+[KMGB]", l)]
    return {"mb": round(sum(_mb(r[1]) for r in rows)), "cpu": round(cpu / dt * 100, 1), "processes": len(rows)}


def isolated(name: str) -> dict:
    """The same page in a process of its own: start-up time to a painted page, and what it costs."""
    code = f"""
import sys, time; t0 = time.perf_counter()
sys.path.insert(0, {str(ROOT)!r}); sys.path.insert(0, {str(ROOT / 'tools')!r}); sys.argv = ['x']
import startup_bench as sb, ui_shots, panel_bench, json, os
q = sb._invisible()
import ui
v = __import__({'hub_globe' if name == 'globe' else 'hub_sketch'!r}).{'GlobeView' if name == 'globe' else 'SketchView'}()
v.resize(1100, 800); v.show()
while not getattr(v, '_ready', False) and time.perf_counter() - t0 < 30: ui_shots.pump(q, .02)
up = time.perf_counter() - t0
ui_shots.pump(q, 3)
print('RESULT' + json.dumps({{'ready_s': round(up, 2), **panel_bench.cost(panel_bench.family(os.getpid()), 4, lambda s: ui_shots.pump(q, s))}}), flush=True)
os._exit(0)
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    m = re.search(r"RESULT(\{.*\})", out.stdout)
    return json.loads(m.group(1)) if m else {"error": out.stderr[-400:]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", default="")
    ap.add_argument("--settle", type=float, default=4.0)
    ap.add_argument("--isolated", action="store_true")
    ap.add_argument("--close", action="store_true", help="close each tab before opening the next (builds that have tabs)")
    a = ap.parse_args()
    import ui_shots
    qapp, _ui, win = ui_shots.build(True)
    win._holo_fullscreen = lambda on: None
    win.resize(1470, 860)
    pump = lambda s: ui_shots.pump(qapp, s)                    # noqa: E731
    me = os.getpid()
    out: dict = {}

    def stage(label):
        pump(a.settle)
        out[label] = cost(family(me), 4.0, pump)
        print(f"{label:34s} {out[label]['mb']:6d} MB  {out[label]['cpu']:6.1f}% CPU  {out[label]['processes']} processes", flush=True)
    pump(3)
    stage("orb only, hub closed")
    win._apply_hub("show", "overview"); stage("hub: overview")
    for name in TOUR:
        t0 = time.monotonic()
        win._open_section(name)
        view = {"globe": "_globe_view", "sketch": "_sketch_view"}.get(name)
        if view:
            while not getattr(getattr(win, view, None), "_ready", True) and time.monotonic() - t0 < 20:
                pump(0.02)
        ms = (time.monotonic() - t0) * 1000
        stage(f"+ {name}")
        out[f"+ {name}"]["open_ms"] = round(ms)
        if a.close and hasattr(win, "panels"):
            win._open_section("overview")
            win.panels.close(name)
    win._open_section("overview"); stage("back to overview, all visited")
    win._apply_hub("hide"); stage("hub closed again")
    if hasattr(win, "panels"):                                 # what is left once the closed hub's pages have gone to sleep
        from hub_panels import HUB_SLEEP_S
        win.panels._doze(time.monotonic() + HUB_SLEEP_S + 1)
        stage(f"hub closed {HUB_SLEEP_S:.0f} s later")
    if a.isolated:
        for name in ("globe", "sketch"):
            out[f"isolated {name}"] = isolated(name); print("isolated", name, out[f"isolated {name}"], flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1))
    os._exit(0)


if __name__ == "__main__":
    main()
