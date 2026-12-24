"""Has macOS been asked about the camera yet? Answered without opening it.

AVFoundation is loaded straight from the system, so this needs no extra
package. Off macOS, or if anything about that fails, the answer is "unknown"
and callers fall back to opening the camera and seeing what happens.
"""
from __future__ import annotations

import sys

_NAMES = {0: "undecided", 1: "restricted", 2: "denied", 3: "authorized"}


def status() -> str:
    """undecided | restricted | denied | authorized | unknown"""
    if sys.platform != "darwin":
        return "unknown"
    try:
        import objc
        objc.loadBundle("AVFoundation", {}, "/System/Library/Frameworks/AVFoundation.framework")
        device = objc.lookUpClass("AVCaptureDevice")
        return _NAMES.get(int(device.authorizationStatusForMediaType_("vide")), "unknown")
    except Exception:
        return "unknown"
