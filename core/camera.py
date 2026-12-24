"""Opening the webcam, the same way everywhere.

On Windows the backend matters: DirectShow opens a camera in a few hundred
milliseconds where Media Foundation, OpenCV's own first choice there, often
takes several seconds. MJPG is asked for because many USB cameras fall to
10 fps at 720p in their raw format.
"""
from __future__ import annotations

import sys
import threading

# DirectShow keeps shared state while a camera is opened or let go. Two threads in there at
# once (Face ID and the gestures, both at start-up) corrupt memory and end the program.
_GATE = threading.RLock()


class _Camera:
    """A cv2.VideoCapture whose release() waits its turn."""

    def __init__(self, cap):
        self._cap = cap

    def __getattr__(self, name):
        return getattr(self._cap, name)

    def release(self) -> None:
        with _GATE:
            self._cap.release()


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
    with _GATE:
        cap = _open(index, size, fps)
    return cap if cap is None or sys.platform != "win32" else _Camera(cap)


def _open(index: int, size, fps):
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
