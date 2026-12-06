"""Live interpreter: JARVIS becomes a two-way interpreter (Arabic ⇄ English by
default, any pair you name) and live subtitles run along the bottom of the
screen -- what was said, and its translation, as it's spoken.

Voice: "Jarvis, interpret between me and him in English and Arabic",
"translate everything to French", "stop interpreting".
"""
import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QTextOption
from PyQt6.QtWidgets import QApplication, QWidget

PLUGIN = {
    "name": "interpreter",
    "description": (
        "Live two-way INTERPRETER mode with on-screen subtitles: JARVIS repeats everything it hears translated into "
        "the other language (default English <-> Arabic). action='start' (languages a, b) when the user asks you to "
        "interpret / translate a conversation live / be an interpreter; action='stop' for 'stop interpreting'. "
        "NOT for translating one sentence or a document -- just answer those directly."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "start | stop"},
        "a": {"type": "STRING", "description": "first language (default English)"},
        "b": {"type": "STRING", "description": "second language (default Arabic)"},
    }},
}
_CTX = None


def instruction(a: str, b: str) -> str:
    return (f"INTERPRETER MODE IS NOW ON ({a} ⇄ {b}). From now until the user says 'stop interpreting': for every "
            f"utterance you hear, say ONLY its faithful translation -- {a} into {b}, {b} into {a}; anything else into {a}. "
            "Keep the speaker's tone, first person and meaning; no commentary, no answering the content, no 'they said'. "
            "If you didn't catch it, say so briefly in the language it was spoken in. Begin by saying, in both languages, "
            "that you're ready to interpret.")


class Subtitles(QWidget):
    """Two lines at the bottom of the screen: the original (dim), the translation."""

    def __init__(self, a: str, b: str):
        super().__init__(None)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.NoDropShadowWindowHint)
        for at in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                   Qt.WidgetAttribute.WA_ShowWithoutActivating):
            self.setAttribute(at)
        g = QApplication.primaryScreen().availableGeometry()
        w = min(1100, int(g.width() * .7))
        self.setGeometry(g.x() + (g.width() - w) // 2, g.bottom() - 190, w, 150)
        self.pair = f"{a.upper()} ⇄ {b.upper()}"
        self.src, self.dst, self.last, self.last_who, self.alpha = "", "", 0.0, "", 0.0
        self._t = QTimer(self, timeout=self._tick)
        self._t.start(33)

    def heard(self, who: str, text: str) -> None:
        if who == "user" and self.last_who == "jarvis":
            self.src = self.dst = ""                                    # a new exchange
        if who == "user":
            self.src = (self.src + " " + text).strip()[-220:]
        else:
            self.dst = (self.dst + " " + text).strip()[-260:]
        self.last_who, self.last = who, time.monotonic()

    def _tick(self):
        want = 1.0 if (self.src or self.dst) and time.monotonic() - self.last < 7 else 0.25
        self.alpha += (want - self.alpha) * .15
        self.update()

    def paintEvent(self, _):
        from hub_fonts import F
        try:
            from ui import C
            acc = QColor(C.PRI)
        except Exception:
            acc = QColor("#00d4ff")
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self.alpha)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        path = QPainterPath(); path.addRoundedRect(r, 18, 18)
        p.fillPath(path, QColor(4, 12, 20, 215))
        p.setPen(QColor(acc.red(), acc.green(), acc.blue(), 140)); p.drawPath(path)
        p.setFont(F(8, mono=True)); p.setPen(acc)
        p.drawText(r.adjusted(18, 10, -18, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, "◉ LIVE INTERPRETER · " + self.pair)
        opt = QTextOption(Qt.AlignmentFlag.AlignHCenter); opt.setWrapMode(QTextOption.WrapMode.WordWrap)
        p.setFont(F(13)); p.setPen(QColor(200, 220, 235, 170))
        p.drawText(r.adjusted(24, 30, -24, -62), self.src[-140:] or "Listening…", opt)
        p.setFont(F(17)); p.setPen(QColor("#ffffff"))
        p.drawText(r.adjusted(24, 70, -24, -8), self.dst[-160:], opt)
        p.end()


def start(ctx):
    global _CTX
    _CTX = ctx


def stop(ctx):
    w = ctx.state.pop("subs", None)
    if w is not None:
        w.close()


def on_event(ctx, kind, *args):
    w = ctx.state.get("subs")
    if kind == "transcript" and w is not None and len(args) >= 2:
        w.heard(str(args[0]), str(args[1]))


def run(parameters, player=None):
    ctx = _CTX
    if ctx is None:
        return "The interpreter plugin isn't running."
    p = parameters or {}
    action = str(p.get("action") or "start").lower()
    if action == "stop":
        ctx.gui(lambda: stop(ctx))
        return "Interpreter mode is OFF. Go back to answering normally and say so in one short line."
    a, b = str(p.get("a") or "English").strip().title(), str(p.get("b") or "Arabic").strip().title()

    def show():
        stop(ctx)
        ctx.state["subs"] = w = Subtitles(a, b)
        w.show()
    ctx.gui(show)
    return instruction(a, b)
