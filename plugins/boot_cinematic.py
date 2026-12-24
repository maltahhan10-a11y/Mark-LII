"""Boot cinematic: a JARVIS power-up over the whole screen when it starts, and
a power-down when you shut it down -- HUD rings drawing in round the orb, a
systems check typing itself out, a shockwave, and a synthesised score.

On a Mac the start-up half runs in its own process, started by main.py before
anything else (core/boot.py, core/boot_screen.py): it is on screen at once,
stays smooth whatever JARVIS is loading, and lights each line when that part
is really up. This plugin then only brings the reactor together as it lands.
The version painted here is the fallback, and the power-down.

Click-through and short (3.6 s up, 1.6 s down); nothing runs once it's done.
Settings: config/plugins/boot_cinematic/settings.json  {"sound": true, "startup": true}
"""
import json
import math
import sys
import threading
import time

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QApplication, QWidget

PLUGIN = {
    "name": "boot_cinematic",
    "description": "A full-screen JARVIS startup sequence with sound, and a power-down when JARVIS shuts down.",
}
BOOT_S, DOWN_S, SR = 3.6, 1.6, 44100


def _accent() -> QColor:
    try:
        from ui import C
        return QColor(C.PRI)
    except Exception:
        return QColor("#00d4ff")


def _font(size, display=False, mono=False):
    from hub_fonts import F
    return F(size, display=display, mono=mono)


# ── the score: synthesised, so there are no files to ship ─────────────────
def _env(n, a, d):
    t = np.arange(n) / SR
    return np.minimum(1, t / max(a, 1e-3)) * np.exp(-np.maximum(0, t - a) / max(d, 1e-3))


def boot_sound() -> np.ndarray:
    n = int(SR * BOOT_S)
    t = np.arange(n) / SR
    out = np.zeros(n, dtype=np.float32)
    k = t < 2.6                                                   # the charge: a rising, detuned sweep
    f = 70 * np.power(600 / 70, np.clip(t / 2.6, 0, 1) ** 1.6)
    ph = 2 * np.pi * np.cumsum(f) / SR
    out += (k * (0.18 * np.sin(ph) + 0.08 * np.sin(ph * 2.01) + 0.05 * np.sin(ph * 2.99)) * np.clip(t / 2.6, 0, 1)).astype(np.float32)
    rng = np.random.default_rng(7)
    noise = np.convolve(rng.standard_normal(n), np.ones(40) / 40, "same")
    out += (0.10 * noise * np.clip(t / 2.6, 0, 1) ** 2 * k).astype(np.float32)
    for at, fr in ((0.55, 1320), (0.9, 1480), (1.25, 1320), (1.6, 1760), (1.95, 1480)):   # system-check blips
        i, m = int(at * SR), int(0.08 * SR)
        out[i:i + m] += (0.07 * np.sin(2 * np.pi * fr * t[:m]) * _env(m, .004, .025)).astype(np.float32)
    i = int(2.62 * SR)                                            # ALL SYSTEMS ONLINE: a chord + a sub boom
    m = n - i
    chord = sum(np.sin(2 * np.pi * fr * t[:m]) for fr in (220, 277.2, 329.6, 440, 554.4))
    out[i:] += (0.09 * chord * _env(m, .02, .55)).astype(np.float32)
    out[i:] += (0.35 * np.sin(2 * np.pi * (48 - 20 * t[:m]) * t[:m]) * _env(m, .005, .35)).astype(np.float32)
    return np.clip(out * 0.8, -1, 1)


def down_sound() -> np.ndarray:
    n = int(SR * DOWN_S)
    t = np.arange(n) / SR
    f = 520 * np.power(45 / 520, np.clip(t / 1.3, 0, 1))
    ph = 2 * np.pi * np.cumsum(f) / SR
    tone = (0.2 * np.sin(ph) + 0.07 * np.sin(ph * 2)) * np.exp(-t * 1.6)
    click = np.zeros(n); i = int(1.35 * SR); click[i:i + 300] = 0.3 * np.exp(-np.arange(300) / 40)
    return np.clip((tone + click) * 0.8, -1, 1).astype(np.float32)


def _play(make):
    def go():                                            # synthesising it takes ~50-200 ms: not on the GUI thread
        try:
            import sounddevice as sd
            sd.play(make(), SR, blocking=False)
        except Exception as exc:
            print(f"[boot_cinematic] no sound: {exc}")
    threading.Thread(target=go, daemon=True).start()


# ── the picture ────────────────────────────────────────────────────────────
class Cinematic(QWidget):
    def __init__(self, mode: str, lines: list[str], centre: QPointF | None = None):
        super().__init__(None)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.NoDropShadowWindowHint)
        for a in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                  Qt.WidgetAttribute.WA_ShowWithoutActivating, Qt.WidgetAttribute.WA_DeleteOnClose):
            self.setAttribute(a)
        scr = QApplication.primaryScreen()
        self.setGeometry(scr.geometry())
        self.mode, self.lines, self.col = mode, lines, _accent()
        self.dur = BOOT_S if mode == "boot" else DOWN_S
        self.c = centre if centre is not None else QPointF(self.width() / 2, self.height() / 2)
        self.t0 = time.monotonic()
        self._tmr = QTimer(self, timeout=self._tick)
        self._tmr.start(16)

    def at(self, t: float) -> None:
        """Freeze at t seconds (tests / previews)."""
        self._tmr.stop()
        self.t0 = time.monotonic() - t

    def _tick(self):
        if time.monotonic() - self.t0 > self.dur:
            self._tmr.stop(); self.close(); return
        self.update()

    def _c(self, a):
        c = QColor(self.col); c.setAlphaF(max(0.0, min(1.0, a))); return c

    def paintEvent(self, _):
        t = time.monotonic() - self.t0
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        (self._boot if self.mode == "boot" else self._down)(p, t)
        p.end()

    def _rings(self, p, t, grow, alpha):
        c = self.c
        for i, (r, w, speed, dash) in enumerate(((90, 2, .6, False), (150, 1.2, -.35, True), (230, 3, .22, False),
                                                 (330, 1, -.15, True), (460, 1.4, .1, False))):
            k = max(0.0, min(1.0, (grow - i * .12) / .5))
            if k <= 0:
                continue
            k = 1 - (1 - k) ** 3
            rr = r * (0.6 + 0.4 * k)
            rect = QRectF(c.x() - rr, c.y() - rr, 2 * rr, 2 * rr)
            start = int((t * speed * 360 + i * 70) * 16) % (360 * 16)
            span = int(360 * 16 * k * (0.86 if i % 2 else 0.7))
            for width, a in ((w * 6, .08), (w, .9)):                   # glow, then the line
                pen = QPen(self._c(alpha * a), width); pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                if dash and width == w:
                    pen.setDashPattern([2, 6])
                p.setPen(pen); p.drawArc(rect, start, span)
            if i in (0, 2, 4):                                          # ticks
                p.setPen(QPen(self._c(alpha * .55), 1))
                n = 36 if i < 4 else 72
                for j in range(int(n * k)):
                    a = math.radians(j * 360 / n + t * speed * 40)
                    p.drawLine(QPointF(c.x() + math.cos(a) * (rr + 6), c.y() + math.sin(a) * (rr + 6)),
                               QPointF(c.x() + math.cos(a) * (rr + (14 if j % 6 == 0 else 9)), c.y() + math.sin(a) * (rr + (14 if j % 6 == 0 else 9))))

    def _boot(self, p, t):
        W, H, c = self.width(), self.height(), self.c
        fade = min(1.0, t / .35) * (1 - max(0.0, (t - 3.15) / .45))
        p.fillRect(self.rect(), QColor(0, 4, 8, int(150 * fade)))
        g = QRadialGradient(c, max(W, H) * .6)                         # light pooling round the orb
        g.setColorAt(0, self._c(.16 * fade)); g.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), g)
        self._rings(p, t, (t - .15) / 1.2, fade)
        # the scan line sweeping down the screen
        y = (t / 2.4) * H
        if y < H:
            p.fillRect(QRectF(0, y - 1, W, 2), self._c(.35 * fade))
            p.fillRect(QRectF(0, y - 40, W, 40), self._c(.04 * fade))
        # systems check, typed
        x0, y0 = c.x() - 520, c.y() - 110
        if x0 < 40:
            x0 = 40
        p.setFont(_font(10, mono=True))
        for i, line in enumerate(self.lines):
            start = .45 + i * .3
            if t < start:
                break
            shown = line[: int((t - start) * 70)]
            ok = t > start + .35 and "...." in line
            p.setPen(self._c(.85 * fade) if not ok else QColor(120, 255, 190, int(230 * fade)))
            p.drawText(QPointF(x0, y0 + i * 22), shown + ("  OK" if ok else ""))
        p.setFont(_font(9, mono=True)); p.setPen(self._c(.6 * fade))
        p.drawText(QPointF(x0, y0 - 34), "J.A.R.V.I.S  ·  MARK LII  ·  BOOT SEQUENCE")
        # ALL SYSTEMS ONLINE + the shockwave
        if t > 2.55:
            k = min(1.0, (t - 2.55) / .4)
            p.setFont(_font(26, display=True))
            text = "ALL SYSTEMS ONLINE"
            spacing = 14 + 30 * (1 - k)
            fm = p.fontMetrics()
            total = sum(fm.horizontalAdvance(ch) for ch in text) + spacing * (len(text) - 1)
            x = c.x() - total / 2
            for ch in text:
                for blur, a in ((6, .18), (0, 1.0)):
                    p.setPen(self._c(a * k * fade) if blur else QColor(235, 252, 255, int(255 * k * fade)))
                    p.drawText(QPointF(x, c.y() + 230 + blur * 0), ch)
                x += fm.horizontalAdvance(ch) + spacing
            s = (t - 2.6) / .8
            if 0 < s < 1:
                rr = 60 + s * max(W, H) * .8
                p.setPen(QPen(self._c((1 - s) * .9), 3 + 10 * (1 - s))); p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, rr, rr)
                p.fillRect(self.rect(), QColor(255, 255, 255, int(40 * (1 - s) ** 3)))

    def _down(self, p, t):
        W, c = self.width(), self.c
        k = min(1.0, t / 1.1)
        p.fillRect(self.rect(), QColor(0, 3, 6, int(170 * min(1.0, t / .3))))
        self._rings(p, t, 1.2 * (1 - k), 1 - k * .5)
        p.setFont(_font(22, display=True)); p.setPen(self._c(1 - k))
        p.drawText(QRectF(0, c.y() + 200, W, 40), Qt.AlignmentFlag.AlignHCenter, "POWERING DOWN")
        if t > 1.05:                                                     # the CRT-off: a line, then a dot
            s = min(1.0, (t - 1.05) / .4)
            w = W * (1 - s) ** 2 + 4
            p.fillRect(QRectF(c.x() - w / 2, c.y() - 1.5, w, 3), QColor(230, 250, 255, int(255 * (1 - s * .6))))
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, int(255 * (1 - s))))
            p.drawEllipse(c, 5 * (1 - s) + 1, 5 * (1 - s) + 1)


# ── hooks ─────────────────────────────────────────────────────────────────
def _settings(ctx) -> dict:
    try:
        return {"sound": True, "startup": True, **json.loads((ctx.data_dir / "settings.json").read_text())}
    except (OSError, ValueError):
        return {"sound": True, "startup": True}


def _centre(ctx):
    try:
        orb = ctx.win.orb
        if orb.isVisible():
            g = orb.frameGeometry()
            scr = QApplication.primaryScreen().geometry()
            return QPointF(g.center().x() - scr.x(), g.center().y() - scr.y())
    except Exception:
        pass
    return None


def _lines(ctx) -> list[str]:
    try:
        from core import plugin_host
        n = len(plugin_host.HOST._recs) if plugin_host.HOST else 0
    except Exception:
        n = 0
    return ["› INTERFACE .............. READY", f"› PLUGINS ................ {n} LOADED"]      # only what is true by now


def play(ctx, mode: str) -> float:
    s = _settings(ctx)
    w = Cinematic(mode, _lines(ctx), _centre(ctx))
    w.show()
    ctx.state["w"] = w
    if s.get("sound", True):
        _play(boot_sound if mode == "boot" else down_sound)
    if mode == "boot":                                   # the reactor assembles as the score lands
        QTimer.singleShot(int(2.45 * 1000), lambda: _assemble(ctx, "ONLINE"))
    return w.dur


def _assemble(ctx, text):
    try:
        ctx.win.orb.assemble(text)
        if hasattr(ctx.win.hud, "assemble"):
            ctx.win.hud.assemble(text)
    except Exception:
        pass


def start(ctx):
    if _settings(ctx).get("startup", True) and not ctx.state.get("played") and "--background" not in sys.argv:
        ctx.state["played"] = True
        from core import boot
        if boot.launched():
            boot.on_landed(lambda: ctx.gui(lambda: _assemble(ctx, "ONLINE")))
        else:
            QTimer.singleShot(700, lambda: play(ctx, "boot"))


def on_shutdown(ctx) -> float:
    return play(ctx, "down")
