"""A first start, before there is an API key: can a new user actually set it up?

    python tests/setup_run.py out.png

The setup card must be in the middle, above the reactor, and take a key.
"""
import base64
import faulthandler
import io
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
faulthandler.dump_traceback_later(60, exit=True)


def main() -> int:
    import ui as ui_mod
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QWidget
    from core import gestures
    started = []
    gestures.GestureEngine.start = lambda self: started.append(1) or True       # no camera in a test
    if ui_mod.API_FILE.exists():
        print("SETUP skipped: there are settings here")
        return 0
    jarvis = ui_mod.JarvisUI(str(ROOT / "face.png"))
    app, win, bad = jarvis._app, jarvis._win, []

    def run(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def check(when):
        card, cw = win._overlay, win.centralWidget()
        middle = card.geometry().center() - cw.rect().center()
        if middle.manhattanLength() > 4:
            bad.append(f"{when}: the card is {middle.x()},{middle.y()} from the middle")
        for fx in (0.05, 0.5, 0.95):
            for fy in (0.05, 0.5, 0.95):
                at = card.geometry().topLeft() + QPoint(int(card.width() * fx), int(card.height() * fy))
                hit = cw.childAt(at)
                if hit is not card and not card.isAncestorOf(hit):
                    bad.append(f"{when}: covered by {type(hit).__name__}")
    def seen(when):
        """What is on the screen itself, not what Qt says is on top."""
        if app.platformName() == "offscreen":
            return
        card = win._overlay
        win.raise_()
        win.activateWindow()
        run(1)
        blank = card.mapToGlobal(QPoint(card.width() // 2, int(card.height() * 0.66)))
        want = QColor(ui_mod.C.PANEL)
        got = app.primaryScreen().grabWindow(0, blank.x() - 40, blank.y() - 10, 80, 20).toImage()
        off = sum(max(abs(c.red() - want.red()), abs(c.green() - want.green()), abs(c.blue() - want.blue())) > 12
                  for c in (got.pixelColor(x, y) for x in range(0, got.width(), 4) for y in range(0, got.height(), 4)))
        print("SETUP", when, "on the screen:", "clear" if not off else f"{off} spots covered", flush=True)
        if off:
            bad.append(f"{when}: something is drawn over the card on the screen")

    try:
        run(4)
        check("at first")
        limit = time.time() + 15
        while win.hud._web is not None and not win.hud._web_ready and time.time() < limit:
            run(0.3)
        run(2)
        print("SETUP the reactor is", "3D" if win.hud._web_ready else "painted")
        top = [type(w).__name__ for w in win.findChildren(QWidget) if w.testAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop)]
        if top:
            bad.append(f"always drawn above every popup: {top}")
        seen("at first")
        win.grab().save(sys.argv[1])
        win.resize(1500, 900)
        run(1)
        check("after a resize")
        run(1)
        if started:
            bad.append("the camera was started before setup")
        win._overlay._key_input.setText("  not-a-key ")
        win._overlay._submit()
        run(2)
        if win._overlay is not None or not win._ready or json.loads(ui_mod.API_FILE.read_text("utf-8"))["gemini_api_key"] != "not-a-key":
            bad.append("the key was not taken")
        if not started:
            bad.append("the camera did not start after setup")
    finally:
        ui_mod.API_FILE.unlink(missing_ok=True)
    if os.environ.get("TOUR_TO_LOG"):
        import PIL.Image
        b = io.BytesIO()
        PIL.Image.open(sys.argv[1]).convert("RGB").save(b, "JPEG", quality=70)
        print(f"PICTURE setup {base64.b64encode(b.getvalue()).decode()}")
    print("SETUP", "FAILED: " + "; ".join(sorted(set(bad))) if bad else "PASSED")
    sys.stdout.flush()
    os._exit(1 if bad else 0)


raise SystemExit(main())
