"""Runs the parts of a plugin that are more than a voice tool.

core/plugin_loader.py finds plugins and dispatches their tools; this host
gives the rest of a plugin somewhere to live:

    PAGES = {"orb": "skins.js", "hub": "skins.js"}
        Scripts from plugins/web/, injected into the 3D orb / hub pages
        whenever they load. They call JP.register(name, {...}) (orb3d/plugins.js)
        and are switched on and off with the plugin.
    HOLO = {"kind": ("TITLE", paint)}
        Extra Holo Desk displays; paint(p, rect, colour, now) draws the body.
    start(ctx) / stop(ctx)
        A service that runs while the plugin is enabled (GUI thread; start
        your own threads for anything slow).
    on_event(ctx, kind, *args)
        "transcript" (who, text) and friends, as JARVIS sees them.
    on_shutdown(ctx) -> seconds
        A last moment before exit (the boot cinematic's power-down).
    on_page(ctx, page)
        A page just got this plugin's script (and it is enabled).

Everything a hook touches happens on the GUI thread; ctx.gui / ctx.js are
safe from any thread. A hook that raises is logged and that plugin skipped --
one broken plugin never takes the others (or JARVIS) down with it.
"""
from __future__ import annotations

import threading
import time
import traceback
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

BASE = Path(__file__).resolve().parent.parent
WEB_DIR = BASE / "plugins" / "web"
DATA_DIR = BASE / "config" / "plugins"

HOST: "PluginHost | None" = None          # the one host, once the UI builds it


def _enabled(name: str) -> bool:
    from memory.config_manager import get_plugin_enabled
    return get_plugin_enabled(name)


class PluginContext:
    """What a plugin's hooks get: the UI, the pages, speech, a data folder."""

    def __init__(self, host: "PluginHost", rec):
        self._host, self.rec, self.name = host, rec, rec.name
        self.state: dict = {}                  # the plugin's own scratch space

    @property
    def ui(self):
        return self._host.ui

    @property
    def win(self):
        return getattr(self._host.ui, "_win", None)

    @property
    def data_dir(self) -> Path:
        d = DATA_DIR / self.name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def enabled(self) -> bool:
        return _enabled(self.name)

    def gui(self, fn) -> None:
        """Run fn() on the GUI thread (from any thread)."""
        self._host.gui(fn)

    def js(self, page: str, code: str) -> None:
        """Run code on the "orb" / "hub" page, or "all" of them (any thread)."""
        self._host.js(page, code)

    def call(self, page: str, fn: str, *args) -> None:
        """JP.call(<this plugin>, fn, ...args) on a page."""
        import json
        self.js(page, f"window.JP && JP.call({json.dumps(self.name)}, {json.dumps(fn)}"
                      + "".join(", " + json.dumps(a) for a in args) + ")")

    def say(self, text: str) -> None:
        """Ask JARVIS to say something (a no-op with no live session)."""
        fn = getattr(self._host.ui, "request_say", None)
        if callable(fn):
            fn(text)

    def log(self, text: str) -> None:
        try:
            self._host.ui.write_log(f"SYS: [{self.name}] {text}")
        except Exception:
            print(f"[{self.name}] {text}")


class _Gui(QObject):
    run = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.run.connect(self._call)

    @staticmethod
    def _call(fn) -> None:
        try:
            fn()
        except Exception:
            traceback.print_exc()


class PluginHost:
    """Built on the GUI thread (JarvisUI); fed plugins by JarvisLive."""

    def __init__(self, ui):
        global HOST
        self.ui = ui
        self._gui = _Gui()
        self._recs: list = []
        self._ctx: dict[str, PluginContext] = {}
        self._live: set[str] = set()           # services started
        self._pages: dict[str, callable] = {}  # page -> js runner (GUI thread)
        self._lock = threading.Lock()
        HOST = self

    # ── plumbing ──────────────────────────────────────────────────────────
    def gui(self, fn) -> None:
        self._gui.run.emit(fn)

    def js(self, page: str, code: str) -> None:
        def go():
            for name, run in list(self._pages.items()):
                if page in ("all", name):
                    run(code)
        self.gui(go)

    def _safe(self, rec, hook: str, *args):
        fn = getattr(rec.module, hook, None)
        if fn is None:
            return None
        try:
            return fn(self._ctx[rec.name], *args)
        except Exception as exc:
            print(f"[Plugins] {rec.name}.{hook} failed: {exc}")
            traceback.print_exc()
            return None

    # ── lifecycle ─────────────────────────────────────────────────────────
    def attach(self, registry, reconnect=None) -> None:
        """JarvisLive found the plugins (any thread): bring the enabled ones up.
        `reconnect()` rebuilds the voice session, so a new tool is declared."""
        self.registry, self.reconnect = registry, reconnect

        def go():
            self._recs = [r for r in registry.records() if r.hooks]
            for r in self._recs:
                self._ctx.setdefault(r.name, PluginContext(self, r))
            for r in self._recs:
                self._apply(r, _enabled(r.name))
            for page in list(self._pages):
                self._inject(page)
        self.gui(go)

    def page_ready(self, page: str, run_js) -> None:
        """A page finished loading (GUI thread): give it every plugin script."""
        self._pages[page] = run_js
        self._inject(page)

    def _inject(self, page: str) -> None:
        run = self._pages.get(page)
        if run is None:
            return
        for r in self._recs:
            file = (getattr(r.module, "PAGES", None) or {}).get(page)
            if not file:
                continue
            try:
                src = (WEB_DIR / file).read_text(encoding="utf-8")
            except OSError as exc:
                print(f"[Plugins] {r.name}: page script {file} missing ({exc})")
                continue
            run(f"(function(){{\n{src}\n}})();")
            on = _enabled(r.name)
            run(f"window.JP && JP.setEnabled({r.name!r}, {str(on).lower()})")
            if on and "on_page" in dir(r.module):
                self._safe(r, "on_page", page)           # e.g. re-apply the saved skin

    def adopt(self, path) -> object:
        """A plugin file appeared while running (plugin_creator): load it, bring
        up its hooks, and refresh the voice session so its tool is declared."""
        reg = getattr(self, "registry", None)
        if reg is None:
            raise RuntimeError("plugins aren't attached yet")
        rec = reg.load_file(path)
        if not rec.valid:
            return rec

        def go():
            self._recs = [r for r in self._recs if r.name != rec.name] + ([rec] if rec.hooks else [])
            self._ctx[rec.name] = PluginContext(self, rec)
            if rec.hooks:
                self._apply(rec, _enabled(rec.name))
                for page in list(self._pages):
                    self._inject(page)
        self.gui(go)
        if rec.run is not None and callable(getattr(self, "reconnect", None)):
            self.reconnect(True, f"new plugin {rec.name}")
        return rec

    def set_enabled(self, name: str, on: bool) -> None:
        """The Plugins tab flipped a switch (any thread): apply it now."""
        def go():
            rec = next((r for r in self._recs if r.name == name), None)
            if rec is not None:
                self._apply(rec, on)
        self.gui(go)

    def _apply(self, rec, on: bool) -> None:
        if getattr(rec.module, "PAGES", None):
            for page in self._pages.values():
                page(f"window.JP && JP.setEnabled({rec.name!r}, {str(bool(on)).lower()})")
        self._holo(rec, on)
        if on and rec.name not in self._live:
            self._live.add(rec.name)
            self._safe(rec, "start")
        elif not on and rec.name in self._live:
            self._live.discard(rec.name)
            self._safe(rec, "stop")

    def _holo(self, rec, on: bool) -> None:
        holo = getattr(rec.module, "HOLO", None)
        view = getattr(getattr(self.ui, "_win", None), "_camera_view", None)
        if not holo or view is None or not hasattr(view, "add_display"):
            return
        for kind, spec in holo.items():
            title, paint, size = (tuple(spec) + (None,))[:3]          # (title, paint[, (w, h)])
            if on:
                view.add_display(kind, title, paint, size)
            else:
                view.remove_display(kind)

    # ── events ────────────────────────────────────────────────────────────
    def emit(self, kind: str, *args) -> None:
        """Any thread: tell every enabled plugin with on_event."""
        def go():
            for r in self._recs:
                if r.name in self._live and "on_event" in r.hooks:
                    self._safe(r, "on_event", kind, *args)
        if any("on_event" in r.hooks for r in self._recs):
            self.gui(go)

    def shutdown(self, budget: float = 2.5) -> None:
        """Worker thread: give plugins their last moment, then return."""
        done, wait = threading.Event(), [0.0]

        def go():
            for r in self._recs:
                if r.name in self._live and "on_shutdown" in r.hooks:
                    wait[0] = max(wait[0], float(self._safe(r, "on_shutdown") or 0))
            done.set()
        self.gui(go)
        done.wait(1.0)
        time.sleep(min(budget, wait[0]))


def emit(kind: str, *args) -> None:
    if HOST is not None:
        HOST.emit(kind, *args)


def shutdown_all(budget: float = 2.5) -> None:
    if HOST is not None:
        HOST.shutdown(budget)


def page_ready(page: str, run_js) -> None:
    if HOST is not None:
        HOST.page_ready(page, run_js)
