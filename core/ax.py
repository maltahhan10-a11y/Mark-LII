"""Read and drive other apps through the macOS accessibility tree.

Taking a screenshot, sending it to a vision model and clicking where it points
costs one to five seconds a step and misses small controls. Every native app
already describes itself: each button, field, menu and label has a role, a
name and an action, and the system will press it without moving the mouse.
This module reads that tree (a few hundred elements in about 0.3 s), presses
and fills elements by what they are called, and reads the tree again so each
step can be checked against what actually changed, not guessed from a picture.

Needs Accessibility permission for the app JARVIS runs in (System Settings >
Privacy & Security > Accessibility); trusted() says whether it is there. Apps
that expose little (games, canvases, some web views) give a short tree, and
Snapshot.usable tells the caller to fall back to looking.

JARVIS's own windows are never read. Asked about its own process, macOS answers
on the calling thread by running AppKit, Qt and Chromium there, and Chromium
aborts the whole app when that thread is not its own. _app_element() refuses;
snapshot() reads the app behind JARVIS instead (target_app).
"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass, field

_OK = sys.platform == "darwin"
if _OK:
    try:
        import ApplicationServices as AS
        import AppKit
    except Exception:                                   # pyobjc missing
        _OK = False

# Elements a person can act on, by role.
ACTIONABLE = frozenset({
    "AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXMenuBarItem",
    "AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXLink", "AXSlider", "AXTab", "AXDisclosureTriangle",
    "AXIncrementor", "AXSwitch", "AXSegmentedControl", "AXColorWell", "AXDockItem", "AXRow",
})
TEXTY = frozenset({"AXStaticText", "AXHeading"})
CONTAINERS_TO_SKIP = frozenset({"AXScrollBar", "AXValueIndicator", "AXSplitter", "AXGrowArea", "AXRuler"})
WINDOW_CHROME = frozenset({"AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton", "AXToolbarButton"})
EDITABLE = frozenset({"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"})
MIN_USABLE = 2                     # fewer actionable elements than this: the app is not describing itself
_ATTRS = ("AXRole", "AXTitle", "AXValue", "AXDescription", "AXEnabled", "AXPosition", "AXSize", "AXChildren",
          "AXSubrole", "AXIdentifier", "AXHelp", "AXPlaceholderValue")

_primed: set[int] = set()


@dataclass
class Element:
    id: int
    role: str
    title: str = ""
    value: str = ""
    desc: str = ""
    enabled: bool = True
    frame: tuple[float, float, float, float] | None = None
    depth: int = 0
    sub: str = ""
    ref: object = field(default=None, repr=False, compare=False)

    @property
    def name(self) -> str:
        """What a person would call it."""
        return (self.title or self.desc or (self.value if self.role in TEXTY else "")).strip()

    @property
    def kind(self) -> str:
        return self.role[2:].lower() if self.role.startswith("AX") else self.role.lower()

    @property
    def actionable(self) -> bool:
        return self.role in ACTIONABLE

    @property
    def editable(self) -> bool:
        return self.role in EDITABLE

    @property
    def centre(self) -> tuple[float, float] | None:
        if not self.frame:
            return None
        x, y, w, h = self.frame
        return x + w / 2, y + h / 2

    def signature(self) -> tuple[str, str]:
        return self.role, self.name.lower()

    def line(self) -> str:
        bits = [f"[{self.id}] {self.kind}"]
        if self.name:
            bits.append(f"“{self.name[:70]}”")
        if self.editable and self.value:
            bits.append(f"value=“{self.value[:60]}”")
        elif self.role in ("AXCheckBox", "AXRadioButton", "AXSwitch", "AXPopUpButton", "AXSlider") and self.value not in ("", "0.0"):
            bits.append(f"value={self.value[:30]}")
        if not self.enabled:
            bits.append("(disabled)")
        return " ".join(bits)


@dataclass
class Snapshot:
    app: str = ""
    pid: int = 0
    window: str = ""
    elements: list[Element] = field(default_factory=list)
    took_ms: float = 0.0
    truncated: bool = False
    error: str = ""

    def __post_init__(self):
        self._by_id: dict[int, Element] = {}

    def index(self) -> "Snapshot":
        self._by_id = {e.id: e for e in self.elements}
        return self

    def get(self, id_: int) -> Element | None:
        return self._by_id.get(int(id_))

    @property
    def actionable(self) -> list[Element]:
        return [e for e in self.elements if e.actionable]

    @property
    def usable(self) -> bool:
        return not self.error and len(self.actionable) >= MIN_USABLE

    def find(self, name: str = "", role: str = "", exact: bool = False) -> Element | None:
        """The best element called `name` (and of `role`, e.g. "button" or "AXButton")."""
        want = _norm(name)
        role = role.lower() if role.lower().startswith("ax") else "ax" + role.lower()
        best, best_score = None, 0
        for e in self.elements:
            if role != "ax" and e.role.lower() != role:
                continue
            if not want:
                return e
            have = _norm(e.name)
            if not have:
                continue
            score = 3 if have == want else (2 if not exact and (have.startswith(want) or want.startswith(have)) else
                                            1 if not exact and want in have else 0)
            score += .5 if e.actionable and score else 0
            score += .25 if e.enabled and score else 0
            if score > best_score:
                best, best_score = e, score
        return best

    def listing(self, limit: int = 140) -> str:
        """The compact text a model reads in place of a screenshot."""
        head = f"App: {self.app}" + (f" | Window: {self.window}" if self.window else "")
        rows, texts = [], 0
        for e in self.elements:
            if e.role in TEXTY:
                if texts >= 30 or not e.name:
                    continue
                texts += 1
            rows.append(("  " * min(e.depth, 3)) + e.line())
            if len(rows) >= limit:
                break
        more = "\n(more elements not shown)" if self.truncated or len(rows) >= limit else ""
        return head + "\n" + "\n".join(rows) + more


def _norm(s: str) -> str:
    return re.sub(r"[\s…\.…]+", " ", str(s or "").lower()).strip()


def trusted() -> bool:
    return _OK and bool(AS.AXIsProcessTrusted())


def available() -> bool:
    return _OK


# ── reading ────────────────────────────────────────────────────────────────
def _valid(v):
    """None for the "no value" marker the API hands back in place of a missing attribute."""
    if v is None:
        return None
    try:
        if AS.AXValueGetType(v) == AS.kAXValueTypeAXError:
            return None
    except Exception:
        pass
    return v


def _point(v):
    v = _valid(v)
    if v is None:
        return None
    try:
        ok, p = AS.AXValueGetValue(v, AS.kAXValueTypeCGPoint, None)
        return (p.x, p.y) if ok else None
    except Exception:
        return None


def _size(v):
    v = _valid(v)
    if v is None:
        return None
    try:
        ok, s = AS.AXValueGetValue(v, AS.kAXValueTypeCGSize, None)
        return (s.width, s.height) if ok else None
    except Exception:
        return None


def _text(v) -> str:
    v = _valid(v)
    if v is None:
        return ""
    if isinstance(v, (str, int, float, bool)):
        return str(v)
    return ""


def front_app() -> tuple[int, str]:
    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    return (int(app.processIdentifier()), str(app.localizedName() or "")) if app else (0, "")


def _windows_front_to_back() -> list[dict]:
    import Quartz
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    return list(Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or [])


def target_app() -> tuple[int, str]:
    """(pid, name) of the app a screen task is about: the front app, or the one right behind JARVIS."""
    if not _OK:
        return 0, ""
    pid, name = front_app()
    if pid and pid != os.getpid():
        return pid, name
    try:
        for w in _windows_front_to_back():
            owner, b = int(w.get("kCGWindowOwnerPID", 0)), w.get("kCGWindowBounds") or {}
            if owner and owner != os.getpid() and int(w.get("kCGWindowLayer", 1)) == 0 \
                    and float(w.get("kCGWindowAlpha", 1)) > 0.05 and b.get("Width", 0) > 120 and b.get("Height", 0) > 90:
                return owner, str(w.get("kCGWindowOwnerName") or "")
    except Exception as exc:
        print(f"[AX] no window list: {exc}")
    return 0, ""


def activate(pid: int, wait_s: float = 1.2) -> bool:
    """Bring an app to the front and wait until it is there."""
    if not _OK or not pid or pid == os.getpid():
        return False
    app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None:
        return False
    app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        if front_app()[0] == pid:
            return True
        time.sleep(0.04)
    return front_app()[0] == pid


class OwnWindow(RuntimeError):
    """Reading our own process through this API would abort it."""


def _app_element(pid: int):
    if not pid or pid == os.getpid():
        raise OwnWindow("that is JARVIS's own window")
    el = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetMessagingTimeout(el, 0.25)           # a hung app must not hang us
    return el


def _attr(el, name):
    err, v = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _valid(v) if err == 0 else None


def snapshot(pid: int = 0, scope: str = "window", budget_s: float = 0.9, max_nodes: int = 700, max_depth: int = 16) -> Snapshot:
    """The front app's (or `pid`'s) focused window; scope "menu" adds the menu bar items."""
    t0 = time.perf_counter()
    snap = Snapshot()
    if not _OK:
        snap.error = "accessibility is not available here"
        return snap.index()
    if not AS.AXIsProcessTrusted():
        snap.error = "JARVIS does not have Accessibility permission yet (System Settings > Privacy & Security > Accessibility)"
        return snap.index()
    name = ""
    if not pid:
        pid, name = target_app()
        if not pid:
            snap.error = "there is no app window behind JARVIS to work in"
            return snap.index()
    elif pid == os.getpid():
        snap.app, snap.pid, snap.error = "JARVIS", pid, "that is JARVIS's own window"
        return snap.index()
    else:
        for a in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
            if int(a.processIdentifier()) == pid:
                name = str(a.localizedName() or ""); break
    snap.app, snap.pid = name, pid
    app = _app_element(pid)
    if pid not in _primed:                                 # Electron apps hide their content until something asks for it
        _primed.add(pid)
        if AS.AXUIElementSetAttributeValue(app, "AXManualAccessibility", True) == 0:
            time.sleep(0.15)
    root = _attr(app, "AXFocusedWindow")
    if root is None:
        wins = _attr(app, "AXWindows")
        root = wins[0] if wins else None
    if root is None:
        snap.error = f"{name or 'the front app'} has no window to read"
        return snap.index()
    snap.window = _text(_attr(root, "AXTitle"))
    deadline, count = t0 + budget_s, [0]
    stack = [(root, 0)]
    if scope == "menu":                                    # the menu bar's titles (not every item under them)
        bar = _attr(app, "AXMenuBar")
        for k in list(_attr(bar, "AXChildren") or []) if bar is not None else []:
            t = _text(_attr(k, "AXTitle"))
            if t:
                snap.elements.append(Element(id=len(snap.elements) + 1, role="AXMenuBarItem", title=t, ref=k))
    while stack:
        if time.perf_counter() > deadline or count[0] >= max_nodes:
            snap.truncated = True
            break
        el, depth = stack.pop()
        count[0] += 1
        err, vals = AS.AXUIElementCopyMultipleAttributeValues(el, _ATTRS, 0, None)
        if err != 0 or not vals:
            continue
        role, title, value, desc, enabled, pos, size, kids, sub, ident, helptext, ph = vals
        role = _text(role)
        if role in CONTAINERS_TO_SKIP:
            continue
        p, s = _point(pos), _size(size)
        e = Element(id=len(snap.elements) + 1, role=role, title=_text(title), value=_text(value)[:200],
                    desc=_text(desc) or _text(helptext) or _text(ph), enabled=_valid(enabled) in (None, True, 1),
                    frame=(p[0], p[1], s[0], s[1]) if p and s else None, depth=depth, sub=_text(sub), ref=el)
        if (e.actionable or (role in TEXTY and e.name)) and e.sub not in WINDOW_CHROME:
            if not (e.frame and (e.frame[2] <= 0 or e.frame[3] <= 0)):   # zero-sized: not on screen
                snap.elements.append(e)
        kids = _valid(kids)
        if kids is not None and depth < max_depth:
            kids = list(kids)
            if role in ("AXTable", "AXOutline", "AXList") and len(kids) > 60:   # a long list: the first screenful is plenty
                kids, snap.truncated = kids[:60], True
            stack.extend((k, depth + 1) for k in reversed(kids))
    snap.took_ms = (time.perf_counter() - t0) * 1000
    return snap.index()


# ── acting ─────────────────────────────────────────────────────────────────
def press(el: Element) -> str:
    """Press an element. Falls back to a click at its centre when it has no press action."""
    if not _OK or el.ref is None:
        return "no element to press"
    err = AS.AXUIElementPerformAction(el.ref, "AXPress")
    if err == 0:
        return f"pressed {el.kind} “{el.name[:40]}”"
    c = el.centre
    if c:
        from actions import computer_control as cc
        cc._click(int(c[0]), int(c[1]))
        return f"clicked {el.kind} “{el.name[:40]}” (no press action)"
    return f"could not press {el.kind} “{el.name[:40]}” (error {err})"


def focus(el: Element) -> bool:
    return _OK and el.ref is not None and AS.AXUIElementSetAttributeValue(el.ref, "AXFocused", True) == 0


def set_value(el: Element, text: str) -> str:
    """Put `text` in a field and read it back; paste it if the field refuses."""
    if not _OK or el.ref is None:
        return "no field to fill"
    focus(el)
    err = AS.AXUIElementSetAttributeValue(el.ref, "AXValue", text)
    got = _text(_attr(el.ref, "AXValue"))
    if err == 0 and got == text:
        return f"filled {el.kind} “{el.name[:40]}” ({len(text)} characters)"
    from actions import computer_control as cc
    cc._hotkey("command", "a")
    cc._clipboard_paste(text)
    return f"typed into {el.kind} “{el.name[:40]}” by pasting ({len(text)} characters)"


def menu(path: str, pid: int = 0) -> str:
    """Press a menu item by its path, e.g. "File > Save As…" (case and ellipsis do not matter)."""
    if not _OK:
        return "menus are not available here"
    pid = pid or target_app()[0]
    if not pid or pid == os.getpid():
        return f"could not find the menu “{path}”: no app in front but JARVIS"
    node = _attr(_app_element(pid), "AXMenuBar")
    steps = [_norm(p) for p in re.split(r"\s*(?:>|›|→|/)\s*", path) if p.strip()]
    if node is None or not steps:
        return f"could not find the menu “{path}”"
    for i, want in enumerate(steps):
        kids = list(_attr(node, "AXChildren") or [])
        if kids and _text(_attr(kids[0], "AXRole")) == "AXMenu":
            kids = list(_attr(kids[0], "AXChildren") or [])
        hit = next((k for k in kids if _norm(_text(_attr(k, "AXTitle"))) == want), None) \
            or next((k for k in kids if want and want in _norm(_text(_attr(k, "AXTitle")))), None)
        if hit is None:
            return f"“{path}” has no “{steps[i]}”"
        if i == len(steps) - 1:
            err = AS.AXUIElementPerformAction(hit, "AXPress")
            return f"chose menu {path}" if err == 0 else f"could not choose “{path}” (error {err})"
        node = hit
    return f"could not find the menu “{path}”"


# ── checking ───────────────────────────────────────────────────────────────
def _key(e: Element) -> tuple:
    return (e.role, e.name.lower())


def diff(before: Snapshot, after: Snapshot) -> tuple[bool, str]:
    """(did anything change, a sentence about it) -- read from the trees, not a picture."""
    if after.error:
        return False, after.error
    parts = []
    if before.app != after.app and after.app:
        parts.append(f"now in {after.app}")
    if before.window != after.window:
        parts.append(f"window is now “{after.window[:50]}”")
    b, a = {}, {}
    for e in before.elements:
        b.setdefault(_key(e), e)
    for e in after.elements:
        a.setdefault(_key(e), e)
    new = [e for k, e in a.items() if k not in b and e.name]
    gone = [e for k, e in b.items() if k not in a and e.name]
    changed = [(b[k], e) for k, e in a.items() if k in b and b[k].value != e.value and (e.editable or e.role in ("AXCheckBox", "AXRadioButton", "AXSwitch"))]
    if new:
        parts.append("new: " + ", ".join(f"{e.kind} “{e.name[:30]}”" for e in new[:5]) + (f" and {len(new) - 5} more" if len(new) > 5 else ""))
    if gone:
        parts.append("gone: " + ", ".join(f"{e.kind} “{e.name[:30]}”" for e in gone[:4]) + (f" and {len(gone) - 4} more" if len(gone) > 4 else ""))
    for old, e in changed[:3]:
        parts.append(f"{e.kind} “{e.name[:30]}” is now “{e.value[:30]}”")
    return bool(parts), "; ".join(parts) if parts else "nothing on screen changed"
