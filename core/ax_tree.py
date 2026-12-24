"""What is on screen, as the OS knows it: the macOS accessibility tree.

A screenshot tells a model what things look like; this tells it what they
ARE -- "button 'Turn in'", "text field 'Search'", with exact frames. The
operator numbers these elements and draws the numbers onto the screenshot,
so the model says "click 14" instead of guessing pixels. That is the single
biggest accuracy win for a computer-using agent, and it costs a few
hundred milliseconds, bounded by a time budget.

Chromium/Electron apps (Teams, Chrome, Slack, VS Code) hide their web
content from accessibility until asked; `AXManualAccessibility` asks.

On Windows the same picture comes from UI Automation (core/win/uia.py).

snapshot() never raises: with no permission, no pyobjc, or an app that
exposes nothing, it returns an empty Snapshot and the operator carries on
from pixels alone.
"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass, field

try:
    import ApplicationServices as AS
    from AppKit import NSWorkspace
    _OK = True
except Exception:                                     # not macOS, or no pyobjc
    _OK = False

INTERACTIVE = {
    "AXButton", "AXLink", "AXTextField", "AXTextArea", "AXCheckBox", "AXRadioButton",
    "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXComboBox", "AXTab", "AXSlider",
    "AXDisclosureTriangle", "AXIncrementor", "AXSearchField", "AXSegmentedControl",
    "AXCell", "AXRow", "AXTabGroup",
}
TEXTUAL = {"AXStaticText", "AXHeading", "AXTextArea", "AXTextField"}
_ATTRS = ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXPosition",
          "AXSize", "AXChildren", "AXEnabled", "AXFocused", "AXHelp", "AXPlaceholderValue"]
_primed: set[int] = set()


@dataclass
class Element:
    id: int
    role: str
    label: str
    x: float          # logical screen points, top-left origin
    y: float
    w: float
    h: float
    focused: bool = False

    @property
    def centre(self) -> tuple[int, int]:
        return int(self.x + self.w / 2), int(self.y + self.h / 2)

    def line(self) -> str:
        r = self.role.replace("AX", "").lower()
        return f"[{self.id}] {r} {self.label!r}" + (" (focused)" if self.focused else "")


@dataclass
class Snapshot:
    app: str = ""
    window: str = ""
    elements: list[Element] = field(default_factory=list)
    text: str = ""                                     # visible static text, reading order
    ms: float = 0.0

    def by_id(self, i) -> Element | None:
        try:
            i = int(i)
        except (TypeError, ValueError):
            return None
        return next((e for e in self.elements if e.id == i), None)

    def describe(self, limit: int = 90, goal: str = "") -> str:
        """The first `limit` elements. On a long page the ones that share a word
        with `goal` are listed wherever they are, in place of the last others."""
        if not self.elements:
            return "(no accessibility elements -- use x/y grid positions)"
        shown = self.elements[:limit]
        if len(self.elements) > limit:
            want = _words(goal)
            late = [e for e in self.elements[limit:] if want & _words(e.label)][:limit // 2]
            shown = self.elements[:limit - len(late)] + late
        more = len(self.elements) - len(shown)
        return "\n".join(e.line() for e in shown) + (f"\n(and {more} more)" if more else "")

    def read(self, limit: int = 1500) -> str:
        """The visible text, for what a downscaled picture is too small to show."""
        return self.text if len(self.text) <= limit else self.text[:limit] + " ..."


_SMALL = {"the", "and", "for", "with", "this", "that", "from", "into", "click", "open", "press", "type", "button"}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"\w{3,}", s.lower()) if w not in _SMALL}


def _val(v, kind):
    try:
        ok, out = AS.AXValueGetValue(v, kind, None)
        return out if ok else None
    except Exception:
        return None


def _attrs(el) -> dict:
    try:
        err, vals = AS.AXUIElementCopyMultipleAttributeValues(el, _ATTRS, 0, None)
    except Exception:
        return {}
    if err or not vals:
        return {}
    out = {}
    for k, v in zip(_ATTRS, vals):
        # missing attributes come back as AXValue error objects; skip them
        if v is None or type(v).__name__ == "AXValueRef" and k not in ("AXPosition", "AXSize"):
            continue
        out[k] = v
    return out


def _clean(s) -> str:
    try:
        s = str(s)
    except Exception:
        return ""
    s = " ".join(s.split())
    return s[:80]


def frontmost() -> tuple[int, str]:
    if sys.platform == "win32":
        from core.win import windows
        w = windows.foreground()
        return (w.pid, windows.app_name(w)) if w else (0, "")
    if not _OK:
        return 0, ""
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return int(app.processIdentifier()), str(app.localizedName() or "")


def snapshot(budget_s: float = 0.45, max_elements: int = 110, screen: tuple[int, int] | None = None) -> Snapshot:
    """Interactive elements and visible text of the frontmost app's focused window."""
    snap = Snapshot()
    if sys.platform == "win32":
        from core.win import uia                             # UI Automation, same roles and frames
        return uia.snapshot(budget_s, max_elements, snap)
    if not _OK:
        return snap
    t0 = time.perf_counter()
    try:
        if not AS.AXIsProcessTrusted():
            return snap
        pid, name = frontmost()
        snap.app = name
        if pid == os.getpid():                                   # our own window: AppKit would run on this thread and abort
            return snap
        app = AS.AXUIElementCreateApplication(pid)
        if pid not in _primed:                                   # expose web content in Chromium/Electron
            _primed.add(pid)
            try:
                AS.AXUIElementSetAttributeValue(app, "AXManualAccessibility", True)
            except Exception:
                pass
        err, win = AS.AXUIElementCopyAttributeValue(app, "AXFocusedWindow", None)
        if err or win is None:
            err, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
            win = wins[0] if (not err and wins) else None
        if win is None:
            return snap
        wa = _attrs(win)
        snap.window = _clean(wa.get("AXTitle", ""))
        sw, sh = screen or (100000, 100000)
        queue, texts, seen_text = [(win, 0)], [], set()
        while queue and time.perf_counter() - t0 < budget_s and len(snap.elements) < max_elements:
            el, depth = queue.pop(0)
            a = wa if el is win else _attrs(el)
            if not a:
                continue
            role = str(a.get("AXRole", ""))
            pos = _val(a["AXPosition"], AS.kAXValueCGPointType) if "AXPosition" in a else None
            size = _val(a["AXSize"], AS.kAXValueCGSizeType) if "AXSize" in a else None
            visible = bool(pos and size and size.width > 2 and size.height > 2
                           and pos.x + size.width > 0 and pos.y + size.height > 0
                           and pos.x < sw and pos.y < sh)
            label = ""
            for k in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp", "AXValue"):
                v = a.get(k)
                if v is not None and not isinstance(v, (bool, int, float)) and _clean(v):
                    label = _clean(v)
                    break
            if role in TEXTUAL and visible:
                v = a.get("AXValue") if role != "AXHeading" else (a.get("AXTitle") or a.get("AXValue"))
                t = _clean(v) if v is not None and not isinstance(v, (bool, int, float)) else ""
                if t and t not in seen_text:
                    seen_text.add(t)
                    texts.append((pos.y, pos.x, t))
            if role in INTERACTIVE and visible and a.get("AXEnabled", True) is not False:
                # rows and cells only count when they say something
                if role not in ("AXRow", "AXCell", "AXTabGroup") or label:
                    snap.elements.append(Element(len(snap.elements) + 1, role, label, pos.x, pos.y,
                                                 size.width, size.height, bool(a.get("AXFocused", False))))
            if depth < 30:
                for ch in (a.get("AXChildren") or [])[:200]:
                    queue.append((ch, depth + 1))
        texts.sort(key=lambda r: (round(r[0] / 8), r[1]))
        snap.text = "\n".join(t for _y, _x, t in texts)[:6000]
    except Exception as exc:
        print(f"[AX] snapshot failed: {exc}")
    snap.ms = (time.perf_counter() - t0) * 1000
    return snap
