"""The screen agent against real windows, with a scripted model.

Run as a program (tests/test_windows.py does), because it needs a real Qt
window of its own: an animated, translucent one over everything, which is what
Jarvis's orb and edge glow are to the agent. A second program is the one being
driven. The model answers at once, so the times are what Jarvis itself adds.
"""
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
sys.path.insert(0, str(ROOT))

FORM = '''
import sys
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import *
app = QApplication([]); w = QWidget(); w.setWindowTitle("Agent Form"); w.setGeometry(120, 120, 560, 360)
lay = QFormLayout(w); name, city = QLineEdit(), QLineEdit()
name.setAccessibleName("Name"); city.setAccessibleName("City")
lay.addRow("Name", name); lay.addRow("City", city)
box = QCheckBox("Subscribe"); lay.addRow(box)
save, clear = QPushButton("Save draft"), QPushButton("Clear"); lay.addRow(save); lay.addRow(clear)
note = QLabel("Total: 1,249.50 EUR"); lay.addRow(note)
bar = QProgressBar(); bar.setRange(0, 0); lay.addRow(bar)      # moves all the time, like a video
save.clicked.connect(lambda: (w.setWindowTitle("Saved " + name.text() + "/" + city.text()), note.setText("Saved just now. " * 3)))
clear.clicked.connect(lambda: (name.clear(), city.clear(), w.setWindowTitle("Agent Form"), note.setText("Empty")))
w.show(); w.activateWindow(); app.exec()
'''


def main() -> int:
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtGui import QColor, QPainter
    from PyQt6.QtWidgets import QApplication, QWidget
    app = QApplication(["agent"])

    class Glow(QWidget):
        def __init__(self):
            super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                             | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.setGeometry(0, 0, 500, 90)
            self.n = 0
            self.t = QTimer(self, timeout=self.step); self.t.start(33)

        def step(self):
            self.n += 1; self.update()

        def paintEvent(self, _e):
            QPainter(self).fillRect(self.rect(), QColor.fromHsv(self.n * 9 % 360, 255, 255, 200))
    glow = Glow(); glow.show()

    class Orb(QWidget):
        """Clickable, and right on top of the button to press."""
        def __init__(self):
            super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.t = QTimer(self, timeout=self.place); self.t.start(50)

        def place(self):
            if ORB:
                x, y = ORB.pop()
                self.setGeometry(x - 60, y - 14, 120, 28); self.show(); self.raise_(); ORB_UP.set()

        def paintEvent(self, _e):
            QPainter(self).fillRect(self.rect(), QColor(0, 200, 255, 220))

        def mousePressEvent(self, _e):
            print("THE ORB TOOK THE CLICK", flush=True)
    orb = Orb()
    form = subprocess.Popen([sys.executable, "-c", FORM])
    out: dict = {}

    def work():
        try:
            out.update(run())
        except Exception as exc:
            import traceback
            traceback.print_exc()
            out["error"] = repr(exc)
        app.exit(0)
    threading.Thread(target=work, daemon=True).start()
    QTimer.singleShot(60_000, app.quit)
    app.exec()
    form.kill()
    print("RESULT " + json.dumps(out), flush=True)
    return 0 if out and "error" not in out else 1


ORB: list = []
ORB_UP = threading.Event()


def until(test, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.05)
    return False


def run() -> dict:
    from actions import screen_agent as sa
    from core.win import uia, windows
    assert until(lambda: windows.find("Agent Form")), "the form did not open"
    windows.focus(windows.find("Agent Form").hwnd)
    uia._quiet(lambda api: None, 20.0)
    until(lambda: "Save draft" in (sa._controls() or sa).describe(), 10) if hasattr(sa, "_controls") else None
    sa._look()                                       # imports paid for
    prompts: list[str] = []
    calls = [0]

    def model(task, data, mime, prompt, level):
        prompts.append(prompt)
        calls[0] += 1
        ids = {m.group(2): int(m.group(1)) for m in re.finditer(r"\[(\d+)\] \w+ '([^':]*)", prompt)}
        if "IN FRONT" in prompt and " - Saved " in prompt:
            yield json.dumps({"action": "done", "text": "Saved."})
        elif "click the Clear" in prompt:
            yield json.dumps({"action": "click", "id": ids["Clear"]} if "STEPS SO FAR:\n(none" in prompt
                             else {"action": "done", "text": "Cleared."})
        else:
            for s in ({"action": "click", "id": ids["Name"]}, {"action": "type", "text": "Zoë Ω"},
                      {"action": "press", "key": "tab"}, {"action": "type", "text": "Dubai"},
                      {"action": "click", "id": ids["Save draft"]}):
                yield json.dumps(s) + "\n"
    sa._stream = model
    if hasattr(windows, "step_aside"):
        button = next(e for e in sa._controls().elements if e.label == "Save draft")
        ORB.append(button.centre)
        ORB_UP.wait(3); time.sleep(0.2)
    t = time.perf_counter()
    said = sa.do("fill in the form and keep it")
    form_ms = (time.perf_counter() - t) * 1000
    title = next((w.title for w in windows.top_level() if w.title.startswith("Saved")), "")
    looks = calls[0]
    calls[0] = 0
    t = time.perf_counter()
    said2 = sa.do("click the Clear button")
    click_ms = (time.perf_counter() - t) * 1000
    cleared = until(lambda: windows.find("Agent Form") is not None, 2)
    return {"form_ms": round(form_ms), "looks": looks, "title": title, "said": said, "click_ms": round(click_ms),
            "click_model_calls": calls[0], "cleared": cleared, "said2": said2,
            "text_seen": "1,249.50" in prompts[0], "steps": sa._last_run.steps}


if __name__ == "__main__":
    sys.exit(main())
