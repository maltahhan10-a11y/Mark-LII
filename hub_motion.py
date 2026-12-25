"""How the hub's pages move: the old one fades while a line runs along the frames of the new one, and a wheel that
glides instead of jumping.

Both are cheap (nothing runs once they have finished) and both are left out when the system asks for less motion.
"""
from __future__ import annotations

import sys
import time

from PyQt6.QtCore import QEasingCurve, QEvent, QObject, QPointF, Qt, QVariantAnimation
from PyQt6.QtGui import QPainter, QPen
from PyQt6.QtWidgets import QScrollArea, QStackedWidget, QWidget

import hub_frame
import theme

FADE_MS, TRACE_MS, GLIDE_MS = 150, 460, 170


def _still() -> bool:
    if sys.platform == "win32":                      # Settings, Accessibility, Visual effects, Animation effects
        import ctypes
        on = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
        return not on.value
    try:
        from hub_power import _reduce_motion
        return _reduce_motion()
    except Exception:
        return False


class _Veil(QWidget):
    """The page that was there, on top of the new one and fading out. Then the frames of the new page draw themselves,
    starting at the top left. Only this is repainted: the page underneath does not know."""

    def __init__(self, over: QStackedWidget, picture):
        super().__init__(over)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._picture, self._ms, self._page, self._born = picture, 0.0, over.currentWidget(), time.monotonic()
        self.setGeometry(over.rect())
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(TRACE_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(float(TRACE_MS))
        self._anim.valueChanged.connect(self._set)
        self._anim.finished.connect(self.end)
        self.show()
        self.raise_()
        self._anim.start()

    def _set(self, v) -> None:
        self._ms = float(v)
        self.update()

    def end(self) -> None:
        self._anim.stop()
        self.hide()
        self.deleteLater()

    def paintEvent(self, _):
        p = QPainter(self)
        old = max(0.0, 1 - self._ms / FADE_MS)
        if old > 0 and self._picture is not None:
            p.setOpacity(old ** 2)
            p.drawPixmap(QPointF(0, 0), self._picture)
        try:
            plates = hub_frame.plates_of(self._page, self._born)
        except RuntimeError:                         # the page was rebuilt meanwhile
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for r in plates:
            late = 170 * (r.x() + r.y()) / max(1, self.width() + self.height())
            k = (self._ms - late) / (TRACE_MS - 170)
            if 0 < k < 1:
                p.setOpacity(1 - k ** 3)
                p.setPen(QPen(hub_frame.ink(theme.C.PRI), 1.3))
                hub_frame.trace(p, r, 1 - (1 - k) ** 2)


def _drawn_elsewhere(w: QWidget | None) -> bool:
    """A web page or a live picture: it cannot be photographed cheaply, and has its own way of appearing."""
    if w is None:
        return True
    return any(c.metaObject().className() in ("QWebEngineView", "QQuickWidget", "QOpenGLWidget") or c.inherits("QWebEngineView") or c.inherits("QOpenGLWidget")
               for c in (w, *w.findChildren(QWidget)))


def turn_to(stack: QStackedWidget, index: int) -> None:
    """stack.setCurrentIndex(index), with the old page giving way to the new one."""
    old = stack.currentWidget()
    if index == stack.currentIndex():
        return
    for v in stack.findChildren(_Veil, options=Qt.FindChildOption.FindDirectChildrenOnly):
        v.end()                                      # a second click before the first fade is over
    if not stack.isVisible() or _still() or _drawn_elsewhere(stack.widget(index)):
        stack.setCurrentIndex(index)
        return
    picture = None if _drawn_elsewhere(old) else old.grab()
    stack.setCurrentIndex(index)
    _Veil(stack, picture)


class _Glide(QObject):
    """Turns the clicks of a mouse wheel into one movement. A touchpad already sends small steps and is left alone."""

    def __init__(self, area: QScrollArea):
        super().__init__(area)
        self._bar = area.verticalScrollBar()
        self._to = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(GLIDE_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: self._bar.setValue(round(float(v))))
        self._bar.sliderPressed.connect(self._anim.stop)
        area.viewport().installEventFilter(self)

    def eventFilter(self, obj, e):
        if e.type() != QEvent.Type.Wheel or not e.pixelDelta().isNull() or e.modifiers() or not e.angleDelta().y():
            return False
        now, top, bottom = self._bar.value(), self._bar.minimum(), self._bar.maximum()
        going = self._anim.state() == QVariantAnimation.State.Running
        to = (self._to if going else now) - e.angleDelta().y() / 120 * 96
        to = max(top, min(bottom, to))
        if to == now and not going:
            return False                             # at the end already: let whatever holds this one scroll
        self._to = to
        self._anim.stop()
        self._anim.setStartValue(float(now))
        self._anim.setEndValue(float(to))
        self._anim.start()
        return True


def smooth(page: QWidget) -> None:
    """Give every scrolling part of a page the glide. Safe to call again."""
    if _still():
        return
    for area in ([page] if isinstance(page, QScrollArea) else []) + page.findChildren(QScrollArea):
        if not getattr(area, "_glide", None):
            area._glide = _Glide(area)
