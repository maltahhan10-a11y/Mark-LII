"""Open Jarvis, watch the reactor for a while, and measure how the window feels.

    python tests/reactor_run.py out.png [seconds]

Prints how late a 20 ms timer on the window's own thread fires (what a click
would wait for) and what the reactor says about itself. JARVIS_REACTOR=anyway
draws it even without a graphics card.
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
    out, seconds = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 15
    import ui as ui_mod
    from PyQt6.QtCore import QTimer
    made = not ui_mod.API_FILE.exists()
    if made:
        ui_mod.API_FILE.write_text(json.dumps({"gemini_api_key": "not-a-key", "gestures_enabled": False, "theme": "light"}), "utf-8")
    ui = ui_mod.JarvisUI(str(ROOT / "face.png"))
    if made:
        ui_mod.API_FILE.unlink()
    app, win = ui._app, ui._win
    win._apply_hub("show", "overview")
    win.resize(1280, 800)
    gaps, at, info = [], [time.perf_counter()], {}

    def beat():
        now = time.perf_counter()
        gaps.append((now - at[0]) * 1000)
        at[0] = now
    timer = QTimer()
    timer.setTimerType(timer.timerType().PreciseTimer)
    timer.timeout.connect(beat)
    timer.start(20)

    def ask():
        for name, view in (("hub", win.hud._web), ("orb", win.orb._orb3d)):      # whichever are still 3D by now
            if view is not None:
                view.page().runJavaScript(f"window.{name} ? JSON.stringify({name}.stats()) : ''",
                                          lambda r, n=name: info.__setitem__(n, r))
    QTimer.singleShot(int(seconds * 1000) - 1500, ask)

    def done():
        win.grab().save(out)
        late = sorted(gaps[50:])
        print("REACTOR", json.dumps({
            "hub": "3D" if win.hud._web_ready else "painted", "orb": "3D" if win.orb._live3d else "painted",
            "beats": len(late), "median_ms": round(late[len(late) // 2], 1), "p99_ms": round(late[int(len(late) * 0.99)], 1),
            "worst_ms": round(late[-1], 1), "stats": info}), flush=True)
        if os.environ.get("TOUR_TO_LOG"):
            import PIL.Image
            im = PIL.Image.open(out).convert("RGB")
            im.thumbnail((1000, 1000))
            b = io.BytesIO()
            im.save(b, "JPEG", quality=70)
            print(f"PICTURE reactor/{Path(out).stem} {base64.b64encode(b.getvalue()).decode()}", flush=True)
        os._exit(0)
    QTimer.singleShot(int(seconds * 1000), done)
    app.exec()
    return 1


raise SystemExit(main())
