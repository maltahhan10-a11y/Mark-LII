"""Styles that write themselves again when the theme changes.

The colours are decided in theme.py. This adds what a page made of widgets
wants on top of them:

    C.PRI, C.TEXT ...          read at paint time, so painted panels follow a change
    css(widget, lambda: ...)   a stylesheet that is written again when the theme changes
    bus.changed                emitted after every change of theme or accent
"""
from __future__ import annotations

import json
import weakref

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QColor

import theme
from theme import C, contrast, mix                                # noqa: F401  (pages take them from here)

_RADIUS = {"s": 6, "m": 10, "l": 12}


class _Bus(QObject):
    changed = pyqtSignal()


bus = _Bus()
_styled: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def css(widget, make) -> None:
    """Style `widget` with make() now, and again whenever the theme changes."""
    _styled[widget] = make
    widget.setStyleSheet(make())


def changed() -> None:
    """The palette is new: rewrite what css() styled and tell whoever paints."""
    for w, make in list(_styled.items()):
        try:
            w.setStyleSheet(make())
        except RuntimeError:                                       # deleted under us
            pass
    bus.changed.emit()


def light() -> bool:
    return theme.mode() == "light"


def radius(size: str = "m") -> int:
    """Corner radius in px: s (chips, fields), m (cards), l (sheets)."""
    return _RADIUS[size]


def pad(n: float) -> int:
    return round(n)


def q(hexc: str, a: int = 255) -> QColor:
    c = QColor(hexc); c.setAlpha(a)
    return c


def rgba(hexc: str, a: float) -> str:
    """'#6cb2eb', .2 -> 'rgba(108,178,235,0.200)' for stylesheets."""
    c = QColor(hexc)
    return f"rgba({c.red()},{c.green()},{c.blue()},{a:.3f})"


def web_vars() -> str:
    """The palette as JSON, for a page that takes it through setTheme()."""
    return json.dumps({**{k.lower(): v for k, v in theme.tokens().items()}, "light": light(), "radius": radius("m")})


def md_look() -> dict:
    """The theme's colours for hub_pet_render.md_html()."""
    return {"strong": C.WHITE, "code": C.TEXT, "link": C.PRI, "chip": C.PANEL2, "block": C.DARK}
