"""What the user has highlighted, in whatever app is in front.

Two ways, in order:

  accessibility  the focused element's AXSelectedText -- exact, instant, and
                 leaves the clipboard alone. Chromium-based browsers only
                 expose it once asked (AXManualAccessibility), so that is set
                 on the front app first.
  copy           where an app does not expose it: press Cmd+C, read the
                 clipboard, then put the user's previous clipboard back.

Plus `paste_text`, which types a result back over the selection (Cmd+V),
again restoring the clipboard afterwards.
"""
from __future__ import annotations

import os
import sys
import time

try:
    import ApplicationServices as AS
    import Quartz
    from AppKit import NSPasteboard, NSPasteboardTypeString, NSWorkspace
    _OK = True
except Exception:
    _OK = False

_WIN = sys.platform == "win32"
_KEY_C, _KEY_V = 8, 9
_primed: set[int] = set()
_own_until = 0.0        # clipboard changes before this are JARVIS's own, not the user copying


def mark_own_clipboard(seconds: float = 1.5) -> None:
    """The next clipboard change(s) are ours (a copy fallback, a paste, a Copy
    button) -- the copy-panel must not pop up for them."""
    global _own_until
    _own_until = max(_own_until, time.monotonic() + seconds)


def own_clipboard() -> bool:
    return time.monotonic() < _own_until


def front_app() -> tuple[int, str]:
    if _WIN:
        from core.ax_tree import frontmost
        return frontmost()
    if not _OK:
        return 0, ""
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return int(app.processIdentifier()), str(app.localizedName() or "")


def _ax_selection(pid: int) -> str:
    if not pid or pid == os.getpid():
        return ""                        # our own window: this call would run Chromium on the wrong thread and abort
    try:
        app = AS.AXUIElementCreateApplication(pid)
        if pid not in _primed:
            _primed.add(pid)
            try:
                AS.AXUIElementSetAttributeValue(app, "AXManualAccessibility", True)
            except Exception:
                pass
        err, el = AS.AXUIElementCopyAttributeValue(app, "AXFocusedUIElement", None)
        if err or el is None:
            return ""
        err, sel = AS.AXUIElementCopyAttributeValue(el, "AXSelectedText", None)
        if err or sel is None:
            return ""
        return str(sel)
    except Exception:
        return ""


def _key(code: int) -> None:
    src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(src, code, down)
        Quartz.CGEventSetFlags(ev, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.01)


def _clipboard() -> tuple[object, str | None, int]:
    pb = NSPasteboard.generalPasteboard()
    return pb, pb.stringForType_(NSPasteboardTypeString), int(pb.changeCount())


def _restore(pb, previous: str | None) -> None:
    pb.clearContents()
    if previous is not None:
        pb.setString_forType_(previous, NSPasteboardTypeString)


def _copy_selection(timeout: float = 0.35) -> str:
    mark_own_clipboard(timeout + 1.5)
    pb, previous, count = _clipboard()
    _key(_KEY_C)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if int(pb.changeCount()) != count:
            break
        time.sleep(0.02)
    else:
        return ""                                     # nothing was selected: nothing copied
    text = pb.stringForType_(NSPasteboardTypeString) or ""
    _restore(pb, previous)
    return str(text)


def _read_windows() -> tuple[str, str]:
    from core.win import clipboard, uia
    _pid, name = front_app()
    text = uia.selected_text().strip()
    if not text:
        mark_own_clipboard(2.0)
        try:
            text = clipboard.copy_selection().strip()
        except Exception as exc:
            print(f"[Selection] copy failed: {exc}")
    return text[:20000], name


def _paste_windows(text: str, pid: int | None) -> bool:
    from core.win import clipboard, windows
    try:
        if pid:
            front = windows.foreground()
            if front is None or front.pid != pid:
                w = next((w for w in windows.top_level() if w.pid == pid), None)
                if w is None or not windows.focus(w.hwnd):
                    return False                      # better not at all than into the wrong window
        mark_own_clipboard(2.0)
        clipboard.paste(text)
        return True
    except Exception as exc:
        print(f"[Selection] paste failed: {exc}")
        return False


def read_selection() -> tuple[str, str]:
    """(highlighted text, front app name). Empty text when nothing is selected."""
    if _WIN:
        return _read_windows()
    if not _OK:
        return "", ""
    pid, name = front_app()
    text = _ax_selection(pid).strip()
    if not text:
        text = _copy_selection().strip()
    return text[:20000], name


def paste_text(text: str, pid: int | None = None) -> bool:
    """Type `text` over the current selection in the app `pid` (or the front one)."""
    if _WIN:
        return bool(text) and _paste_windows(text, pid)
    if not _OK or not text:
        return False
    try:
        if pid:
            from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is not None:
                app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
                time.sleep(0.15)
        mark_own_clipboard(2.0)
        pb, previous, _count = _clipboard()
        pb.clearContents()
        pb.setString_forType_(text, NSPasteboardTypeString)
        _key(_KEY_V)
        time.sleep(0.25)                              # let the app read it before restoring
        _restore(pb, previous)
        return True
    except Exception as exc:
        print(f"[Selection] paste failed: {exc}")
        return False
