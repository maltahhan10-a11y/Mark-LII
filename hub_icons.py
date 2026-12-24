"""Line icons for pages that paint them: the set in assets/icons, by way of theme.py."""
from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt

import theme

PREFIX = "icon:"


def is_icon(glyph: str) -> bool:
    return str(glyph).startswith(PREFIX)


def available(name: str) -> bool:
    return (theme.ICONS / f"{name}.svg").is_file()


def paint(p, name: str, rect: QRectF, colour="#3b7cf5", opacity: float | None = None) -> None:
    """Draw icon `name` centred in `rect` (as large as fits, square)."""
    if not available(name):
        return
    from PyQt6.QtGui import QColor
    c = QColor(colour)
    if opacity is not None:
        c.setAlphaF(opacity)
    theme.paint_icon(p, rect, name, c)


def draw_glyph(p, rect: QRectF, glyph: str, colour, size: float | None = None) -> None:
    """Paint a glyph string: "icon:name" as a line icon, anything else as text."""
    from PyQt6.QtGui import QColor
    if is_icon(glyph):
        side = size or min(rect.width(), rect.height()) * .62
        paint(p, glyph[len(PREFIX):], QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side), colour)
    else:
        p.setPen(QColor(colour))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)


def pixmap(name: str, colour="#3b7cf5", size: int = 18, dpr: float = 2.0):
    return theme.pixmap(name, str(colour), size, dpr)


def icon(name: str, colour="#3b7cf5", size: int = 18):
    return theme.icon(name, str(colour), size)
