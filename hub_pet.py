"""Pet mode's chat panel: click the orb, type, get an answer -- or get it done.

Pet mode turns the floating orb into a quiet desktop companion (no listening,
no speaking). Clicking it opens this panel beside the orb, in the same glass,
tether and comet style as the Ask panel (hub_ask.paint_tethered_card):

    ┌ ◈ JARVIS            AUTO · ASK · DO   ↺  ✕ ┐
    │  transcript (streamed answers, live steps)  │
    │  [allow / deny bar when an action is risky] │
    │  [file chip] [folder chip] [screen chip]    │
    │  type here…                                 │
    │  File  Folder  Screen                 ↑ Send │
    └─────────────────────────────────────────────┘

ASK streams one grounded model call (core.pet_agent.ask). DO runs the agent
loop over JARVIS's own tools via core.pet_bridge. AUTO picks from the wording.
Every step shown is a real tool call with its real result; risky ones wait
for Allow/Deny here. Files and folders can also be dropped onto the panel.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PyQt6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor, QGuiApplication, QTextCursor
from PyQt6.QtWidgets import (QFileDialog, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                             QTextBrowser, QVBoxLayout, QWidget)

from hub_ask import TETHER, _C, paint_tethered_card
from hub_fonts import F
from hub_pet_render import SCROLL as _SCROLL, transcript_html

W = 440
MAX_LOG_H = 400
SUGGESTIONS = (
    ("What's on my screen?", "screen", "ask", "What's on my screen? Explain anything worth knowing."),
    ("Summarise a file", "file", "ask", "Summarise this: the key points, then anything I should act on."),
    ("Explain a folder", "folder", "ask", "What is this folder? Explain its structure and what's in it."),
    ("Do it for me", "", "do", ""),
)
class _Input(QPlainTextEdit):
    """Enter sends, Shift+Enter is a new line; grows from 1 to 5 lines."""
    send = pyqtSignal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.send.emit()
            return
        super().keyPressEvent(e)


class PetPanel(QWidget):
    _delta = pyqtSignal(str)                 # streamed answer so far
    _event = pyqtSignal(dict)                # agent step / note
    _done = pyqtSignal(str, bool)            # final text, ok
    _ask_ok = pyqtSignal(str, str)           # approval request: title, detail

    def __init__(self, anchor=None, on_thinking=None):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAcceptDrops(True)
        self.anchor = anchor or (lambda: None)
        self.on_thinking = on_thinking or (lambda busy: None)
        from core.pet_agent import Conversation
        self.conv = Conversation()
        self.msgs: list[dict] = []           # {"role": you|jarvis|step|note|error, ...}
        self.pending: list[tuple[str, str]] = []   # (kind, path) -- screen has path ""
        self.mode = "auto"
        self._busy = False
        self._busy_t0 = 0.0
        self._cancel = threading.Event()
        self._approval: dict | None = None
        self._side, self._born, self._open_t, self._closing = 1, time.monotonic(), 0.0, -1.0
        self._peek = self._hover = False
        self._delta.connect(self._on_delta)
        self._event.connect(self._on_event)
        self._done.connect(self._on_done)
        self._ask_ok.connect(self._show_approval)
        self._build()
        self._render_t = QTimer(self, singleShot=True, interval=40, timeout=self._render)
        self._tick = QTimer(self, timeout=self._step)

    # ── layout ──────────────────────────────────────────────────────────────
    def _build(self) -> None:
        self._card = QWidget(self)
        lay = QVBoxLayout(self._card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(9)

        head = QHBoxLayout(); head.setSpacing(4)
        self._title = QLabel("◈ JARVIS")
        self._title.setFont(F(8, mono=True))
        head.addWidget(self._title); head.addStretch()
        self._modes = {}
        for m in ("auto", "ask", "do"):
            b = QPushButton(m.upper()); b.setFont(F(7, mono=True)); b.setFixedHeight(20)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip({"auto": "Pick from what you type", "ask": "Just answer", "do": "Use tools on this Mac"}[m])
            b.clicked.connect(lambda _=False, m=m: self._set_mode(m))
            head.addWidget(b); self._modes[m] = b
        head.addSpacing(6)
        self._new = QPushButton("↺"); self._new.setToolTip("New chat")
        self._close = QPushButton("✕")
        for b in (self._new, self._close):
            b.setFixedSize(22, 22); b.setCursor(Qt.CursorShape.PointingHandCursor); head.addWidget(b)
        self._new.clicked.connect(self.new_chat)
        self._close.clicked.connect(self.dismiss)
        lay.addLayout(head)

        self._sugg = QWidget(); sl = QGridLayout(self._sugg); sl.setContentsMargins(0, 0, 0, 0); sl.setSpacing(6)
        self._sugg_btns = []
        for i, (label, att, mode, prompt) in enumerate(SUGGESTIONS):
            b = QPushButton(label); b.setFont(F(8)); b.setFixedHeight(28)
            from hub_icons import icon as _icon
            b.setIcon(_icon({"screen": "monitor", "file": "file-text", "folder": "folder"}.get(att, "sparkles"), "#9fc4d4", 15))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, a=att, m=mode, p=prompt: self._suggest(a, m, p))
            sl.addWidget(b, i // 2, i % 2); self._sugg_btns.append(b)
        lay.addWidget(self._sugg)

        self._log = QTextBrowser(); self._log.setOpenExternalLinks(True); self._log.setFont(F(10))
        self._log.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._log.document().setDocumentMargin(2)
        self._log.hide()
        lay.addWidget(self._log)

        self._appr = QWidget(); al = QHBoxLayout(self._appr); al.setContentsMargins(10, 6, 6, 6); al.setSpacing(6)
        self._appr_l = QLabel(); self._appr_l.setWordWrap(True); self._appr_l.setFont(F(8.5))
        self._allow = QPushButton("Allow"); self._deny = QPushButton("Deny")
        al.addWidget(self._appr_l, 1)
        for b in (self._allow, self._deny):
            b.setFont(F(8)); b.setFixedHeight(24); b.setCursor(Qt.CursorShape.PointingHandCursor); al.addWidget(b)
        self._allow.clicked.connect(lambda: self._answer_approval(True))
        self._deny.clicked.connect(lambda: self._answer_approval(False))
        self._appr.hide()
        lay.addWidget(self._appr)

        self._chips = QWidget(); self._chips_l = QHBoxLayout(self._chips)
        self._chips_l.setContentsMargins(0, 0, 0, 0); self._chips_l.setSpacing(5)
        self._chips.hide()
        lay.addWidget(self._chips)

        self._input = _Input(); self._input.setFont(F(10.5))
        self._input.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._input.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._input.setPlaceholderText("Ask JARVIS anything, or tell it what to do…")
        self._input.send.connect(self.send)
        self._input.textChanged.connect(self._fit_input)
        lay.addWidget(self._input)

        bar = QHBoxLayout(); bar.setSpacing(5)
        self._b_file = QPushButton(" File"); self._b_dir = QPushButton(" Folder"); self._b_scr = QPushButton(" Screen")
        from hub_icons import icon as _icon
        for b, ic in ((self._b_file, "paperclip"), (self._b_dir, "folder"), (self._b_scr, "monitor")):
            b.setIcon(_icon(ic, "#9fc4d4", 14))
        for b in (self._b_file, self._b_dir, self._b_scr):
            b.setFont(F(7.5)); b.setFixedHeight(24); b.setCursor(Qt.CursorShape.PointingHandCursor); bar.addWidget(b)
        self._b_file.clicked.connect(self._pick_file)
        self._b_dir.clicked.connect(self._pick_folder)
        self._b_scr.clicked.connect(lambda: self._add("screen", ""))
        bar.addStretch()
        self._go = QPushButton("↑"); self._go.setFixedSize(30, 30); self._go.setFont(F(12))
        self._go.setCursor(Qt.CursorShape.PointingHandCursor)
        self._go.clicked.connect(lambda: self.stop() if self._busy else self.send())
        bar.addWidget(self._go)
        lay.addLayout(bar)
        self._restyle()
        self._fit_input()

    def _restyle(self) -> None:
        C = _C()
        chip = (f"QPushButton {{ color: {C.TEXT_MED}; background: rgba(255,255,255,0.04); border: 1px solid {C.BORDER};"
                f" border-radius: 11px; padding: 0 9px; }} QPushButton:hover {{ color: #ffffff; border-color: {C.PRI}; }}")
        for b in self._sugg_btns + [self._b_file, self._b_dir, self._b_scr, self._allow, self._deny]:
            b.setStyleSheet(chip)
        self._allow.setStyleSheet(chip.replace(C.TEXT_MED, C.GREEN, 1))
        for m, b in self._modes.items():
            on = m == self.mode
            b.setStyleSheet(f"QPushButton {{ color: {C.WHITE if on else C.TEXT_DIM}; background: "
                            f"{'rgba(0,212,255,0.16)' if on else 'transparent'}; border: 1px solid "
                            f"{C.PRI if on else 'transparent'}; border-radius: 9px; padding: 0 8px; }}"
                            f"QPushButton:hover {{ color: #ffffff; }}")
        plain = (f"QPushButton {{ color: {C.TEXT_DIM}; background: transparent; border: none; }}"
                 f"QPushButton:hover {{ color: {C.PRI}; }}")
        self._new.setStyleSheet(plain); self._close.setStyleSheet(plain)
        self._title.setStyleSheet(f"color: {C.PRI}; background: transparent; letter-spacing: 2px;")
        self._log.setStyleSheet(f"QTextBrowser {{ background: transparent; color: {C.WHITE}; border: none; }}" + _SCROLL)
        self._appr.setStyleSheet(f"background: rgba(255,179,71,0.08); border: 1px solid #ffb347; border-radius: 8px;")
        self._appr_l.setStyleSheet(f"color: {C.WHITE}; background: transparent; border: none;")
        self._input.setStyleSheet(f"QPlainTextEdit {{ background: rgba(0,0,0,0.38); color: {C.WHITE}; border: 1px solid "
                                  f"{C.BORDER_B}; border-radius: 10px; padding: 4px 8px; }} QPlainTextEdit:focus "
                                  f"{{ border-color: {C.PRI}; }}" + _SCROLL)
        busy = self._busy
        self._go.setText("■" if busy else "↑")
        self._go.setToolTip("Stop" if busy else "Send (Enter)")
        self._go.setStyleSheet(f"QPushButton {{ color: {'#ffffff' if busy else '#001018'}; background: "
                               f"{C.RED if busy else C.PRI}; border: none; border-radius: 15px; }}"
                               f"QPushButton:hover {{ background: {'#ff6680' if busy else '#5ae4ff'}; }}")

    def _fit_input(self) -> None:
        doc = self._input.document()
        lines = max(1, min(5, int(doc.size().height())))
        self._input.setFixedHeight(22 + lines * 20)

    # ── look (shared with the Ask panel) ────────────────────────────────────
    def paintEvent(self, _):
        paint_tethered_card(self)

    def _card_rect(self) -> QRectF:
        x = 10 if self._side > 0 else TETHER + 10
        return QRectF(x, 10, W, self.height() - 20)

    def _anchor_y(self) -> float:
        a = self.anchor()
        if a is None:
            return self.height() / 2
        return float(max(30, min(self.height() - 30, a.center().y() - self.y())))

    def _place(self) -> None:
        self._card.setFixedWidth(W)
        self._card.adjustSize()
        h = max(170, self._card.sizeHint().height() + 20)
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
            self._side, x, y = 1, pos.x() - self.width() // 2, pos.y() + 18
        x = min(max(g.left() + 4, x), g.right() - self.width() - 4)
        y = min(max(g.top() + 4, y), g.bottom() - h - 4)
        self.move(QPoint(int(x), int(y)))
        r = self._card_rect()
        self._card.setGeometry(QRect(int(r.left()), int(r.top()), int(r.width()), int(r.height())))

    # ── open / close ────────────────────────────────────────────────────────
    def toggle(self) -> None:
        if self.isVisible() and self._closing < 0:
            self.dismiss()
        else:
            self.open()

    def open(self) -> None:
        self._born, self._open_t, self._closing = time.monotonic(), 0.0, -1.0
        self._restyle()
        self._render()
        self._place()
        self._card.hide()
        self.setWindowOpacity(1.0)
        self.show(); self.raise_(); self.activateWindow()
        try:
            from AppKit import NSApp
            NSApp.activateIgnoringOtherApps_(True)
        except Exception:
            pass
        self._input.setFocus()
        self._tick.start(16)

    def dismiss(self) -> None:
        if self.isVisible() and self._closing < 0:
            self._closing = 0.0
            self._tick.start(16)

    def _step(self) -> None:
        if not self.isVisible():
            self._tick.stop()
            return
        if self._open_t < 1.0:
            self._open_t = min(1.0, self._open_t + 0.016 / 0.34)
            self._card.setVisible(1 - (1 - self._open_t) ** 3 > 0.35)
        if self._closing >= 0:
            self._closing = min(1.0, self._closing + 0.016 / 0.2)
            self.setWindowOpacity(1 - self._closing)
            if self._closing >= 1.0:
                self.hide(); self._tick.stop(); self.setWindowOpacity(1.0)
                return
        moving = self._open_t < 1.0 or self._busy or self._closing >= 0 or time.monotonic() - self._born < 0.9
        self._tick.setInterval(16 if moving else 50)      # the comet keeps turning at rest, cheaply
        self.update()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.stop() if self._busy else self.dismiss()
            return
        super().keyPressEvent(e)

    def changeEvent(self, e):
        # Clicking away folds it, unless it is working, waiting for a yes, or holds a draft.
        if (e.type() == e.Type.ActivationChange and not self.isActiveWindow() and self.isVisible()
                and not self._busy and self._approval is None and not self._input.toPlainText().strip()
                and self._open_t >= 1.0 and not getattr(self, "_picking", False)):
            self.dismiss()
        super().changeEvent(e)

    # ── attachments ─────────────────────────────────────────────────────────
    def _pick_file(self) -> None:
        self._picking = True
        paths, _ = QFileDialog.getOpenFileNames(self, "Attach files", str(Path.home()))
        self._picking = False
        for p in paths:
            self._add("file", p)
        self.open() if not self.isVisible() else self._input.setFocus()

    def _pick_folder(self) -> None:
        self._picking = True
        p = QFileDialog.getExistingDirectory(self, "Attach a folder", str(Path.home()))
        self._picking = False
        if p:
            self._add("folder", p)
        self.open() if not self.isVisible() else self._input.setFocus()

    def _add(self, kind: str, path: str) -> None:
        if (kind, path) in self.pending:
            return
        self.pending.append((kind, path))
        self._sync_chips()

    def _sync_chips(self) -> None:
        C = _C()
        while self._chips_l.count():
            w = self._chips_l.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i, (kind, path) in enumerate(self.pending):
            name = Path(path).name if path else "Screen (taken when you send)"
            b = QPushButton(f"{name[:28]}  ✕"); b.setFont(F(7.5)); b.setFixedHeight(22)
            from hub_icons import icon as _icon
            b.setIcon(_icon({"file": "file-text", "folder": "folder", "screen": "monitor"}[kind], "#ffffff", 13))
            b.setToolTip(path or "A fresh screenshot is taken when you send, with JARVIS's windows hidden")
            b.setStyleSheet(f"QPushButton {{ color: {C.WHITE}; background: rgba(0,212,255,0.10); border: 1px solid "
                            f"{C.BORDER_B}; border-radius: 11px; padding: 0 8px; }} QPushButton:hover "
                            f"{{ border-color: {C.RED}; }}")
            b.clicked.connect(lambda _=False, i=i: (self.pending.pop(i), self._sync_chips()))
            self._chips_l.addWidget(b)
        self._chips_l.addStretch()
        self._chips.setVisible(bool(self.pending))
        if self.isVisible():
            self._place()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p:
                self._add("folder" if Path(p).is_dir() else "file", p)

    # ── conversation ────────────────────────────────────────────────────────
    def _set_mode(self, m: str) -> None:
        self.mode = m
        self._restyle()

    def _suggest(self, att: str, mode: str, prompt: str) -> None:
        if mode == "do":
            self._set_mode("do")
            self._input.setPlaceholderText("Tell JARVIS what to do on your Mac…")
            self._input.setFocus()
            return
        if att == "file":
            self._pick_file()
        elif att == "folder":
            self._pick_folder()
        elif att == "screen":
            self._add("screen", "")
        if att == "screen" or any(k == att for k, _ in self.pending):
            self._input.setPlainText(prompt)
            self.send()

    def new_chat(self) -> None:
        if self._busy:
            self.stop()
        self.conv.clear()
        self.msgs.clear()
        self.pending.clear()
        self._sync_chips()
        self._set_mode("auto")
        self._input.setPlaceholderText("Ask JARVIS anything, or tell it what to do…")
        self._render()
        self._place()

    def send(self) -> None:
        text = self._input.toPlainText().strip()
        if self._busy or not (text or self.pending):
            return
        from core import pet_agent
        pending, self.pending = list(self.pending), []
        self._sync_chips()
        self._input.clear()
        mode = self.mode if self.mode != "auto" else pet_agent.classify(text)
        shown = text or "(attachments)"
        if pending:
            shown += "  \n" + " · ".join(("screen" if k == "screen" else f"{k}: {Path(p).name}") for k, p in pending)
        self.msgs.append({"role": "you", "text": shown, "mode": mode})
        self.msgs.append({"role": "jarvis", "text": ""})
        self._busy, self._busy_t0 = True, time.monotonic()
        self._cancel = threading.Event()
        self._restyle(); self._render(); self._place()
        self._tick.start(16)
        self.on_thinking(True)
        threading.Thread(target=self._work, args=(text, pending, mode, self._cancel), daemon=True,
                         name="pet-agent").start()

    def _work(self, text: str, pending: list, mode: str, cancel: threading.Event) -> None:
        from core import pet_agent, pet_bridge
        try:
            atts = []
            for kind, path in pending:
                atts.append(pet_agent.attach_screen() if kind == "screen" else
                            pet_agent.attach_folder(path) if kind == "folder" else pet_agent.attach_file(path))
            if mode == pet_agent.DO:
                out = pet_agent.act(self.conv, text, atts, decls=pet_bridge.declarations(), execute=pet_bridge.execute,
                                    on_event=self._event.emit, approve=self._approve, cancel=cancel)
            else:
                out = pet_agent.ask(self.conv, text, atts, on_delta=self._delta.emit, cancel=cancel)
            self._done.emit(out, True)
        except Exception as exc:
            self._done.emit(f"{str(exc).splitlines()[0][:220]}", False)

    def stop(self) -> None:
        self._cancel.set()
        if self._approval is not None:
            self._answer_approval(False)

    # worker -> GUI
    def _on_delta(self, text: str) -> None:
        if self.msgs and self.msgs[-1]["role"] == "jarvis":
            self.msgs[-1]["text"] = text
            self._render_t.start(40)

    def _on_event(self, ev: dict) -> None:
        tail = self.msgs.pop() if self.msgs and self.msgs[-1]["role"] == "jarvis" else None
        if ev.get("type") == "note":
            self.msgs.append({"role": "note", "text": ev.get("text", "")})
        else:
            last = self.msgs[-1] if self.msgs else {}
            if last.get("role") == "step" and last.get("name") == ev.get("name") and last.get("state") == "running":
                last.update(ev)
            else:
                self.msgs.append({"role": "step", **ev})
        if tail is not None:
            self.msgs.append(tail)
        self._render_t.start(40)

    def _on_done(self, text: str, ok: bool) -> None:
        self._busy = False
        self.on_thinking(False)
        if self.msgs and self.msgs[-1]["role"] == "jarvis":
            self.msgs[-1] = {"role": "jarvis" if ok else "error", "text": text or "(no answer)"}
        self._restyle(); self._render(); self._place()
        self._input.setFocus()

    # approvals: the worker blocks on an Event until the user answers here
    def _approve(self, name: str, args: dict, level: str) -> bool:
        ev = threading.Event()
        box = {"ev": ev, "ok": False}
        self._approval_req = box
        detail = ", ".join(f"{k}={str(v)[:40]}" for k, v in list(args.items())[:4])
        self._ask_ok.emit(name, detail)
        ev.wait(120)
        return bool(box["ok"])

    def _show_approval(self, name: str, detail: str) -> None:
        self._approval = self._approval_req
        self._appr_l.setText(f"<b>Allow {name}?</b>  <span style='color:#9ab'>{detail}</span>")
        self._appr.show(); self._place()
        self.show(); self.raise_()

    def _answer_approval(self, ok: bool) -> None:
        box, self._approval = self._approval, None
        self._appr.hide(); self._place()
        if box:
            box["ok"] = ok
            box["ev"].set()

    # ── transcript ──────────────────────────────────────────────────────────
    def _render(self) -> None:
        busy_tail = self._busy and self.msgs and self.msgs[-1]["role"] == "jarvis" and not self.msgs[-1]["text"]
        out = transcript_html(self.msgs, busy_tail, time.monotonic() - self._busy_t0)
        has = bool(self.msgs)
        self._log.setVisible(has)
        self._sugg.setVisible(not has)
        if has:
            self._log.setHtml(out)
            doc = self._log.document()
            doc.setTextWidth(W - 44)
            self._log.setFixedHeight(int(max(40, min(MAX_LOG_H, doc.size().height() + 6))))
            self._log.moveCursor(QTextCursor.MoveOperation.End)
            self._log.ensureCursorVisible()
        if self.isVisible():
            self._place()
        if busy_tail:
            self._render_t.start(330)
