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

import atexit
import json
import subprocess
import sys
import threading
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


def _tie_to_us(proc: subprocess.Popen):
    """Have Windows end `proc` with us, however we end. While it waits for its
    answer it cannot notice that by itself. Keep the result: it is the tie."""
    if sys.platform != "win32":
        return None
    try:
        import win32job
        job = win32job.CreateJobObject(None, "")
        what = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(job, what)
        info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, what, info)
        win32job.AssignProcessToJobObject(job, int(proc._handle))
        return job
    except Exception as exc:
        print(f"[Geo] the location helper may outlive Jarvis for a while: {exc}")
        return None


class GeoLocator(QObject):
    fix = pyqtSignal(dict)            # {"lat", "lon", "acc"}
    status_changed = pyqtSignal(str)  # "granted" | "denied" | "unavailable" | "asking"
    _told = pyqtSignal(str)           # a line from the helper, brought over to the GUI thread

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status = "unknown"
        self._src = None
        self._helper: subprocess.Popen | None = None
        self._told.connect(self._heard)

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
        if sys.platform == "win32":
            self._begin_on_its_own()
            return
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

    def _begin_on_its_own(self) -> None:
        """Windows can take a minute to say whether the location may be known,
        and holds everything up meanwhile: core/geo_source.py asks for us."""
        if self._helper is not None and self._helper.poll() is None:
            self._ask_again()
            return
        try:
            self._helper = subprocess.Popen(
                [sys.executable, "-m", "core.geo_source"], cwd=str(BASE_DIR), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            print(f"[Geo] no position source: {exc}")
            self._set("unavailable")
            return
        atexit.register(self._helper.kill)
        self._job = _tie_to_us(self._helper)
        threading.Thread(target=self._listen, args=(self._helper,), daemon=True, name="geo").start()

    def _listen(self, helper: subprocess.Popen) -> None:
        for line in helper.stdout:
            self._told.emit(line.strip())

    def _heard(self, line: str) -> None:
        what, *rest = line.split() if line else ("",)
        try:
            if what == "fix":
                self._store(*map(float, rest))
            elif what == "state":
                self._set(rest[0])
        except (TypeError, ValueError, IndexError):
            print(f"[Geo] not understood: {line!r}")

    def _ask_again(self) -> None:
        try:
            self._helper.stdin.write("again\n")
        except OSError:
            pass

    def refresh(self) -> None:
        if self._helper is not None:
            self._begin_on_its_own()
        elif self._src is not None:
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
        self._store(c.latitude(), c.longitude(), acc)

    def _store(self, lat: float, lon: float, acc: float) -> None:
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
