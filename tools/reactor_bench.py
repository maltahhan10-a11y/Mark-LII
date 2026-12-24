"""What the reactor costs to draw, in the same web view JARVIS uses.

    venv/bin/python tools/reactor_bench.py [--page orb3d/exploded.html] [--views orb,hub] [--eco] [--json out.json]

A real window on the real GPU at 1% opacity, never in front and never clickable. For every state it
reports how often a frame was drawn, how long the page's own code took, how long the GPU took, how many
draw calls a frame needs, and the CPU and memory of the page's processes. Works on any page that answers
to window.orb, so an old build can be measured next to a new one.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
SIZES = {"orb": (188, 188), "orb-big": (489, 489), "hub": (1000, 760)}
STATES = ("idle", "listening", "thinking", "speaking", "error", "sleeping")

# Put in before the page's own code: every animation frame that draws is timed on both sides.
WATCH = r"""(() => {
  const F = window.__frames = {at: [], js: [], gpu: [], calls: [], on: true}, ctx = [];
  const get = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (kind, ...a) {
    const gl = get.call(this, kind, ...a);
    if (gl && /webgl2/.test(kind) && !gl.__seen) {
      gl.__seen = true; gl.__t = gl.getExtension('EXT_disjoint_timer_query_webgl2'); gl.__n = 0; gl.__wait = []; ctx.push(gl);
      for (const k of ['drawArrays', 'drawElements', 'drawArraysInstanced', 'drawElementsInstanced']) {
        const f = gl[k].bind(gl);
        gl[k] = (...b) => {
          if (!gl.__n++ && gl.__t && F.on && F.inFrame && gl.__wait.length < 4) { gl.__q = gl.createQuery(); gl.beginQuery(gl.__t.TIME_ELAPSED_EXT, gl.__q); }
          return f(...b);
        };
      }
    }
    return gl;
  };
  const raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = cb => raf(t => {
    const before = ctx.map(g => g.__n = 0), t0 = performance.now(); F.inFrame = true;
    cb(t); F.inFrame = false;
    const js = performance.now() - t0; let n = 0;
    for (const g of ctx) {
      n += g.__n;
      if (g.__q) { g.endQuery(g.__t.TIME_ELAPSED_EXT); g.__wait.push(g.__q); g.__q = null; }
      g.__wait = g.__wait.filter(q => {
        if (!g.getQueryParameter(q, g.QUERY_RESULT_AVAILABLE)) return true;
        if (!g.getParameter(g.__t.GPU_DISJOINT_EXT)) F.gpu.push(g.getQueryParameter(q, g.QUERY_RESULT) / 1e6);
        g.deleteQuery(q); return false;
      });
    }
    if (n) { F.at.push(t0); F.js.push(js); F.calls.push(n); }
  });
})();"""
READ = """(() => { const F = __frames, s = a => [...a].sort((x, y) => x - y), q = (a, p) => a.length ? s(a)[Math.min(a.length - 1, Math.floor(a.length * p))] : null,
  gap = F.at.slice(1).map((x, i) => x - F.at[i]);
  return JSON.stringify({frames: F.at.length, fps: F.at.length > 1 ? (F.at.length - 1) / (F.at[F.at.length - 1] - F.at[0]) * 1000 : 0, gap50: q(gap, .5), gap95: q(gap, .95), gap99: q(gap, .99), js50: q(F.js, .5), js95: q(F.js, .95),
    gpu50: q(F.gpu, .5), gpu95: q(F.gpu, .95), calls: q(F.calls, .5)}); })()"""
CLEAR = "for (const k of ['at', 'js', 'gpu', 'calls']) __frames[k].length = 0"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--page", default=str(ROOT / "orb3d" / "exploded.html"))
    ap.add_argument("--views", default="orb,hub")
    ap.add_argument("--states", default=",".join(STATES))
    ap.add_argument("--seconds", type=float, default=5)
    ap.add_argument("--eco", action="store_true")
    ap.add_argument("--js", default="", help="run this once the page is up, for example orb.explode(true)")
    ap.add_argument("--json", default="")
    ap.add_argument("--shots", default="", help="save what each state looks like in this folder")
    a = ap.parse_args()
    import startup_bench
    from panel_bench import cost, family
    from ui_shots import pump
    qapp = startup_bench._invisible()
    from PyQt6.QtCore import Qt, QUrl
    from PyQt6.QtGui import QColor
    from PyQt6.QtWebEngineCore import QWebEngineScript
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QWidget
    run = lambda s: pump(qapp, s)                                # noqa: E731
    out: dict = {}
    for view in a.views.split(","):
        win = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        win.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        win.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        win.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        win.setWindowOpacity(0.01)
        win.resize(*SIZES[view])
        v = QWebEngineView(win)
        v.page().setBackgroundColor(QColor(0, 0, 0, 0))
        s = QWebEngineScript()
        s.setSourceCode(WATCH)
        s.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        s.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        v.page().scripts().insert(s)
        v.resize(win.size())
        url = QUrl.fromLocalFile(str(Path(a.page).resolve()))
        if view == "hub":
            url.setQuery("hub")
        v.setUrl(url)
        win.show()

        def js(code):
            box: list = []
            v.page().runJavaScript(code, box.append)
            for _ in range(400):
                if box:
                    return box[0]
                run(.01)
            return None
        run(4)
        js(f"orb.setPower({{eco: {str(a.eco).lower()}, paused: false, calm: false}}); 1")
        if a.js:
            js(a.js + "; 1")
            run(2.5)
        for state in a.states.split(","):
            js(f"orb.setLevel(0); orb.setState({state!r}); 1")
            run(2.5)
            js(CLEAR + "; 1")
            used, t = None, 0.0
            level = .0
            # A voice: the level changes about as often as the sound loop reports it.
            def talk(sec):
                nonlocal t, level
                import math
                import time
                end = time.monotonic() + sec
                while time.monotonic() < end:
                    if state in ("speaking",):
                        t += .05
                        level = abs(math.sin(t * 3.1)) * (.5 + .4 * math.sin(t * .9))
                        v.page().runJavaScript(f"orb.setLevel({level:.2f})")
                    run(.05)
            used = cost(family(os.getpid()), a.seconds, talk)
            got = json.loads(js(READ) or "{}")
            row = {**got, **used}
            out[f"{view} {state}"] = row
            f = lambda x: "  n/a" if x is None else f"{x:5.2f}"          # noqa: E731
            print(f"{view:8s} {state:10s} {row['fps']:5.1f} fps  gap95 {f(got.get('gap95'))} ms  page {f(got.get('js50'))}/{f(got.get('js95'))} ms  "
                  f"gpu {f(got.get('gpu50'))}/{f(got.get('gpu95'))} ms  {got.get('calls')} draws  {used['cpu']:5.1f}% CPU  {used['mb']} MB", flush=True)
            if a.shots:
                Path(a.shots).mkdir(parents=True, exist_ok=True)
                v.grab().save(str(Path(a.shots) / f"{view}-{state}.png"))
        js("orb.setLevel(0); 1")
        v.setParent(None)
        v.deleteLater()
        win.close()
        run(1)
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
