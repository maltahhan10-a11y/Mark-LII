"""What Jarvis is saying, as he says it.

`Words` paces a growing line of text at the speed of speech, so it reads as a
subtitle however the words arrive (one at a time, or a sentence at once), and
paints it a page at a time with the newest words fading in. The overview shows
it under the reactor; `Bubble` shows it beside the floating orb when the window
is closed. Nothing runs while nobody is talking.
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from hub_fonts import F

PACE = 17.0                     # characters a second: a little ahead of the voice
LINGER = 2.4                    # seconds the last words stay up
FADE = 9.0                      # characters over which a new word comes up to full strength


class Words:
    def __init__(self):
        self.who, self.text, self.shown, self._at, self._until = "", "", 0.0, 0.0, 0.0

    def say(self, who: str, text: str) -> None:
        """`text` is everything said so far in this turn; "" ends the turn."""
        now = time.monotonic()
        text = " ".join(str(text or "").split())
        if not text:
            self._until = min(self._until, now + LINGER) if self._until else 0.0
            return
        if who != self.who or not text.startswith(self.text[:12]):
            self.shown = 0.0
        if not self.alive():
            self._at = now
        self.who, self.text = who, text
        self._until = now + LINGER + 3.0

    def clear(self) -> None:
        self.text, self.shown, self._until = "", 0.0, 0.0

    def alive(self) -> bool:
        return bool(self.text) and (self.shown < len(self.text) or time.monotonic() < self._until)

    def step(self) -> bool:
        """Move on by the clock. False once there is nothing left to show."""
        now = time.monotonic()
        behind = len(self.text) - self.shown
        if behind > 0:
            self.shown = min(float(len(self.text)), self.shown + max(PACE, behind / 6) * min(.25, now - self._at))
            self._until = max(self._until, now + LINGER)
        self._at = now
        if not self.alive():
            self.clear()
            return False
        return True

    # ── on the page ─────────────────────────────────────────────────────────
    def lines(self, font: QFont, width: float, rows: int) -> list[list[tuple[int, str]]]:
        """The page being spoken: up to `rows` lines of (position in the text, word)."""
        fm, space = QFontMetricsF(font), QFontMetricsF(font).horizontalAdvance(" ")
        page, line, x, pos = [], [], 0.0, 0
        for word in self.text.split(" "):
            w = fm.horizontalAdvance(word)
            if line and x + w > width:
                page.append(line)
                line, x = [], 0.0
                if len(page) == rows:
                    if pos > self.shown:              # the next page has not been reached yet
                        return page
                    page = []
            line.append((pos, word))
            x += w + space
            pos += len(word) + 1
        return page + [line] if line else page

    def paint(self, p: QPainter, r: QRectF, font: QFont, colour: QColor, rows: int, centred: bool = True) -> None:
        fm = QFontMetricsF(font)
        space, high = fm.horizontalAdvance(" "), fm.height() * 1.22
        p.setFont(font)
        c = QColor(colour)
        for i, line in enumerate(self.lines(font, r.width(), rows)):
            wide = sum(fm.horizontalAdvance(w) for _p, w in line) + space * (len(line) - 1)
            x = r.left() + ((r.width() - wide) / 2 if centred else 0)
            y = r.top() + i * high + fm.ascent()
            for pos, word in line:
                k = max(0.0, min(1.0, (self.shown - pos) / FADE))
                if k > 0:
                    c.setAlphaF(colour.alphaF() * k)
                    p.setPen(c)
                    p.drawText(int(x), int(y + (1 - k) * 4), word)
                x += fm.horizontalAdvance(word) + space


class Bubble(QWidget):
    """The words beside the orb. It takes no clicks and never the focus."""
    W, ROWS, PAD = 320, 3, 16

    def __init__(self, anchor, below=lambda: 0):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                         | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.anchor, self.below = anchor, below
        self.words = Words()
        self._font = F(10.5)
        self._high, self._fade, self._leaving = 0.0, 0.0, False
        self._tmr = QTimer(self)
        self._tmr.setInterval(16)
        self._tmr.timeout.connect(self._step)

    def say(self, who: str, text: str) -> None:
        self.words.say(who, text)
        if text and self.words.alive():
            self._leaving = False
            if not self.isVisible():
                self._high, self._fade = 0.0, 0.0
                self.setWindowOpacity(0.0)
                self._fit()
                self.show()
            self._tmr.start()

    def dismiss(self) -> None:
        self._leaving = True

    def _fit(self) -> None:
        rows = max(1, len(self.words.lines(self._font, self.W - 2 * self.PAD, self.ROWS)))
        want = rows * QFontMetricsF(self._font).height() * 1.22 + 2 * self.PAD - 4
        self._high = want if self._high <= 0 else self._high + (want - self._high) * .25
        a = self.anchor()
        scr = (QGuiApplication.screenAt(a.center()) if a is not None else None) or QGuiApplication.primaryScreen()
        g, h = scr.availableGeometry(), round(self._high) + 16
        if a is None:
            x, y = g.right() - self.W - 24, g.bottom() - h - 24
        else:
            x = a.left() - self.W - 12 if a.center().x() > g.center().x() else a.right() - 4
            y = max(a.center().y() - h // 2 - 12, self.below())
        self.setGeometry(int(min(max(g.left(), x), g.right() - self.W - 16)), int(min(max(g.top(), y), g.bottom() - h)), self.W + 16, h)

    def _step(self) -> None:
        if not self._leaving and not self.words.step():
            self._leaving = True
        self._fade += ((0.0 if self._leaving else 1.0) - self._fade) * .2
        if self._leaving and self._fade < .03:
            self._tmr.stop()
            self.words.clear()
            self.hide()
            return
        self.setWindowOpacity(min(1.0, self._fade))
        if not self._leaving:
            self._fit()
        self.update()

    def paintEvent(self, _):
        from theme import C
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(8, 6, -8, -10)
        p.setPen(Qt.PenStyle.NoPen)
        shade = QColor(C.SHADOW)
        shade.setAlpha(12)
        p.setBrush(shade)
        for k in range(5):
            p.drawRoundedRect(r.adjusted(-k, -k + 2, k, k + 2), 12 + k, 12 + k)
        p.setBrush(QColor(C.PANEL))
        p.setPen(QPen(QColor(C.BORDER_B), 1))
        p.drawRoundedRect(r, 12, 12)
        self.words.paint(p, r.adjusted(self.PAD, self.PAD - 4, -self.PAD, 0), self._font, QColor(C.WHITE), self.ROWS, centred=False)
        p.end()
