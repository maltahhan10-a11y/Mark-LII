"""The hub's GLOBE view: a live 3D Earth with aircraft, earthquakes and the ISS.

The page (orb3d/globe.html) draws everything; this widget feeds it. Data is
fetched off the GUI thread and only while the view is on screen -- the
flight network's free tier is rationed, so a hidden globe costs nothing.

Commands from anywhere (the `world` voice tool runs on a worker thread) go
through `request()`, which hops onto the GUI thread with a queued signal and
waits for the page if it is still loading.

The page talks back through its title ("req:route:EK202:<n>",
"req:center:24.7,46.7:<n>") -- a clicked plane asks for its route, a
settled rotation asks for the aircraft under the new centre. No web
channel dependency, nothing to keep in sync.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QVBoxLayout, QWidget

import hub_theme as T
from hub_web import watch
from actions import world_data as wd

_HTML = Path(__file__).resolve().parent / "orb3d" / "globe.html"


class _Bus(QObject):
    cmd = pyqtSignal(str, dict)


_bus: _Bus | None = None                 # None while the panel is closed
_early: list[tuple[str, dict]] = []


def request(cmd: str, **kw) -> None:
    """Thread-safe: focus / layer / track on the globe."""
    if _bus is None:
        _early.append((cmd, kw))
        del _early[:-20]
        from hub_panels import want
        want("globe")                    # a command for a closed globe opens it
    else:
        _bus.cmd.emit(cmd, kw)


class GlobeView(QWidget):
    _push = pyqtSignal(str)                  # JS to run, from worker threads
    mode_changed = pyqtSignal(str)           # "2d" (map) / "3d" (globe) -- the hub makes room for the map
    fullscreen_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        global _bus
        self._ready = False
        self._queue: list[str] = []
        self._center: tuple[float, float] | None = None
        self._busy: set[str] = set()
        T.css(self, lambda: f"background: {T.C.BG};")
        T.bus.changed.connect(self.apply_theme)
        self._power: dict = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        # The page (a whole Chromium renderer) is built the first time the
        # globe is shown or a command targets it -- not at launch, where most
        # sessions never look at it. JS sent before then waits in _queue.
        self._web = None
        self._lay = lay
        self._push.connect(self._js)
        _bus = _Bus(self)
        _bus.cmd.connect(self._on_cmd)
        for cmd, kw in _early:
            self._on_cmd(cmd, kw)
        _early.clear()

        self._t_flights = QTimer(self, timeout=lambda: self._fetch("flights"))
        self._t_quakes = QTimer(self, timeout=lambda: self._fetch("quakes"))
        self._t_iss = QTimer(self, timeout=lambda: self._fetch("iss"))

    # ── page plumbing ────────────────────────────────────────────────────
    def _ensure_web(self) -> None:
        if self._web is not None:
            return
        try:
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            from PyQt6.QtWebEngineCore import QWebEngineSettings
            v = QWebEngineView(self)
            v.page().setBackgroundColor(QColor(T.C.BG))
            # The page is a local file; without this every remote request it
            # makes (the map's tiles) is silently refused -- a black map.
            v.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
            # From 6.10 on, setting only that one shuts the page out of its own
            # scripts and styles, which leaves an empty globe.
            v.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
            v.loadFinished.connect(self._on_loaded)
            watch(v, "globe")
            v.titleChanged.connect(self._on_title)
            v.setUrl(QUrl.fromLocalFile(str(_HTML)))
            self._lay.addWidget(v)
            self._web = v
        except Exception as exc:
            print(f"[Globe] unavailable: {exc}")
            self._web = False                      # don't retry every call

    def set_power_state(self, s: dict) -> None:
        self._power = {k: s.get(k) for k in ("eco", "paused", "calm")}
        self._js(f"globe.setPower({json.dumps(self._power)})")

    def unload(self) -> None:
        """Let the page go: the textures and its renderer process are most of what JARVIS uses while it is open."""
        for t in (self._t_flights, self._t_quakes, self._t_iss):
            t.stop()
        self._stop_cameras()
        web, self._web, self._ready = self._web, None, False
        self._queue.clear()
        if web:
            self._lay.removeWidget(web)
            web.hide()
            web.deleteLater()

    def closing(self) -> None:
        global _bus
        _bus = None

    def _js(self, code: str) -> None:
        if not self._ready:
            self._queue = (self._queue + [code])[-60:]     # never-opened globe: keep the latest
            return
        if self._web:
            self._web.page().runJavaScript(f"window.globe && ({code})")

    def _call(self, fn: str, *args) -> None:
        self._push.emit(f"globe.{fn}(" + ",".join(json.dumps(a) for a in args) + ")")

    def _on_loaded(self, ok: bool) -> None:
        self._ready = bool(ok)
        if not ok:
            return
        self.apply_theme()
        if self._power:
            self._js(f"globe.setPower({json.dumps(self._power)})")
        for code in self._queue:
            self._js(code)
        self._queue.clear()
        self._fetch("home")
        if self.isVisible():
            self._start()

    def apply_theme(self) -> None:
        import theme
        t = theme.tokens()
        self._js(f"globe.setAccent({t['PRI']!r})")
        if self._ready and self._web:
            self._web.page().runJavaScript(theme.web_vars())

    def _on_title(self, title: str) -> None:
        if not title.startswith("req:"):
            return
        if title.startswith("req:mode:"):                # req:mode:2d:<n>
            self.mode_changed.emit(title.split(":")[2])
            return
        if title.startswith("req:fullscreen"):
            self.fullscreen_requested.emit()
            return
        if title.startswith("req:cam:"):                 # req:cam:live:<url-encoded id>:<n>
            self._camera_request(*title[8:].rsplit(":", 1)[0].split(":", 1))
            return
        if title.startswith("req:map:"):                 # the 2D map: req:map:<url-encoded JSON>:<n>
            from urllib.parse import unquote
            try:
                self._map_request(json.loads(unquote(title[8:].rsplit(":", 1)[0])))
            except Exception as exc:
                print(f"[Map] bad request: {exc}")
            return
        parts = title.split(":")
        if len(parts) >= 3 and parts[1] == "route":
            cs = parts[2]
            self._bg("route:" + cs, lambda: self._call("setRoute", cs, wd.route(cs)))
        elif len(parts) >= 3 and parts[1] == "center":
            try:
                lat, lon = (float(v) for v in parts[2].split(","))
            except ValueError:
                return
            self._center = (lat, lon)
            self._fetch("flights")

    def _on_cmd(self, cmd: str, kw: dict) -> None:
        self._ensure_web()                         # a voice command is about the globe: build it
        if cmd == "map":                           # voice: show a route / results on the 2D map
            self._locate()
            self._js(f"globe.map.show({json.dumps(kw.get('data') or {})})")
            return
        if cmd == "focus":
            self._js(f"globe.focus({json.dumps(kw.get('target') or 'home')})")
        elif cmd == "cameras":
            self._cams = {c["id"]: c for c in kw.get("list") or []}
            self._stop_cameras()
            self._js(f"globe.cameras.show({json.dumps(kw.get('list') or [])}, {json.dumps(kw.get('place') or '')}, "
                     f"{json.dumps(kw.get('lat'))}, {json.dumps(kw.get('lon'))})")
        elif cmd == "layer":
            self._js(f"globe.layer({json.dumps(kw.get('name') or '')}, true)")
        elif cmd == "radar":
            self._js("globe.radar(true)")
        elif cmd == "track":
            self._js(f"globe.track({json.dumps((kw.get('callsign') or '').upper())})")

    # ── public cameras ───────────────────────────────────────────────────
    def _camera_request(self, what: str, cam_id: str) -> None:
        from urllib.parse import unquote

        from actions.cameras import Live
        cam_id = unquote(cam_id)
        if what == "live":
            cam = getattr(self, "_cams", {}).get(cam_id)
            if not cam or not Live.start(cam, lambda i, url: self._call("cameras.frame", i, url)):
                self._call("cameras.over", cam_id)
        else:
            Live.stop("" if what == "closed" else cam_id)

    @staticmethod
    def _stop_cameras() -> None:
        import sys
        mod = sys.modules.get("actions.cameras")     # never loaded: nothing can be running
        if mod:
            mod.Live.stop()

    # ── the 2D map ───────────────────────────────────────────────────────
    def _map_request(self, req: dict) -> None:
        """From the page: route / nearby / places / save / delete / suggest / locate."""
        from actions import maps_core as mc
        op, rid = req.get("op"), req.get("id")

        def reply(data):
            self._call("map.result", {"op": op, "id": rid, "data": data})
        if op == "locate":
            self._locate()
            reply(mc.location())
        elif op == "places":
            self._bg("map-places", lambda: reply({"places": mc.places(), "me": mc.location()}))
        elif op == "route":
            self._bg(f"map-route-{rid}", lambda: reply(mc.route(req.get("to") or req.get("dest") or {},
                                                                 req.get("mode") or "car", req.get("from") or None,
                                                                 all_modes=True)))
        elif op == "nearby":
            self._bg(f"map-nearby-{rid}", lambda: reply(mc.nearby(req.get("q", ""), req.get("near") or None,
                                                                  float(req.get("radius") or 5))))
        elif op == "ask":                            # Ask JARVIS: a plain-language place request
            self._bg(f"map-ask-{rid}", lambda: reply(mc.ask_places(req.get("q", ""), req.get("near") or None)))
        elif op == "suggest":
            self._bg(f"map-suggest-{rid}", lambda: reply({"q": req.get("q"), "hits": mc.suggest(req.get("q", ""))}))
        elif op == "search":                         # Enter: every candidate, as pins and a list
            def go():
                hits = mc.suggest(req.get("q", ""), limit=10) or mc.geocode(req.get("q", ""), limit=8)
                me = mc.location()
                for h in hits:
                    h.setdefault("km", round(mc.km(me["lat"], me["lon"], h["lat"], h["lon"]), 2))
                reply({"query": req.get("q", ""), "center": me, "results": hits, "radius_km": 0, "search": True})
            self._bg(f"map-search-{rid}", go)
        elif op == "setme":                         # "I'm here" from the map's right-click menu
            from core.geo import save_last_fix
            mc.set_fix(float(req["lat"]), float(req["lon"]))
            save_last_fix(float(req["lat"]), float(req["lon"]), 0.0)
        elif op == "save":
            self._bg("map-save", lambda: reply(mc.save_place(req.get("name", ""), req.get("where", ""))))
        elif op == "delete":
            mc.delete_place(req.get("name", ""))
            reply({"places": mc.places()})

    def _locate(self) -> None:
        """Ask the hub's GeoLocator for a fresh fix (it handles permission)."""
        from core import geo
        loc = geo.locator()
        if not getattr(self, "_geo_wired", False):
            loc.fix.connect(lambda _f: self._push_me())
            self._geo_wired = True
        loc.refresh()

    def _push_me(self) -> None:
        from actions import maps_core as mc
        self._call("map.setMe", mc.location())

    # ── data ─────────────────────────────────────────────────────────────
    def _bg(self, key: str, fn) -> None:
        if key in self._busy:
            return
        self._busy.add(key)

        def run():
            try:
                fn()
            except Exception as exc:
                print(f"[Globe] {key}: {exc}")
            finally:
                self._busy.discard(key)
        threading.Thread(target=run, daemon=True, name=f"globe-{key}").start()

    def _fetch(self, kind: str) -> None:
        if kind == "home":
            self._bg("home", lambda: self._call("setHome", wd.home()))
        elif kind == "flights":
            def go():
                lat, lon = self._center or (wd.home()["lat"], wd.home()["lon"])
                fl = wd.flights(lat, lon, half_deg=4.5, ttl=18)
                self._call("setFlights", fl, {"lat": lat, "lon": lon, "error": wd.last_error("flights")})
            self._bg("flights", go)
        elif kind == "quakes":
            self._bg("quakes", lambda: self._call("setQuakes", wd.quakes("day", 2.5)))
        elif kind == "iss":
            self._bg("iss", lambda: self._call("setISS", wd.iss(), wd.iss_track()))

    def _start(self) -> None:
        for kind in ("flights", "quakes", "iss"):
            self._fetch(kind)
        self._t_flights.start(20_000)
        self._t_quakes.start(300_000)
        self._t_iss.start(30_000)          # the page interpolates along the track in between

    def showEvent(self, e):
        super().showEvent(e)
        self._ensure_web()
        self._js("globe.setVisible(true)")
        if self._ready:
            self._start()

    def hideEvent(self, e):
        super().hideEvent(e)
        if self._web:
            self._js("globe.setVisible(false)")
        self._stop_cameras()
        for t in (self._t_flights, self._t_quakes, self._t_iss):
            t.stop()
