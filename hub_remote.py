"""The hub's Phone page, second half: orders from the phone. Switch, pairing, unlock, what ran lately."""
from __future__ import annotations

import sys

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from config import for_this_machine
from hub_cards import Switch, button, label, line_edit, row

STEPS = ("In Telegram, message @BotFather, send /newbot and follow it. It gives you a token. In Terminal run\n"
         "security add-generic-password -a jarvis -s markii-telegram -w\n"
         "and paste the token when it asks. Then switch this off and on again.")
WINDOWS = sys.platform == "win32"
if WINDOWS:
    STEPS = ("In Telegram, message @BotFather, send /newbot and follow it. It gives you a token: paste it here.\n"
             "Make a new bot for this PC. Two computers cannot share one, so do not use the token of your Mac's bot.")
WORDS = {"waiting_approval": "waiting for you", "queued": "in the queue"}


class _Bus(QObject):
    """Carries "something changed" from the Telegram and Siri threads to whichever Phone page is open.

    It lives as long as JARVIS does. The desk used to be given the page's own signal, and when the page had
    been closed the next message from the phone called into freed memory and took the whole app down
    (17 Dec 2026, 11:08). Qt drops a page's connection to this by itself when the page goes."""
    changed = pyqtSignal()


_bus: _Bus | None = None


def bus() -> _Bus:
    global _bus
    if _bus is None:
        _bus = _Bus()
    return _bus


class RemoteOrders(QWidget):
    """Reads everything from the desk each time, so it is right however the state was changed."""

    def __init__(self, desk=None, parent=None):
        super().__init__(parent)
        from core import remote
        from core.remote import settings
        self._desk, self._settings, self._shown = desk or remote.get, settings, None
        self.v = QVBoxLayout(self); self.v.setContentsMargins(0, 0, 0, 0); self.v.setSpacing(4)
        s = settings.load()
        self._on = Switch(s["on"]); self._on.toggled.connect(self._turn)
        self.v.addWidget(row("Take orders from my phone", "Through your own Telegram bot and Siri. Off means nothing runs and nothing is open.", self._on))
        self._token = QWidget(); h = QHBoxLayout(self._token); h.setContentsMargins(0, 4, 0, 4); h.setSpacing(8)
        self._field = line_edit("Bot token"); self._field.setEchoMode(self._field.EchoMode.Password); self._field.setAccessibleName("Bot token")
        self._field.returnPressed.connect(self._keep)
        keep = button("Save", "solid", h=34); keep.clicked.connect(self._keep)
        h.addWidget(self._field, 1); h.addWidget(keep)
        self._awake = Switch(s["awake"]); self._awake.toggled.connect(self._keep_awake)
        self.v.addWidget(row("Stay awake with the lid shut", for_this_machine("Only while orders are on. On battery it lets the Mac sleep below 15%."), self._awake))
        self._line = label("", 9, "TEXT_MED", wrap=True); self.v.addWidget(self._line); self.v.addWidget(self._token)
        self._act = QWidget(); h = QHBoxLayout(self._act); h.setContentsMargins(0, 6, 0, 6)
        self._me = button("That's me", "solid"); self._me.clicked.connect(self._pair)
        self._open = button("Unlock", "solid", icon="shield"); self._open.clicked.connect(lambda: self._with(lambda d: d.unlock()))
        h.addWidget(self._me); h.addWidget(self._open); h.addStretch(); self.v.addWidget(self._act)
        self._list = label("", 9, "TEXT_DIM", wrap=True); self.v.addWidget(self._list)
        bus().changed.connect(self.refresh)
        self._tmr = QTimer(self); self._tmr.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, e):
        super().showEvent(e); self.refresh(); self._tmr.start(3000)

    def hideEvent(self, e):
        super().hideEvent(e); self._tmr.stop()

    def _with(self, work) -> None:
        d = self._desk()
        if d is not None:
            work(d)
        self.refresh()

    def _turn(self, on: bool) -> None:
        self._settings.save(on=on)
        self._with(lambda d: d.turn(on))

    def _keep(self) -> None:
        """The token goes straight into the Credential Manager, and out of the field."""
        token = self._field.text().strip()
        if not token:
            return
        self._field.clear()
        self._settings.keep_secret(self._settings.BOT_SERVICE, token)
        self._with(lambda d: d.turn(True))

    def _keep_awake(self, on: bool) -> None:
        self._settings.save(awake=on)
        self._with(lambda d: d.running and d.awake.set(on))

    def _pair(self) -> None:
        self._with(lambda d: d.bot and d.bot.stranger and d.pair(d.bot.stranger[0]))

    def _words(self) -> tuple[str, bool, bool, str]:
        """(what is going on, is somebody waiting to be confirmed, is it locked, the last orders)"""
        s, d = self._settings.load(), self._desk()
        if not s["on"]:
            return "Off.", False, False, ""
        if d is None:
            return "JARVIS is still starting.", False, False, ""
        if not d.running:
            return (f"{d.problem}\n{STEPS}" if d.problem else "Starting."), False, False, ""
        if d.bot.state != "on":
            return d.bot.state if d.bot.state != "starting" else "Connecting to Telegram.", False, s["locked"], ""
        if not s["user_id"]:
            if d.bot.stranger:
                n, name = d.bot.stranger
                return f"{name} wrote to the bot (Telegram ID {n}). If that is you, confirm it: from then on nobody else is answered.", True, False, ""
            return "The bot is ready. Open it in Telegram on your phone and send it any message.", False, False, ""
        lines = ["Locked from the phone. Nothing runs until you unlock it here." if s["locked"] else "Ready. Only your own Telegram account is answered."]
        if d.awake.problem and s["awake"]:
            lines.append(d.awake.problem)
        if d.siri is not None:
            lines.append({"on": f"Siri: http://{d.siri.address}:{d.siri.port}/order"}.get(d.siri.state, f"Siri: {d.siri.state}."))
        last = "\n".join(f"#{o.id}  {WORDS.get(o.status, o.status)}  {o.text[:70]}" for o in d.queue.recent(6))
        return "\n".join(lines), False, s["locked"], last

    def refresh(self) -> None:
        d = self._desk()
        if d is not None:
            d.on_change = bus().changed.emit
        now = self._words()
        if now == self._shown:
            return
        self._shown = now
        text, stranger, locked, last = now
        self._token.setVisible(WINDOWS and d is not None and not d.running and bool(d.problem) and self._settings.load()["on"])
        self._line.setText(for_this_machine(text)); self._me.setVisible(stranger); self._open.setVisible(locked)
        self._act.setVisible(stranger or locked)
        self._list.setText(last); self._list.setVisible(bool(last))
