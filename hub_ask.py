"""The orb's Ask panel: highlighted text or the clipboard -> Explain, Answer,
Write, or Grade / Mark.

It comes out of the orb, not the hub: a thin line joins it to the orb's edge and
the card opens along it. While JARVIS works, a short bar runs along the top of
the card. Then the answer renders in the card with Copy, Replace selection and
Speak.

Two ways in:
  Option+Space   reads what is highlighted in the front app (falls back to the
                 clipboard if nothing is) and takes the keyboard, so you can
                 also just type an instruction.
  copying text   the same panel, in a quiet "peek": it does not steal focus
                 and folds away by itself after a few seconds untouched.

Cost: everything is QPainter on one small window. 60 fps only while opening
or thinking, a few frames a second at rest, stopped when hidden.
"""
from __future__ import annotations

import math
import threading
import time

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QConicalGradient, QCursor, QGuiApplication, QLinearGradient, QPainter,
                         QPainterPath, QPen, QRadialGradient)
from PyQt6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextBrowser,
                             QVBoxLayout, QWidget)

import hub_theme as T
from hub_fonts import F

# (name, glyph, instruction, replaceable, accent)
MAIN_ACTIONS = (
    ("Explain", "icon:sparkles", "Explain this clearly: what it means and why, with a quick example if it helps. "
     "Keep it short.", False, None),
    ("Answer", "icon:circle-help", "Answer the question(s) in this directly. For maths or science, show the key working "
     "briefly and state the final answer clearly.", False, None),
    ("Write", "icon:pen-line", "Write what this calls for. If it is a prompt, question or assignment, write a strong, "
     "well-structured response. If it is a draft, rewrite it to be clearer and better in the same voice. "
     "Return only the written text.", True, None),
    ("Grade / Mark", "icon:clipboard-check", "Mark this like a fair but strict teacher. Give a mark (out of 10, or a letter grade "
     "if that fits better), then: what's good, what's wrong (quote it and give the correction), and the two most "
     "useful ways to improve. If the text includes a question, rubric or mark scheme, mark against it.",
     False, None),
)
MORE_ACTIONS = (
    ("Summarise", "Summarise this in 3-5 short bullet points.", False),
    ("Simplify", "Rewrite this in simpler, plain words. Return only the rewritten text.", True),
    ("Translate", "Translate this into English; if it is already English, into Arabic. Return only the "
     "translation.", True),
    ("Fix", "Fix the grammar and spelling, keeping the meaning and tone. Return only the corrected text.", True),
)
ACTIONS = tuple((n, i, r) for n, _g, i, r, _a in MAIN_ACTIONS) + MORE_ACTIONS

W = 452                 # the card
TETHER = 74             # room on the orb's side for the line to it
PEEK_S = 9.0            # an untouched clipboard peek folds away after this


def build_prompt(text: str, app: str, instruction: str, source: str = "highlight") -> str:
    where = f" in {app}" if app else ""
    what = "highlighted this text" if source == "highlight" else "copied this text"
    if text.strip():
        return (f"You are JARVIS. The user {what}{where}:\n<<<\n{text[:12000]}\n>>>\n\n"
                f"Their instruction: {instruction.strip() or 'Explain this.'}\n"
                "Answer directly. Use Markdown only where it helps (short lists, bold for the key point). If the "
                "instruction asks for written or rewritten text, return only that text, with no preamble. Never use emoji.")
    return (f"You are JARVIS. The user asks: {instruction.strip()}\n"
            "Answer directly and concisely, using Markdown only where it helps. Never use emoji.")


def _C():
    return T.C


def _qc(hexc: str, a: int = 255) -> QColor:
    c = QColor(hexc)
    c.setAlpha(max(0, min(255, int(a))))
    return c


def paint_tethered_card(self) -> None:
    """Tether, card, and a working bar, painted on `self`.

    Shared by the Ask panel and the pet panel. `self` provides: _card_rect(),
    _anchor_y(), _side, _open_t, _born, _busy, _busy_t0, _peek, _hover.
    """
    C = _C()
    col = QColor(C.PRI)
    p = QPainter(self)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    now = time.monotonic()
    e = 1 - (1 - self._open_t) ** 3                              # ease-out reveal
    r = self._card_rect()
    rad = T.radius("l")

    # ── the tether: one line from the orb's edge to the card ──
    a_y = self._anchor_y()
    x0, x1 = (r.right(), self.width()) if self._side > 0 else (0.0, r.left())
    y0 = max(r.top() + 30, min(r.bottom() - 30, a_y))
    path = QPainterPath(QPointF(x1, a_y))
    path.cubicTo(QPointF((x0 + x1) / 2, a_y), QPointF((x0 + x1) / 2, y0), QPointF(x0, y0))
    p.setOpacity(min(1.0, e * 1.6))
    p.setPen(QPen(_qc(C.BORDER_B), 1.5, cap=Qt.PenCapStyle.RoundCap)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(col); p.drawEllipse(QPointF(x0, y0), 3, 3)
    p.setOpacity(1.0)

    # ── the card, opening from the tether side ──
    if self._side > 0:
        clip = QRectF(r.right() - (r.width() + 12) * e, 0, (r.width() + 12) * e + 2, self.height())
    else:
        clip = QRectF(r.left() - 2, 0, (r.width() + 12) * e + 2, self.height())
    p.save(); p.setClipRect(clip)
    for k in (10, 6, 3):                                          # a soft shadow below
        p.setBrush(QColor(0, 0, 0, 20)); p.drawRoundedRect(r.adjusted(-k * .5, 0, k * .5, k), rad + k, rad + k)
    p.setPen(QPen(_qc(C.BORDER_B), 1)); p.setBrush(_qc(C.PANEL)); p.drawRoundedRect(r, rad, rad)
    if self._busy:                                                # working: a short bar running along the top
        t = ((now - self._busy_t0) * .8) % 1.0
        x0b, x1b = r.left() + rad, r.right() - rad
        seg = (x1b - x0b) * .3
        a = x0b + (x1b - x0b + seg) * t - seg
        p.setPen(QPen(col, 2, cap=Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(max(x0b, a), r.top() + 1.5), QPointF(min(x1b, a + seg), r.top() + 1.5))
    if self._peek and not self._hover and not self._busy:        # how long a peek stays
        left = max(0.0, 1 - (now - self._born) / PEEK_S)
        p.setPen(QPen(_qc(col.name(), 120), 1.5, cap=Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(r.left() + rad, r.bottom() - 2), QPointF(r.left() + rad + (r.width() - 2 * rad) * left, r.bottom() - 2))
    p.restore()
    p.end()


class _Tile(QPushButton):
    """A big action tile: glyph + name, glowing on hover."""

    def __init__(self, name: str, glyph: str, accent: str):
        super().__init__()
        self.name, self.glyph, self.accent = name, glyph, accent
        self.hot = 0.0
        self.setFixedHeight(54)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")

    def paintEvent(self, _):
        C = _C()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        hov, rad = self.underMouse(), T.radius("m")
        p.setPen(QPen(_qc(C.TEXT_DIM if hov else C.BORDER_B), 1)); p.setBrush(_qc(C.PANEL2 if hov else C.PANEL))
        p.drawRoundedRect(r, rad, rad)
        from hub_icons import draw_glyph
        draw_glyph(p, QRectF(r.left(), r.top() + 6 + (1 if self.isDown() else 0), r.width(), 24), self.glyph, _qc(self.accent), size=19)
        p.setPen(_qc(C.TEXT)); p.setFont(F(8.5, 500))
        p.drawText(QRectF(r.left() + 2, r.top() + 30, r.width() - 4, 20), Qt.AlignmentFlag.AlignCenter, self.name)
        p.end()


class OrbAskPanel(QWidget):
    _answer = pyqtSignal(str, bool)            # text, ok -- from the worker thread

    def __init__(self, on_speak=None, anchor=None, on_thinking=None):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.on_speak = on_speak
        self.anchor = anchor or (lambda: None)          # -> the orb's QRect on screen, or None
        self.on_thinking = on_thinking or (lambda busy: None)
        self.text, self.app, self.pid, self.source = "", "", 0, "highlight"
        self.answer = ""
        self._replaceable = False
        self._busy = False
        self._verb, self._dots = "", -1
        self._peek = False
        self._side = 1                                  # +1: orb is to the panel's right
        self._born = time.monotonic()
        self._open_t = 0.0                              # 0..1 reveal
        self._closing = -1.0
        self._busy_t0 = 0.0
        self._hover = False
        self._answer.connect(self._show_answer)
        C = _C()

        self._card = QWidget(self)
        lay = QVBoxLayout(self._card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        head = QHBoxLayout(); head.setSpacing(8)
        self._src = QLabel("")
        self._src.setFont(F(8))
        head.addWidget(self._src); head.addStretch()
        self._close_b = QPushButton(); self._close_b.setFixedSize(24, 24)
        from hub_cards import set_icon
        set_icon(self._close_b, "x", "TEXT_DIM", 14)
        self._close_b.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_b.clicked.connect(self.dismiss)
        head.addWidget(self._close_b)
        lay.addLayout(head)

        self._quote = QLabel("")
        self._quote.setWordWrap(True)
        self._quote.setFont(F(9))
        self._quote.setMaximumHeight(84)
        lay.addWidget(self._quote)

        self._ask = QLabel("What should I do with it?")
        self._ask.setFont(F(9.5, 600))
        lay.addWidget(self._ask)

        grid = QGridLayout(); grid.setSpacing(8)
        self._tiles = []
        for i, (name, glyph, instr, repl, accent) in enumerate(MAIN_ACTIONS):
            t = _Tile(name, glyph, accent or C.PRI)
            t.clicked.connect(lambda _=False, ins=instr, r=repl, n=name: self.run(ins, r, n))
            grid.addWidget(t, 0, i)
            self._tiles.append(t)
        lay.addLayout(grid)

        more = QHBoxLayout(); more.setSpacing(5)
        self._chips = []
        for name, instr, repl in MORE_ACTIONS:
            b = QPushButton(name)
            b.setFont(F(8.5)); b.setFixedHeight(28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=instr, r=repl, n=name: self.run(i, r, n))
            more.addWidget(b); self._chips.append(b)
        more.addStretch()
        lay.addLayout(more)

        self._input = QLineEdit()
        self._input.setPlaceholderText("…or tell JARVIS exactly what to do with it")
        self._input.setFont(F(10))
        self._input.setFixedHeight(34)
        self._input.returnPressed.connect(lambda: self.run(self._input.text(), True, "Custom"))
        lay.addWidget(self._input)

        self._result = QTextBrowser()
        self._result.setOpenExternalLinks(True)
        self._result.setFont(F(10))
        self._result.hide()
        lay.addWidget(self._result)

        foot = QHBoxLayout(); foot.setSpacing(6)
        self._copy = QPushButton(" Copy")
        self._replace = QPushButton(" Replace selection")
        self._speak = QPushButton(" Speak")
        self._again = QPushButton(" Something else")
        from hub_cards import set_icon
        for b, ic in ((self._copy, "copy"), (self._replace, "replace"), (self._speak, "volume-2"), (self._again, "rotate-ccw")):
            b.setFont(F(8.5)); b.setFixedHeight(28); b.setCursor(Qt.CursorShape.PointingHandCursor)
            set_icon(b, ic, "TEXT_MED", 14)
            foot.addWidget(b)
        foot.addStretch()
        self._copy.clicked.connect(self._do_copy)
        self._replace.clicked.connect(self._do_replace)
        self._speak.clicked.connect(self._do_speak)
        self._again.clicked.connect(self._back_to_actions)
        self._foot = QWidget(); self._foot.setLayout(foot); self._foot.hide()
        lay.addWidget(self._foot)

        self._restyle()
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._step)

    # ── look ────────────────────────────────────────────────────────────────
    def _restyle(self) -> None:
        C = _C()
        src = "HIGHLIGHTED TEXT" if self.source == "highlight" else "CLIPBOARD"
        self._src.setText(src.capitalize() + (f" from {self.app}" if self.app else ""))
        self._src.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        self._ask.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
        self._quote.setStyleSheet(f"color: {C.TEXT_MED}; background: {C.DARK};"
                                  f" border-left: 2px solid {C.BORDER_B}; padding: 8px 12px; border-radius: {T.radius('s')}px;")
        chip = (f"QPushButton {{ color: {C.TEXT_MED}; background: transparent; border: 1px solid {C.BORDER_B};"
                f" border-radius: {T.radius('s')}px; padding: 0 10px; }} QPushButton:hover {{ color: {C.TEXT}; background: {C.PANEL2}; }}")
        for b in self._chips + [self._copy, self._replace, self._speak, self._again]:
            b.setStyleSheet(chip)
        self._close_b.setStyleSheet(f"QPushButton {{ color: {C.TEXT_DIM}; background: transparent; border: none; }}"
                                    f"QPushButton:hover {{ color: {C.TEXT}; }}")
        self._input.setStyleSheet(f"QLineEdit {{ background: {C.DARK}; color: {C.TEXT}; border: 1px solid "
                                  f"{C.BORDER_B}; border-radius: {T.radius('s')}px; padding: 0 12px; }} QLineEdit:focus "
                                  f"{{ border-color: {C.PRI}; }}")
        self._result.setStyleSheet(f"QTextBrowser {{ background: transparent; color: {C.TEXT}; border: none; }}")

    def _card_rect(self) -> QRectF:
        x = 10 if self._side > 0 else TETHER + 10
        return QRectF(x, 10, W, self.height() - 20)

    def paintEvent(self, _):
        paint_tethered_card(self)

    # ── geometry: beside the orb, on whichever side has room ───────────────
    def _anchor_y(self) -> float:
        a = self.anchor()
        if a is None:
            return self.height() / 2
        return float(max(30, min(self.height() - 30, a.center().y() - self.y())))

    def _place(self) -> None:
        self._card.adjustSize()
        h = max(220, self._card.sizeHint().height() + 20)
        self.resize(W + TETHER + 20, h)
        a = self.anchor()
        scr = QGuiApplication.screenAt(a.center() if a else QCursor.pos()) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        if a is not None and a.isValid():
            on_right = a.center().x() > g.center().x()
            self._side = 1 if on_right else -1
            x = a.left() - self.width() + 14 if on_right else a.right() - 14
            y = a.center().y() - h // 2
        else:
            pos = QCursor.pos()
            self._side = 1
            x, y = pos.x() - self.width() // 2, pos.y() + 18
        x = min(max(g.left() + 4, x), g.right() - self.width() - 4)
        y = min(max(g.top() + 4, y), g.bottom() - h - 4)
        self.move(QPoint(int(x), int(y)))
        r = self._card_rect()
        self._card.setGeometry(QRect(int(r.left()), int(r.top()), int(r.width()), int(r.height())))

    # ── flow ────────────────────────────────────────────────────────────────
    def open_for(self, text: str, app: str = "", pid: int = 0, source: str = "highlight", peek: bool = False) -> None:
        """Show the panel for `text`. `peek` = from a copy: don't take focus, fold away untouched."""
        self.text, self.app, self.pid, self.source = text, app, pid, source
        self._peek = peek
        self._restyle()
        excerpt = " ".join(text.split())
        self._quote.setText(f"“{excerpt[:300]}{'…' if len(excerpt) > 300 else ''}”" if excerpt
                            else "Nothing highlighted or copied — just ask.")
        self._back_to_actions()
        for t in self._tiles + self._chips:
            t.setVisible(bool(text))
        self._ask.setVisible(bool(text))
        self._input.clear()
        self._born = time.monotonic()
        self._open_t, self._closing = 0.0, -1.0
        self._place()
        self._card.hide()
        self.setWindowOpacity(1.0)
        self.show(); self.raise_()
        if not peek:
            self.activateWindow()
            try:
                from AppKit import NSApp
                NSApp.activateIgnoringOtherApps_(True)       # take the keyboard so the line can be typed into
            except Exception:
                pass
            self._input.setFocus()
        self._tick.start(16)

    def _back_to_actions(self) -> None:
        self._result.hide(); self._foot.hide()
        for w in self._tiles + self._chips:
            w.setVisible(bool(self.text))
        self._ask.setVisible(bool(self.text))
        if self.isVisible():
            self._place()

    def run(self, instruction: str, replaceable: bool, name: str = "") -> None:
        if self._busy or not (instruction.strip() or self.text.strip()):
            return
        self._busy, self._busy_t0, self._peek = True, time.monotonic(), False
        self._replaceable = replaceable and bool(self.text) and self.source == "highlight"
        for w in self._tiles + self._chips:
            w.hide()
        self._ask.hide()
        verb = {"Explain": "Explaining it", "Answer": "Working it out", "Write": "Writing it",
                "Grade / Mark": "Marking it", "Summarise": "Summarising", "Simplify": "Simplifying",
                "Translate": "Translating", "Fix": "Fixing it"}.get(name, "On it")
        self._verb, self._dots = verb, -1
        self._result.setPlainText(f"{verb}…")
        self._fit_result(compact=True)
        self._result.show(); self._foot.hide()
        self._place()
        self._tick.start(16)
        self.on_thinking(True)
        prompt = build_prompt(self.text, self.app, instruction, self.source)

        def work():
            try:
                from core import models
                r = models.call("text", prompt, config_overrides={"thinking_config": {"thinking_budget": 0}})
                self._answer.emit((getattr(r, "text", "") or "").strip() or "No answer came back.", True)
            except Exception as exc:
                self._answer.emit(f"I couldn't reach the model: {str(exc).splitlines()[0][:140]}", False)
        threading.Thread(target=work, daemon=True, name="orb-ask").start()

    def _show_answer(self, text: str, ok: bool) -> None:
        self._busy = False
        self.on_thinking(False)
        from core.text_clean import strip_emoji
        text = strip_emoji(text)
        self.answer = text
        self._result.setMarkdown(text)
        self._fit_result()
        self._foot.setVisible(ok)
        self._replace.setVisible(ok and self._replaceable)
        self._copy.setText("⧉  Copy")
        self._place()

    def _fit_result(self, compact: bool = False) -> None:
        """Size the answer area to its text: no empty slab while thinking."""
        if compact:
            self._result.setFixedHeight(34)
            return
        doc = self._result.document()
        doc.setTextWidth(W - 48)
        self._result.setFixedHeight(int(max(60, min(330, doc.size().height() + 14))))

    def _step(self) -> None:
        if not self.isVisible():
            self._tick.stop()
            return
        if self._open_t < 1.0:
            self._open_t = min(1.0, self._open_t + 0.016 / 0.38)
            # contents appear once the wipe has opened enough to hold them
            self._card.setVisible(1 - (1 - self._open_t) ** 3 > 0.35)
        if self._closing >= 0:
            self._closing = min(1.0, self._closing + 0.016 / 0.22)
            self.setWindowOpacity(1 - self._closing)
            if self._closing >= 1.0:
                self.hide(); self._tick.stop(); self.setWindowOpacity(1.0)
                return
        if self._peek and not self._hover and not self._busy and time.monotonic() - self._born > PEEK_S:
            self.dismiss()
        if self._busy:                                    # "Marking it." -> ".." -> "..." while it works
            n = int((time.monotonic() - self._busy_t0) * 3) % 4
            if n != self._dots:
                self._dots = n
                self._result.setPlainText(f"{self._verb}{'.' * n}")
        moving = self._open_t < 1.0 or self._busy or self._closing >= 0 or time.monotonic() - self._born < 0.9
        self._tick.setInterval(16 if moving else 250)      # at rest only the peek's countdown line moves
        self.update()

    def dismiss(self) -> None:
        if self.isVisible() and self._closing < 0:
            self._closing = 0.0
            self._tick.start(16)

    # ── result buttons ──────────────────────────────────────────────────────
    def _do_copy(self) -> None:
        from core import selection
        selection.mark_own_clipboard()
        QGuiApplication.clipboard().setText(self.answer)
        self._copy.setText("✓  Copied")

    def _do_replace(self) -> None:
        text = self.answer
        self.hide()
        from core.selection import paste_text
        threading.Thread(target=paste_text, args=(text, self.pid), daemon=True).start()

    def _do_speak(self) -> None:
        if self.on_speak:
            self.on_speak(self.answer)

    # ── interaction ─────────────────────────────────────────────────────────
    def enterEvent(self, e):
        self._hover = True
        if self._peek:
            self._born = time.monotonic() - 0.95          # reading it: reset the fold-away clock
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        if self._peek:
            self._born = time.monotonic() - 0.95
        super().leaveEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(e)

    def changeEvent(self, e):
        # Clicking elsewhere puts it away -- unless it is mid-answer or just a peek.
        if (e.type() == e.Type.ActivationChange and not self.isActiveWindow() and not self._busy
                and not self._peek and self.isVisible() and self._open_t >= 1.0):
            self.dismiss()
        super().changeEvent(e)


AskBubble = OrbAskPanel          # the name the window used before
