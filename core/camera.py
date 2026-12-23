"""Opening the webcam, the same way everywhere.

On Windows the backend matters: DirectShow opens a camera in a few hundred
milliseconds where Media Foundation, OpenCV's own first choice there, often
takes several seconds. MJPG is asked for because many USB cameras fall to
10 fps at 720p in their raw format.
"""
from __future__ import annotations

import sys


def backends() -> list[int]:
    """Backends to try, best first."""
    import cv2
    if sys.platform == "win32":
        names = ("CAP_DSHOW", "CAP_MSMF", "CAP_ANY")
    elif sys.platform == "darwin":
        names = ("CAP_AVFOUNDATION", "CAP_ANY")
    else:
        names = ("CAP_ANY",)
    return [getattr(cv2, n) for n in names if hasattr(cv2, n)] or [0]


def backend() -> int:
    return backends()[0]


def open_camera(index: int = 0, size: tuple[int, int] | None = None, fps: int | None = None):
    """An opened cv2.VideoCapture, or None when the camera cannot be used."""
    import cv2
    for b in backends():
        cap = cv2.VideoCapture(int(index), b)
        if not cap.isOpened():
            cap.release()
            continue
        if size:
            if sys.platform == "win32":
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
        if fps:
            cap.set(cv2.CAP_PROP_FPS, fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)            # the newest frame, not a queue of old ones
        return cap
    return None


def permission_hint() -> str:
    if sys.platform == "win32":
        return ("Allow it in Settings > Privacy & security > Camera "
                "(also 'Let desktop apps access your camera'), and close other programs using it.")
    return "Grant Camera permission in System Settings > Privacy & Security."
