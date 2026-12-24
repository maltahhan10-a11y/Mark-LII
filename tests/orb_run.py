"""Work the floating orb with hands that are not there.

    python tests/orb_run.py out.png

Opens Jarvis without a camera and plays gestures into it from another thread
at camera rate, through the same callbacks the real one uses. Checks what the
orb did, and prints how late a 20 ms timer on the window's thread fired.
JARVIS_REACTOR=anyway draws in 3D even without a graphics card.
"""
import base64
import faulthandler
import io
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
faulthandler.dump_traceback_later(100, exit=True)
FRAME = 1 / 30


def main() -> int:
    out = sys.argv[1]
    import ui as ui_mod
    from PyQt6.QtCore import QObject, QTimer, pyqtSignal
    from PyQt6.QtWidgets import QApplication
    from core import gestures
    gestures.GestureEngine.start = lambda self: True           # no camera, no thread
    cfg = json.loads(ui_mod.API_FILE.read_text("utf-8")) if ui_mod.API_FILE.exists() else None
    if cfg is None:
        ui_mod.API_FILE.write_text(json.dumps({"gemini_api_key": "not-a-key", "gestures_enabled": True, "theme": "dark"}), "utf-8")
    ui = ui_mod.JarvisUI(str(ROOT / "face.png"))
    app, win = ui._app, ui._win
    orb = win.orb
    win._start_gestures(force=True)
    eng = win._gesture_engine
    scr = QApplication.primaryScreen().availableGeometry()
    gaps, at, res, shots = [], [time.perf_counter()], {}, []

    def beat():
        now = time.perf_counter()
        gaps.append((now - at[0]) * 1000)
        at[0] = now
    timer = QTimer()
    timer.setTimerType(timer.timerType().PreciseTimer)
    timer.timeout.connect(beat)

    class Hop(QObject):
        go = pyqtSignal(object)
    hop = Hop()
    hop.go.connect(lambda f: f())

    def gui(f, wait=5.0):
        """Run `f` on the window's thread and bring back what it returns."""
        done, box = threading.Event(), []

        def call():
            try:
                box.append(f())
            except Exception as exc:
                box.append(exc)
            done.set()
        hop.go.emit(call)
        done.wait(wait)
        return box[0] if box else None

    def pose():
        """What the 3D reactor says it is doing; empty for the painted one."""
        done, box = threading.Event(), []
        if not orb._live3d:
            return {}

        def ask():
            orb._orb3d.page().runJavaScript("JSON.stringify(Object.assign(orb.pose(), orb.stats()))",
                                            lambda r: (box.append(r), done.set()))
        hop.go.emit(ask)
        done.wait(5)
        return json.loads(box[0]) if box and box[0] else {}

    def shot():
        gui(lambda: shots.append(orb.grab().toImage()))

    def frames(n, f):
        for i in range(n):
            f(i)
            time.sleep(FRAME)

    def play():
        limit = time.time() + 25
        while time.time() < limit and not orb._live3d and orb._orb3d is not None:
            time.sleep(0.2)
        time.sleep(3)
        gui(lambda: (orb.move(scr.center().x(), scr.center().y()), gaps.clear(), at.__setitem__(0, time.perf_counter()), timer.start(20)))
        res["look"] = "3D" if orb._live3d else "painted"
        # a hand comes into view and moves about: the reactor faces it
        frames(15, lambda i: eng._on_hand((0.8 * i / 15, -0.5 * i / 15, 0.0)))
        time.sleep(0.4)
        res["faces"] = pose()
        limit = time.time() + 5                                 # the hand stays put: it has to get there, however slowly this is drawn
        while orb._live3d and res["faces"].get("lookX", 0) <= 0.7 and time.time() < limit:
            time.sleep(0.2)
            res["faces"] = pose()
        shot()
        # pinch, move slowly, stop, let go
        x0 = gui(orb.x)
        eng._on_grip("one", True)
        frames(20, lambda i: eng._on_drag(-0.002, 0.0))
        frames(8, lambda i: eng._on_drag(0.0, 0.0))
        eng._on_grip("one", False)
        time.sleep(0.4)
        res["slow_drag"] = gui(orb.x) - x0
        # throw it at the right-hand edge
        path = []
        gui(lambda: orb.move(scr.right() - orb.width() - 520, orb.y()))
        eng._on_grip("one", True)
        clock = [time.monotonic() - FRAME]

        def swing(_):                                           # 1200 pixels a second by the clock, even where sleeps run long
            now = time.monotonic()
            eng._on_drag(1200 * (now - clock[0]) / (QApplication.primaryScreen().geometry().width() * 1.6), 0.0)
            clock[0] = now
        frames(8, swing)
        eng._on_grip("one", False)
        for _ in range(100):
            path.append(gui(orb.x))
            time.sleep(0.02)
        res["throw_peak"], res["throw_end"], res["edge"] = max(path), path[-1], scr.right() - gui(orb.width) + 13
        res["after_throw"] = pose()
        # both hands: turn it, grow it, open it, let go
        eng._on_grip("two", True)
        frames(12, lambda i: eng._on_twist(0.06))
        res["turned"] = pose().get("roll")
        frames(30, lambda i: eng._on_resize(1.06))
        time.sleep(0.8)
        res["scale"], res["open"] = round(gui(orb.scale), 2), pose().get("apart")
        shot()
        eng._on_grip("two", False)
        time.sleep(1.0)
        res["closed"] = pose().get("apart")
        eng._on_grip("two", True)
        frames(20, lambda i: eng._on_resize(0.93))
        eng._on_grip("two", False)
        eng._on_hand(None)
        gui(lambda: win._on_gesture("dismiss", "right"))
        gui(lambda: win._on_dial_feedback("volume 64%"))
        time.sleep(0.8)
        shot()
        gui(lambda: win._on_gesture("halt", ""))
        time.sleep(2.2)
        res["rest"] = pose()
        limit = time.time() + 8                                 # drawn by a processor, orders reach the page late
        while res["rest"].get("flip") and time.time() < limit:
            time.sleep(0.3)
            res["rest"] = pose()
        res["still"] = not gui(lambda: orb._glide.isActive())
        saved = json.loads(ui_mod.API_FILE.read_text("utf-8")).get("orb_pos")
        res["saved"] = saved == [gui(orb.x), gui(orb.y)]
        hop.go.emit(finish)

    def finish():
        late = sorted(gaps)
        res.update(median_ms=round(late[len(late) // 2], 1), p99_ms=round(late[int(len(late) * 0.99)], 1), worst_ms=round(late[-1], 1))
        if cfg is None:
            ui_mod.API_FILE.unlink()
        else:
            ui_mod.API_FILE.write_text(json.dumps(cfg, indent=4), "utf-8")
        print("ORB", json.dumps(res), flush=True)
        import PIL.Image
        side = 460
        sheet = PIL.Image.new("RGB", (side * len(shots), side), "#16181d")
        for i, im in enumerate(shots):
            im = im.convertToFormat(im.Format.Format_RGBA8888)
            p = PIL.Image.frombytes("RGBA", (im.width(), im.height()), im.constBits().asstring(im.sizeInBytes()), "raw", "RGBA", im.bytesPerLine())
            p.thumbnail((side, side))
            sheet.paste(p, (side * i, 0), p)
        sheet.save(out)
        if os.environ.get("TOUR_TO_LOG"):
            b = io.BytesIO()
            sheet.save(b, "JPEG", quality=75)
            print(f"PICTURE orb/{Path(out).stem} {base64.b64encode(b.getvalue()).decode()}", flush=True)
        bad = []

        def need(ok, what):
            if not ok:
                bad.append(what)
        for i, im in enumerate(shots):                  # the reactor is really there, at each size, even edge on
            box = min(im.width(), im.height()) * (168 / 218)
            hit = sum(im.pixelColor(int(box * (.30 + .05 * x)), int(box * (.30 + .05 * y))).alpha() > 60 for x in range(9) for y in range(9))
            need(hit >= 9, f"picture {i} has no reactor in it ({hit})")
        need(res["slow_drag"] < -20, "a slow drag was lost")
        need(res["throw_peak"] >= res["edge"] - 25, "the throw never reached the edge")
        need(res["throw_end"] < res["throw_peak"] - 10, "it did not bounce")
        need(res["scale"] > 2.5, "two hands did not grow it")
        need(res["still"], "it never came to rest")
        need(res["saved"], "its place was not saved")
        if res["look"] == "3D":
            need(res["faces"].get("lookX", 0) > 0.5, "it did not face the hand")
            need(abs((res["turned"] or 0)) > 0.4, "it did not turn with two hands")
            need((res["open"] or 0) > 0.8, "it did not open")
            need((res["closed"] or 0) < 0.05, "it did not close")
            need(res["rest"].get("flip") == 0, "it is still flipping")
        print("ORB", "FAILED: " + "; ".join(bad) if bad else "PASSED", flush=True)
        os._exit(1 if bad else 0)

    QTimer.singleShot(500, lambda: threading.Thread(target=play, daemon=True).start())
    app.exec()
    return 1


raise SystemExit(main())
