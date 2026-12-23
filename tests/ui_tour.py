"""Photograph every page of the hub, the orb and the overlays.

    python tests/ui_tour.py <folder> [width height]

Not a test by itself: somebody has to look. It does fail when a page raises,
and it lists labels whose text does not fit.
"""
import faulthandler
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = Path(sys.argv[1])
SIZE = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else None
OUT.mkdir(parents=True, exist_ok=True)
errors: list[str] = []
faulthandler.enable()                                    # so does a crash outside Python
faulthandler.dump_traceback_later(100, exit=True)      # a page that hangs says where
sys.excepthook = lambda *e: (errors.append(str(e[1])), traceback.print_exception(*e))


def to_log() -> None:
    """The pictures as text, where a job's log is all that can be fetched."""
    import base64
    import io

    import PIL.Image
    for f in sorted(OUT.glob("*.png")):
        im = PIL.Image.open(f).convert("RGB")
        im.thumbnail((900, 900))
        b = io.BytesIO(); im.save(b, "JPEG", quality=62)
        print(f"PICTURE {OUT.name}/{f.stem} {base64.b64encode(b.getvalue()).decode()}", flush=True)


def main() -> int:
    import ui as ui_mod
    from PyQt6.QtWidgets import QAbstractButton, QLabel
    import json
    if not ui_mod.API_FILE.exists():
        ui_mod.API_FILE.write_text(json.dumps({"gemini_api_key": "not-a-key", "gestures_enabled": False, "theme": "dark"}), "utf-8")
        made = True
    else:
        made = False
    try:
        ui = ui_mod.JarvisUI(str(ROOT / "face.png"))
        app, win = ui._app, ui._win
        if os.environ.get("TOUR_THEME"):
            win.set_theme(os.environ["TOUR_THEME"], save=False)          # switched live, as a user would

        def pump(s):
            end = time.monotonic() + s
            while time.monotonic() < end:
                app.processEvents(); time.sleep(0.005)

        def clipped(top, page):
            for w in top.findChildren(QLabel) + top.findChildren(QAbstractButton):
                if not w.isVisible() or not w.text() or "<" in w.text():
                    continue
                need = w.fontMetrics().horizontalAdvance(max(w.text().splitlines(), key=len).replace("&", ""))
                if not getattr(w, "wordWrap", lambda: False)() and need > w.width() + 2:
                    print(f"CLIPPED {page}: {w.text()[:50]!r} needs {need}, has {w.width()}")
        if SIZE:
            win.resize(*SIZE)
        for key in win.section_names():
            t0 = time.monotonic()
            try:
                win._apply_hub("show", key)
                if SIZE:
                    win.resize(*SIZE)
                opened = time.monotonic() - t0
                pump(8.0 if key == "overview" else 1.2)          # long enough for the reactor to load and power up
                if key == "overview":
                    print("REACTOR", "3D" if win.hud._web_ready else "painted", flush=True)
                print(f"PAGE {key}: opened in {opened * 1000:.0f} ms, {time.monotonic() - t0 - (8.0 if key == "overview" else 1.2):.1f} s late in all", flush=True)
                win.grab().save(str(OUT / f"hub-{key}.png"))
                clipped(win, key)
            except Exception:
                traceback.print_exc(); errors.append(key)
        try:
            win._close_section_overlays()
        except Exception:
            traceback.print_exc()
        ui.notify("Face ID", "Look at the camera.", key="faceid", timeout=20)
        pump(0.8)
        for i, w in enumerate(app.topLevelWidgets()):
            if w.isVisible() and w is not win and w.width() > 20:
                w.grab().save(str(OUT / f"top-{type(w).__name__}-{i}.png"))
        win._show_setup(); pump(0.4)
        win.grab().save(str(OUT / "setup.png"))
        win._overlay.hide()
        win._show_confirm_banner("Shut down the computer", "Unsaved work in other programs will be lost."); pump(0.4)
        win.grab().save(str(OUT / "confirm.png")); win._hide_confirm_banner()
        win._open_palette(); pump(0.4)
        win.grab().save(str(OUT / "palette.png")); win._palette.close_palette()
        win.orb.set_expanded(True); win.orb.push_log("You: what's on today?"); pump(1.0)
        win.orb.grab().save(str(OUT / "orb-details.png")); win.orb.set_expanded(False)
        panel = win._ask_panel(); panel.open_for("The mitochondrion is the powerhouse of the cell.", "Word"); pump(0.8)
        panel.grab().save(str(OUT / "ask.png")); panel.hide()
    finally:
        if made:
            ui_mod.API_FILE.unlink(missing_ok=True)
    print("ERRORS", errors)
    if os.environ.get("TOUR_TO_LOG"):
        to_log()
    sys.stdout.flush()
    os._exit(1 if errors else 0)


main()
