"""The orb's Ask panel: highlighted text or the clipboard -> Explain, Answer,
Write, or Grade / Mark.

It comes out of the orb, not the hub: a tether of light runs from the orb's
edge, the panel wipes open along it, a comet of light circles its border, and
while JARVIS works a scan line sweeps the card and sparks run up the tether
toward the orb. Then the answer renders in the card with Copy, Replace
selection and Speak.

Two ways in:
  Option+Space   reads what is highlighted in the front app (falls back to the
                 clipboard if nothing is) and takes the keyboard, so you can
                 also just type an instruction.
  copying text   the same panel, in a quiet "peek": it does not steal focus
                 and folds away by itself after a few seconds untouched.

Cost: everything is QPainter on one small window. 60 fps only while opening
or thinking, 30 fps at rest, stopped when hidden.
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

from hub_fonts import F

# (name, glyph, instruction, replaceable, accent)
MAIN_ACTIONS = (
    ("Explain", "icon:sparkles", "Explain this clearly: what it means and why, with a quick example if it helps. "
     "Keep it short.", False, None),
    ("Answer", "icon:circle-help", "Answer the question(s) in this directly. For maths or science, show the key working "
     "briefly and state the final answer clearly.", False, "#5ab0ff"),
    ("Write", "icon:pen-line", "Write what this calls for. If it is a prompt, question or assignment, write a strong, "
     "well-structured response. If it is a draft, rewrite it to be clearer and better in the same voice. "
     "Return only the written text.", True, "#3ddc97"),
    ("Grade / Mark", "icon:clipboard-check", "Mark this like a fair but strict teacher. Give a mark (out of 10, or a letter grade "
     "if that fits better), then: what's good, what's wrong (quote it and give the correction), and the two most "
     "useful ways to improve. If the text includes a question, rubric or mark scheme, mark against it.",
     False, "#ffb347"),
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
TETHER = 74             # room on the orb's side for the light tether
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
    from ui import C
    return C


def _qc(hexc: str, a: int = 255) -> QColor:
    c = QColor(hexc)
    c.setAlpha(max(0, min(255, int(a))))
    return c


def paint_tethered_card(self) -> None:
    """Tether + glass card + comet border + thinking scan, painted on `self`.

    Shared by the Ask panel and the pet panel. `self` provides: _card_rect(),
    _anchor_y(), _side, _open_t, _born, _busy, _busy_t0, _peek, _hover.
    """
    C = _C()
    col = QColor(C.PRI)
    p = QPainter(self)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    now = time.monotonic()
    age = now - self._born
    e = 1 - (1 - self._open_t) ** 3                              # ease-out reveal
    r = self._card_rect()

    # ── the tether: a beam of light from the orb's edge to the card ──
    a_y = self._anchor_y()
    if self._side > 0:
        x0, x1 = r.right(), self.width()
    else:
        x0, x1 = 0.0, r.left()
    y1 = a_y
    y0 = max(r.top() + 30, min(r.bottom() - 30, a_y))
    tl = min(1.0, e * 1.6)
    beam = QLinearGradient(x1, 0, x0, 0)
    beam.setColorAt(0, _qc(col.name(), 0)); beam.setColorAt(0.35, _qc(col.name(), int(170 * tl)))
    beam.setColorAt(1, _qc(col.name(), int(230 * tl)))
    path = QPainterPath(QPointF(x1, y1))
    path.cubicTo(QPointF((x0 + x1) / 2, y1), QPointF((x0 + x1) / 2, y0), QPointF(x0, y0))
    for w, a in ((14, 0.10), (6, 0.28), (2.2, 1.0)):
        p.setOpacity(a)
        p.setPen(QPen(beam, w, cap=Qt.PenCapStyle.RoundCap)); p.drawPath(path)
    p.setOpacity(1.0)
    if not self._busy and tl > 0.5:                               # a slow pulse of light flowing out to the card
        ph = (age * 0.55) % 1.0
        pt = path.pointAtPercent(ph)
        g = QRadialGradient(pt, 9)
        g.setColorAt(0, _qc("#ffffff", int(200 * (1 - ph)))); g.setColorAt(1, _qc(col.name(), 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(pt, 9, 9)
    if self._busy:                                                # sparks racing up to the orb
        for k in range(4):
            ph = ((now - self._busy_t0) * 1.4 + k / 4) % 1.0
            pt = path.pointAtPercent(1 - ph)
            g = QRadialGradient(pt, 6)
            g.setColorAt(0, QColor(255, 255, 255, 230)); g.setColorAt(1, _qc(col.name(), 0))
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(pt, 6, 6)
    # docking flare where the tether meets the card
    fl = QRadialGradient(QPointF(x0, y0), 16)
    fl.setColorAt(0, _qc("#ffffff", int(200 * tl))); fl.setColorAt(0.3, _qc(col.name(), int(160 * tl)))
    fl.setColorAt(1, _qc(col.name(), 0))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(fl); p.drawEllipse(QPointF(x0, y0), 16, 16)

    # ── the card, wiped open from the tether side ──
    if self._side > 0:
        clip = QRectF(r.right() - (r.width() + 12) * e, 0, (r.width() + 12) * e + 2, self.height())
    else:
        clip = QRectF(r.left() - 2, 0, (r.width() + 12) * e + 2, self.height())
    p.save(); p.setClipRect(clip)
    card = QPainterPath(); card.addRoundedRect(r, 16, 16)
    for k in range(5):                                            # outer glow
        p.setPen(QPen(_qc(col.name(), 32 - k * 6), 2)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(-k * 1.5, -k * 1.5, k * 1.5, k * 1.5), 16 + k, 16 + k)
    body = QLinearGradient(r.topLeft(), r.bottomRight())
    body.setColorAt(0, QColor(8, 26, 38, 242)); body.setColorAt(1, QColor(1, 7, 12, 248))
    p.fillPath(card, body)
    wash = QRadialGradient(QPointF(x0, y0), r.width() * 0.9)
    wash.setColorAt(0, _qc(col.name(), 40)); wash.setColorAt(1, _qc(col.name(), 0))
    p.fillPath(card, wash)
    hl = QLinearGradient(r.left(), 0, r.right(), 0)
    for x, a in ((0, 0), (0.3, 70), (0.7, 25), (1, 0)):
        hl.setColorAt(x, QColor(255, 255, 255, a))
    p.setPen(QPen(hl, 1)); p.drawLine(QPointF(r.left() + 16, r.top() + 0.5), QPointF(r.right() - 16, r.top() + 0.5))
    # comet round the border
    ang = (age * 120.0) % 360.0
    cg = QConicalGradient(r.center(), -ang)
    hot = col.lighter(160); clear = _qc(col.name(), 0); dim = _qc(col.name(), 70)
    cg.setColorAt(0.0, hot); cg.setColorAt(0.09, clear); cg.setColorAt(0.49, clear); cg.setColorAt(0.5, dim)
    cg.setColorAt(0.6, clear); cg.setColorAt(0.97, clear); cg.setColorAt(1.0, hot)
    p.setPen(QPen(_qc(col.name(), 70), 1)); p.drawPath(card)
    p.setPen(QPen(cg, 1.8)); p.drawPath(card)
    p.setOpacity(0.28); p.setPen(QPen(cg, 5)); p.drawPath(card); p.setOpacity(1.0)
    # arrival shimmer
    if age < 0.9:
        sx = r.left() - 90 + (r.width() + 180) * (age / 0.9) ** 0.8
        band = QLinearGradient(sx - 70, r.top(), sx + 20, r.bottom())
        band.setColorAt(0, QColor(255, 255, 255, 0)); band.setColorAt(0.5, QColor(255, 255, 255, 40))
        band.setColorAt(1, QColor(255, 255, 255, 0))
        p.save(); p.setClipPath(card, Qt.ClipOperation.IntersectClip); p.fillRect(r, band); p.restore()
    # thinking: a scan line sweeping the card
    if self._busy:
        t = ((now - self._busy_t0) * 0.7) % 1.0
        sy = r.top() + r.height() * (0.5 - 0.5 * math.cos(t * 2 * math.pi))
        scan = QLinearGradient(0, sy - 26, 0, sy + 26)
        scan.setColorAt(0, _qc(col.name(), 0)); scan.setColorAt(0.5, _qc(col.name(), 46)); scan.setColorAt(1, _qc(col.name(), 0))
        p.save(); p.setClipPath(card, Qt.ClipOperation.IntersectClip); p.fillRect(QRectF(r.left(), sy - 26, r.width(), 52), scan); p.restore()
        p.setPen(QPen(_qc(col.name(), 160), 1)); p.drawLine(QPointF(r.left() + 10, sy), QPointF(r.right() - 10, sy))
    # peek countdown along the bottom edge
    if self._peek and not self._hover and not self._busy:
        left = max(0.0, 1 - (now - self._born) / PEEK_S)
        p.setPen(QPen(_qc(col.name(), 120), 1.4, cap=Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(r.left() + 18, r.bottom() - 3), QPointF(r.left() + 18 + (r.width() - 36) * left, r.bottom() - 3))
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
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        hov = self.underMouse()
        down = self.isDown()
        a = QColor(self.accent)
        path = QPainterPath(); path.addRoundedRect(r, 11, 11)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, _qc(self.accent, 70 if hov else 34)); g.setColorAt(1, _qc("#02080d", 200))
        p.fillPath(path, g)
        if hov:
            glow = QRadialGradient(QPointF(r.center().x(), r.bottom()), r.width() * 0.7)
            glow.setColorAt(0, _qc(self.accent, 90)); glow.setColorAt(1, _qc(self.accent, 0))
            p.fillPath(path, glow)
        p.setPen(QPen(_qc(self.accent, 230 if hov else 110), 1.4 if hov else 1))
        p.drawPath(path)
        from hub_icons import draw_glyph
        p.setFont(F(15))
        draw_glyph(p, QRectF(r.left(), r.top() + 3 + (1 if down else 0), r.width(), 26), self.glyph,
                   a.lighter(150) if hov else a, size=22)
        p.setPen(QColor(C.WHITE) if hov else QColor(C.TEXT))
        p.setFont(F(7.5, display=True))
        p.drawText(QRectF(r.left() + 2, r.top() + 28, r.width() - 4, 20), Qt.AlignmentFlag.AlignCenter, self.name.upper())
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
        self._src.setFont(F(7.5, mono=True))
        head.addWidget(self._src); head.addStretch()
        self._close_b = QPushButton("✕"); self._close_b.setFixedSize(22, 22)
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
        self._ask.setFont(F(9.5, display=True))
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
            b.setFont(F(7.5)); b.setFixedHeight(22)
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
        self._copy = QPushButton("⧉  Copy")
        self._replace = QPushButton("⇄  Replace selection")
        self._speak = QPushButton("  Speak")
        from hub_icons import icon as _icon
        self._speak.setIcon(_icon("volume-2", "#9fc4d4", 15))
        self._again = QPushButton("↺  Another action")
        for b in (self._copy, self._replace, self._speak, self._again):
            b.setFont(F(7.5)); b.setFixedHeight(24); b.setCursor(Qt.CursorShape.PointingHandCursor)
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
        self._src.setText(f"◈ {src}" + (f"  ·  {self.app}" if self.app else ""))
        self._src.setStyleSheet(f"color: {C.PRI}; background: transparent; letter-spacing: 2px;")
        self._ask.setStyleSheet(f"color: {C.WHITE}; background: transparent;")
        self._quote.setStyleSheet(f"color: {C.TEXT_MED}; background: rgba(255,255,255,0.035);"
                                  f" border-left: 2px solid {C.PRI}; padding: 7px 11px; border-radius: 5px;")
        chip = (f"QPushButton {{ color: {C.TEXT_MED}; background: rgba(255,255,255,0.04); border: 1px solid {C.BORDER};"
                f" border-radius: 11px; padding: 0 10px; }} QPushButton:hover {{ color: #ffffff; border-color: {C.PRI}; }}")
        for b in self._chips + [self._copy, self._replace, self._speak, self._again]:
            b.setStyleSheet(chip)
        self._close_b.setStyleSheet(f"QPushButton {{ color: {C.TEXT_DIM}; background: transparent; border: none; }}"
                                    f"QPushButton:hover {{ color: {C.PRI}; }}")
        self._input.setStyleSheet(f"QLineEdit {{ background: rgba(0,0,0,0.38); color: {C.WHITE}; border: 1px solid "
                                  f"{C.BORDER_B}; border-radius: 9px; padding: 0 12px; }} QLineEdit:focus "
                                  f"{{ border-color: {C.PRI}; }}")
        self._result.setStyleSheet(f"QTextBrowser {{ background: transparent; color: {C.WHITE}; border: none; }}")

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
        self._tick.setInterval(16 if moving else 33)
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
