"""The floating layer: an always-on-top orb, and an edge glow for listening.

MARK LII normally runs with no window at all. What stays on screen is
`FloatingOrb` -- a small frameless, translucent, always-on-top widget that can
be dragged or thrown with the mouse or a bare-hand pinch, and that opens the full
hub only when asked. Everything else (voice, tools, integrations, the remote
dashboard) runs whether or not the hub window exists, because the backend only
ever talks to the `JarvisUI` facade.

`ScreenGlow` is the second half: a click-through light around the edges of the
display while the assistant is listening, in the manner of the Apple
Intelligence indicator.

The orb is the 3D reactor (reactor_view), or presence.paint() until that has
loaded, with a status line and four buttons under it.
"3D reactor" in Settings puts the WebGL reactor in its place.
"""
from __future__ import annotations

import json

import math
import presence
import orb_motion
import reactor_view
from reactor_view import RADIUS
import theme
from hub_fonts import F as _F
import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor, QConicalGradient, QCursor, QFont, QImage, QLinearGradient,
    QPainter, QPen,
)
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

ORB_SIZE = 168          # the orb box; the orb itself is inset for glow room
ORB_FOOT = 50           # status line / action strip below the orb
PANEL_W = 270           # the expanded side panel
AGENTS_W = 300          # the agent launcher
AGENT_ROW = 64          # one agent sub-panel
AGENT_PAD = 12
GLOW_BAND = 64.0        # thickness of the light at the screen edge, in px
GLOW_MS = 40            # 25 a second: a soft light needs no more, and it covers the whole screen
GLOW_LAYERS = 5         # independent depth bands — each sweeps at a different rate

# The orb is painted at ORB_SIZE and then scaled, so every dimension in this
# file stays a design coordinate and only two places know about the zoom: the
# transform in paintEvent and the inverse in _zone_at.
ORB_SCALE_MIN = 0.55
ORB_SCALE_MAX = 2.60
OPEN_TRAVEL = 0.60      # pulled this much past its largest, the reactor is fully apart

# Fallback accent for the glow when the configured colour is not valid.
_AURORA_BASE = "#3b7cf5"


_parts_live: dict = {}


def reactor_colors() -> dict:
    """The reactor's part colours as last set (config, or the customise
    panel's live preview)."""
    if _parts_live:
        return dict(_parts_live)
    try:
        from memory.config_manager import get_reactor_colors
        return get_reactor_colors()
    except Exception:
        return {}


def set_reactor_colors_live(parts: dict) -> None:
    _parts_live.clear()
    _parts_live.update(parts or {})


def _C():
    """The live palette. Imported lazily so ui.py can import this module."""
    from ui import C
    return C


# macOS window levels. A Qt::Tool window lands on NSFloatingWindowLevel (3),
# which is above ordinary windows but *below* the menu bar and the Dock — so a
# full-screen effect gets its top and bottom edges clipped. Going to 25
# (NSScreenSaverWindowLevel - 1) puts the glow over the entire desktop.
_NS_LEVEL_OVERLAY = 25
# CanJoinAllSpaces | Stationary | FullScreenAuxiliary: follow the user across
# Spaces, don't slide with them, and stay up over a full-screened app.
_NS_BEHAVIOR_ALL_SPACES = (1 << 0) | (1 << 4) | (1 << 8)


def raise_above_menubar(widget, level: int = _NS_LEVEL_OVERLAY) -> bool:
    """Lift a native window above the macOS menu bar and onto every Space.

    Qt has no API for either, so this reaches through the NSView that backs
    the widget and talks to AppKit directly. Every failure mode is silent and
    non-fatal: without it the window simply behaves as an ordinary floating
    panel, which is what it did before.
    """
    import platform
    if platform.system() == "Windows":
        # Above the taskbar and other always-on-top windows, without taking
        # the keyboard from whatever the user is typing in.
        try:
            import ctypes
            swp = ctypes.WinDLL("user32").SetWindowPos
            swp.argtypes = (ctypes.c_void_p, ctypes.c_void_p) + (ctypes.c_int,) * 4 + (ctypes.c_uint,)
            return bool(swp(int(widget.winId()), -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010))
        except Exception:
            return False
    if platform.system() != "Darwin":
        return False
    try:
        import ctypes
        import ctypes.util

        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        view = ctypes.c_void_p(int(widget.winId()))
        if not view.value:
            return False

        # id window = [view window]
        objc.objc_msgSend.restype = ctypes.c_void_p
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        window = objc.objc_msgSend(view, objc.sel_registerName(b"window"))
        if not window:
            return False

        # [window setLevel:level] / [window setCollectionBehavior:...]
        objc.objc_msgSend.restype = None
        objc.objc_msgSend.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long
        ]
        objc.objc_msgSend(
            ctypes.c_void_p(window), objc.sel_registerName(b"setLevel:"), level
        )
        objc.objc_msgSend(
            ctypes.c_void_p(window),
            objc.sel_registerName(b"setCollectionBehavior:"),
            _NS_BEHAVIOR_ALL_SPACES,
        )
        return True
    except Exception as exc:
        print(f"[Overlay] Could not raise window above the menu bar: {exc}")
        return False


def _col(hex_str: str, alpha: int = 255) -> QColor:
    c = QColor(hex_str)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )



# aurora_ribbon() runs inside paintEvent at 30fps. The accent only changes when
# the user drags the hue wheel, so memoise on it and the per-frame cost drops
# to one dict lookup.
_ribbon_cache: dict[str, list[QColor]] = {}


def aurora_ribbon(accent_hex: str) -> list[QColor]:
    """The glow gradient: one colour family, never a rainbow.

    Built from the accent the user chose in Settings -- its deep shade, the
    colour itself, lighter tints and a silvery sheen -- with only a few
    degrees of hue drift for shimmer. Blue runs navy -> blue -> ice; red runs
    crimson -> red -> coral; brown runs espresso -> tan; silver stays greys.
    The glow rotates these stops, so it reads as one colour shifting in light.
    """
    key = (accent_hex or "").strip().lower()
    got = _ribbon_cache.get(key)
    if got is not None:
        return got

    accent = QColor(key)
    if not accent.isValid():
        accent = QColor(_AURORA_BASE)
    h = accent.hsvHueF()
    if h < 0:                                  # pure grey: no hue to keep
        h = 0.0
    s = accent.hsvSaturationF()
    v = max(accent.valueF(), 0.35)
    white = QColor(255, 255, 255)

    def shade(dh: float, sat_k: float, val_k: float, tint: float = 0.0) -> QColor:
        c = QColor()
        c.setHsvF((h + dh) % 1.0, max(0.0, min(1.0, s * sat_k)), max(0.0, min(1.0, v * val_k)))
        return _mix(c, white, tint) if tint else c

    # (hue drift, saturation x, value x, white tint) -- eight stops around the ring
    ribbon = [
        shade(0.000, 1.00, 1.00),            # the colour
        shade(0.012, 1.05, 0.55),            # deep shade
        shade(0.000, 0.95, 0.85),
        shade(-0.010, 0.55, 1.00, 0.35),     # light tint
        shade(0.000, 1.00, 1.00),            # the colour
        shade(0.008, 0.25, 1.00, 0.55),      # silver sheen
        shade(-0.012, 1.00, 0.70),
        shade(0.000, 0.80, 1.00, 0.18),
    ]

    if len(_ribbon_cache) > 32:
        _ribbon_cache.clear()
    _ribbon_cache[key] = ribbon
    return ribbon


# ────────────────────────────────────────────────────────────────────────────
#  Screen-edge aurora
# ────────────────────────────────────────────────────────────────────────────
class ScreenGlow(QWidget):
    """A click-through aurora around the edge of the screen.

    Shown while the assistant is listening or speaking; the band's width and
    opacity ride the live audio level, so it breathes with the voice. The
    window hides itself once the fade-out completes, so an idle assistant
    costs nothing.
    """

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

        self._target = 0.0      # 0..1 — how present the aurora should be
        self._level = 0.0       # eased actual
        self._amp = 0.0         # live audio peak 0..1
        self._amp_disp = 0.0    # smoothed for paint
        self._speaking = False

        # Multi-layer spectral aurora: each layer has its own phase and speed.
        # Layers are ordered back-to-front; the outermost (index 0) is widest
        # and slowest, the innermost (index GLOW_LAYERS-1) is narrowest and
        # fastest. This stacking is what makes the edge read as volumetric
        # light rather than a flat painted stripe.
        self._phases = [i / GLOW_LAYERS for i in range(GLOW_LAYERS)]
        # (speaking_speed, idle_speed) per layer — outer layers breathe slowly
        _layer_speeds = [(0.006, 0.003), (0.010, 0.005), (0.016, 0.008),
                         (0.022, 0.012), (0.030, 0.018)]
        self._layer_speeds = _layer_speeds[:GLOW_LAYERS]

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)

    # -- API -----------------------------------------------------------------

    def set_active(self, active: bool, speaking: bool = False) -> None:
        self._speaking = speaking
        self._target = 1.0 if active else 0.0
        if active and not self.isVisible():
            scr = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
            if scr is not None:
                self.setGeometry(scr.geometry())
            self.show()
            raise_above_menubar(self)
        if active and not self._tmr.isActive():
            self._tmr.start(GLOW_MS)

    def set_audio_level(self, level: float) -> None:
        try:
            lv = max(0.0, min(1.0, float(level)))
        except (TypeError, ValueError):
            return
        if lv > self._amp:
            self._amp = lv

    def set_music(self, level: float) -> None:
        """GUI thread, from the music visualiser plugin: 0 = no music. Music
        holds a softer aurora up on its own and its beat drives the breath."""
        self._music = max(0.0, min(1.0, float(level)))
        if self._music > 0.02:
            self._amp = max(self._amp, self._music)
            if not self.isVisible():
                scr = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
                if scr is not None:
                    self.setGeometry(scr.geometry())
                self.show()
                raise_above_menubar(self)
            if not self._tmr.isActive():
                self._tmr.start(GLOW_MS)

    # -- animation -----------------------------------------------------------

    def _step(self) -> None:
        self._amp *= 0.84
        self._amp_disp += (self._amp - self._amp_disp) * 0.30
        target = max(self._target, 0.55 if getattr(self, "_music", 0.0) > 0.02 else 0.0)
        self._level += (target - self._level) * 0.12

        spd_idx = 1 if self._speaking else 0
        for i in range(GLOW_LAYERS):
            spd = self._layer_speeds[i][spd_idx] * GLOW_MS / 28          # the speeds were tuned at 28 ms
            # Audio level accelerates each layer by a different multiplier so
            # the bands shear against each other, giving the aurora movement.
            boost = 1.0 + self._amp_disp * (0.8 + i * 0.35)
            self._phases[i] = (self._phases[i] + spd * boost) % 1.0

        if target == 0.0 and self._level < 0.01:
            self._level = 0.0
            self._tmr.stop()
            self.hide()
            return
        self.update()

    # -- paint ---------------------------------------------------------------

    def paintEvent(self, _) -> None:
        """Multi-band spectral aurora: GLOW_LAYERS independent depth passes.

        Each layer has its own phase, band width, and opacity envelope. Outer
        layers are wide and faint (ambient bloom); inner layers are narrow and
        bright (the hot edge). Together they create a sense of depth that a
        single-layer gradient cannot.
        """
        if self._level <= 0.005:
            return
        p = QPainter(self)
        if not p.isActive():
            return

        W, H = self.width(), self.height()
        if W <= 0 or H <= 0:
            return
        scale = min(1.0, 400.0 / max(W, H))      # a soft glow: 400 px is plenty
        lw, lh = max(int(W * scale), 8), max(int(H * scale), 8)

        amp = self._amp_disp
        base_strength = self._level * (0.30 + 0.45 * amp)

        pri = _col(_C().PRI)
        stops = aurora_ribbon(pri.name())

        # Layer parameters: (band_fraction, opacity_fraction, phase_index)
        # Outermost layer = widest band, lowest opacity; innermost = narrowest, brightest.
        layer_params = [
            (1.00, 0.28),   # layer 0 — wide ambient bloom
            (0.72, 0.38),   # layer 1 — mid glow
            (0.50, 0.52),   # layer 2 — inner glow
            (0.32, 0.70),   # layer 3 — bright rim
            (0.18, 0.95),   # layer 4 — hot edge
        ]

        acc = ap = None
        for li in range(min(GLOW_LAYERS, len(layer_params))):
            band_frac, opac_frac = layer_params[li]
            # Inner layers also flare harder with audio
            audio_lift = amp * (0.05 + li * 0.08)
            strength = base_strength * (opac_frac + audio_lift)
            if strength < 0.008:
                continue

            band = GLOW_BAND * band_frac * (0.75 + 0.5 * amp * band_frac) * self._level * scale

            layer = QImage(lw, lh, QImage.Format.Format_ARGB32_Premultiplied)
            layer.fill(Qt.GlobalColor.transparent)
            lp = QPainter(layer)
            lp.setRenderHint(QPainter.RenderHint.Antialiasing)

            phase_angle = -self._phases[li] * 360.0
            grad = QConicalGradient(QPointF(lw / 2, lh / 2), phase_angle)
            for i, col in enumerate(stops + [stops[0]]):
                # Inner layers use slightly saturated/shifted stops for chromatic depth
                if li >= 3:
                    # Inner layers burn a little brighter -- same hue, so the
                    # hot edge stays the chosen colour instead of drifting.
                    shifted = QColor(col)
                    h, s, v, a = shifted.getHsvF()
                    shifted.setHsvF(max(h, 0.0), min(1.0, s * 1.08), min(1.0, v * 1.12), a)
                    grad.setColorAt(min(i / len(stops), 1.0), shifted)
                else:
                    grad.setColorAt(min(i / len(stops), 1.0), col)
            lp.fillRect(0, 0, lw, lh, grad)

            lp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            lp.drawImage(0, 0, self._mask_for(lw, lh, band))
            lp.end()

            # Composite into one small image; the full-screen scale happens
            # once below instead of once per layer (5x the expensive part).
            if acc is None:
                acc = QImage(lw, lh, QImage.Format.Format_ARGB32_Premultiplied)
                acc.fill(Qt.GlobalColor.transparent)
                ap = QPainter(acc)
            ap.setOpacity(min(1.0, strength))
            ap.drawImage(0, 0, layer)

        if acc is not None:
            ap.end()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(QRectF(0, 0, W, H), acc)

    def _mask_for(self, w: int, h: int, band: float) -> QImage:
        """Edge masks depend only on size and band width; the band moves with
        the voice every frame, but in 2 px steps it repeats constantly. Five
        layers x 30 fps of fresh masks was most of the glow's cost."""
        key = (w, h, int(band / 2))
        cache = getattr(self, "_mask_cache", None)
        if cache is None:
            cache = self._mask_cache = {}
        m = cache.get(key)
        if m is None:
            if len(cache) > 96:
                cache.clear()
            m = cache[key] = self._edge_mask(w, h, key[2] * 2 + 1)
        return m

    @staticmethod
    def _edge_mask(w: int, h: int, band: float) -> QImage:
        """An alpha ramp: opaque at every edge, transparent `band` px inward.

        Four-stop ramp with a steeper outer shoulder and a longer soft tail
        gives the aurora a bright hot edge that blooms inward, which reads
        closer to a real light source than a straight linear ramp.
        """
        mask = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        mask.fill(Qt.GlobalColor.transparent)
        mp = QPainter(mask)
        mp.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        band = max(band, 2.0)

        white = QColor(255, 255, 255, 255)
        clear = QColor(255, 255, 255, 0)
        # Extended ramp: hot shoulder at the edge, long soft decay inward.
        ramp = ((0.0, 255), (0.12, 210), (0.30, 130), (0.58, 40), (0.82, 10), (1.0, 0))

        edges = (
            ((0, 0), (0, band), QRectF(0, 0, w, band)),
            ((w, 0), (w - band, 0), QRectF(w - band, 0, band, h)),
            ((0, h), (0, h - band), QRectF(0, h - band, w, band)),
            ((0, 0), (band, 0), QRectF(0, 0, band, h)),
        )
        for (x0, y0), (x1, y1), rect in edges:
            g = QLinearGradient(QPointF(x0, y0), QPointF(x1, y1))
            for pos, alpha in ramp:
                c = QColor(white if alpha else clear)
                c.setAlpha(alpha)
                g.setColorAt(pos, c)
            mp.fillRect(rect, g)
        mp.end()
        return mask


# ────────────────────────────────────────────────────────────────────────────
#  The floating orb
# ────────────────────────────────────────────────────────────────────────────
class FloatingOrb(QWidget):
    """The always-present face of the assistant.

    Left click toggles the hub, drag moves it, right click opens the menu.
    Hovering reveals three hit zones under the orb: HUB, MIC, STOP.
    """
    _live3d = False                                  # the three.js reactor is drawing, not the painter

    hub_toggled = pyqtSignal()
    wake_requested = pyqtSignal()
    mute_toggled = pyqtSignal()
    interrupt_requested = pyqtSignal()
    quit_requested = pyqtSignal()
    position_changed = pyqtSignal(int, int)
    expanded_changed = pyqtSignal(bool)
    agent_run_requested = pyqtSignal(str)
    meeting_toggled = pyqtSignal()
    graphics_cycle = pyqtSignal()
    gestures_toggled = pyqtSignal()
    scaled = pyqtSignal()
    pet_toggled = pyqtSignal()
    pet_clicked = pyqtSignal()          # pet mode: a click opens the chat panel

    def __init__(self, assistant_name: str = "JARVIS", parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        # Keep the orb on screen when the app is not frontmost (see ScreenGlow).
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._name = assistant_name.upper()
        self.state = "SLEEPING"
        self.muted = False
        self.hub_open = False
        self.meeting = False
        self.graphics_mode = "auto"
        self.gestures_paused = False
        self.gesture_hint = ""          # transient gesture readout
        self.timer_text = ""            # the running countdown, e.g. "Pasta 04:59"
        self._gesture_until = 0.0
        self.caption = ""               # what he is hearing right now, so you can see he heard you
        self._caption_until = 0.0
        self.pet = False                # a quiet desktop companion: watches the pointer, a click opens the chat
        self._gaze_sent = (9.0, 9.0)

        self.expanded = False
        self.agents_mode = False
        self._agents_w = 0.0            # animated 0 -> AGENTS_W
        self._agents: list = []         # [(key, name, description)]
        self._agent_zone = -1           # hovered RUN button, -1 = none
        self._agent_busy: set = set()   # keys currently working
        self._scale = 1.0               # live zoom, driven by the two-hand pinch
        self._scale_to = 1.0            # where the zoom is heading
        self._open = 0.0                # how far the reactor is pulled apart, 0 to 1
        self._grip = ""                 # what holds the orb: "one" hand, "two", "mouse"
        self._travel_sent = (0.0, 0.0)
        self.motion = orb_motion.Motion()
        self._panel_w = 0.0             # animated 0 -> PANEL_W
        self._apply_size()
        self._log: list[str] = []       # last few activity lines, newest last

        # Gesture readiness
        self.hands_seen = 0
        self.hand_pose = ""
        self.reading = ("", 0.0, 0.0, False)     # (gesture being read, how sure, how much of its hold is done, does it do anything)
        self._tint = 0.0
        self._pose_tint = 0.0

        self._tick = 0
        self._flare = 0.0
        self._hover = 0.0
        self._amp = 0.0
        self._amp_disp = 0.0
        self._t0 = time.monotonic()

        self._drag_from = None
        self._moved = False
        self._zone = -1

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(33)   # 30 fps — was 16 ms (62 fps), halving paint calls

    # -- API -----------------------------------------------------------------

    # ── the 3D reactor ──────────────────────────────────────────
    # Rendered by Three.js in a transparent, click-through web view over the
    # orb rect; everything around it stays QPainter, so drag, hover and every
    # interaction are the same with either look.

        # Travel and zoom run on their own timer, at the screen's own pace and
        # only while something moves; the paint timer above is far too slow.
        self._glide = QTimer(self)
        self._glide.setTimerType(Qt.TimerType.PreciseTimer)
        self._glide.timeout.connect(self._glide_step)
        self._glide_at = 0.0
        self._init_3d()

    def _init_3d(self) -> None:
        self._orb3d, self._live3d = None, False
        if reactor_view.wanted():
            # In a frame the size of the orb's own box: a page is always drawn
            # over what its window paints, and must not reach the panels.
            self._box3d = QWidget(self)
            self._box3d.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._orb3d = reactor_view.make(self._box3d, "orb", self._ready_3d, self._lost_3d)
            if self._orb3d is not None:
                self._place_3d()

    def _ready_3d(self) -> None:
        self._live3d = True
        self._place_3d()
        self._accent_sent = self._parts_sent = None
        self._js(f"window.orb.setState({self._mood(self.state)!r}); window.orb.setMuted({str(bool(self.muted and not self.pet)).lower()})")
        self._sync_accent()
        if self.pet:
            self.set_pet(True)
        self._plugins_ready()
        self.update()

    def _lost_3d(self) -> None:
        view, self._orb3d, self._live3d = self._orb3d, None, False
        reactor_view.retire(view)
        self._box3d.hide()
        self.update()

    def _plugins_ready(self) -> None:
        from core import plugin_host
        plugin_host.page_ready("orb", self._js)

    def _place_3d(self) -> None:
        if self._orb3d is None:
            return
        # Always as large as the orb can get, centred on it and cut off by its
        # frame; the page is told how much of it to use. See `zoom` in stage.js.
        side = int(ORB_SIZE * ORB_SCALE_MAX)
        box = round(ORB_SIZE * self._scale)
        self._box3d.setGeometry(0, 0, box, box)
        at = (box - side) // 2
        self._orb3d.setGeometry(at, at, side, side)
        self._js(f"window.orb && window.orb.zoom({self._scale / ORB_SCALE_MAX:.4f})")

    def _js(self, code: str) -> None:
        if self._orb3d is not None:
            try:
                self._orb3d.page().runJavaScript(code)
            except Exception:
                pass

    def _sync_accent(self) -> None:
        """Push the hub's accent, and the reactor's part colours, to the 3D
        orb whenever either changes."""
        try:
            pri = presence.light(theme.accent())
        except Exception:
            return
        if pri != getattr(self, "_accent_sent", None):
            self._accent_sent = pri
            self._js(f"window.orb && window.orb.setAccent({pri!r})")
        parts = reactor_colors()
        if parts != getattr(self, "_parts_sent", None):
            self._parts_sent = parts
            self._js(f"window.orb && window.orb.setParts({json.dumps(parts)})")

    def assemble(self, text: str = "ONLINE") -> None:
        """GUI thread: the reactor comes apart, says `text`, and snaps back."""
        self._js(f"window.orb && window.orb.assemble({json.dumps(str(text)[:28])})")

    def explode(self, on: bool = True) -> None:
        """GUI thread: the reactor opens into its layers and stays open, or goes back together."""
        self._open = 1.0 if on else 0.0
        self._js(f"window.orb && window.orb.pull({self._open:.0f})")

    def set_pet(self, on: bool) -> None:
        """The desktop pet: it bobs, blinks and watches the pointer (setPet in stage.js)."""
        self.pet = bool(on)
        self._gaze_sent = (9.0, 9.0)
        self._js(f"window.orb && (window.orb.setPet({str(self.pet).lower()}), window.orb.setState({self._mood(self.state)!r}))")
        self.update()
        if not on:
            self._js("window.orb && window.orb.lookAt(0,0)")

    def _push_gaze(self) -> None:
        """Where the pointer is from the orb, -1 to 1. Sent only when it has moved."""
        from PyQt6.QtGui import QCursor
        d = QCursor.pos() - self.mapToGlobal((self._orb_rect().center() * self._scale).toPoint())
        g = tuple(round(max(-1.0, min(1.0, v / 600.0)), 2) for v in (d.x(), d.y()))
        if abs(g[0] - self._gaze_sent[0]) + abs(g[1] - self._gaze_sent[1]) >= 0.04:
            self._gaze_sent = g
            self._js(f"window.orb && window.orb.lookAt({g[0]},{g[1]})")

    def _mood(self, state: str) -> str:
        """The state as the reactor shows it. A pet is quiet by choice, so its orb does not go red."""
        return "idle" if self.pet and state.upper() in ("MUTED", "SLEEPING") else state.lower()

    def set_caption(self, text: str) -> None:
        self.caption = " ".join(str(text or "").split())
        self._caption_until = time.time() + 3.0
        self.update()

    def set_state(self, state: str) -> None:
        self._js(f"window.orb && window.orb.setState({self._mood(state)!r})")
        if state != self.state:
            self._flare = 1.0
        self.state = state

    def set_audio_level(self, level: float) -> None:
        try:
            lv = max(0.0, min(1.0, float(level)))
        except (TypeError, ValueError):
            return
        if lv > self._amp:
            self._amp = lv

    def set_timer_text(self, text: str) -> None:
        if text != self.timer_text:
            self.timer_text = text
            self.update()

    def flash_gesture(self, text: str) -> None:
        self.gesture_hint = text
        self._gesture_until = time.time() + 2.0
        self._flare = 1.0
        if self._tmr.interval() != 33:
            self._tmr.setInterval(33)

    def set_expanded(self, expanded: bool) -> None:
        """Grow the orb into a panel, or fold it back to just the orb."""
        expanded = bool(expanded)
        if expanded == self.expanded:
            return
        self.expanded = expanded
        self._flare = 1.0
        self.expanded_changed.emit(expanded)

    def toggle_expanded(self) -> None:
        self.set_expanded(not self.expanded)

    def set_agents(self, agents: list, shown: bool = True) -> None:
        """Show the agent launcher: a card per agent, each with a RUN button.

        `agents` is a list of (key, name, description). The orb keeps no
        knowledge of what an agent is or how to start one -- it draws the
        cards, and emits the key of whichever RUN was pressed.
        """
        self._agents = list(agents or [])
        self.agents_mode = bool(shown and self._agents)
        if self.agents_mode:
            # The two panels occupy the same space, so opening the launcher
            # closes the status readout rather than fighting it for width.
            self.expanded = False
        self._agent_zone = -1
        self.update()

    def set_agent_busy(self, key: str, busy: bool = True) -> None:
        """Mark one agent as working, so its card can say so."""
        if busy:
            self._agent_busy.add(key)
        else:
            self._agent_busy.discard(key)
        self.update()

    def hide_agents(self) -> None:
        self.agents_mode = False
        self._agent_zone = -1

    def set_hidden(self, hidden: bool) -> None:
        """Take the orb off screen entirely, or bring it back.

        Hiding is cosmetic only — the assistant keeps listening and every tool
        keeps working; there is simply nothing to look at.
        """
        if hidden:
            self.hide()
        else:
            self.show()
            self.raise_()
            raise_above_menubar(self)

    def set_hand_state(self, hands: int, pose: str = "") -> None:
        """The camera can see this many hands, holding this pose (or none)."""
        if hands and not self.hands_seen:
            self._flare = 1.0           # a small greeting as the hand arrives
        self.hands_seen = int(hands)
        self.hand_pose = pose or ""

    def set_reading(self, label: str, sure: float, held: float, does: bool) -> None:
        """Which gesture the camera is reading, for the line under the orb."""
        now = (label, float(sure), float(held), bool(does))
        if now != self.reading:
            self.reading = now
            self.update()

    def push_log(self, text: str) -> None:
        """Feed one activity line to the expanded panel."""
        line = " ".join(str(text).split())
        if not line:
            return
        self._log.append(line)
        del self._log[:-6]

    def showEvent(self, e) -> None:
        super().showEvent(e)
        # Re-assert the level every time: macOS resets it when a window is
        # re-shown, and a Qt::Tool panel would otherwise sink back under
        # full-screen apps.
        raise_above_menubar(self)

    # ── travel: held, thrown, bouncing ───────────────────────────────────
    def nudge(self, dx: float, dy: float, at: float | None = None) -> None:
        """Move by a pixel delta, clamped to the screen. Used by pinch-drag.
        `at` is when the hand moved, so that a throw keeps its speed even if
        this thread was busy and hears of several moves at once."""
        if self.motion.mode != "held":
            self.motion.hold(self.x(), self.y())
        self.motion.drag(dx, dy, at or time.monotonic())
        self._start_glide()

    def grip(self, how: str, on: bool, at: float | None = None) -> None:
        """A hand (or two) took hold of the orb, or let it go."""
        if on:
            self._grip = how
            if how == "one":
                self.motion.hold(self.x(), self.y())
            else:
                self.motion.stop()
            self._js(f"window.orb && window.orb.grab({how!r})")
        else:
            if how == "one":
                self.motion.let_go(at or time.monotonic(), throw=self._grip != "two")
            elif self._open:
                self._open = 0.0                       # it springs back together
                self._js("window.orb && window.orb.pull(0)")
            if self._grip == how:
                self._grip = ""
                self._js("window.orb && window.orb.grab('')")
        self._start_glide()

    def pull(self, ratio: float, may_open: bool = True) -> str:
        """Two hands moved apart (over 1) or together: grow or shrink, and
        past the largest size pull the reactor open. Returns what to say."""
        try:
            ratio = float(ratio)
        except (TypeError, ValueError):
            return ""
        if not (ratio > 0.0) or not math.isfinite(ratio):
            return ""
        want = self._scale_to * ratio
        if self._open > 0.0 or (want > ORB_SCALE_MAX and may_open and self._live3d):
            self._open = max(0.0, min(1.0, self._open + math.log(ratio) / OPEN_TRAVEL))
            self._scale_to = ORB_SCALE_MAX
            self._js(f"window.orb && window.orb.pull({self._open:.3f})")
        else:
            self._scale_to = max(ORB_SCALE_MIN, min(ORB_SCALE_MAX, want))
        self._start_glide()
        self.scaled.emit()
        if self._open > 0.0:
            return "pulled open"
        if self._scale_to in (ORB_SCALE_MIN, ORB_SCALE_MAX):
            return "smallest" if self._scale_to == ORB_SCALE_MIN else "largest"
        return f"orb {self._scale_to:.0%}"

    def _start_glide(self) -> None:
        if not self._glide.isActive():
            scr = self.screen()
            hz = scr.refreshRate() if scr is not None else 60.0
            self._glide_at = time.monotonic()
            self._glide.start(max(8, int(1000 / max(30.0, min(hz, 120.0)))))

    def _glide_step(self) -> None:
        now = time.monotonic()
        dt, self._glide_at = now - self._glide_at, now
        if abs(self._scale_to - self._scale) > 0.002:
            k = 1 - math.exp(-dt / 0.06)
            to = self._scale + (self._scale_to - self._scale) * k
            self.set_scale(self._scale_to if abs(self._scale_to - to) < 0.004 else to, settle=False)
        m = self.motion
        if m.moving:
            hit = m.step(dt, self._keep_on)
            x, y = round(m.x), round(m.y)
            if (x, y) != (self.x(), self.y()):
                self.move(x, y)
            side = ORB_SIZE * self._scale
            if hit is not None:
                self._js(f"window.orb && window.orb.bump({hit[0] / side:.2f},{hit[1] / side:.2f})")
            v = (round(m.vx / side, 1), round(m.vy / side, 1))
            if v != self._travel_sent:
                self._travel_sent = v
                self._js(f"window.orb && window.orb.travel({v[0]},{v[1]})")
            if not m.moving:
                self.position_changed.emit(self.x(), self.y())
        if not m.moving and self._travel_sent != (0.0, 0.0):
            self._travel_sent = (0.0, 0.0)
            self._js("window.orb && window.orb.travel(0,0)")
        if not m.moving and abs(self._scale_to - self._scale) <= 0.002:
            self._glide.stop()

    def _keep_on(self, x: float, y: float) -> tuple[float, float]:
        areas = [s.availableGeometry() for s in QApplication.screens()]
        return orb_motion.keep_on_screens(x, y, self.width(), self.height(),
                                          [(a.left(), a.top(), a.left() + a.width(), a.top() + a.height()) for a in areas])

    def _move_to(self, x: int, y: int) -> None:
        x, y = (round(v) for v in self._keep_on(x, y))
        self.motion.shift(x - self.x(), y - self.y())
        self.move(x, y)
        self.position_changed.emit(x, y)

    # -- animation -----------------------------------------------------------

    @property
    def _listening(self) -> bool:
        return self.state in ("LISTENING", "THINKING") and not self.muted

    def _step(self) -> None:
        self._tick += 1
        self._amp *= 0.80
        self._amp_disp += (self._amp - self._amp_disp) * 0.35
        amp = self._amp_disp
        # The 3D orb's level, from this GUI-thread tick (set_audio_level runs on
        # audio threads). Each push is an IPC hop; a change the eye can't see
        # isn't worth one.
        lv = round(min(1.0, max(amp, getattr(self, "music_level", 0.0))), 2)
        if abs(lv - getattr(self, "_last_js_level", -1.0)) >= 0.03:
            self._last_js_level = lv
            self._js(f"window.orb && window.orb.setLevel({lv})")
        if self._tick % 10 == 0:                     # 3 Hz is plenty for a theme change
            self._sync_accent()

        self._flare *= 0.90

        tgt_hover = 1.0 if self.underMouse() else 0.0
        self._hover += (tgt_hover - self._hover) * 0.20

        self._tint     += ((1.0 if self.hands_seen else 0.0) - self._tint)     * 0.10
        self._pose_tint += ((1.0 if self.hand_pose else 0.0) - self._pose_tint) * 0.14

        if self.gesture_hint and time.time() > self._gesture_until:
            self.gesture_hint = ""
        if self.caption and time.time() > self._caption_until:
            self.caption = ""
            self.update()
        if self.pet and self._tick % 2 == 0 and self.isVisible():
            self._push_gaze()

        # ── Panel slide ───────────────────────────────────────────────────
        target_w = PANEL_W if self.expanded else 0.0
        if abs(self._panel_w - target_w) > 0.5:
            self._panel_w += (target_w - self._panel_w) * 0.28
            if abs(self._panel_w - target_w) <= 0.5:
                self._panel_w = target_w
            self._apply_size()

        target_a = AGENTS_W if self.agents_mode else 0.0
        if abs(self._agents_w - target_a) > 0.5:
            self._agents_w += (target_a - self._agents_w) * 0.28
            if abs(self._agents_w - target_a) <= 0.5:
                self._agents_w = target_a
            self._apply_size()

        # Paint only when the next frame would differ. Asleep, muted or simply
        # quiet, the orb costs a repaint a second and no more.
        chrome = (abs(self._hover - tgt_hover) > 0.01 or abs(self._panel_w - target_w) > 0.5
                  or abs(self._agents_w - target_a) > 0.5 or bool(self.gesture_hint) or self._flare > 0.02)
        alive = not self._live3d and presence.moving(self.state, self.muted, amp)
        if chrome or alive or self._tick % 10 == 0:
            self.update()
        want = 33 if chrome or alive or tgt_hover else 100
        if self._tmr.interval() != want:
            self._tmr.setInterval(want)

    # -- size ----------------------------------------------------------------

    def _apply_size(self) -> None:
        """Resize the window to the design size times the live zoom."""
        s = self._scale
        self.setFixedSize(
            max(1, int(round((ORB_SIZE + self._panel_w + self._agents_w) * s))),
            max(1, int(round(self._design_height() * s))),
        )

    def _design_height(self) -> float:
        """How tall the window is in design units.

        The orb alone needs ORB_SIZE + ORB_FOOT. The launcher usually needs
        more than that, so the window grows downward to fit the cards instead
        of squeezing them into the orb's height.
        """
        base = ORB_SIZE + ORB_FOOT
        if self._agents_w > 2 and self._agents:
            need = AGENT_PAD * 2 + 22 + len(self._agents) * AGENT_ROW + 16
            return max(base, need)
        return base

    def scale_by(self, ratio: float) -> float:
        """Multiply the orb's size by `ratio`. Returns the scale actually set.

        Multiplicative because the gesture reports a ratio per frame: the
        deltas compose, so letting go and grabbing again continues from the
        current size instead of snapping back to where a drag began.
        """
        try:
            ratio = float(ratio)
        except (TypeError, ValueError):
            return self._scale
        if not (ratio > 0.0) or not math.isfinite(ratio):
            return self._scale
        return self.set_scale(self._scale * ratio)

    def set_scale(self, scale: float, settle: bool = True) -> float:
        try:
            scale = float(scale)
        except (TypeError, ValueError):
            return self._scale
        if not math.isfinite(scale):
            return self._scale
        scale = max(ORB_SCALE_MIN, min(ORB_SCALE_MAX, scale))
        if settle:
            self._scale_to = scale
        if abs(scale - self._scale) < 1e-3:
            return self._scale
        # Grow about the orb's centre rather than its top-left, so the orb
        # stays under the hands instead of sliding away from them.
        old_w, old_h = self.width(), self.height()
        self._scale = scale
        self._apply_size()
        dx = (self.width() - old_w) // 2
        dy = (self.height() - old_h) // 2
        if dx or dy:
            g = self.frameGeometry().topLeft()
            self._move_to(g.x() - dx, g.y() - dy)
        self.update()
        self._place_3d()
        return self._scale

    def scale(self) -> float:
        return self._scale

    # -- geometry ------------------------------------------------------------

    def _orb_rect(self) -> QRectF:
        m = 16.0
        return QRectF(m, m, ORB_SIZE - 2 * m, ORB_SIZE - 2 * m)

    def _agent_zones(self) -> list[tuple[str, QRectF]]:
        """RUN button rects, in design coordinates, keyed by agent."""
        if self._agents_w <= 2 or not self._agents:
            return []
        x0 = ORB_SIZE - 6
        w = self._agents_w - 10
        y = AGENT_PAD + 24
        out = []
        for key, _name, _desc in self._agents:
            out.append((key, QRectF(x0 + w - 70, y + 16, 48, 28)))
            y += AGENT_ROW
        return out

    def _zones(self) -> list[tuple[str, QRectF]]:
        y = ORB_SIZE + 9
        w = (ORB_SIZE - 26) / 4
        names = ("HUB", "MIC", "STOP", "LESS" if self.expanded else "MORE")
        return [
            (n, QRectF(13 + i * w, y, w - 2, 28)) for i, n in enumerate(names)
        ]

    # -- paint ---------------------------------------------------------------

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._scale != 1.0:
            p.scale(self._scale, self._scale)
        C = _C()
        r = self._orb_rect()
        cx, cy, rad = r.center().x(), r.center().y(), r.width() / 2
        if not self._live3d:
            size = ORB_SIZE * RADIUS
            presence.paint(p, cx, cy, size, presence.light(theme.accent()), self.state, self._amp_disp, time.monotonic() - self._t0,
                           self.muted and not self.pet, theme.mode() == "dark")
            if self.muted and not self.pet:
                theme.paint_icon(p, QRectF(cx - 15, cy - 15, 30, 30), "mic-off", "#ffffff")
            if self._tint > 0.02:                       # a hand is in view; the ring closes as it takes hold
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(_col(C.FILL, int(230 * self._tint)), 2.4, cap=Qt.PenCapStyle.RoundCap))
                rr = size * 1.12
                p.drawArc(QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr), 90 * 16, -int(360 * 16 * (0.25 + 0.75 * self._pose_tint)))
        self._paint_footer(p, C)
        if self._panel_w > 2:
            self._paint_panel(p, C)
        if self._agents_w > 2:
            self._paint_agents(p, C)

    def _surface(self, p: QPainter, C, rect: QRectF, radius: float = 12) -> None:
        """A panel that reads on any wallpaper: soft shadow, solid surface, hairline."""
        p.setPen(Qt.PenStyle.NoPen)
        for k in range(4):
            p.setBrush(_col(C.SHADOW, 14))
            p.drawRoundedRect(rect.adjusted(-k, -k + 2, k, k + 2), radius + k, radius + k)
        p.setBrush(_col(C.PANEL)); p.setPen(QPen(_col(C.BORDER_B), 1.0))
        p.drawRoundedRect(rect, radius, radius)

    def _paint_agents(self, p: QPainter, C) -> None:
        """One card per agent, each with its Run button."""
        w = self._agents_w
        x0 = ORB_SIZE - 6
        outer = QRectF(x0, 10, w - 14, self._design_height() - 22)
        if outer.width() < 12:
            return
        p.setOpacity(min(1.0, w / AGENTS_W))
        self._surface(p, C, outer)
        tx, tw = outer.x() + AGENT_PAD + 2, outer.width() - AGENT_PAD * 2 - 4
        p.setFont(_F(9.5, QFont.Weight.Bold)); p.setPen(_col(C.WHITE))
        p.drawText(QRectF(tx, outer.y() + 4, tw, 24), Qt.AlignmentFlag.AlignVCenter, "Agents")
        zones = dict(self._agent_zones())
        y = AGENT_PAD + 24.0
        for i, (key, name, desc) in enumerate(self._agents):
            busy, hot = key in self._agent_busy, i == self._agent_zone
            if i:
                p.setPen(QPen(_col(C.BORDER), 1.0)); p.drawLine(QPointF(tx, y), QPointF(tx + tw, y))
            room = tw - 66
            p.setFont(_F(9, QFont.Weight.Medium)); p.setPen(_col(C.TEXT))
            p.drawText(QRectF(tx, y + 8, room, 16), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(name.capitalize() if name.isupper() else name, Qt.TextElideMode.ElideRight, int(room)))
            p.setFont(_F(8)); p.setPen(_col(C.TEXT_DIM))
            p.drawText(QRectF(tx, y + 26, room, 28), Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop, desc)
            run = zones.get(key)
            if run is not None:
                p.setPen(QPen(_col(C.BORDER_B if not hot else C.FILL), 1.0)); p.setBrush(_col(C.FILL if hot and not busy else C.PANEL2))
                p.drawRoundedRect(run, 6, 6)
                p.setFont(_F(8.5, QFont.Weight.Medium)); p.setPen(_col(C.ON_FILL if hot and not busy else C.TEXT))
                p.drawText(run, Qt.AlignmentFlag.AlignCenter, "Busy" if busy else "Run")
            y += AGENT_ROW
        p.setOpacity(1.0)

    def _paint_panel(self, p: QPainter, C) -> None:
        """The expanded readout: what it is doing, and the last few lines."""
        w = self._panel_w
        rect = QRectF(ORB_SIZE - 6, 14, w - 14, ORB_SIZE - 24)
        if rect.width() < 12:
            return
        p.setOpacity(min(1.0, w / PANEL_W))
        self._surface(p, C, rect)
        tx, tw, y = rect.x() + 14, rect.width() - 28, rect.y() + 10
        p.setFont(_F(10, QFont.Weight.Bold)); p.setPen(_col(C.WHITE))
        p.drawText(QRectF(tx, y, tw, 18), Qt.AlignmentFlag.AlignVCenter, self._name.capitalize())
        p.setFont(_F(8.5)); p.setPen(_col(C.TEXT_MED))
        p.drawText(QRectF(tx, y, tw, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self._status_word())
        y += 26
        p.setPen(QPen(_col(C.BORDER), 1.0)); p.drawLine(QPointF(tx, y), QPointF(tx + tw, y))
        y += 7
        p.setFont(_F(8))
        lines = self._log[-max(0, int((rect.bottom() - 10 - y) // 17)):]
        for line in lines:
            p.setPen(_col(C.TEXT_MED))
            p.drawText(QRectF(tx, y, tw, 17), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, int(tw)))
            y += 17
        if not lines:
            p.setPen(_col(C.TEXT_DIM)); p.drawText(QRectF(tx, y, tw, 17), Qt.AlignmentFlag.AlignVCenter, "Nothing yet")
        p.setOpacity(1.0)

    def _status_word(self) -> str:
        if self.gesture_hint:
            return self.gesture_hint.capitalize() if self.gesture_hint.isupper() else self.gesture_hint[:1].upper() + self.gesture_hint[1:]
        if self.caption:                             # the end of it, which is what was just said
            return self.caption if len(self.caption) <= 30 else "… " + self.caption[-28:].split(" ", 1)[-1]
        if self.timer_text:
            text = self.timer_text
            return text.capitalize() if text.isupper() else text[:1].upper() + text[1:]
        if self.hand_pose:
            return self.hand_pose.replace("_", " ").capitalize()
        if self.pet and not self.hands_seen:
            return "Click me to type"
        return "Hand in view" if self.hands_seen else presence.word(self.state, self.muted)

    def _paint_reading(self, p: QPainter, C, said: str) -> bool:
        """The gesture being read, how sure that is, and its hold filling up. False when there is none to show."""
        label, sure, held, does = self.reading
        if not (self.hands_seen and label) or self.gesture_hint:
            return False
        p.setFont(_F(8.5, QFont.Weight.Medium))
        m = p.fontMetrics()
        share = f"{sure:.0%}"
        w = min(ORB_SIZE - 4.0, max(118.0, m.horizontalAdvance(label) + m.horizontalAdvance("100%") + 46.0))
        pill = QRectF((ORB_SIZE - w) / 2, ORB_SIZE + 5, w, 26)
        self._surface(p, C, pill, 13)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(_col(C.PRI if does else C.TEXT_DIM))
        p.drawEllipse(QPointF(pill.x() + 14, pill.center().y()), 3, 3)
        p.setPen(_col(C.TEXT))
        room = pill.adjusted(24, 0, -12 - m.horizontalAdvance("100%"), 0)
        p.drawText(room, Qt.AlignmentFlag.AlignVCenter, m.elidedText(label, Qt.TextElideMode.ElideRight, int(room.width())))
        p.setPen(_col(C.TEXT_DIM))
        p.drawText(pill.adjusted(0, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, share)
        if held > 0:
            line = QRectF(pill.x() + 13, pill.bottom() - 4, (pill.width() - 26) * min(1.0, held), 2)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_col(C.GREEN if held >= 1 else C.PRI)); p.drawRoundedRect(line, 1, 1)
        return True

    def _paint_footer(self, p: QPainter, C) -> None:
        if self._hover < 0.35:
            p.setOpacity(1.0 - self._hover / 0.35)
            text = self._status_word()
            if self._paint_reading(p, C, text):
                p.setOpacity(1.0)
                return
            p.setFont(_F(8.5, QFont.Weight.Medium))
            w = min(ORB_SIZE - 8.0, p.fontMetrics().horizontalAdvance(text) + 24.0)
            pill = QRectF((ORB_SIZE - w) / 2, ORB_SIZE + 6, w, 24)
            self._surface(p, C, pill, 12)
            p.setPen(_col(C.TEXT))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(w - 14)))
            p.setOpacity(1.0)
            if self._hover < 0.05:
                return
        zones = self._zones()
        p.setOpacity(min(self._hover / 0.6, 1.0))
        bar = zones[0][1].united(zones[-1][1]).adjusted(-4, -4, 4, 4)
        self._surface(p, C, bar, 10)
        icons = {"HUB": "app-window", "MIC": "mic-off" if self.muted else "mic", "STOP": "square",
                 "MORE": "chevron-right", "LESS": "chevron-left"}
        for i, (name, rect) in enumerate(zones):
            if i == self._zone:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_col(C.HOVER)); p.drawRoundedRect(rect, 7, 7)
            colour = C.RED if name == "MIC" and self.muted else C.PRI if i == self._zone else C.TEXT_MED
            theme.paint_icon(p, QRectF(rect.center().x() - 8, rect.center().y() - 8, 16, 16), icons[name], colour)
        p.setOpacity(1.0)

    # -- interaction ---------------------------------------------------------

    def _zone_at(self, pos) -> int:
        if self._hover < 0.3:
            return -1
        # Mouse positions arrive in device pixels; the zones are design
        # coordinates. Undo the paint transform rather than scaling every
        # rect, so the two can never disagree.
        pt = QPointF(pos)
        if self._scale != 1.0:
            pt = QPointF(pt.x() / self._scale, pt.y() / self._scale)
        for i, (_n, rect) in enumerate(self._zones()):
            if rect.contains(pt):
                return i
        return -1

    def _agent_zone_at(self, pos) -> int:
        """Index of the RUN button under `pos`, or -1.

        Unlike the orb's own zones this ignores hover state: the launcher is
        already open, so its buttons must stay clickable even when the pointer
        arrives straight onto one without crossing the orb first.
        """
        if self._agents_w <= 2:
            return -1
        pt = QPointF(pos)
        if self._scale != 1.0:
            pt = QPointF(pt.x() / self._scale, pt.y() / self._scale)
        for i, (_k, rect) in enumerate(self._agent_zones()):
            if rect.adjusted(-6, -6, 6, 6).contains(pt):
                return i
        return -1

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_from = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._moved = False
            self._caught = self.motion.mode == "free"       # stopped in flight: that click opens nothing
            self.motion.stop()
            e.accept()

    def mouseMoveEvent(self, e) -> None:
        zone = self._zone_at(e.position())
        if zone != self._zone:
            self._zone = zone
            self.setToolTip({0: "Open or close Jarvis", 1: "Microphone", 2: "Stop", 3: "Details"}.get(zone, ""))
            self.update()
        az = self._agent_zone_at(e.position())
        if az != self._agent_zone:
            self._agent_zone = az
            self.update()
        if self._drag_from is None:                      # it turns to face the pointer
            p, side = e.position() / self._scale, ORB_SIZE / 2
            if p.x() < ORB_SIZE:
                self._js(f"window.orb && window.orb.lookAt({p.x() / side - 1:.2f},{p.y() / side - 1:.2f})")
        if self._drag_from is not None and e.buttons() & Qt.MouseButton.LeftButton:
            target = e.globalPosition().toPoint() - self._drag_from
            if not self._moved:
                start = self.frameGeometry().topLeft()
                if (target - start).manhattanLength() > 4:
                    self._moved = True
                    self.motion.hold(self.x(), self.y(), orb_motion.MOUSE_LAG)
                    self._grip = "mouse"
                    self._js("window.orb && window.orb.grab('mouse')")
            if self._moved:
                self.motion.to(target.x(), target.y(), time.monotonic())
                self._start_glide()
            e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self._drag_from = None
        if self._moved:
            self.motion.let_go(time.monotonic())
            self._grip = ""
            self._js("window.orb && window.orb.grab('')")
            self._start_glide()
            return
        if getattr(self, "_caught", False):
            self.position_changed.emit(self.x(), self.y())
            return

        # The launcher sits over the area a stray click would otherwise read
        # as "open the hub", so it is checked first.
        az = self._agent_zone_at(e.position())
        if az >= 0:
            zones = self._agent_zones()
            if az < len(zones):
                self.agent_run_requested.emit(zones[az][0])
            return

        zone = self._zone_at(e.position())
        if self.pet and zone not in (0, 1, 2, 3):
            self.pet_clicked.emit()                  # a pet: click it to talk, by typing
            return
        if zone == 0:
            self.hub_toggled.emit()
        elif zone == 1:
            self.mute_toggled.emit()
        elif zone == 2:
            self.interrupt_requested.emit()
        elif zone == 3:
            self.toggle_expanded()
        else:
            self.hub_toggled.emit()

    def wheelEvent(self, e) -> None:
        """Scroll over the orb to resize it."""
        turn = e.angleDelta().y() / 120.0
        if turn:
            # only two hands can hold it open, so a wheel never does
            self.flash_gesture(self.pull(1.09 ** max(-4.0, min(4.0, turn)), may_open=False))
        e.accept()

    def mouseDoubleClickEvent(self, e) -> None:
        self.wake_requested.emit()

    def enterEvent(self, e) -> None:
        if self._tmr.interval() != 33:
            self._tmr.setInterval(33)                # hover fades in at full rate at once
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self._zone = -1
        self._js("window.orb && window.orb.lookAt(0,0)")

    def contextMenuEvent(self, e) -> None:
        C = _C()
        m = QMenu(self)
        m.setStyleSheet(f"""
            QMenu {{ background: {C.PANEL}; color: {C.TEXT}; border: 1px solid {C.BORDER_B}; border-radius: 8px; padding: 6px; }}
            QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 5px; }}
            QMenu::item:selected {{ background: {C.HOVER}; color: {C.WHITE}; }}
            QMenu::separator {{ height: 1px; background: {C.BORDER}; margin: 5px 4px; }}
        """)
        m.setFont(_F(9))
        m.addAction("Close Jarvis" if self.hub_open else "Open Jarvis",
                    self.hub_toggled.emit)
        m.addAction("Hide details" if self.expanded else "Show details",
                    self.toggle_expanded)
        m.addAction("Hide orb", lambda: self.set_hidden(True))
        m.addAction("Wake", self.wake_requested.emit)
        m.addAction("Microphone on" if self.muted else "Microphone off",
                    self.mute_toggled.emit)
        m.addAction("Stop speaking", self.interrupt_requested.emit)
        m.addSeparator()
        m.addAction("End meeting mode" if self.meeting else "Meeting mode", self.meeting_toggled.emit)
        m.addAction("End pet mode" if self.pet else "Pet mode", self.pet_toggled.emit)
        m.addAction(f"Graphics: {self.graphics_mode}", self.graphics_cycle.emit)
        m.addAction("Resume gestures" if self.gestures_paused else "Pause gestures", self.gestures_toggled.emit)
        m.addSeparator()
        m.addAction(f"Quit {self._name.capitalize()}", self.quit_requested.emit)
        m.exec(e.globalPos())
