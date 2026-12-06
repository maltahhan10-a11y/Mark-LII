"""Where the Mac is: macOS Location Services through Qt Positioning.

Started once by the hub at launch (GUI thread). It asks macOS for location
permission the proper way (Qt's QLocationPermission -- without that request,
and without NSLocationWhenInUseUsageDescription in the app bundle, macOS
silently says no), takes a fix, refreshes it every ten minutes, and keeps
the last fix on disk (config/last_fix.json), so the map and "near me" know
where you are from the first second of the next launch, not after a lookup.

Fixes flow into actions.maps_core.set_fix(), which everything else reads.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, pyqtSignal

BASE_DIR = Path(__file__).resolve().parent.parent
LAST_FIX = BASE_DIR / "config" / "last_fix.json"
REFRESH_MS = 10 * 60 * 1000


def load_last_fix() -> dict | None:
    try:
        d = json.loads(LAST_FIX.read_text(encoding="utf-8"))
        return d if {"lat", "lon", "t"} <= set(d) else None
    except Exception:
        return None


def save_last_fix(lat: float, lon: float, acc: float) -> None:
    try:
        LAST_FIX.parent.mkdir(parents=True, exist_ok=True)
        LAST_FIX.write_text(json.dumps({"lat": lat, "lon": lon, "acc": acc, "t": time.time()}), encoding="utf-8")
    except Exception:
        pass


class GeoLocator(QObject):
    fix = pyqtSignal(dict)            # {"lat", "lon", "acc"}
    status_changed = pyqtSignal(str)  # "granted" | "denied" | "unavailable" | "asking"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status = "unknown"
        self._src = None

    def start(self) -> None:
        """Ask for permission if needed, then start updates. Safe to call again."""
        try:
            from PyQt6.QtCore import QCoreApplication, QLocationPermission
            perm = QLocationPermission()
            perm.setAccuracy(QLocationPermission.Accuracy.Precise)
            perm.setAvailability(QLocationPermission.Availability.WhenInUse)
            app = QCoreApplication.instance()
            state = app.checkPermission(perm)
            if state == Qt.PermissionStatus.Granted:
                self._begin()
            elif state == Qt.PermissionStatus.Denied:
                self._set("denied")
            else:
                self._set("asking")
                app.requestPermission(perm, self, self._answered)
        except Exception as exc:                       # older Qt: no permission API -- just try
            print(f"[Geo] permission API unavailable ({exc}); trying directly")
            self._begin()

    def _answered(self, permission) -> None:
        try:
            from PyQt6.QtCore import QCoreApplication
            ok = QCoreApplication.instance().checkPermission(permission) == Qt.PermissionStatus.Granted
        except Exception:
            ok = False
        if ok:
            self._begin()
        else:
            self._set("denied")

    def _begin(self) -> None:
        if self._src is None:
            try:
                from PyQt6.QtPositioning import QGeoPositionInfoSource
                self._src = QGeoPositionInfoSource.createDefaultSource(self)
            except Exception as exc:
                print(f"[Geo] no position source: {exc}")
            if self._src is None:
                self._set("unavailable")
                return
            self._src.positionUpdated.connect(self._on_fix)
            self._src.errorOccurred.connect(lambda e: print(f"[Geo] position error: {e}"))
            self._src.setUpdateInterval(REFRESH_MS)
            self._src.startUpdates()
        self._set("granted")
        self._src.requestUpdate(10_000)

    def refresh(self) -> None:
        if self._src is not None:
            self._src.requestUpdate(10_000)
        else:
            self.start()

    def _on_fix(self, info) -> None:
        c = info.coordinate()
        if not c.isValid():
            return
        try:
            acc = float(info.attribute(info.Attribute.HorizontalAccuracy) or 0.0)
        except Exception:
            acc = 0.0
        lat, lon = c.latitude(), c.longitude()
        from actions import maps_core
        maps_core.set_fix(lat, lon, acc)
        save_last_fix(lat, lon, acc)
        self.fix.emit({"lat": lat, "lon": lon, "acc": acc})

    def _set(self, s: str) -> None:
        if s != self.status:
            self.status = s
            print(f"[Geo] location: {s}")
            self.status_changed.emit(s)


_locator: GeoLocator | None = None


def locator() -> GeoLocator:
    """The one locator (create it on the GUI thread)."""
    global _locator
    if _locator is None:
        _locator = GeoLocator()
    return _locator
