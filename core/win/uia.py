"""What is on screen according to Windows itself: UI Automation.

One cached query returns every visible control of the front window with its
name, type and position, so the whole tree costs one cross-process call where
walking it node by node costs thousands. All UIA work runs on a single
dedicated thread: COM wants one apartment, and a program that hangs while
answering must cost the caller its time budget and nothing more.
"""
from __future__ import annotations

import queue
import threading
import time

from core.win import IS_WIN, windows

# UIA control type -> the role names core/ax_tree.py uses.
ROLES = {
    50000: "AXButton", 50001: "AXCalendar", 50002: "AXCheckBox", 50003: "AXComboBox", 50004: "AXTextField",
    50005: "AXLink", 50007: "AXListItem", 50011: "AXMenuItem", 50013: "AXRadioButton", 50015: "AXSlider",
    50016: "AXIncrementor", 50019: "AXTab", 50020: "AXStaticText", 50024: "AXTreeItem", 50029: "AXCell",
    50030: "AXTextArea", 50031: "AXSplitButton", 50035: "AXHeaderItem",
}
_NEEDS_LABEL = {"AXListItem", "AXTreeItem", "AXCell", "AXHeaderItem", "AXTextArea"}

_NAME, _TYPE, _RECT, _ENABLED, _FOCUS, _OFFSCREEN, _HELP, _VALUE = (
    30005, 30003, 30001, 30010, 30008, 30022, 30013, 30045)
_CONTROL_VIEW = 30016


class _Worker:
    def __init__(self):
        self._jobs: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stuck = 0

    def _loop(self, jobs: queue.Queue) -> None:
        import comtypes
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            # Importing comtypes joins the importing thread to a single-threaded
            # apartment. When that is this thread, leave it and join the right one.
            comtypes.CoUninitialize()
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        api = None
        while True:
            fn, box, done = jobs.get()
            try:
                if api is None:
                    api = _Api()
                box["value"] = fn(api)
            except Exception as exc:
                box["error"] = exc
            done.set()

    def run(self, fn, timeout: float):
        """`fn(api)` on the UIA thread, or None when it misses the deadline."""
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._jobs = queue.Queue()
                self._thread = threading.Thread(target=self._loop, args=(self._jobs,), daemon=True, name="uia")
                self._thread.start()
        box: dict = {}
        done = threading.Event()
        self._jobs.put((fn, box, done))
        if not done.wait(timeout):
            self._stuck += 1
            if self._stuck >= 3:
                # The thread is held by a program that will not answer. Leave
                # it behind and give the next caller a fresh one.
                self._stuck, self._thread = 0, None
            return None
        self._stuck = 0
        if "error" in box:
            raise box["error"]
        return box.get("value")


class _Api:
    def __init__(self):
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        self.U = U
        self.auto = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                                 interface=U.IUIAutomation)
        self.cache = self.auto.CreateCacheRequest()
        for prop in (_NAME, _TYPE, _RECT, _ENABLED, _FOCUS, _HELP, _VALUE):
            self.cache.AddProperty(prop)
        # Only the cached values are read, so UIA need not hand back live
        # objects. That roughly halves the time on a busy web page.
        self.cache.AutomationElementMode = U.AutomationElementMode_None
        kinds = None
        for t in ROLES:
            c = self.auto.CreatePropertyCondition(_TYPE, t)
            kinds = c if kinds is None else self.auto.CreateOrCondition(kinds, c)
        seen = self.auto.CreateAndCondition(self.auto.CreatePropertyCondition(_OFFSCREEN, False),
                                            self.auto.CreatePropertyCondition(_CONTROL_VIEW, True))
        self.wanted = self.auto.CreateAndCondition(seen, kinds)

    def controls(self, hwnd: int, limit: int) -> list[tuple]:
        """(role, name, value, (l, t, r, b), enabled, focused) in tree order."""
        root = self.auto.ElementFromHandle(hwnd)
        found = root.FindAllBuildCache(self.U.TreeScope_Descendants, self.wanted, self.cache)
        out = []
        for i in range(min(found.Length, limit)):
            el = found.GetElement(i)
            r = el.CachedBoundingRectangle
            value = el.GetCachedPropertyValue(_VALUE)
            out.append((ROLES.get(el.CachedControlType, ""), el.CachedName or el.CachedHelpText or "",
                        value if isinstance(value, str) else "", (r.left, r.top, r.right, r.bottom),
                        bool(el.CachedIsEnabled), bool(el.CachedHasKeyboardFocus)))
        return out

    def selection(self) -> str:
        el = self.auto.GetFocusedElement()
        pattern = el.GetCurrentPattern(10014)                 # TextPattern
        if not pattern:
            return ""
        ranges = pattern.QueryInterface(self.U.IUIAutomationTextPattern).GetSelection()
        return "\n".join(ranges.GetElement(i).GetText(20000) for i in range(ranges.Length)).strip("\x00")

    def focused_is_text(self) -> bool:
        el = self.auto.GetFocusedElement()
        return el.CurrentControlType in (50004, 50030) and bool(el.CurrentIsEnabled)

    def open_tab(self, hwnd: int):
        """The rectangle of the selected tab nearest the top of the window: a page can have tabs of its own, lower down."""
        root = self.auto.ElementFromHandle(hwnd)
        want = self.auto.CreateAndCondition(self.auto.CreatePropertyCondition(_TYPE, 50019),
                                            self.auto.CreatePropertyCondition(30079, True))       # SelectionItem.IsSelected
        found = root.FindAllBuildCache(self.U.TreeScope_Descendants, want, self.cache)
        rects = [found.GetElement(i).CachedBoundingRectangle for i in range(min(found.Length, 40))]
        rects = [r for r in rects if r.right - r.left > 20 and r.bottom - r.top > 8]
        return min(((r.top, r.left, r.right, r.bottom) for r in rects), default=None)

    def named_value(self, hwnd: int, kind: int, tests) -> str:
        """The value of the first control of `kind` whose name passes `tests`."""
        root = self.auto.ElementFromHandle(hwnd)
        found = root.FindAllBuildCache(self.U.TreeScope_Descendants,
                                       self.auto.CreatePropertyCondition(_TYPE, kind), self.cache)
        for i in range(min(found.Length, 60)):
            el = found.GetElement(i)
            v = el.GetCachedPropertyValue(_VALUE)
            if isinstance(v, str) and tests(el.CachedName or "", v):
                return v
        return ""


_worker = _Worker()


def available() -> bool:
    if not IS_WIN:
        return False
    try:
        import comtypes  # noqa: F401
        return True
    except Exception:
        return False


def warm() -> None:
    """Generate the COM wrapper and connect ahead of first use."""
    if available():
        threading.Thread(target=lambda: _quiet(lambda api: None, 20.0), daemon=True, name="uia-warm").start()


def _quiet(fn, timeout: float, default=None):
    try:
        got = _worker.run(fn, timeout)
        return default if got is None else got
    except Exception as exc:
        print(f"[UIA] {type(exc).__name__}: {exc}")
        return default


def clean(s, limit: int = 80) -> str:
    return " ".join(str(s or "").split())[:limit]


def build(app: str, window: str, rows: list[tuple], area: tuple[int, int, int, int],
          max_elements: int, snap):
    """Fill an ax_tree.Snapshot from UIA rows. Separate so it can be tested."""
    from core.ax_tree import Element
    snap.app, snap.window = app, window
    left, top, right, bottom = area
    texts, said, places = [], set(), set()
    for role, name, value, (l, t, r, b), enabled, focused in rows:
        w, h = r - l, b - t
        if not role or w <= 2 or h <= 2 or r <= left or b <= top or l >= right or t >= bottom:
            continue
        label = clean(name)
        if role == "AXStaticText":
            if label and label not in said:
                said.add(label)
                texts.append((t, l, clean(name, 300)))
            continue
        shown = clean(value)
        if role in ("AXTextField", "AXTextArea", "AXComboBox") and shown and shown != label:
            label = f"{label}: {shown}" if label else shown
        if not enabled or (role in _NEEDS_LABEL and not label) or (l, t, r, b, label) in places:
            continue
        places.add((l, t, r, b, label))
        if len(snap.elements) < max_elements:
            # Half scrolled out of view: the middle to click is that of the part that shows.
            x0, y0, x1, y1 = max(l, left), max(t, top), min(r, right), min(b, bottom)
            snap.elements.append(Element(len(snap.elements) + 1, role, label, x0, y0, x1 - x0, y1 - y0, focused))
    texts.sort(key=lambda row: (round(row[0] / 8), row[1]))
    snap.text = "\n".join(t for _y, _x, t in texts)[:6000]
    return snap


def snapshot(budget_s: float, max_elements: int, snap):
    """Controls and visible text of the front window and any menu over it."""
    t0 = time.perf_counter()
    front = windows.working()
    if front is None or not available():
        return snap
    targets = windows.popups_over(front) + [front]        # a menu on top is what matters first

    def collect(api):
        rows = []
        for w in targets:
            rows += api.controls(w.hwnd, 1500)
        return rows
    rows = _quiet(collect, budget_s, [])
    build(windows.app_name(front), clean(front.title), rows,
          (min(w.rect[0] for w in targets), min(w.rect[1] for w in targets),
           max(w.rect[2] for w in targets), max(w.rect[3] for w in targets)), max_elements, snap)
    snap.ms = (time.perf_counter() - t0) * 1000
    return snap


def selected_text(timeout: float = 0.35) -> str:
    return _quiet(lambda api: api.selection(), timeout, "")


def in_text_field(timeout: float = 0.3) -> bool:
    return bool(_quiet(lambda api: api.focused_is_text(), timeout, False))


def open_tab(hwnd: int, timeout: float = 0.7) -> tuple[int, int, int, int] | None:
    """(left, top, width, height) of the tab that is open in this window, or None."""
    r = _quiet(lambda api: api.open_tab(hwnd), timeout)
    return (r[1], r[0], r[2] - r[1], r[3] - r[0]) if r else None


def browser_url(hwnd: int, timeout: float = 0.8) -> str:
    """The address bar of a Chromium or Firefox window."""
    def looks_like_url(name: str, value: str) -> bool:
        head = value.strip().split("/")[0]
        return " " not in value.strip() and ("." in head or "://" in value or head.startswith("localhost"))
    url = _quiet(lambda api: api.named_value(hwnd, 50004, looks_like_url), timeout, "").strip()
    return url if not url or "://" in url else "https://" + url
