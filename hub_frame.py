"""The hub's metalwork: the plate every card is cut from, and the line that runs along it when a page opens.

Each voice has its own cut, so the hub looks like a different machine with each:

    jarvis   a hairline frame with one bright run along the top left, like an engraved instrument
    edith    corner brackets with the sides left open, like a lens
    ultron   armour: two corners cut off, with a second edge along each cut

    plate(p, rect)          fill and frame. `hover` 0..1, `on` for the chosen one
    plates_of(page)         where the plates on a page are, for the opening trace
    trace(p, rect, k)       the frame drawn as far as `k`, from the top left both ways round
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QLineF, QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

import theme

CUT = 12.0


def ink(colour: str, a: float = 255) -> QColor:
    c = QColor(colour)
    c.setAlpha(max(0, min(255, round(a))))
    return c


def outline(r: QRectF, cut: float | None = None) -> QPolygonF:
    """The plate's corners, clockwise from the top left."""
    if theme.livery() != "ultron":
        return QPolygonF([r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft()])
    c = min(CUT if cut is None else cut, r.height() / 3, r.width() / 3)
    return QPolygonF([r.topLeft(), QPointF(r.right() - c, r.top()), QPointF(r.right(), r.top() + c), r.bottomRight(),
                      QPointF(r.left() + c, r.bottom()), QPointF(r.left(), r.bottom() - c)])


def _remember(p: QPainter, r: QRectF) -> None:
    dev = p.device()
    if isinstance(dev, QWidget):
        seen = dev.__dict__.setdefault("_plates", {})
        if len(seen) > 80:
            seen.clear()
        seen[(round(r.x()), round(r.y()), round(r.width()), round(r.height()))] = time.monotonic()


def plate(p: QPainter, r: QRectF, hover: float = 0.0, on: bool = False, fill: str = "", cut: float | None = None,
          solid: bool = True) -> None:
    """A surface. `r` is its outer edge; the lines are kept on whole pixels inside it."""
    c = theme.C
    r = QRectF(round(r.x()) + .5, round(r.y()) + .5, round(r.width()) - 1, round(r.height()) - 1)
    _remember(p, r)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    shape = outline(r, cut)
    if solid:
        base = fill or (theme.mix(c.PANEL, c.PRI, .09) if on else theme.mix(c.PANEL, c.PANEL2, hover))
        g = QLinearGradient(r.topLeft(), r.bottomLeft())              # glass: a little lighter where the light falls
        g.setColorAt(0.0, QColor(theme.mix(base, c.PANEL2, .55)))
        g.setColorAt(min(1.0, 90 / max(1.0, r.height())), QColor(base))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawPolygon(shape)
    p.setBrush(Qt.BrushStyle.NoBrush)
    look = theme.livery()
    side = theme.mix(c.BORDER_A, c.BORDER_B, .8 * hover)
    lit = ink(c.PRI, 235 if on else 130 + 90 * hover)
    small = r.height() < 40
    arm = min(9.0 if small else 13.0, r.height() / 3) + (4 * hover if not small else 0)
    p.setPen(QPen(ink(side, 105 if look == "edith" and not on else 255), 1))
    p.drawPolygon(shape)
    pen = QPen(lit, 1)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    p.setPen(pen)
    if look == "edith":
        for x, y, sx, sy in ((r.left(), r.top(), 1, 1), (r.right(), r.top(), -1, 1), (r.right(), r.bottom(), -1, -1), (r.left(), r.bottom(), 1, -1)):
            p.drawPolyline(QPolygonF([QPointF(x + sx * arm, y), QPointF(x, y), QPointF(x, y + sy * arm)]))
    elif look == "ultron":
        a, b, d, e = shape[1], shape[2], shape[4], shape[5]
        p.drawLines([QLineF(a, b), QLineF(d, e)])
        if not small:
            k = QPointF(-4, 4)
            p.setPen(QPen(ink(c.PRI, 70 + 90 * hover), 1))
            p.drawLines([QLineF(a + k, b + k), QLineF(d - k, e - k)])
    else:
        run = min(r.width() * .5, (16.0 if small else 26.0) + 26.0 * hover)
        p.drawLine(r.topLeft(), QPointF(r.left() + run, r.top()))
        p.drawLine(r.topLeft(), QPointF(r.left(), r.top() + min(6.0, r.height() / 3)))
    p.restore()


def trace(p: QPainter, r: QRectF, k: float) -> None:
    """The outline from the top left, both ways round, as far as `k` of the way to the far corner."""
    pts = [q for q in outline(r)]
    half = len(pts) // 2
    for way in (pts[:half + 1], [pts[0]] + pts[:half - 1:-1]):
        runs = [QLineF(a, b) for a, b in zip(way, way[1:])]
        left = sum(x.length() for x in runs) * max(0.0, min(1.0, k))
        for run in runs:
            if left <= 0:
                break
            n = run.length()
            p.drawLine(QLineF(run.p1(), run.pointAt(min(1.0, left / n))) if n else run)
            left -= n


def plates_of(page: QWidget, since: float) -> list[QRectF]:
    """The plates painted on a page and in it since then, in the page's own coordinates."""
    out = []
    for w in (page, *page.findChildren(QWidget)):
        seen = getattr(w, "_plates", None)
        if seen and w.isVisible():
            at = QPointF(w.mapTo(page, QPoint(0, 0)) if w is not page else QPoint(0, 0))
            out += [QRectF(x + .5, y + .5, wd, h).translated(at) for (x, y, wd, h), t in list(seen.items()) if t >= since]
    return out


def chip(p: QPainter, r: QRectF, hot: bool = False) -> None:
    """A small dark socket for a control painted by hand."""
    c = theme.C
    p.setPen(QPen(QColor(c.BORDER_B if hot else c.BORDER_A), 1))
    p.setBrush(QColor(c.PANEL))
    p.drawPolygon(outline(r, 6))


def meter(p: QPainter, r: QRectF, frac: float, colour: str = "", blocks: int = 0) -> None:
    """How full something is, in blocks: a bar that can be counted rather than guessed at."""
    c = theme.C
    n = blocks or max(6, int(r.width() // 7))
    step = r.width() / n
    full = max(0.0, min(1.0, frac)) * n
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(n):
        k = max(0.0, min(1.0, full - i))
        p.setBrush(QColor(theme.mix(c.BAR_BG, colour or c.PRI, k)))
        p.drawRect(QRectF(r.left() + i * step, r.top(), max(1.0, step - 2), r.height()))


def path(points) -> QPainterPath:
    out = QPainterPath()
    out.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    out.closeSubpath()
    return out
