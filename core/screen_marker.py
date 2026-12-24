"""A marker JARVIS can draw on the screen with.

"What's the answer to this?" about an image on screen wants two things: the
answer spoken, and the answer *shown* -- a circle round the right option, an
arrow at the line that is wrong, the result written next to the question.
This is the layer that shows it.

It is the same kind of window as the aurora: transparent, always on top,
and click-through, so nothing drawn here ever gets in the way of the mouse.
Annotations arrive in the 0-1000 grid the vision model already answers in
(see actions.screen_agent) and are mapped to the logical screen here, so
Retina scaling and capture downscaling cancel out exactly as they do for
clicks. They hold for a few seconds and fade, or go at once on "clear".

Everything is drawn in one accent colour with a soft dark outline, so it
reads on a white document and a dark IDE alike -- which is the difference
between a marker and a scribble.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QApplication, QWidget

GRID = 1000
HOLD_S = 8.0        # how long a set of marks stays before fading
FADE_S = 1.2
ACCENT = QColor(255, 176, 0)          # a highlighter amber
OUTLINE = QColor(20, 20, 24, 200)


@dataclass
class Mark:
    kind: str                 # circle | box | arrow | text | underline | dot
    x: float                  # grid coords, 0-1000
    y: float
    x2: float = 0.0           # box/arrow/underline end
    y2: float = 0.0
    text: str = ""
    at: float = field(default_factory=time.monotonic)


class ScreenMarker(QWidget):
    """The drawing layer. `show_marks` from the GUI thread only."""

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self._marks: list[Mark] = []
        self._shown_at = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._fit_screen()

    def _fit_screen(self) -> None:
        scr = QApplication.primaryScreen()
        if scr is not None:
            self.setGeometry(scr.geometry())

    # ── API ────────────────────────────────────────────────────────────────

    def show_marks(self, marks: list[Mark], hold: float = HOLD_S) -> None:
        self._fit_screen()
        self._marks = list(marks)
        self._shown_at = time.monotonic()
        self._hold = hold
        self.show()
        self.raise_()
        self.update()
        self._timer.start(40)

    def clear(self) -> None:
        self._marks = []
        self._timer.stop()
        self.hide()

    # ── drawing ────────────────────────────────────────────────────────────

    def _alpha(self) -> float:
        age = time.monotonic() - self._shown_at
        if age < self._hold:
            return 1.0
        return max(0.0, 1.0 - (age - self._hold) / FADE_S)

    def _tick(self) -> None:
        if self._alpha() <= 0.0:
            self.clear()
        else:
            self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)              # ended here, always: one left open takes the app down
        try:
            self._paint_all(p)
        finally:
            p.end()

    def _paint_all(self, p: QPainter) -> None:
        if not self._marks:
            return
        p.setOpacity(self._alpha())
        draw_marks(p, self._marks, self.width(), self.height())


def draw_marks(p: QPainter, marks: list, W: float, H: float, ox: float = 0.0, oy: float = 0.0) -> None:
    """Draw grid-space marks into a W x H area at (ox, oy). Shared by the
    on-screen overlay and the hub's SCREEN view, so what the hub shows is
    exactly what was drawn on the desktop."""
    import math
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pt = lambda gx, gy: QPointF(ox + gx / GRID * W, oy + gy / GRID * H)
    stroke = max(3.0, W / 400)

    for m in marks:
        pen_out = QPen(OUTLINE, stroke + 3, Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        pen_in = QPen(ACCENT, stroke, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setBrush(Qt.BrushStyle.NoBrush)

        if m.kind in ("circle", "dot"):
            c = pt(m.x, m.y)
            r = W / 45 if m.kind == "circle" else stroke * 1.6
            for pen in (pen_out, pen_in):
                p.setPen(pen)
                if m.kind == "dot":
                    p.setBrush(pen.color())
                p.drawEllipse(c, r, r)
            p.setBrush(Qt.BrushStyle.NoBrush)

        elif m.kind == "box":
            r = QRectF(pt(m.x, m.y), pt(m.x2, m.y2)).normalized()
            for pen in (pen_out, pen_in):
                p.setPen(pen)
                p.drawRoundedRect(r, 6, 6)

        elif m.kind == "underline":
            y = pt(0, m.y2 or m.y).y()
            a1, b1 = pt(m.x, 0).x(), pt(m.x2, 0).x()
            for pen in (pen_out, pen_in):
                p.setPen(pen)
                p.drawLine(QPointF(a1, y), QPointF(b1, y))

        elif m.kind == "arrow":
            # Tail at (x, y), head at (x2, y2): the arrow points AT the thing.
            tail, head = pt(m.x, m.y), pt(m.x2, m.y2)
            path = QPainterPath(tail)
            path.lineTo(head)
            ang = math.atan2(head.y() - tail.y(), head.x() - tail.x())
            ln = W / 60
            for da in (2.6, -2.6):
                path.moveTo(head)
                path.lineTo(head.x() + ln * math.cos(ang + da),
                            head.y() + ln * math.sin(ang + da))
            for pen in (pen_out, pen_in):
                p.setPen(pen)
                p.drawPath(path)

        if m.text:
            _draw_text(p, m, W, H, pt)


def _draw_text(p: QPainter, m: Mark, W: float, H: float, pt) -> None:
    """A label beside the mark, in a pill so it reads on any background."""
    from hub_fonts import F
    font = F(max(13, int(W / 90)), QFont.Weight.DemiBold)
    p.setFont(font)
    fm = p.fontMetrics()
    w, h = fm.horizontalAdvance(m.text) + 18, fm.height() + 8
    anchor = pt(m.x2 or m.x, m.y2 or m.y) if m.kind in ("arrow",) else pt(m.x, m.y)
    # Put the label to the right of the mark unless that runs off the area.
    x = anchor.x() + W / 40
    if x + w > pt(GRID, 0).x():
        x = anchor.x() - w - W / 40
    y = anchor.y() - h / 2
    rect = QRectF(x, y, w, h)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(OUTLINE)
    p.drawRoundedRect(rect, h / 2, h / 2)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(ACCENT)
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, m.text)


def marks_from(rows: list[dict]) -> list[Mark]:
    """Parse the vision model's annotation list, tolerantly."""
    out = []
    for r in rows or []:
        try:
            kind = str(r.get("kind") or r.get("type") or "circle").lower()
            if kind not in ("circle", "box", "arrow", "text", "underline", "dot"):
                kind = "circle"
            out.append(Mark(kind=kind,
                            x=float(r.get("x", 0)), y=float(r.get("y", 0)),
                            x2=float(r.get("x2", 0)), y2=float(r.get("y2", 0)),
                            text=str(r.get("text") or r.get("label") or "")[:60]))
        except Exception:
            continue
    return out[:12]
