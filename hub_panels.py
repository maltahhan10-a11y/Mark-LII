"""The hub's panels as tabs: each one exists, and costs something, only while it is open.

    open     builds the panel the first time (the globe, Sketch Lab and the reactor
             are whole Chromium pages) and puts a tab up for it
    leave    a panel in the background gets hideEvent and stops its feeds and frames;
             after `sleep_after` seconds its page is thrown away and the tab stays
    close    the tab goes and the memory goes with it
    pop out  the panel moves to a window of its own and keeps its state
    hub shut everything sleeps after HUB_SLEEP_S

A panel with something heavy to free defines unload(); its next showEvent is
expected to build it again. Panels marked fresh are rebuilt on every opening
(settings, memory: they read the current state when made).

Measured 2026-12-16 with tools/panel_bench.py: a panel in a Python process of its
own costs 460 MB (Sketch Lab) to 1,144 MB (globe) because each one carries its own
Qt and Chromium, so panels share this process and give back what they used.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Callable

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

import hub_theme as T
from hub_fonts import fit

HUB_SLEEP_S = 90.0
_opener: Callable[[str], None] | None = None


def on_want(fn: Callable[[str], None] | None) -> None:
    """fn(key), called from any thread, when a command arrives for a panel that is not open."""
    global _opener
    _opener = fn


def want(key: str) -> None:
    if _opener is not None:
        _opener(key)


@dataclass
class Spec:
    key: str
    label: str
    icon: str
    build: Callable[[], QWidget]
    hint: str = ""
    fresh: bool = False            # rebuilt on every opening
    wide: bool = False             # takes the side panel's room too
    pinned: bool = False           # no close button


class BrokenPanel(QWidget):
    """Stands in for a panel that could not be made, so one bad panel costs one tab and nothing else."""
    again = pyqtSignal(str)

    def __init__(self, spec: Spec, why: str):
        super().__init__()
        from hub_cards import button, label
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True); self.setObjectName("Broken")
        T.css(self, lambda: f"QWidget#Broken {{ background: {T.C.BG}; }}")
        v = QVBoxLayout(self); v.setContentsMargins(40, 40, 40, 40); v.setSpacing(8); v.addStretch()
        for w in (label(f"{spec.label} could not open", 13, weight=600), label("The rest of JARVIS is fine. The details are in Logs, under Crashes.", 9.5, "TEXT_MED", wrap=True),
                  label(why, 8.5, "TEXT_DIM", mono=True, wrap=True)):
            w.setAlignment(Qt.AlignmentFlag.AlignHCenter); v.addWidget(w)
        b = button("Try again", "solid"); b.clicked.connect(lambda: self.again.emit(spec.key))
        h = QHBoxLayout(); h.addStretch(); h.addWidget(b); h.addStretch(); v.addSpacing(10); v.addLayout(h); v.addStretch()


class PanelWindow(QWidget):
    """One panel in its own window. Closing the window closes the panel."""
    closing = pyqtSignal(str)
    docking = pyqtSignal(str)

    def __init__(self, spec: Spec, widget: QWidget, title: str):
        super().__init__(None, Qt.WindowType.Window)
        self.key = spec.key
        self.setWindowTitle(f"{spec.label} — {title}")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(self, lambda: f"PanelWindow {{ background: {T.C.BG}; }}")
        self.resize(1080, 720)
        v = QVBoxLayout(self); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        bar = QWidget(); bar.setFixedHeight(34)
        h = QHBoxLayout(bar); h.setContentsMargins(14, 0, 8, 0)
        name = QLabel(spec.label); fit(name, 9, 500)
        T.css(name, lambda: f"color: {T.C.TEXT_MED}; background: transparent;")
        back = QPushButton("Move back to the hub"); fit(back, 8); back.setCursor(Qt.CursorShape.PointingHandCursor)
        T.css(back, lambda: f"QPushButton {{ color: {T.C.TEXT_MED}; background: transparent; border: none; border-radius: {T.radius('s')}px;"
                            f" padding: 4px 10px; }} QPushButton:hover {{ color: {T.C.TEXT}; background: {T.C.PANEL2}; }}")
        back.clicked.connect(lambda: self.docking.emit(self.key))
        h.addWidget(name); h.addStretch(); h.addWidget(back)
        T.css(bar, lambda: f"background: {T.C.DARK}; border-bottom: 1px solid {T.C.BORDER};")
        v.addWidget(bar)
        self.widget = widget
        v.addWidget(widget, 1)
        widget.show()

    def release(self) -> QWidget:
        w, self.widget = self.widget, None
        w.setParent(None)
        return w

    def closeEvent(self, e):
        if self.widget is not None:
            self.closing.emit(self.key)
        super().closeEvent(e)


class PanelHost(QStackedWidget):
    changed = pyqtSignal()                       # tabs, or which one is in front
    shown = pyqtSignal(str)                      # a panel came to the front

    def __init__(self, specs, title: str = "JARVIS", parent=None):
        super().__init__(parent)
        self.specs: dict[str, Spec] = {s.key: s for s in specs}
        self.title = title
        self.sleep_after = 300.0                 # 0: background panels keep their memory
        self._built: dict[str, QWidget] = {}
        self._tabs: list[str] = []
        self._windows: dict[str, PanelWindow] = {}
        self._asleep: set[str] = set()
        self._seen: dict[str, float] = {}
        self._front = ""
        self._leaving: list[QWidget] = []
        self._guest: QWidget | None = None       # a live camera picture borrowing the space
        self._hub_hidden_at = 0.0
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._doze)
        self._tick.start(15_000)

    # ── what is open ───────────────────────────────────────────────────────
    def tabs(self) -> list[dict]:
        return [{"key": k, "label": self.specs[k].label, "icon": self.specs[k].icon, "front": k == self._front,
                 "pinned": self.specs[k].pinned, "asleep": k in self._asleep} for k in self._tabs]

    @property
    def front(self) -> str:
        return self._front

    def is_open(self, key: str) -> bool:
        return key in self._tabs or key in self._windows

    def popped(self, key: str) -> bool:
        return key in self._windows

    def on_screen(self, key: str) -> bool:
        w = self._built.get(key)
        return bool(w is not None and w.isVisible() and (key in self._windows or (key == self._front and self._guest is None)))

    def widget(self, key: str) -> QWidget | None:
        return self._built.get(key)

    def adopt(self, key: str, widget: QWidget) -> None:
        """A panel somebody else made and keeps (the reactor): the host only shows and hides it."""
        self._built[key] = widget
        self.addWidget(widget)

    def ensure(self, key: str) -> QWidget:
        w = self._built.get(key)
        if w is None:
            w = self._make(self.specs[key])
            self._built[key] = w
            self.addWidget(w)
        self._asleep.discard(key)
        return w

    def _make(self, spec: Spec) -> QWidget:
        from core import crash_guard
        try:
            with crash_guard.doing(f"opening the {spec.label} panel"):
                return spec.build()
        except Exception as exc:
            crash_guard.caught(type(exc), exc, sys.exc_info()[2], f"opening the {spec.label} panel")
            w = BrokenPanel(spec, f"{type(exc).__name__}: {exc}"[:300])
            # On the next turn of the event loop: this deletes the very button that was clicked.
            w.again.connect(lambda key: QTimer.singleShot(0, lambda: self._retry(key)))
            return w

    def _retry(self, key: str) -> None:
        popped = key in self._windows
        if popped:
            self.close(key)
        else:
            self._drop(key)
        self.open(key)
        if popped:
            self.pop_out(key)

    # ── open, close, move ──────────────────────────────────────────────────
    def open(self, key: str) -> QWidget | None:
        if key not in self.specs:
            return None
        if key in self._windows:
            win = self._windows[key]
            win.show(); win.raise_(); win.activateWindow()
            self.shown.emit(key)
            return self._built.get(key)
        if self.specs[key].fresh and key in self._built and key != self._front:
            self._drop(key)
        w = self.ensure(key)
        if key not in self._tabs:
            self._tabs.append(key)
        if self._front and self._front != key:
            self._seen[self._front] = time.monotonic()
        self._front = key
        if self._guest is None:
            self.setCurrentWidget(w)
        self.changed.emit()
        self.shown.emit(key)
        return w

    def close(self, key: str) -> None:                                    # noqa: A003  (a tab, not the widget)
        win = self._windows.pop(key, None)
        if win is not None:
            win.release(); win.hide(); win.deleteLater()
        elif key not in self._tabs or self.specs[key].pinned:
            return
        else:
            i = self._tabs.index(key)
            self._tabs.remove(key)
            if key == self._front:
                self._front = ""
                after = self._tabs[min(i, len(self._tabs) - 1)] if self._tabs else next(iter(self.specs))
                self.open(after)
        self._drop(key)
        self.changed.emit()

    def close_others(self, key: str) -> None:
        for k in [k for k in self._tabs if k != key and not self.specs[k].pinned]:
            self.close(k)

    def cycle(self, step: int) -> None:
        if self._tabs:
            self.open(self._tabs[(self._tabs.index(self._front) + step) % len(self._tabs)])

    def pop_out(self, key: str) -> None:
        if key in self._windows or key not in self.specs or self.specs[key].pinned:
            return
        w = self.ensure(key)
        if key in self._tabs:
            i = self._tabs.index(key); self._tabs.remove(key)
            if key == self._front:
                self._front = ""
                self.open(self._tabs[min(i, len(self._tabs) - 1)] if self._tabs else next(iter(self.specs)))
        self.removeWidget(w)
        win = PanelWindow(self.specs[key], w, self.title)
        win.closing.connect(self.close)
        win.docking.connect(self.dock)
        self._windows[key] = win
        win.show(); win.raise_()
        self.changed.emit()

    def dock(self, key: str) -> None:
        win = self._windows.pop(key, None)
        if win is None:
            return
        self.addWidget(win.release())
        win.hide(); win.deleteLater()
        self.open(key)

    def _drop(self, key: str) -> None:
        """Give back what a panel used."""
        w = self._built.pop(key, None)
        self._asleep.discard(key); self._seen.pop(key, None)
        if w is None:
            return
        linger = getattr(w, "linger", 0)          # ms a closed panel needs to finish saving
        if hasattr(w, "closing"):
            w.closing()
        if hasattr(w, "unload") and not linger:
            w.unload()
        if getattr(w, "keep", False):            # it holds state somebody else feeds (tasks, the desk): only its heavy part went
            if self.indexOf(w) < 0:
                self.addWidget(w)
            self._built[key] = w
            return
        self.removeWidget(w)
        w.hide()
        if linger:
            self._leaving.append(w)

            def go():
                self._leaving.remove(w)
                w.unload()
                w.deleteLater()
            QTimer.singleShot(linger, go)
            return
        w.setParent(None)
        w.deleteLater()

    # ── a guest in the same space (the live camera tool) ───────────────────
    def show_guest(self, w: QWidget) -> None:
        self._guest = w
        if self.indexOf(w) < 0:
            self.addWidget(w)
        self.setCurrentWidget(w)
        self.changed.emit()

    def hide_guest(self) -> None:
        if self._guest is None:
            return
        self._guest = None
        if self._front:
            self.setCurrentWidget(self.ensure(self._front))
        self.changed.emit()

    # ── sleep ──────────────────────────────────────────────────────────────
    def hub_visible(self, on: bool) -> None:
        self._hub_hidden_at = 0.0 if on else time.monotonic()
        if on:
            self._asleep.discard(self._front)

    def _doze(self, now: float | None = None) -> list[str]:
        """Throw away the pages nobody has looked at for a while. Returns which."""
        now = time.monotonic() if now is None else now
        out = []
        hub_gone = self._hub_hidden_at and now - self._hub_hidden_at > HUB_SLEEP_S
        for key, w in list(self._built.items()):
            if key in self._windows or key in self._asleep or not hasattr(w, "unload") or w.isVisible():
                continue
            away = now - self._seen.get(key, now) if key != self._front else 0.0
            if hub_gone or (self.sleep_after and key != self._front and away > self.sleep_after):
                w.unload()
                self._asleep.add(key)
                out.append(key)
        if out:
            self.changed.emit()
        return out
