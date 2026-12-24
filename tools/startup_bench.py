"""How smooth is JARVIS's startup? Runs the real UI, off screen, and times it.

    venv/bin/python tools/startup_bench.py [--seconds 9] [--no-web] [--json out.json]

Nothing is shown and nothing leaves the Mac: the window system is Qt's
offscreen one at the laptop's real size and pixel density, and the camera,
microphone, hotkeys, location, config writes, reminders and network session
are stubbed. What is left is the work that competes with the startup
animation: building the interface, loading plugins, warming modules, painting.

It reports when the first frame of the boot sequence lands, how far apart its
frames are, and every stretch the interface thread was blocked, with the code
that blocked it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

T0 = time.perf_counter()
ROOT = Path(__file__).resolve().parent.parent


def _args():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seconds", type=float, default=9.0, help="how long to watch after the UI is up")
    ap.add_argument("--stall", type=float, default=33.0, help="report interface-thread gaps longer than this (ms)")
    ap.add_argument("--no-web", action="store_true", help="leave out the WebGL pages")
    ap.add_argument("--native", action="store_true",
                    help="real macOS windows and GPU, kept 99%% transparent and click-through")
    ap.add_argument("--full", action="store_true", help="also load the local 4B router, as a real launch does")
    ap.add_argument("--json", default="", help="also write the numbers here")
    return ap.parse_args()


def _offscreen(width=1470, height=956, dpr=2.0) -> None:
    """Qt's offscreen platform, pretending to be a 13-inch MacBook Air."""
    cfg = Path(tempfile.mkdtemp(prefix="jarvis-bench-")) / "screen.json"
    cfg.write_text(json.dumps({"synchronousWindowSystemEvents": False, "windowFrameMargins": False, "screens": [{
        "name": "air", "x": 0, "y": 0, "width": width, "height": height,
        "logicalDpi": 72, "logicalBaseDpi": 72, "dpr": dpr}]}))
    # Qt splits this at colons, so a Windows path (C:...) cannot be in it.
    os.environ["QT_QPA_PLATFORM"] = "offscreen" if os.name == "nt" else f"offscreen:configfile={cfg}"
    os.environ.setdefault("MARKLII_NO_LOCAL", "1")


def _invisible():
    """Every window is 99% transparent and ignores the mouse, and the app never
    takes focus or a Dock icon: real windows on the real GPU, nothing to see."""
    from PyQt6 import QtWebEngineWidgets                      # noqa: F401  (before the app exists)
    from PyQt6.QtCore import QEvent, QObject, Qt
    from PyQt6.QtWidgets import QApplication, QWidget
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    qapp = QApplication(sys.argv)
    import AppKit
    AppKit.NSApp.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)

    class Hide(QObject):
        def eventFilter(self, o, e):
            if e.type() in (QEvent.Type.Show, QEvent.Type.Paint) and isinstance(o, QWidget) and o.isWindow():
                if o.windowOpacity() > 0.02:
                    o.setWindowOpacity(0.01)                  # 0 would count as hidden, and macOS stops painting it
                if not o.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents) and o.windowHandle():
                    o.windowHandle().setFlag(Qt.WindowType.WindowTransparentForInput, True)
            return False
    qapp._hide = Hide()
    qapp.installEventFilter(qapp._hide)
    return qapp                                               # keep it: PyQt deletes an unowned QApplication


class Watch:
    """Samples the interface thread; a gap between beats is a stall."""

    def __init__(self, stall_ms: float):
        self.stall = stall_ms / 1000
        self.beat = time.perf_counter()
        self.gaps: list[tuple[float, float, str]] = []      # (when, length, what)
        self._stack = ""
        self._ident = threading.get_ident()
        self._stop = False
        threading.Thread(target=self._sample, daemon=True).start()

    def tick(self) -> None:
        now = time.perf_counter()
        gap = now - self.beat
        if gap > self.stall:
            self.gaps.append((self.beat - T0, gap, self._stack or "(not caught: the GIL or a native call)"))
        self.beat, self._stack = now, ""

    def _sample(self) -> None:
        while not self._stop:
            time.sleep(0.004)
            if time.perf_counter() - self.beat > self.stall * 0.6 and not self._stack:
                self._stack = self._where()

    def _where(self) -> str:
        """The innermost project frames, by walking -- never keeping a frame
        alive, which would keep its QPainter alive past its paintEvent."""
        out, fr = [], sys._current_frames().get(self._ident)
        while fr is not None and len(out) < 3:
            f = fr.f_code.co_filename
            if f.startswith(str(ROOT)) and "/venv/" not in f and "startup_bench" not in f:
                out.append(f"{Path(f).name}:{fr.f_lineno} {fr.f_code.co_name}")
            fr = fr.f_back
        return " < ".join(out)


def main() -> int:
    a = _args()
    if not a.native:
        _offscreen()
        a.no_web = True                                       # Chromium has no GPU surface off screen
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    sys.argv = ["jarvis-bench"]
    marks: dict[str, float] = {}
    mark = lambda k: marks.setdefault(k, time.perf_counter() - T0)

    from core import boot
    stats_file = Path(tempfile.mkdtemp(prefix="jarvis-bench-")) / "boot.json"
    if a.native:                                              # the start-up screen, as main.py launches it
        os.environ["JARVIS_BOOT_STATS"] = str(stats_file)
        cfg = json.loads((ROOT / "config" / "api_keys.json").read_text())
        boot.launch([sys.executable, "-E", "-s", str(boot.SCREEN), json.dumps(
            {"ghost": True, "sound": False, "accent": cfg.get("ui_color"), "orb_pos": cfg.get("orb_pos"),
             "orb_scale": cfg.get("orb_scale", 1.0)})])
        marks["start-up screen launched"] = time.perf_counter() - T0
        boot.on_landed(lambda: mark("finale"))
    import main as app
    mark("imports done")
    import overlay, ui                                       # noqa: E401

    # ── no side effects ───────────────────────────────────────────────────
    overlay.raise_above_menubar = lambda *_a, **_k: True      # a native window call: crashes off screen
    for mod in (ui, sys.modules.get("hub_nav")):
        if mod is not None and hasattr(mod, "_write_config_key"):
            mod._write_config_key = lambda *_a, **_k: None
    from core import geo, hotkey, scheduler
    hotkey.HotkeyHub.start = lambda self: True
    geo.locator = lambda: type("L", (), {"start": lambda s: None})()
    scheduler.get().start = lambda *_a, **_k: None
    ui.MainWindow._authorise_camera = lambda self: None
    from core import gestures
    def tracker(self):                                        # the real tracker, minus the camera
        import cv2                                            # noqa: F401
        import mediapipe                                      # noqa: F401
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision
        opts = vision.HandLandmarkerOptions(base_options=mp_python.BaseOptions(
            model_asset_path=str(gestures.ensure_model()), delegate=mp_python.BaseOptions.Delegate.CPU))
        self._bench = vision.HandLandmarker.create_from_options(opts)
        mark("hand tracking ready")
    gestures.GestureEngine._run = tracker
    import sounddevice
    sounddevice.play = lambda *_a, **_k: None
    if a.no_web:
        overlay.FloatingOrb._init_3d = lambda self: setattr(self, "_orb3d", None)
        ui.HudCanvas._init_web = lambda self: None

    from PyQt6.QtCore import QTimer
    frames: list[tuple[float, float]] = []                    # boot sequence: (when, paint cost)
    from plugins import boot_cinematic                        # the registry loads its own copy
    _cls_seen = set()

    def hook_cinematic():
        mod = sys.modules.get("plugins.boot_cinematic", boot_cinematic)
        cls = mod.Cinematic
        if cls in _cls_seen:
            return
        _cls_seen.add(cls)
        orig = cls.paintEvent

        def paint(self, ev):
            t = time.perf_counter()
            orig(self, ev)
            frames.append((t - T0, time.perf_counter() - t))
            mark("first animation frame")
        cls.paintEvent = paint

    if a.native:
        _keep = _invisible()                                  # noqa: F841
    jarvis = app.JarvisUI(str(ROOT / "face.png"))
    mark("interface built")
    boot.step("interface")
    w = Watch(a.stall)
    beat = QTimer(); beat.timeout.connect(w.tick); beat.start(4)

    def runner():
        import asyncio
        j = app.JarvisLive(jarvis)
        jarvis._win._hook = QTimer.singleShot
        jarvis.plugins.gui(hook_cinematic)
        mark("plugins loaded")

        async def go():
            from core.integration_accel import configured_integrations, load_config
            import importlib
            def warm():                                       # the same imports, none of the network checks
                for m, _l in configured_integrations(load_config()):
                    try:
                        importlib.import_module(m)
                    except Exception:
                        pass
            threading.Thread(target=warm, daemon=True).start()
            if a.full and app._LOCAL_ROUTER:
                from brain import local_brain
                def brain():
                    local_brain.get().load()
                    mark("local brain loaded")
                from core.background import when_quiet
                when_quiet(brain, name="LocalBrain", delay=8.0, need_gb=4.0)
            j._build_config()
            mark("voice session configured")
            await asyncio.sleep(0.6)                          # stands in for the connection itself
            boot.step("voice", "ok", "connected")
        asyncio.run(go())

    hook_cinematic()
    threading.Thread(target=runner, daemon=True).start()
    QTimer.singleShot(int(a.seconds * 1000), jarvis._app.quit)
    jarvis._app.exec()

    gaps = [b[0] - x[0] for x, b in zip(frames, frames[1:])]
    cost = sorted(c for _t, c in frames)
    pct = lambda xs, q: sorted(xs)[min(len(xs) - 1, int(len(xs) * q))] * 1000 if xs else 0.0
    helper = {}
    if stats_file.exists():
        h = json.loads(stats_file.read_text())
        g = h["gaps_s"]
        helper = {"first_frame_s": round(marks["start-up screen launched"] + h["first_frame_s"], 2), "frames": len(g) + 1,
                  "fps": round(len(g) / sum(g), 1), "gap_ms_p95": round(pct(g, .95), 1), "gap_ms_max": round(max(g) * 1000, 1),
                  "dropped_over_33ms": sum(x > .0335 for x in g)}
    out = {"start_up_screen": helper, "marks_s": {k: round(v, 3) for k, v in marks.items()},
           "animation": {"frames": len(frames), "fps": round(1 / (sum(gaps) / len(gaps)), 1) if gaps else 0,
                         "paint_ms_p50": round(pct(cost, .5), 1), "paint_ms_p95": round(pct(cost, .95), 1),
                         "gap_ms_p95": round(pct(gaps, .95), 1), "gap_ms_max": round(max(gaps, default=0) * 1000, 1),
                         "dropped_over_33ms": sum(g > .0335 for g in gaps)},
           "stalls": {"count": len(w.gaps), "total_ms": round(sum(g for _a, g, _s in w.gaps) * 1000),
                      "worst_ms": round(max((g for _a, g, _s in w.gaps), default=0) * 1000)}}
    print("\n=== startup ===")
    print(json.dumps(out, indent=1))
    for at, g, stack in sorted(w.gaps, key=lambda x: -x[1])[:14]:
        print(f"  {at:6.2f}s  blocked {g * 1000:6.0f} ms  {stack}")
    if a.json:
        Path(a.json).write_text(json.dumps({**out, "gaps": w.gaps}, indent=1))
    sys.stdout.flush()
    os._exit(0)                                               # Chromium's teardown is not what we measure


if __name__ == "__main__":
    main()
