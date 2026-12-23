"""Windows' position source, in a process of its own (started by core/geo.py).

Creating it can take Windows a minute, and the call keeps Python's lock all
that time, so on a thread it still froze the whole app. Here it can take as
long as it likes.

    out:  "state granted" | "state unavailable" | "fix <lat> <lon> <accuracy>"
    in:   "again" asks for a fresh fix; the end of the input ends the process
"""
from __future__ import annotations

import os
import sys
import threading

from PyQt6.QtCore import QCoreApplication, QObject, pyqtSignal

REFRESH_MS = 10 * 60 * 1000


class _Asked(QObject):
    again = pyqtSignal()


def say(*words) -> None:
    print(*words, flush=True)


def main() -> int:
    app = QCoreApplication(sys.argv)
    asked = _Asked()

    def listen() -> None:
        for line in sys.stdin:
            if line.strip() == "again":
                asked.again.emit()
        os._exit(0)                                    # Jarvis is gone
    threading.Thread(target=listen, daemon=True).start()

    try:
        from PyQt6.QtPositioning import QGeoPositionInfoSource
        src = QGeoPositionInfoSource.createDefaultSource(app)
    except Exception:
        src = None
    if src is None:
        say("state unavailable")
        return 0

    def found(info) -> None:
        c = info.coordinate()
        if c.isValid():
            try:
                acc = float(info.attribute(info.Attribute.HorizontalAccuracy) or 0.0)
            except Exception:
                acc = 0.0
            say("fix", c.latitude(), c.longitude(), acc)
    src.positionUpdated.connect(found)
    asked.again.connect(lambda: src.requestUpdate(10_000))
    src.setUpdateInterval(REFRESH_MS)
    src.startUpdates()
    say("state granted")
    src.requestUpdate(10_000)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
