"""The hand mouse on a real Windows desktop: does the real pointer, button, wheel and window do what the hand did, and how soon?

    python tests/desk_run.py

A window of our own, in a program of its own, writes down every event Windows gives
it. A made-up hand drives core/hand_mouse.py 30 times a second, and from there on
everything is what Jarvis runs: the desk's thread, the driver, SendInput, SetWindowPos.
Needs a desktop, so it is a run of its own and not one of the tests.
"""
import json
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

WINDOW = r'''
import ctypes, json, sys, time
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import tkinter as t
r = t.Tk(); r.title("Jarvis Hand Test"); r.geometry("620x420+200+140")
x = t.Text(r, font=("Segoe UI", 14)); x.pack(fill="both", expand=True)
x.insert("end", "\n".join(f"Line {i} for the hand to scroll and select" for i in range(400)))
def say(kind, e):
    print(json.dumps([kind, time.time(), e.x_root, e.y_root, getattr(e, "delta", 0)]), flush=True)
for name, kind in (("<ButtonPress-1>", "down"), ("<ButtonRelease-1>", "up"), ("<Double-Button-1>", "double"), ("<ButtonPress-3>", "right"),
                   ("<ButtonPress-2>", "middle"), ("<MouseWheel>", "wheel")):
    x.bind(name, lambda e, k=kind: say(k, e), add="+")
r.after(300, lambda: (r.lift(), r.focus_force(), print(json.dumps(["ready", time.time(), 0, 0, 0]), flush=True)))
r.mainloop()
'''
OPEN = dict(near=(.9, 1.0, 1.1, 1.2), arch=(1.8, 1.9, 1.8, 1.7))
PINCH = {0: dict(near=(.12, .7, .9, 1.0), arch=(1.2, 1.8, 1.8, 1.7), pinched=True), 1: dict(near=(.5, .12, .55, .8), arch=(1.5, 1.2, 1.8, 1.7)),
         2: dict(near=(.8, .5, .12, .45), arch=(1.8, 1.7, 1.2, 1.4))}
bad = []


def check(ok, what):
    print(f"DESK {'ok  ' if ok else 'FAIL'} {what}", flush=True)
    if not ok:
        bad.append(what)


class Window:
    def __init__(self):
        self.events = []
        self.p = subprocess.Popen([sys.executable, "-c", WINDOW], stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.events.append(json.loads(line))

    def wait(self, kind, since=0.0, seconds=2.0):
        end = time.time() + seconds
        while time.time() < end:
            for e in list(self.events):
                if e[0] == kind and e[1] >= since:
                    return e
            time.sleep(.002)
        return None


class Hand:
    def __init__(self, mouse):
        from core.hand_mouse import View
        self.m, self.View, self.x, self.y, self.next, self.cost = mouse, View, .5, .3, time.monotonic(), []

    def frame(self, other=None, **pose):
        self.next = max(self.next + 1 / 30, time.monotonic() - .02)
        time.sleep(max(0, self.next - time.monotonic()))
        views = {} if pose.get("gone") else {0: self.View(self.x, self.y, **{**OPEN, **pose})}
        if other:
            views[1] = other
        t = time.perf_counter()
        self.m.update(time.monotonic() * 1000, views)
        self.cost.append((time.perf_counter() - t) * 1000)

    def hold(self, s, **pose):
        for _ in range(max(1, round(s * 30))):
            self.frame(**pose)

    def go(self, dx, dy, s, **pose):
        n = max(1, round(s * 30))
        for _ in range(n):
            self.x, self.y = self.x + dx / n, self.y + dy / n
            self.frame(**pose)


def main() -> int:
    from core import desk as D
    from core import gesture_live, hand_mouse
    from core.win import arrange, windows
    from core.win import input as winput
    from core.win.hand_driver import Driver
    winput.make_dpi_aware()
    os_, w = Driver(), Window()
    desk = D.Desk(os_)
    try:
        if not w.wait("ready", seconds=20):
            print("DESK FAILED: the test window did not open")
            return 1
        time.sleep(1)
        hwnd = next(x.hwnd for x in windows.top_level() if x.title == "Jarvis Hand Test")
        windows.focus(hwnd)
        screen = os_.screens()[0]
        print("DESK screens", os_.screens(), "window", os_.rect(hwnd), "edges", os_.edges(hwnd))
        m = hand_mouse.HandMouse(desk)
        h = Hand(m)

        def aim(x, y):
            m.set_on(False)
            time.sleep(.15)                           # let the last movement end, or this one is taken for a hand on the real mouse
            winput.pointer(x, y)
            time.sleep(.05)
            desk.cursor.yielded = -1e9
            h.x, h.y = .5, .3
            m.set_on(True)
            h.hold(.3)

        def middle():
            l, t, ww, hh = os_.rect(hwnd)
            return l + ww // 2, t + hh // 2

        # how soon the pointer goes with the hand
        late = []
        for k in range(12):
            aim(600, 400)
            time.sleep(1 / 30)                        # the next picture comes a picture later: the steadying goes by the clock
            was = os_.where()
            t0 = time.perf_counter()
            h.next = time.monotonic() - 1 / 30
            h.x += .03
            h.frame()
            while os_.where() == was and time.perf_counter() - t0 < .3:
                time.sleep(.0005)
            late.append((time.perf_counter() - t0) * 1000)
        print("DESK pointer, each:", [round(x, 1) for x in late], flush=True)
        check(statistics.median(late) < 20, f"the pointer moves {statistics.median(late):.1f} ms after the picture (worst {max(late):.1f})")

        # clicks
        late = []
        for k in range(10):
            aim(*middle())
            at, since = os_.where(), time.time()
            h.next = time.monotonic() - 1 / 30
            h.frame(**PINCH[0])
            e = w.wait("down", since, .5)
            late.append((e[1] - since) * 1000 if e else 999)
            h.hold(.07, **PINCH[0]), h.hold(.7)
            up = w.wait("up", since, .5)
            if not e or not up or max(abs(e[2] - at[0]), abs(e[3] - at[1])) > 3:
                check(False, f"click {k} landed at {e and e[2:4]}, up {up and up[2:4]}, pointed at {at}")
        check(statistics.median(late) < 40, f"a click arrives in the other program {statistics.median(late):.1f} ms after the picture (worst {max(late):.1f})")

        aim(*middle())
        since = time.time()
        for _ in range(2):
            h.hold(.08, **PINCH[0]), h.hold(.12)
        check(w.wait("double", since), "two pinches are a double click")
        aim(*middle())
        since = time.time()
        h.hold(.15, **PINCH[1]), h.hold(.1)
        check(w.wait("right", since), "middle finger and thumb are the right button")
        winput.press("esc")

        # scrolling
        aim(*middle())
        since = time.time()
        h.hold(.15, scroll=True), h.go(0, -.1, .25, scroll=True)
        mid = time.time()
        h.hold(1.6)
        turns = [e for e in w.events if e[0] == "wheel" and e[1] >= since]
        after = sum(e[4] for e in turns if e[1] > mid + .05)
        check(sum(e[4] for e in turns) < -600 and after < -200, f"the page scrolls finely and rolls on ({len(turns)} turns, {sum(e[4] for e in turns)} units, {after} after letting go)")

        # windows: carry, throw, stretch, undo
        l, t, ww, hh = os_.rect(hwnd)
        aim(*middle())
        h.hold(.12, **PINCH[2]), h.go(.04, .02, .5, **PINCH[2]), h.hold(.3, **PINCH[2])
        now = os_.rect(hwnd)
        check(now[0] > l + screen['full'][2] * .015 and now[1] > t + screen['full'][3] * .007 and now[2:] == (ww, hh), f"a window goes with the hand ({(l, t)} to {now[:2]})")
        h.hold(.5)
        check(max(abs(a - b) for a, b in zip(os_.rect(hwnd), now)) < 8, "put down gently, it stays there")
        aim(*middle())
        h.hold(.12, **PINCH[2]), h.go(.25, 0, .17, **PINCH[2])
        t0 = time.perf_counter()
        h.hold(.6)
        want = D.zone("right", screen["work"])
        check(max(abs(a - b) for a, b in zip(os_.rect(hwnd), want)) <= 2, f"thrown right, it takes the right half ({os_.rect(hwnd)}, wanted {want})")
        aim(*middle())
        h.hold(.12, **PINCH[2]), h.go(0, -.25, .17, **PINCH[2]), h.hold(.7)
        check(os_.maximised(hwnd), "thrown up, it fills the screen")
        aim(*middle())
        h.hold(.12, **PINCH[2]), h.go(0, .05, .4, **PINCH[2]), h.hold(.3, **PINCH[2]), h.hold(.4)
        check(not os_.maximised(hwnd), f"pulled down again, it comes loose ({os_.rect(hwnd)})")

        # smooth? every picture of a glide, as Windows drew it
        desk.place(hwnd, "left")
        time.sleep(.5)
        seen, end = [], time.perf_counter() + .4
        desk.place(hwnd, "right")
        while time.perf_counter() < end:
            x = os_.rect(hwnd)[0]
            if not seen or seen[-1][1] != x:
                seen.append((time.perf_counter(), x))
            time.sleep(.001)
        gaps = [(b[0] - a[0]) * 1000 for a, b in zip(seen, seen[1:])]
        check(len(seen) >= 8, f"a window glides in {len(seen)} steps over {(seen[-1][0] - seen[0][0]) * 1000:.0f} ms (widest gap {max(gaps or [0]):.0f} ms)")

        check(statistics.median(h.cost) < 2, f"the hand mouse costs the camera {statistics.median(h.cost):.2f} ms a picture (worst {max(h.cost):.1f})")
        m.set_on(False)
        tabs(desk, os_, gesture_live)
    finally:
        w.p.kill()
    print("DESK", "FAILED: " + "; ".join(bad) if bad else "PASSED", flush=True)
    return 1 if bad else 0


def tabs(desk, os_, live):
    """The open tab of a real browser, carried by its handle."""
    from core.win import uia, windows
    exe = next((p for p in (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"), Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")) if p.exists()), None)
    if exe is None:
        print("DESK skipped: no browser here for the tabs")
        return
    own = Path(tempfile.mkdtemp())
    pages = []
    for n in ("First", "Second", "Third"):
        (own / f"{n}.html").write_text(f"<title>Tab {n}</title><h1>{n}</h1>")
        pages.append((own / f"{n}.html").as_uri())
    p = subprocess.Popen([str(exe), f"--user-data-dir={own / 'profile'}", "--no-first-run", "--no-default-browser-check", "--disable-sync", "--new-window", *pages])
    try:
        hwnd, end = None, time.time() + 30
        while hwnd is None and time.time() < end:
            hwnd = next((x.hwnd for x in windows.top_level() if x.title.startswith("Tab ")), None)
            time.sleep(.3)
        if hwnd is None:
            print("DESK skipped: the browser did not open its pages:", [x.title for x in windows.top_level()])
            return
        time.sleep(4)
        windows.focus(hwnd)
        t0 = time.perf_counter()
        was = uia.open_tab(hwnd, 5)
        took = (time.perf_counter() - t0) * 1000
        t0 = time.perf_counter()
        uia.open_tab(hwnd, 5)
        check(was is not None, f"the open tab is found ({was}, {took:.0f} ms the first time, {(time.perf_counter() - t0) * 1000:.0f} ms after)")
        if was is None:
            return
        c = type("C", (), {"desk": desk, "say": lambda self, t: print("DESK said", t), "ui": lambda self, *a: None})()
        g, x = live.CarryTab(c), .5
        g.begin((x, .3))
        time.sleep(.8)
        way = 1 if was[0] < 300 else -1               # the first page is open, so it goes right; the last one goes left
        for _ in range(24):
            x += way * .0055
            g.follow((x, .3))
            time.sleep(1 / 30)
        time.sleep(.3)
        g.end()
        time.sleep(1)
        now = uia.open_tab(hwnd, 5)
        check(now is not None and abs(now[0] - was[0]) > was[2] * .7, f"the tab is carried along the row (from {was[0]} to {now and now[0]}, it is {was[2]} wide)")
    finally:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)


if __name__ == "__main__":
    raise SystemExit(main())
