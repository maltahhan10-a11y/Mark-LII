"""Pictures of every hub panel, without putting anything on screen.

    venv/bin/python tools/ui_shots.py --out DIR [--views reactor,globe] [--theme light] [--voice ultron] [--size 1470x900] [--offscreen]

Real windows on the real GPU at 1% opacity, so the WebGL pages draw too. The
camera, microphone, hotkeys, location, reminders, config writes and the voice
session are stubbed, as in startup_bench.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))


def build(native: bool = True, config: dict | None = None):
    """The real MainWindow with every side effect stubbed. Returns (qapp, ui module, window)."""
    import startup_bench as sb
    os.environ.setdefault("MARKLII_NO_LOCAL", "1")
    if not native:
        sb._offscreen()
    os.chdir(ROOT)
    if native:
        qapp = sb._invisible()
    else:
        from PyQt6 import QtWebEngineWidgets                  # noqa: F401
        from PyQt6.QtWidgets import QApplication
        qapp = QApplication(["shots"])
    import overlay
    import ui
    overlay.raise_above_menubar = lambda *_a, **_k: True
    if config:
        real = ui._read_full_config
        ui._read_full_config = lambda: {**real(), **config}
    for name in ("ui", "hub_nav", "hub_panels", "hub_theme"):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, "_write_config_key"):
            m._write_config_key = lambda *_a, **_k: None
    from core import geo, hotkey, scheduler
    hotkey.HotkeyHub.start = lambda self: True
    geo.locator = lambda: type("L", (), {"start": lambda s: None})()
    scheduler.get().start = lambda *_a, **_k: None
    ui.MainWindow._authorise_camera = lambda self: None
    ui.MainWindow._start_gestures = lambda self, *a, **k: None
    ui.MainWindow._check_config = lambda self: True
    if not native:
        overlay.FloatingOrb._init_3d = lambda self: setattr(self, "_orb3d", None)
        ui.HudCanvas._init_web = lambda self: None
    win = ui.MainWindow(str(ROOT / "face.png"))
    win._ready = True
    return qapp, ui, win


def pump(qapp, seconds: float) -> None:
    """Run the app for a while. Also carries out deleteLater(), which processEvents() alone
    leaves for an event loop this script never enters: without it nothing closed is ever freed."""
    from PyQt6.QtCore import QCoreApplication, QEvent
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        time.sleep(0.004)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--views", default="overview,tasks,screen,camera,globe,skills,command,planner,telemetry,sketch")
    ap.add_argument("--sections", default="", help="overlay sections too: settings,memory,plugins,audio")
    ap.add_argument("--theme", default="")
    ap.add_argument("--accent", default="")
    ap.add_argument("--voice", default="", help="jarvis, edith or ultron: the hub wears the look of the voice")
    ap.add_argument("--level", type=float, default=0.0, help="how loud somebody is talking, 0 to 1")
    ap.add_argument("--size", default="1470x900")
    ap.add_argument("--wait", type=float, default=2.5)
    ap.add_argument("--offscreen", action="store_true")
    a = ap.parse_args()
    cfg = {k: v for k, v in (("theme", a.theme), ("ui_color", a.accent)) if v}
    if a.voice:
        from core import voices
        voices.use(a.voice)
    qapp, ui, win = build(not a.offscreen, cfg)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    w, h = (int(x) for x in a.size.split("x"))
    win._holo_fullscreen = lambda on: None                    # stay at the asked size
    win.resize(w, h)
    win.show()
    for line in ("SYS: JARVIS online.", "You: what's on my calendar today?",
                 "JARVIS: Two things. Physics at ten, then the design review at three.",
                 "SYS: Weather: 24 degrees, clear.", "You: open the globe", "JARVIS: Here it is."):
        win._log_sig.emit(line)
    for name in [v for v in (a.views + "," + a.sections).split(",") if v]:
        win._open_section(name)
        if hasattr(win, "_spotlight"):
            win._spotlight.hide()
        pump(qapp, a.wait)
        for i in range(24 if a.level else 0):                 # a voice, so that whatever follows one is seen doing it
            loud = a.level * (.45 + .55 * abs(__import__("math").sin(i * .9)))
            win.hud.set_audio_level(loud); win._trace.feed(loud)
            pump(qapp, .035)
        win.grab().save(str(out / f"{name}.png"))
        print("saved", name, flush=True)
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
