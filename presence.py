"""Jarvis's face: the arc reactor.

The floating orb and the overview show it in 3D (orb3d/reactor.js). This is
the same reactor painted from three pictures of it, for a computer whose
graphics cannot run WebGL and for the moment before the 3D one has loaded:
the metal, the light on it tinted with the accent, and the hottest light.
`moving()` says whether the next frame would look any different.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap, QRadialGradient

_PICTURES = Path(__file__).resolve().parent / "assets" / "reactor"
_FILL = 0.456                      # the housing's radius in those pictures, as a share of their width

WORDS = {"LISTENING": "Listening", "SPEAKING": "Speaking", "THINKING": "Thinking", "SLEEPING": "Standby",
         "MUTED": "Muted", "INITIALISING": "Starting", "PROCESSING": "Working", "CONNECTING": "Connecting"}


def word(state: str, muted: bool = False) -> str:
    return "Muted" if muted else WORDS.get(str(state).upper(), str(state).capitalize())


def moving(state: str, muted: bool, level: float) -> bool:
    return not muted and (level > 0.01 or str(state).upper() in ("LISTENING", "SPEAKING", "THINKING", "PROCESSING",
                                                                "INITIALISING", "CONNECTING"))


def _a(c: QColor, alpha: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


@lru_cache(maxsize=24)
def _layer(name: str, px: int, tint: str = "") -> QPixmap:
    pm = QPixmap(str(_PICTURES / f"{name}.png")).scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio,
                                                        Qt.TransformationMode.SmoothTransformation)
    if tint and not pm.isNull():
        q = QPainter(pm)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        q.fillRect(pm.rect(), QColor(tint))
        q.end()
    return pm


def light(accent: str) -> str:
    """The colour of the reactor's light: the accent, or its own icy blue
    while nobody has picked one."""
    import theme
    return "#24b8ff" if QColor(accent) == QColor(theme.DEFAULT_ACCENT) else accent


def paint(p: QPainter, cx: float, cy: float, r: float, accent: str, state: str = "LISTENING", level: float = 0.0,
          t: float = 0.0, muted: bool = False, dark: bool = True, halo: bool = True) -> None:
    """The reactor at (cx, cy) with radius `r`. `t` is time in seconds, `level` the voice, 0 to 1."""
    state = str(state).upper()
    asleep = muted or state == "SLEEPING"
    thinking = state in ("THINKING", "PROCESSING", "INITIALISING", "CONNECTING") and not asleep
    base = QColor("#ff4060") if muted else QColor(accent)
    live = 0.0 if asleep else min(1.0, level)
    glow = 0.30 if asleep else 0.86 + 0.06 * math.sin(t * 1.9) + 0.2 * live
    c = QPointF(cx, cy)
    p.save()
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    p.setPen(Qt.PenStyle.NoPen)
    if halo:
        g = QRadialGradient(c, r * 1.26)
        g.setColorAt(0.72, _a(base, (0.42 if dark else 0.30) * (0.25 if asleep else 0.7 + 0.6 * live)))
        g.setColorAt(1.0, _a(base, 0))
        p.setBrush(g)
        p.drawEllipse(c, r * 1.26, r * 1.26)

    ratio = p.device().devicePixelRatioF() if p.device() else 1.0
    px, side = max(8, round(r / _FILL * ratio)), r / _FILL
    box = QRectF(-side / 2, -side / 2, side, side)
    p.translate(c)
    p.rotate(0.0 if asleep else (t * 4.0) % 360)
    for name, tint, alpha in (("metal", "", 1.0), ("light", base.name(), glow), ("hot", "#ffffff", glow * (0.75 + 0.5 * live))):
        pm = _layer(name, px, tint)
        p.setOpacity(min(1.0, alpha))
        p.drawPixmap(box, pm, QRectF(pm.rect()))
    p.setOpacity(1.0)
    p.rotate(0.0 if asleep else -((t * 4.0) % 360))
    p.translate(-c)

    if thinking:                                     # an arc running round the housing
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_a(base, 0.9), max(1.4, r * 0.025), cap=Qt.PenCapStyle.RoundCap))
        rr = r * 1.10
        p.drawArc(QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr), int(-t * 220 * 16) % 5760, 80 * 16)
    p.restore()
