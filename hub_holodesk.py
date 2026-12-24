"""HOLO DESK: the camera view turned into a holographic workspace.

You see yourself as a hologram -- the camera feed in the accent colour with
scanlines, a perspective light-grid desk and a vignette -- with your hands
traced in light and every face boxed and identified from JARVIS's people
memory (enrolled faces only; anyone else is "unidentified", never guessed).

Displays (clock, system, planner, tasks, today, people) are summoned and
handled with your hands:

    open palm, held still     the display wheel opens over your palm
    pinch on a wheel item     that display materialises
    pinch on a display        grab it; move your hand to move it
    drop it on the ✕ zone     it collapses away
    throw it                  let go mid-swipe and it flies off the desk and collapses
    two hands pinch it        pull apart / together to resize
    clap                      wheel at the centre      swipe right  next display
    palm push                 clear the desk           swipe left   close the last one

Cost: frames arrive downscaled from the camera thread at <= 24 fps and only
while the desk is on screen; faces are detected ~4x a second and recognised
~every 1.5 s on their own thread; static layers (grid, scanlines, vignette)
are baked once per size; one 30 fps timer drives every animation.
"""
from __future__ import annotations

import math
import time
from collections import deque

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

from core.face_track import FaceWorker
from hub_holo_paint import DISPLAYS, PALM_HOLD_S, PANEL_H, PANEL_W, PINCH_OFF, PINCH_ON, HoloPaint, _C, _qc

FLICK_WINDOW_S = 0.16        # the last stretch of a drag that says how fast it was thrown
FLICK_W_PER_S = 1.6          # desk widths per second; a plain drag stays well under 1
FLICK_MIN_FRAC = 0.05        # and it must have gone somewhere: at least this much of the desk width


def release_velocity(hist, now: float, width: float) -> tuple[float, float] | None:
    """(vx, vy) in desk widths per second from the last (t, x, y) samples of a drag, when it was fast enough
    to be a throw; None for a normal let-go. Reads only pinched frames, so the finger jumping to the
    fingertip as the pinch opens does not count as speed."""
    pts = [h for h in hist if now - h[0] <= FLICK_WINDOW_S + 0.05]
    if len(pts) < 3:
        return None
    t0, x0, y0 = pts[0]
    t1, x1, y1 = pts[-1]
    dt = t1 - t0
    if dt < 0.04 or math.hypot(x1 - x0, y1 - y0) < FLICK_MIN_FRAC * width:
        return None
    vx, vy = (x1 - x0) / dt / width, (y1 - y0) / dt / width
    return (vx, vy) if math.hypot(vx, vy) >= FLICK_W_PER_S else None

class Panel:
    def __init__(self, kind: str, title: str, x: float, y: float, size: tuple | None = None):
        self.kind, self.title = kind, title
        self.w, self.h = size or (PANEL_W, PANEL_H)
        self.x, self.y = x, y               # centre, as a fraction of the desk
        self.scale = 1.0
        self.born = time.monotonic()
        self.closing = -1.0                 # >=0: collapsing away
        self.fling: tuple[float, float] | None = None   # desk widths per second while a thrown panel flies off
        self.grab: dict | None = None
        self.used = time.monotonic()

    def rect(self, W: float, H: float) -> QRectF:
        w, h = self.w * self.scale, self.h * self.scale
        return QRectF(self.x * W - w / 2, self.y * H - h / 2, w, h)


class HoloDeskView(HoloPaint, QWidget):
    _frame_sig = pyqtSignal(object, list)
    _faces_sig = pyqtSignal(list)

    def __init__(self, providers: dict | None = None, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(320, 240)
        self.providers = providers or {}
        self.displays = list(DISPLAYS)
        self.clear = True                         # natural-colour camera; False = the tinted hologram look             # + plugin displays (core/plugin_host)
        self._painters: dict = {}
        self._sizes: dict = {}
        self._chrome: dict = {}                    # (w, h, colour) -> the panel's static layer
        self._engine = None
        self._px: QPixmap | None = None
        self._img_size = (16, 9)
        self._hands: list[list] = []
        self._hand_state: list[dict] = []
        self._faces: list[dict] = []
        self._faces_at = 0.0
        self.panels: list[Panel] = []
        self.wheel: dict | None = None
        self._static: QPixmap | None = None
        self._fps = deque(maxlen=20)
        self._t0 = time.monotonic()
        self._frame_sig.connect(self._on_frame)
        self._faces_sig.connect(self._on_faces)
        self._faceworker = FaceWorker(lambda f: self._faces_sig.emit(f))
        self._tint = None
        self._set_tint()
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._step)
        self.setMouseTracking(True)

    # ── wiring (same surface as the old CameraView) ─────────────────────────
    @property
    def active(self) -> bool:
        return self.isVisible() and self._engine is not None

    def set_engine(self, engine) -> None:
        self._engine = engine
        if self.isVisible():
            self._arm()

    def _arm(self) -> None:
        if self._engine is None or not hasattr(self._engine, "set_frame_sink"):
            return

        def sink(frame, lm):
            try:
                import cv2
                import numpy as np
                h, w = frame.shape[:2]
                small = cv2.resize(frame, (640, int(640 * h / w))) if w > 640 else frame
                self._faceworker.feed(small)
                if self.clear:                                         # you, as you are: full colour, sharp
                    big = cv2.resize(frame, (1280, int(1280 * h / w))) if w > 1280 else frame
                    out = cv2.cvtColor(big, cv2.COLOR_BGR2RGB)
                else:
                    # The hologram look: monochrome, tinted to the accent here on
                    # the camera thread (~0.5 ms) so the GUI draws one pixmap.
                    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
                    out = np.clip(gray[..., None] * self._tint[None, None, :] + 8, 0, 255).astype(np.uint8)
                self._frame_sig.emit(np.ascontiguousarray(out), list(lm))
            except Exception:
                pass
        self._engine.set_frame_sink(sink, fps=24.0)
        self._faceworker.start()

    def showEvent(self, e):
        super().showEvent(e)
        self._arm()
        self._tick.start(33)

    def hideEvent(self, e):
        super().hideEvent(e)
        self._tick.stop()
        self._faceworker.stop()
        if self._engine is not None and hasattr(self._engine, "set_frame_sink"):
            self._engine.set_frame_sink(None)

    def _set_tint(self) -> None:
        import numpy as np
        c = QColor(_C().PRI)
        self._tint = np.array([c.red(), c.green(), c.blue()], dtype=np.float32) / 255.0 * 1.15

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._static = None

    # ── input ────────────────────────────────────────────────────────────────
    def _on_frame(self, frame, landmarks) -> None:
        h, w = frame.shape[:2]
        self._img_size = (w, h)
        if frame.ndim == 2:
            img = QImage(frame.data, w, h, w, QImage.Format.Format_Grayscale8).copy()
        else:
            img = QImage(frame.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        self._px = QPixmap.fromImage(img)
        self._hands = landmarks
        self._fps.append(time.monotonic())
        self._interpret()

    def _on_faces(self, faces: list) -> None:
        self._faces, self._faces_at = faces, time.monotonic()

    def _cover(self) -> QRectF:
        iw, ih = self._img_size
        W, H = self.width(), self.height()
        s = max(W / iw, H / ih)
        return QRectF((W - iw * s) / 2, (H - ih * s) / 2, iw * s, ih * s)

    def _to_px(self, nx: float, ny: float) -> QPointF:
        r = self._cover()
        return QPointF(r.x() + nx * r.width(), r.y() + ny * r.height())

    def _interpret(self) -> None:
        """Hands -> cursors, pinches, palms; then grabs, wheel picks, resizes."""
        now = time.monotonic()
        W, H = max(1, self.width()), max(1, self.height())
        states = []
        for i, hand in enumerate(self._hands[:2]):
            if len(hand) < 21:
                continue
            prev = self._hand_state[i] if i < len(self._hand_state) else {}
            size = math.dist(hand[0][:2], hand[9][:2]) or 1e-3
            gap = math.dist(hand[4][:2], hand[8][:2]) / size
            pinch = gap < (PINCH_OFF if prev.get("pinch") else PINCH_ON)
            tip = self._to_px(*((hand[4][0] + hand[8][0]) / 2, (hand[4][1] + hand[8][1]) / 2)) if pinch else self._to_px(*hand[8][:2])
            sx = prev.get("x", tip.x()) + (tip.x() - prev.get("x", tip.x())) * 0.55      # light smoothing
            sy = prev.get("y", tip.y()) + (tip.y() - prev.get("y", tip.y())) * 0.55
            ext = all(math.dist(hand[t][:2], hand[0][:2]) > 1.15 * math.dist(hand[t - 2][:2], hand[0][:2]) for t in (8, 12, 16, 20))
            palm = self._to_px(*hand[9][:2])
            st = {"x": sx, "y": sy, "pinch": pinch, "open": ext and not pinch, "palm": (palm.x(), palm.y()),
                  "open_since": prev.get("open_since", now) if (ext and not pinch) else None,
                  "trail": (prev.get("trail") or deque(maxlen=14)), "pinch_t": prev.get("pinch_t", now) if pinch else None}
            st["trail"].append((sx, sy))
            st["started"] = pinch and not prev.get("pinch")
            st["ended"] = prev.get("pinch") and not pinch
            states.append(st)
        self._hand_state = states

        # the wheel: an open palm held still opens it over the palm
        for st in states:
            if st["open"] and st["open_since"] and now - st["open_since"] > PALM_HOLD_S and self.wheel is None:
                self.open_wheel(st["palm"][0] / W, st["palm"][1] / H)
        if self.wheel is not None:
            hover = None
            for st in states:
                for k, (cx, cy) in enumerate(self._wheel_items()):
                    if math.hypot(st["x"] - cx, st["y"] - cy) < 40:
                        hover = k
                        if st["started"]:
                            self.spawn(self.displays[k][0], cx / W, cy / H)
                            self.wheel = None
                            return
            if self.wheel is not None:
                self.wheel["hover"] = hover
                if hover is not None:
                    self.wheel["seen"] = now
                if now - self.wheel["seen"] > 4.0:
                    self.wheel = None

        # grabs and two-handed resize
        for i, st in enumerate(states):
            if st["started"]:
                for pnl in reversed(self.panels):
                    if pnl.closing < 0 and pnl.rect(W, H).adjusted(-14, -14, 14, 14).contains(QPointF(st["x"], st["y"])):
                        if pnl.grab and pnl.grab.get("hand") != i:              # second hand: resize
                            o = self._hand_state[pnl.grab["hand"]] if pnl.grab["hand"] < len(states) else st
                            pnl.grab.update(two=i, d0=math.hypot(st["x"] - o["x"], st["y"] - o["y"]) or 1, s0=pnl.scale)
                        else:
                            pnl.grab = {"hand": i, "dx": pnl.x * W - st["x"], "dy": pnl.y * H - st["y"]}
                        pnl.used = now
                        self.panels.remove(pnl); self.panels.append(pnl)      # to the front
                        break
        for pnl in self.panels:
            g = pnl.grab
            if not g or pnl.closing >= 0:
                continue
            a = states[g["hand"]] if g["hand"] < len(states) else None
            if a is None or not a["pinch"]:
                if a is not None and a.get("ended"):
                    if self._in_trash(a["x"], a["y"]):
                        pnl.closing = 0.0
                    elif g.get("two") is None and (v := release_velocity(g.get("hist", ()), now, W)) is not None:
                        pnl.closing, pnl.fling = 0.0, v                      # thrown: it keeps going while it collapses
                pnl.grab = None
                continue
            if g.get("two") is not None and g["two"] < len(states) and states[g["two"]]["pinch"]:
                b = states[g["two"]]
                pnl.scale = max(0.55, min(2.4, g["s0"] * math.hypot(a["x"] - b["x"], a["y"] - b["y"]) / g["d0"]))
            else:
                g.pop("two", None)
                pnl.x = min(0.98, max(0.02, (a["x"] + g["dx"]) / W))
                pnl.y = min(0.96, max(0.04, (a["y"] + g["dy"]) / H))
                g.setdefault("hist", deque(maxlen=8)).append((now, a["x"], a["y"]))

    def _in_trash(self, x: float, y: float) -> bool:
        return math.hypot(x - self.width() / 2, y - (self.height() - 82)) < 60

    # ── what the engine's own gestures do here ───────────────────────────────
    def on_gesture(self, name: str, detail: str = "") -> bool:
        """Desk meanings for the global gestures. True = handled here."""
        if name == "summon":
            self.open_wheel(0.5, 0.45) if self.wheel is None else setattr(self, "wheel", None)
        elif name == "dismiss":
            live = [p for p in self.panels if p.closing < 0]
            if detail == "left" and live:
                max(live, key=lambda p: p.used).closing = 0.0
            elif detail == "right":
                shown = {p.kind for p in live}
                nxt = next((k for k, _t in self.displays if k not in shown), None)
                if nxt:
                    self.spawn(nxt, 0.3 + 0.12 * (len(live) % 4), 0.32 + 0.1 * (len(live) % 3))
        elif name == "halt":
            for p in self.panels:
                p.closing = max(p.closing, 0.0)
        elif name == "wake":
            pass                                          # a pinch tap: the desk reads pinches itself
        else:
            return False
        return True

    def resize_focused(self, ratio: float) -> None:
        live = [p for p in self.panels if p.closing < 0]
        if live:
            p = max(live, key=lambda q: q.used)
            p.scale = max(0.55, min(2.4, p.scale * ratio))

    def open_wheel(self, x: float, y: float) -> None:
        self.wheel = {"x": x, "y": y, "born": time.monotonic(), "seen": time.monotonic(), "hover": None}

    def _wheel_items(self) -> list[tuple[float, float]]:
        w = self.wheel
        if not w:
            return []
        e = min(1.0, (time.monotonic() - w["born"]) / 0.35)
        e = 1 - (1 - e) ** 3
        n = len(self.displays)
        cx, cy = w["x"] * self.width(), w["y"] * self.height()
        rings = [n] if n <= 10 else [8, n - 8]             # past ten displays: an inner and an outer ring
        out = []
        for j, m in enumerate(rings):
            R = (108 if j == 0 else 196) * e
            off = 0 if j == 0 else math.pi / m
            out += [(cx + R * math.cos(-math.pi / 2 + off + k * 2 * math.pi / m), cy + R * math.sin(-math.pi / 2 + off + k * 2 * math.pi / m))
                    for k in range(m)]
        return out

    def add_display(self, kind: str, title: str, paint, size: tuple | None = None) -> None:
        """A plugin display: paint(p, rect, colour, now) draws its body; size=(w, h) px."""
        self._painters[kind] = paint
        if size:
            self._sizes[kind] = (int(size[0]), int(size[1]))
        if kind not in dict(self.displays):
            self.displays.append((kind, title))

    def remove_display(self, kind: str) -> None:
        self._painters.pop(kind, None)
        self.displays = [d for d in self.displays if d[0] != kind]
        for pnl in self.panels:
            if pnl.kind == kind and pnl.closing < 0:
                pnl.closing = 0.0

    def spawn(self, kind: str, x: float, y: float) -> None:
        for p in self.panels:
            if p.kind == kind and p.closing < 0:
                p.x, p.y, p.used, p.born = x, y, time.monotonic(), time.monotonic() - 0.2
                return
        title = dict(self.displays).get(kind, kind.upper())
        self.panels.append(Panel(kind, title, min(0.85, max(0.15, x)), min(0.8, max(0.2, y)), self._sizes.get(kind)))

    # ── animation clock ──────────────────────────────────────────────────────
    def _step(self) -> None:
        for p in list(self.panels):
            if p.closing >= 0:
                if p.fling:
                    p.x += p.fling[0] * 0.033 * (1 - p.closing * .6)         # leaves the way it was thrown, slowing as it shrinks
                    p.y += p.fling[1] * 0.033 * (1 - p.closing * .6) * self.width() / max(1, self.height())
                p.closing += 0.033 / 0.32
                if p.closing >= 1:
                    self.panels.remove(p)
        if self._px is None and not self.panels and self.wheel is None:
            self._still = getattr(self, "_still", 0) + 1            # nothing on the desk moves: once a second is plenty
            if self._still % 30:
                return
        self.update()

    def unload(self) -> None:
        """The panel closed: let the picture and the cached glass go. What was on the desk stays."""
        self._px = self._static = None
        self._chrome.clear(); self._hands = []; self._faces = []; self._fps.clear()

    # ── paint ────────────────────────────────────────────────────────────────
    def paintEvent(self, _):
        C = _C()
        col = QColor(C.FILL)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        now = time.monotonic()
        t = now - self._t0
        p.fillRect(self.rect(), QColor(C.BG if self._px is None else "#000000"))
        # the hologram of you: monochrome feed, multiplied with the accent, flickering a hair
        if self._px is not None:
            r = self._cover()
            if not self.clear:
                p.setOpacity(0.66 + 0.03 * math.sin(t * 23))            # the hologram look flickers a hair
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(r.toRect(), self._px)
            p.setOpacity(1.0)
        if int(t * 2) % 4 == 0:
            self._set_tint()                                            # follow the accent if it changes
        if self._static is None or self._static.size() != self.size():
            self._static = self._bake()
        if self._px is not None:
            p.drawPixmap(0, 0, self._static)
        if not self.clear and self._px is not None:
            sy = (t * 0.18 % 1.0) * H                                   # a slow scan sweep
            band = QLinearGradient(0, sy - 40, 0, sy + 4)
            band.setColorAt(0, _qc(col.name(), 0)); band.setColorAt(1, _qc(col.name(), 40))
            p.fillRect(QRectF(0, sy - 40, W, 44), band)

        self._paint_faces(p, col, now)
        self._paint_panels(p, col, now)
        self._paint_hands(p, col)                                       # your hands in front of what they hold
        if any(pn.grab for pn in self.panels):
            self._paint_trash(p, now)
        if self.wheel is not None:
            self._paint_wheel(p, col, now)
        self._paint_chrome(p, col, C)
        p.end()
