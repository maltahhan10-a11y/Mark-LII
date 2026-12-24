"""Keeps a web view alive.

Each Chromium page (the reactor, the globe, Sketch Lab) runs in a process of its
own. When macOS kills that process for memory, or a graphics driver fault takes
it, the view goes blank for good and nothing says why. watch() writes it in the
crash log and loads the page again, a few times at most.
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QTimer

MOST, WITHIN_S = 3, 300.0


def watch(view, name: str) -> None:
    """loadFinished fires again after a reload, so whoever fills the page in on loading does so again."""
    died: list[float] = []

    def gone(status, code) -> None:
        if status.name == "NormalTerminationStatus":
            return                                       # we let it go ourselves
        now = time.monotonic()
        died[:] = [t for t in died if now - t < WITHIN_S] + [now]
        again = len(died) <= MOST
        from core import crash_guard
        crash_guard.note(f"the {name} page stopped ({status.name}, code {code}); " + ("loading it again" if again else f"it keeps stopping, so it stays off until {name} is opened again"))
        if again:
            QTimer.singleShot(400 * len(died), view, view.reload)      # dropped with the view if that is closed first
    view.page().renderProcessTerminated.connect(gone)
