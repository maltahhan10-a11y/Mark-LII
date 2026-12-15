"""Line icons for the interface: Lucide (ISC), one stroke weight, any colour.

A glyph given to the interface may be an ordinary character or "icon:<name>";
draw_glyph() paints either, so a table of glyphs can move from characters to
icons one entry at a time. Icons come from orb3d/icons/lucide (unmodified SVG,
licence beside them) and are recoloured here, never in the files.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

DIR = Path(__file__).resolve().parent / "orb3d" / "icons" / "lucide"
STROKE = "1.75"                                   # one weight everywhere (Lucide's own is 2)
PREFIX = "icon:"


def is_icon(glyph: str) -> bool:
    return str(glyph).startswith(PREFIX)


def available(name: str) -> bool:
    return (DIR / f"{name}.svg").is_file()


@lru_cache(maxsize=256)
def _svg(name: str, colour: str) -> bytes:
    raw = (DIR / f"{name}.svg").read_text(encoding="utf-8")
    return raw.replace("currentColor", colour).replace('stroke-width="2"', f'stroke-width="{STROKE}"').encode()


@lru_cache(maxsize=256)
def _renderer(name: str, colour: str) -> QSvgRenderer:
    return QSvgRenderer(QByteArray(_svg(name, colour)))


def _hex(colour) -> str:
    c = QColor(colour)
    return c.name(QColor.NameFormat.HexRgb)


def paint(p: QPainter, name: str, rect: QRectF, colour="#00d4ff", opacity: float | None = None) -> None:
    """Draw icon `name` centred in `rect` (as large as fits, square)."""
    if not available(name):
        return
    c = QColor(colour)
    side = min(rect.width(), rect.height())
    box = QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side)
    old = p.opacity()
    p.setOpacity(old * (c.alphaF() if opacity is None else opacity))
    _renderer(name, _hex(c)).render(p, box)
    p.setOpacity(old)


def draw_glyph(p: QPainter, rect: QRectF, glyph: str, colour, size: float | None = None) -> None:
    """Paint a glyph string: "icon:name" as a line icon, anything else as text."""
    if is_icon(glyph):
        side = size or min(rect.width(), rect.height()) * .62
        paint(p, glyph[len(PREFIX):], QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side), colour)
    else:
        p.setPen(QColor(colour))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)


def pixmap(name: str, colour="#00d4ff", size: int = 18, dpr: float = 2.0) -> QPixmap:
    px = QPixmap(int(size * dpr), int(size * dpr))
    px.setDevicePixelRatio(dpr)
    px.fill(Qt.GlobalColor.transparent)
    if available(name):
        p = QPainter(px)
        _renderer(name, _hex(colour)).render(p, QRectF(0, 0, size, size))
        p.end()
    return px


def icon(name: str, colour="#00d4ff", size: int = 18) -> QIcon:
    return QIcon(pixmap(name, colour, size))
