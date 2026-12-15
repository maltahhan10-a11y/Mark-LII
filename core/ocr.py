"""Reading text off the screen with Apple's own recogniser.

Vision runs on the Neural Engine, needs no network and no quota, and reads a
full Retina window in a few hundred milliseconds. The picture goes in at full
resolution -- the JPEG the vision model gets is a third of it, which is why
small print used to come back wrong. Nothing is uploaded or stored.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass


@dataclass
class Line:
    text: str
    confidence: float
    x: float                        # 0..1 from the left
    y: float                        # 0..1 from the top
    w: float
    h: float


def available() -> bool:
    if sys.platform != "darwin":
        return False
    import importlib.util
    return importlib.util.find_spec("Vision") is not None


def read_cgimage(image, fast: bool = False) -> list[Line]:
    """Every line of text in a CGImage, in reading order."""
    import objc
    import Vision
    with objc.autorelease_pool():
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelFast if fast
                                 else Vision.VNRequestTextRecognitionLevelAccurate)
        req.setUsesLanguageCorrection_(True)
        if req.respondsToSelector_("setAutomaticallyDetectsLanguage:"):
            req.setAutomaticallyDetectsLanguage_(True)
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, None)
        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise RuntimeError(f"text recognition failed: {err}")
        out = []
        for obs in req.results() or []:
            top = obs.topCandidates_(1)
            if not top:
                continue
            b = obs.boundingBox()
            out.append(Line(str(top[0].string()), float(top[0].confidence()), b.origin.x,
                            1 - b.origin.y - b.size.height, b.size.width, b.size.height))
    return reading_order(out)


def reading_order(lines: list[Line]) -> list[Line]:
    """Top to bottom; pieces whose middles share a row go left to right."""
    rows: list[list[Line]] = []
    for ln in sorted(lines, key=lambda a: a.y + a.h / 2):
        mid = ln.y + ln.h / 2
        if rows:
            ref = rows[-1][0]
            if abs(mid - (ref.y + ref.h / 2)) < 0.5 * min(ln.h, ref.h):
                rows[-1].append(ln)
                continue
        rows.append([ln])
    return [ln for row in rows for ln in sorted(row, key=lambda a: a.x)]


def as_text(lines: list[Line]) -> str:
    """Lines back into text: one row per line, a blank line at a real gap."""
    out, prev = [], None
    for ln in lines:
        if prev is not None and abs((ln.y + ln.h / 2) - (prev.y + prev.h / 2)) < 0.5 * min(ln.h, prev.h):
            out[-1] += "   " + ln.text
        else:
            if prev is not None and ln.y - (prev.y + prev.h) > 1.6 * prev.h:
                out.append("")
            out.append(ln.text)
        prev = ln
    return "\n".join(out)


def front_window() -> tuple[int, str, str]:
    """(window id, app, title) of the front-most ordinary window that is not ours."""
    import Quartz
    mine = os.getpid()
    for w in Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0) or []:
        b = w.get("kCGWindowBounds", {})
        if (w.get("kCGWindowLayer", 1) == 0 and w.get("kCGWindowOwnerPID") != mine
                and b.get("Width", 0) > 200 and b.get("Height", 0) > 120 and w.get("kCGWindowAlpha", 1) > 0.05):
            return int(w["kCGWindowNumber"]), str(w.get("kCGWindowOwnerName") or ""), str(w.get("kCGWindowName") or "")
    return 0, "", ""


def grab(whole_screen: bool = False):
    """(CGImage, app, title): the front window, or everything on the main display."""
    import Quartz
    if not whole_screen:
        wid, app, title = front_window()
        if wid:
            img = Quartz.CGWindowListCreateImage(
                Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, wid,
                Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageBestResolution)
            if img is not None and Quartz.CGImageGetWidth(img) > 1:
                return img, app, title
    img = Quartz.CGWindowListCreateImage(
        Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()), Quartz.kCGWindowListOptionOnScreenOnly, 0,
        Quartz.kCGWindowImageBestResolution)
    if img is None or Quartz.CGImageGetWidth(img) <= 1:
        raise RuntimeError("macOS did not allow a picture of the screen (System Settings > Privacy & Security > "
                           "Screen Recording)")
    return img, "", ""
