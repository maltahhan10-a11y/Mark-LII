"""The floating layer: an always-on-top orb, and an edge glow for listening.

MARK LII normally runs with no window at all. What stays on screen is
`FloatingOrb` -- a small frameless, translucent, always-on-top widget that can
be dragged with the mouse or with a bare-hand pinch, and that opens the full
hub only when asked. Everything else (voice, tools, integrations, the remote
dashboard) runs whether or not the hub window exists, because the backend only
ever talks to the `JarvisUI` facade.

`ScreenGlow` is the second half: a click-through, full-screen border that
breathes colour around the edges of the display while the assistant is
listening, in the manner of the Apple Intelligence indicator.

ENHANCEMENTS (Mark LII Rev-2):
 - FloatingOrb: holographic hex-grid background panel, plasma core with
   chromatic aberration highlight, neural-web particle connections, multi-layer
   depth rings with parallax offset, spectral waveform bars, refraction lens flare
 - ScreenGlow: multi-band spectral aurora (5 independent depth layers), each
   layer sweeps at a different rate so the edge reads as volumetric light, not
   a flat stripe
"""
from __future__ import annotations

import json

import math
from pathlib import Path
from hub_fonts import F as _F
import random
import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor, QConicalGradient, QCursor, QFont, QImage, QLinearGradient,
    QPainter, QPainterPath, QPen, QRadialGradient,
)
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

from core import look   # noqa: E402
from core.look import ORB_FOOT, ORB_SIZE   # noqa: E402  (the start-up screen draws round the same box)
PANEL_W = 246           # the expanded side panel
AGENTS_W = 300          # the agent launcher
AGENT_ROW = 58          # one agent sub-panel
AGENT_PAD = 12
GLOW_BAND = 110.0       # thickness of the screen-edge aurora, in px (widened for depth)
GLOW_LAYERS = 5         # independent depth bands — each sweeps at a different rate

# Per-agent accent colours for the launcher cards. Each agent reads in its own
# theme so the rack reads as a crew of specialists, not a menu of clones.
_AGENT_THEMES = {
    "plan":    "#00d4ff",   # Planner  — cyan
    "blender": "#00ff88",   # Builder  — green
    "scan":    "#ffcc00",   # Face scan — gold
    "monitor": "#5ab8cc",   # Watch    — steel blue
    "dev":     "#ff6b00",   # Dev      — orange
    "status":  "#007a99",   # System   — dim cyan
}

# The orb is painted at ORB_SIZE and then scaled, so every dimension in this
# file stays a design coordinate and only two places know about the zoom: the
# transform in paintEvent and the inverse in _zone_at.
ORB_SCALE_MIN = 0.55
ORB_SCALE_MAX = 2.60

# Fallback accent for the glow when the configured colour is not valid.
_AURORA_BASE = "#00d4ff"


_parts_live: dict = {}
_hud_style = ["exploded"]
HUD_STYLES = ("exploded", "clean", "full")


def hud_style() -> str:
    """"exploded" (the Helix Core, which can open up into its twelve layers), "clean" (one status ring) or "full" (the whole instrument)."""
    return _hud_style[0]


def set_hud_style(style: str) -> str:
    s = str(style).lower()
    _hud_style[0] = s if s in HUD_STYLES else HUD_STYLES[0]
    return _hud_style[0]


def reactor_page(which: str) -> Path:
    """The page that draws the reactor: the Helix Core is one of its own, the other two looks share theirs."""
    folder = Path(__file__).resolve().parent / "orb3d"
    new = folder / "exploded.html"
    return new if hud_style() == "exploded" and new.exists() and (folder / "exploded.js").exists() else folder / f"{which}.html"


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


def bands_js(page: str, bands) -> str:
    """The call that hands a page his voice as eighteen levels; pages without cells have no setBands."""
    return f"window.{page}.setBands && window.{page}.setBands({json.dumps(bands)})" if bands else "0"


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
            self._tmr.start(28)      # ~36 fps for smoother depth animation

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
                self._tmr.start(28)

    # -- animation -----------------------------------------------------------

    def _step(self) -> None:
        self._amp *= 0.84
        self._amp_disp += (self._amp - self._amp_disp) * 0.30
        target = max(self._target, 0.55 if getattr(self, "_music", 0.0) > 0.02 else 0.0)
        self._level += (target - self._level) * 0.12

        spd_idx = 1 if self._speaking else 0
        for i in range(GLOW_LAYERS):
            spd = self._layer_speeds[i][spd_idx]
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
        p = QPainter(self)              # ended here, always: one left open takes the app down
        try:
            self._paint_all(p)
        finally:
            p.end()

    def _paint_all(self, p: QPainter) -> None:
        """Multi-band spectral aurora: GLOW_LAYERS independent depth passes.

        Each layer has its own phase, band width, and opacity envelope. Outer
        layers are wide and faint (ambient bloom); inner layers are narrow and
        bright (the hot edge). Together they create a sense of depth that a
        single-layer gradient cannot.
        """
        if self._level <= 0.005:
            return
        if not p.isActive():
            return

        W, H = self.width(), self.height()
        if W <= 0 or H <= 0:
            return
        scale = min(1.0, 400.0 / max(W, H))      # a soft glow: 400 px is plenty
        lw, lh = max(int(W * scale), 8), max(int(H * scale), 8)

        amp = self._amp_disp
        base_strength = self._level * (0.52 + 0.48 * amp)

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
    pet_clicked = pyqtSignal()          # pet mode: a click opens the chat panel
    pet_toggled = pyqtSignal()
    core_requested = pyqtSignal(bool)   # open the reactor up, or put it together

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
        self.pet = False                    # desktop-pet mode: quiet, click to chat
        self._gaze_sent = (9.0, 9.0)
        self.graphics_mode = "auto"
        self.gestures_paused = False
        self.gesture_hint = ""          # transient gesture readout
        self.timer_text = ""            # the running countdown, e.g. "⏱ PASTA 04:59"
        self._gesture_until = 0.0
        self.caption = ""               # what he is hearing right now, faint, so you can see he heard you
        self._caption_until = 0.0

        self.expanded = False
        self.agents_mode = False
        self._agents_w = 0.0            # animated 0 -> AGENTS_W
        self._agents: list = []         # [(key, name, description)]
        self._agent_zone = -1           # hovered RUN button, -1 = none
        self._agent_busy: set = set()   # keys currently working
        self._scale = 1.0               # live zoom, driven by the two-hand pinch
        self._panel_w = 0.0             # animated 0 -> PANEL_W
        self._agent_accents: dict[str, str] = {}   # key -> accent hex
        self._apply_size()
        self._log: list[str] = []       # last few activity lines, newest last

        # Gesture readiness
        self.hands_seen = 0
        self.hand_pose = ""
        self._tint = 0.0
        self._pose_tint = 0.0

        self._tick = 0
        self._spin = 0.0
        self._spin2 = 140.0
        self._spin3 = 70.0              # third arc layer (new depth ring)
        self._aurora = 0.0
        self._flare = 0.0
        self._hover = 0.0
        self._core = 1.0
        self._amp = 0.0
        self._amp_disp = 0.0
        self._pulses: list[float] = []
        self._sparks: list[list[float]] = []
        self._energy: list[list[float]] = []
        self._rings: list[list[float]] = []
        self._bars = [0.0] * 44

        # Neural-web node graph: [x, y, vx, vy, life] nodes that drift around
        # the orb body and connect to nearby neighbours with faint lines,
        # giving the glass sphere a "live neural network" texture.
        self._web_nodes: list[list[float]] = []

        # Hex-grid cells for the expanded panel background — [col, row, phase]
        # Each cell pulses at a slightly different rate for a data-scan effect.
        self._hex_cells: list[list[float]] = []
        self._hex_built = False         # built lazily on first panel open

        # Chromatic lens flare: [angle, radius, life, size] points that orbit
        # just inside the rim and leave short colour trails, creating the
        # impression of light refracting through a glass sphere.
        self._lens_flares: list[list[float]] = []

        # Depth ring offsets: three arcs at slightly different radii and
        # speeds create a parallax illusion of a hollow sphere.
        self._depth_rings = [
            [0.0, 0.88, 1.5, 1.0],     # [phase, radius_frac, speed, alpha]
            [120.0, 0.82, -1.1, 0.7],
            [240.0, 0.76, 0.7, 0.5],
        ]

        self._drag_from = None
        self._moved = False
        self._zone = -1

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(33)   # 30 fps — was 16 ms (62 fps), halving paint calls

    # -- API -----------------------------------------------------------------

    # ── the 3D sphere ──────────────────────────────────────────────────────
    # The sphere itself is rendered by Three.js in a transparent, click-
    # through web view sitting over the orb rect; everything around it --
    # hit zones, panels, agents, the log -- stays QPainter, so drag, hover
    # and every existing interaction are untouched. WebGL is GPU-rendered
    # and runs its own frame loop, so this costs the Qt thread nothing per
    # frame; Python only sends state changes and the audio level. With no
    # WebEngine the 2D paint below carries on exactly as before.

        self._init_3d()

    def _init_3d(self) -> None:
        self._orb3d = None
        try:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtGui import QColor as _QC
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            html = reactor_page("orb")
            if not html.exists():
                return
            v = QWebEngineView(self)
            v.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            v.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            v.setStyleSheet("background: transparent")
            v.page().setBackgroundColor(_QC(0, 0, 0, 0))
            v.loadFinished.connect(lambda ok: ok and (self._js(
                f"window.orb && (window.orb.setState({self.state.lower()!r}),"
                f" window.orb.setMuted({str(bool(self.muted)).lower()}),"
                f" window.orb.setPet && window.orb.setPet({str(bool(self.pet)).lower()}),"
                f" window.orb.setStyle && window.orb.setStyle({hud_style()!r}))"),
                setattr(self, "_accent_sent", None), self._sync_accent(), self._plugins_ready()))
            from hub_web import watch
            watch(v, "orb")
            v.setUrl(QUrl.fromLocalFile(str(html)))
            v.lower()                                  # panels paint over it
            self._orb3d = v
            self._place_3d()
        except Exception as exc:
            print(f"[Orb] 3D layer unavailable ({exc}); using 2D")
            self._orb3d = None

    def use_page(self, html: Path) -> None:
        """Change the look while running: another page in the same view. loadFinished sends the state again."""
        if self._orb3d is not None:
            from PyQt6.QtCore import QUrl
            self._place_3d()
            self._orb3d.setUrl(QUrl.fromLocalFile(str(html)))

    def _plugins_ready(self) -> None:
        from core import plugin_host
        plugin_host.page_ready("orb", self._js)

    def _place_3d(self) -> None:
        if self._orb3d is None:
            return
        r = self._orb_rect()
        # Room for the halo and outer ring. The Helix Core measures itself against its own window, so
        # it gets exactly this one's square: nothing is cut off and its centre is the window's.
        pad = r.x() if hud_style() == "exploded" else 26
        s = self._scale
        self._orb3d.setGeometry(int((r.x() - pad) * s), int((r.y() - pad) * s),
                                int((r.width() + 2 * pad) * s), int((r.height() + 2 * pad) * s))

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
            pri = _C().PRI
        except Exception:
            return
        pri = look.glow(pri, hud_style())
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
        """GUI thread: open the reactor into its layers and leave it open, or put it together.
        The other looks have no layers to leave open; they play their show instead."""
        on = str(bool(on)).lower()
        self._js(f"window.orb && (window.orb.isApart ? window.orb.explode({on}) : {on} && window.orb.assemble('CORE'))")

    def set_state(self, state: str) -> None:
        self._js(f"window.orb && window.orb.setState({state.lower()!r})")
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

    voice_bands = None                               # eighteen levels of his voice while he talks (core/voice_bands.py)

    def set_pet(self, on: bool) -> None:
        """Desktop-pet look: bobbing, blinking, eyes on the cursor (orb.html setPet)."""
        self.pet = bool(on)
        self._gaze_sent = (9.0, 9.0)
        self._js(f"window.orb && window.orb.setPet && window.orb.setPet({str(self.pet).lower()})")

    def _push_gaze(self) -> None:
        """Pet mode: where the cursor is, relative to the orb, -1..1 (~8 Hz, only on change)."""
        from PyQt6.QtGui import QCursor
        c = self.mapToGlobal((self._orb_rect().center() * self._scale).toPoint())
        d = QCursor.pos() - c
        gx = round(max(-1.0, min(1.0, d.x() / 600.0)), 2)
        gy = round(max(-1.0, min(1.0, d.y() / 600.0)), 2)
        if abs(gx - self._gaze_sent[0]) + abs(gy - self._gaze_sent[1]) >= 0.04:
            self._gaze_sent = (gx, gy)
            self._js(f"window.orb && window.orb.setGaze && window.orb.setGaze({gx}, {gy})")

    def set_timer_text(self, text: str) -> None:
        if text != self.timer_text:
            self.timer_text = text
            self.update()

    def set_caption(self, text: str) -> None:
        self.caption = " ".join(str(text or "").split())
        self._caption_until = time.time() + 3.0
        self.update()

    def flash_gesture(self, text: str) -> None:
        self.gesture_hint = text[:1].upper() + text[1:]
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
        # Give each agent its theme colour so the rack reads as a crew.
        try:
            from ui import C as _C
            _fallback = _C.PRI
        except Exception:
            _fallback = "#00d4ff"
        self._agent_accents = {
            key: _AGENT_THEMES.get(key, _fallback)
            for key, _name, _desc in self._agents
        }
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

    def push_log(self, text: str) -> None:
        """Feed one activity line to the expanded panel."""
        line = " ".join(str(text).split())
        if not line:
            return
        self._log.append(line)
        del self._log[:-6]

    def setVisible(self, on: bool) -> None:
        # A frameless tool window of fixed size comes up 20 points too high the first time macOS
        # shows it (the height of the title bar it does not have), which left the start-up rings
        # centred below the orb. Put it back where it was placed.
        spot = self.pos()
        super().setVisible(on)
        if on and self.pos() != spot:
            self.move(spot)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        # Re-assert the level every time: macOS resets it when a window is
        # re-shown, and a Qt::Tool panel would otherwise sink back under
        # full-screen apps.
        raise_above_menubar(self)

    def nudge(self, dx: int, dy: int) -> None:
        """Move by a pixel delta, clamped to the screen. Used by pinch-drag."""
        g = self.geometry()
        self._move_to(g.x() + int(dx), g.y() + int(dy))

    def _move_to(self, x: int, y: int) -> None:
        scr = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if scr is not None:
            a = scr.availableGeometry()
            x = max(a.left() - 12, min(x, a.right() - self.width() + 12))
            y = max(a.top() - 12, min(y, a.bottom() - self.height() + 12))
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
            self._js(f"window.orb && (window.orb.setLevel({lv}), {bands_js('orb', self.voice_bands)})")
        if self._tick % 10 == 0:                     # 3 Hz is plenty for a theme change
            self._sync_accent()
        if self.pet and self._tick % 4 == 0:
            self._push_gaze()

        speaking = self.state == "SPEAKING"
        boost = 1.0 + amp * 1.6
        self._spin  = (self._spin  + (1.6 if speaking else 0.55) * boost) % 360
        self._spin2 = (self._spin2 - (1.1 if speaking else 0.38) * boost) % 360
        self._spin3 = (self._spin3 + (0.6 if speaking else 0.20) * boost) % 360
        self._aurora = (self._aurora + (0.010 if self._listening else 0.004)) % 1.0
        self._flare *= 0.90

        tgt_hover = 1.0 if self.underMouse() else 0.0
        self._hover += (tgt_hover - self._hover) * 0.20

        self._tint     += ((1.0 if self.hands_seen else 0.0) - self._tint)     * 0.10
        self._pose_tint += ((1.0 if self.hand_pose else 0.0) - self._pose_tint) * 0.14

        tgt_core = 1.0 + amp * (0.16 if speaking else 0.08)
        if self.muted:
            tgt_core = 0.90
        self._core += (tgt_core - self._core) * 0.24

        # The 2D sphere's particles, rings and bars: only when it is the 2D sphere
        # being drawn. With the 3D orb they were simulated 30 times a second and
        # never painted.
        if getattr(self, "_orb3d", None) is None:
            rad = ORB_SIZE * 0.5

            # ── Sonar pulses (max 2, cheap) ──────────────────────────────────
            lim = ORB_SIZE * 0.52
            spd = 1.4 if (speaking or amp > 0.05) else 0.65
            self._pulses = [r + spd for r in self._pulses if r + spd < lim]
            if len(self._pulses) < 2 and random.random() < (0.06 if speaking else 0.018):
                self._pulses.append(ORB_SIZE * 0.15)

            # ── Orbiting sparks (hard cap 6/4) ───────────────────────────────
            cap = 6 if speaking else 4
            if len(self._sparks) < cap and random.random() < 0.18:
                self._sparks.append([
                    random.uniform(0, 360),
                    random.uniform(ORB_SIZE * 0.24, ORB_SIZE * 0.42),
                    random.uniform(0.5, 2.0) * (1 if random.random() < 0.7 else -1),
                    1.0,
                ])
            self._sparks = [
                [s[0] + s[2] * boost, s[1], s[2], s[3] - 0.010]
                for s in self._sparks if s[3] > 0
            ]

            # ── Energy particles (hard cap 8/4) ──────────────────────────────
            want = 8 if speaking else 4
            # Advance existing
            self._energy = [
                e for e in (
                    [e[0] + e[2], e[1] + e[3], e[2], e[3], e[4] - 0.010, e[5]]
                    for e in self._energy
                ) if e[4] > 0 and abs(e[0]) < rad * 1.1 and abs(e[1]) < rad * 1.1
            ]
            # Spawn only one per step to avoid burst allocation
            if len(self._energy) < want:
                ang = random.uniform(0, 360)
                rr = rad * random.uniform(0.82, 0.94)
                self._energy.append([
                    rr * math.cos(math.radians(ang)),
                    rr * math.sin(math.radians(ang)),
                    -math.cos(math.radians(ang)) * random.uniform(0.06, 0.14),
                    -math.sin(math.radians(ang)) * random.uniform(0.06, 0.14),
                    random.uniform(0.7, 1.0),
                    random.uniform(1.2, 2.2),
                ])

            # ── Micro-rings (max 2, no dash pattern in step) ─────────────────
            if len(self._rings) < 2 and random.random() < (0.08 if speaking else 0.03):
                self._rings.append([
                    rad * random.uniform(0.72, 0.82),
                    random.uniform(0, 360),
                    random.uniform(0.4, 1.0) * (1 if random.random() < 0.7 else -1),
                    1.0,
                ])
            self._rings = [
                [r[0] + r[2] * 0.4, r[1] + r[2] * 2.5, r[2], r[3] - 0.010]
                for r in self._rings if r[3] > 0 and r[0] < rad * 1.5
            ]

            # ── Depth rings ───────────────────────────────────────────────────
            for dr in self._depth_rings:
                dr[0] = (dr[0] + dr[2] * boost * 0.35) % 360

            # ── Waveform bars (every other tick to halve update cost) ─────────
            if self._tick % 2 == 0:
                for i in range(len(self._bars)):
                    target = amp * random.uniform(0.4, 1.0) if not self.muted else 0.01
                    self._bars[i] += (target - self._bars[i]) * 0.25

        if self.gesture_hint and time.time() > self._gesture_until:
            self.gesture_hint = ""
        if self.caption and time.time() > self._caption_until:
            self.caption = ""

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

        if getattr(self, "_orb3d", None) is not None:
            # The sphere animates itself on the GPU. The QPainter chrome only
            # changes when something visible moves: a hover fading, a panel
            # sliding, a gesture hint showing, the state text. Repainting it
            # thirty times a second at rest was most of the orb's CPU cost
            # while JARVIS was busy with the camera and the microphone.
            moving = (abs(self._hover - tgt_hover) > 0.01
                      or abs(self._panel_w - target_w) > 0.5
                      or abs(self._agents_w - target_a) > 0.5
                      or bool(self.gesture_hint))
            if moving or self._tick % 15 == 0:          # slow heartbeat for the status text
                self.update()
            # Nothing on the chrome moving and no sound: tick at 10 Hz, not 30.
            # A hover, a panel or a gesture hint brings it straight back.
            idle = not moving and tgt_hover == 0.0 and self._amp_disp < 0.01 and self._flare < 0.02
            want = 100 if idle else 33
            if self._tmr.interval() != want:
                self._tmr.setInterval(want)
            return

        self.update()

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

    def set_scale(self, scale: float) -> float:
        try:
            scale = float(scale)
        except (TypeError, ValueError):
            return self._scale
        if not math.isfinite(scale):
            return self._scale
        scale = max(ORB_SCALE_MIN, min(ORB_SCALE_MAX, scale))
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
            out.append((key, QRectF(x0 + w - 60, y + 14, 44, 22)))
            y += AGENT_ROW
        return out

    def _zones(self) -> list[tuple[str, QRectF]]:
        y = ORB_SIZE + 6
        w = (ORB_SIZE - 14) / 4
        names = ("HUB", "MIC", "STOP", "LESS" if self.expanded else "MORE")
        return [
            (n, QRectF(7 + i * w, y, w - 3, 20)) for i, n in enumerate(names)
        ]

    # -- paint ---------------------------------------------------------------

    def paintEvent(self, _) -> None:
        p = QPainter(self)              # ended here, always: one left open takes the app down
        try:
            self._paint_all(p)
        finally:
            p.end()

    def _paint_all(self, p: QPainter) -> None:
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._scale != 1.0:
            p.scale(self._scale, self._scale)
        C = _C()

        r = self._orb_rect()
        cx, cy = r.center().x(), r.center().y()
        rad = r.width() / 2
        amp = self._amp_disp
        speaking = self.state == "SPEAKING"
        accent = _col(C.ACC if speaking else (C.MUTED_C if self.muted else C.PRI))

        if getattr(self, "_orb3d", None) is not None:
            # The sphere is the web view's job; jump to the chrome around it.
            self._paint_chrome(p, C, accent, cx, cy, rad)
            return

        # ── 1. Outer halo (single radial gradient) ────────────────────────
        lift = 28 * self._tint
        halo = QRadialGradient(QPointF(cx, cy), rad * 2.0)
        halo.setColorAt(0.0, _col(accent.name(), int(65 + 85 * amp + lift)))
        halo.setColorAt(0.50, _col(accent.name(), int(22 + 35 * amp)))
        halo.setColorAt(1.0,  _col(accent.name(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF(cx, cy), rad * 2.0, rad * 2.0)

        # ── 2. Aurora rim ring ────────────────────────────────────────────
        self._paint_aurora_ring(p, cx, cy, rad, accent)

        # ── 2b. Readiness collar ──────────────────────────────────────────
        if self._tint > 0.01:
            self._paint_ready_collar(p, cx, cy, rad, accent)

        # ── 3. Depth rings (2 plain dashed circles, no per-ring gradient) ─
        p.setBrush(Qt.BrushStyle.NoBrush)
        for dr in self._depth_rings[:2]:          # only first two — skip third
            phase, r_frac, _spd, base_alpha = dr
            rr = rad * r_frac
            a = int(base_alpha * (38 + 45 * amp))
            if a < 3:
                continue
            pen = QPen(_col(accent.name(), min(255, a)), 0.7)
            pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawEllipse(QPointF(cx, cy), rr, rr)

        # ── 4. Glass body ─────────────────────────────────────────────────
        body = QRadialGradient(QPointF(cx - rad * 0.28, cy - rad * 0.32), rad * 1.7)
        body.setColorAt(0.0, _col("#0b2c3a", 234))
        body.setColorAt(0.55, _col(C.PANEL, 226))
        body.setColorAt(1.0, _col("#00060a", 240))
        p.setBrush(body)
        p.setPen(QPen(_col(accent.name(), 155), 1.2))
        p.drawEllipse(QPointF(cx, cy), rad * 0.87, rad * 0.87)

        # ── 5. Instrument ticks (36 instead of 72) ────────────────────────
        p.save()
        p.translate(cx, cy)
        p.rotate(self._spin)
        for i in range(36):
            major = i % 3 == 0
            a = int((145 if major else 55) * (0.5 + 0.5 * self._core))
            p.setPen(QPen(_col(accent.name(), a), 1.4 if major else 0.8))
            r0 = rad * (0.90 if major else 0.94)
            p.drawLine(QPointF(r0, 0), QPointF(rad, 0))
            p.rotate(10)          # 10° steps → 36 ticks
        p.restore()

        # ── 6. Single counter-rotating arc bracket ────────────────────────
        p.save()
        p.translate(cx, cy)
        p.rotate(self._spin2)
        p.setPen(QPen(_col(accent.name(), 175), 1.8))
        arc_r = rad * 0.78
        arc = QRectF(-arc_r, -arc_r, arc_r * 2, arc_r * 2)
        for start in (0, 120, 240):
            p.drawArc(arc, int((start + 8) * 16), int(55 * 16))
        p.restore()

        # ── 7. Sonar pulses ───────────────────────────────────────────────
        p.setBrush(Qt.BrushStyle.NoBrush)
        for pr in self._pulses:
            frac = 1.0 - (pr / (rad * 1.6))
            p.setPen(QPen(_col(accent.name(), int(90 * max(frac, 0.0))), 1.1))
            p.drawEllipse(QPointF(cx, cy), pr, pr)

        # ── 8. Waveform ring (pre-computed trig, 24 bars) ─────────────────
        # Pre-compute angles once per paint so we're not calling math.radians
        # 44 times per frame. 24 bars is plenty for a responsive waveform.
        n = 24
        ribbon_stops = aurora_ribbon(accent.name())
        step_ang = 2 * math.pi / n
        base_ang = -math.pi / 2 + math.radians(self._spin * 0.15)
        r0_w = rad * 0.64
        for i, v in enumerate(self._bars[:n]):
            ang = base_ang + i * step_ang
            cos_a, sin_a = math.cos(ang), math.sin(ang)
            r1_w = r0_w + rad * (0.04 + v * 0.24)
            ri = int((i / n + self._aurora) % 1.0 * (len(ribbon_stops) - 1))
            bar_col = ribbon_stops[ri]
            p.setPen(QPen(bar_col if v > 0.04 else _col(accent.name(), 45), 1.8))
            p.drawLine(
                QPointF(cx + cos_a * r0_w, cy + sin_a * r0_w),
                QPointF(cx + cos_a * r1_w, cy + sin_a * r1_w),
            )

        # ── 9. Core ───────────────────────────────────────────────────────
        core_r = rad * 0.26 * self._core
        core = QRadialGradient(QPointF(cx, cy), core_r * 2.0)
        core.setColorAt(0.0, _col("#ffffff", 242))
        core.setColorAt(0.28, _col(accent.name(), 210))
        core.setColorAt(0.65, _col(accent.name(), 68))
        core.setColorAt(1.0,  _col(accent.name(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(core)
        p.drawEllipse(QPointF(cx, cy), core_r * 2.0, core_r * 2.0)

        # Specular lens (single, no chromatic aberration split)
        lens_r = core_r * 0.60
        lens = QRadialGradient(
            QPointF(cx - lens_r * 0.40, cy - lens_r * 0.48), lens_r
        )
        lens.setColorAt(0.0, _col("#ffffff", int(145 + 90 * amp)))
        lens.setColorAt(1.0, _col("#ffffff", 0))
        p.setBrush(lens)
        p.drawEllipse(
            QPointF(cx - lens_r * 0.34, cy - lens_r * 0.42),
            lens_r * 0.68, lens_r * 0.68
        )

        # Nucleus
        nuc_r = core_r * (0.28 + 0.10 * amp)
        p.setBrush(_col("#ffffff", int(200 + 55 * amp)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), nuc_r, nuc_r)

        # ── 10. Sparks (max 6) ────────────────────────────────────────────
        for ang, rr, _spd, life in self._sparks:
            a = math.radians(ang)
            p.setBrush(_col(accent.name(), int(185 * life)))
            p.drawEllipse(
                QPointF(cx + math.cos(a) * rr, cy + math.sin(a) * rr), 1.5, 1.5
            )

        # ── 11. Energy particles (max 8) ──────────────────────────────────
        for ex, ey, _vx, _vy, life, size in self._energy:
            p.setBrush(_col(accent.name(), int(130 * life)))
            p.drawEllipse(QPointF(cx + ex, cy + ey), size * 0.45, size * 0.45)

        # ── 12. Micro-rings (max 2, plain pen) ────────────────────────────
        for rr, _ph, _spd, life in self._rings:
            p.setPen(QPen(_col(accent.name(), int(80 * life)), 0.7))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), rr, rr)

        self._paint_chrome(p, C, accent, cx, cy, rad)

    def _paint_chrome(self, p, C, accent, cx, cy, rad) -> None:
        """Everything that is not the sphere: marker, zones, panels, agents."""
        # ── 13. Hub-open marker ───────────────────────────────────────────
        if self.hub_open:
            p.setBrush(_col(C.GREEN, 215))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(cx, cy - rad * 1.02), 3.0, 3.0)

        # ── 14. Status + action zones ─────────────────────────────────────
        self._paint_footer(p, C, accent)

        # ── 15. Expanded side panel ───────────────────────────────────────
        if self._panel_w > 2:
            self._paint_panel(p, C, accent)

        # ── 16. Agent launcher ────────────────────────────────────────────
        if self._agents_w > 2:
            self._paint_agents(p, C, accent)

    def _paint_ready_collar(self, p: QPainter, cx, cy, rad, accent) -> None:
        """Dashed while a hand is merely seen, solid while a pose is held."""
        t, pt = self._tint, self._pose_tint
        r = rad * 1.14

        # Soft wash so the change is felt even out of the corner of the eye.
        wash = QRadialGradient(QPointF(cx, cy), r * 1.35)
        wash.setColorAt(0.0, _col(accent.name(), 0))
        wash.setColorAt(0.72, _col(accent.name(), int(18 * t + 22 * pt)))
        wash.setColorAt(1.0, _col(accent.name(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(wash)
        p.drawEllipse(QPointF(cx, cy), r * 1.35, r * 1.35)

        # The collar. Dashes close up as a pose engages, so "seen" and
        # "holding something" are distinguishable at a glance.
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(_col(accent.name(), int(58 * t + 112 * pt)), 1.5 + 0.9 * pt)
        if pt < 0.75:
            pen.setStyle(Qt.PenStyle.CustomDashLine)
            gap = 3.5 - 3.0 * pt
            pen.setDashPattern([2.0 + 5.0 * pt, max(gap, 0.5)])
        p.setPen(pen)
        p.drawEllipse(QPointF(cx, cy), r, r)


    def _paint_agents(self, p: QPainter, C, accent) -> None:
        """One sub-panel per agent, themed by role with a status ring that
        pulses while working and glows steady when idle.

        Each card wears its own accent colour (_AGENT_THEMES) so the rack reads
        as a crew of specialists rather than a menu of clones. A lit bar down
        the left edge brightens when the agent is working; a dot beside the
        status word pulses at the same rate. The RUN button takes the agent's
        theme colour when hovered.
        """
        w = self._agents_w
        x0 = ORB_SIZE - 6
        outer = QRectF(x0, 10, w - 10, self._design_height() - 20)
        if outer.width() < 12:
            return
        p.setOpacity(min(1.0, w / AGENTS_W))

        shell = QPainterPath()
        shell.addRoundedRect(outer, 8, 8)
        p.fillPath(shell, _col(C.PANEL, 238))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_col(accent.name(), 135), 1.0))
        p.drawPath(shell)

        tx = outer.x() + AGENT_PAD
        tw = outer.width() - AGENT_PAD * 2
        y = outer.y() + 9

        p.setFont(_F(8, QFont.Weight.Bold))
        p.setPen(_col(accent.name(), 242))
        p.drawText(QRectF(tx, y, tw, 14), Qt.AlignmentFlag.AlignLeft, "\u25c8 AGENTS")
        p.setFont(_F(6))
        p.setPen(_col(C.TEXT_DIM, 190))
        p.drawText(QRectF(tx, y + 1, tw, 12), Qt.AlignmentFlag.AlignRight,
                   f"{len(self._agents)} READY")
        y += 16
        p.setPen(QPen(_col(C.BORDER, 210), 1.0))
        p.drawLine(QPointF(tx, y), QPointF(tx + tw, y))
        y += 8

        zones = dict(self._agent_zones())
        for i, (key, name, desc) in enumerate(self._agents):
            hot = (i == self._agent_zone)
            busy = key in self._agent_busy
            acol = QColor(self._agent_accents.get(key, accent.name()))
            card = QRectF(tx - 3, y, tw + 6, AGENT_ROW - 8)

            sub = QPainterPath()
            sub.addRoundedRect(card, 6, 6)
            p.fillPath(sub, _col(acol.name(), 30 if hot else 14))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_col(acol.name(), 150 if hot else 70), 1.0))
            p.drawPath(sub)

            # Lit bar down the left edge: bright when working, dim when idle.
            bar_a = 235 if busy else 120
            if hot:
                bar_a = min(255, bar_a + 20)
            p.fillRect(QRectF(card.x() + 1.5, card.y() + 6, 2.0, card.height() - 12),
                       _col(acol.name(), bar_a))

            ix = card.x() + 10
            iw = card.width() - 20

            p.setFont(_F(7, QFont.Weight.Bold))
            p.setPen(_col(C.TEXT, 245))
            p.drawText(QRectF(ix, card.y() + 5, iw - 54, 12),
                       Qt.AlignmentFlag.AlignLeft, name[:18])

            p.setPen(QPen(_col(C.BORDER, 120), 1.0))
            p.drawLine(QPointF(ix, card.y() + 19), QPointF(ix + iw - 54, card.y() + 19))

            p.setFont(_F(6))
            p.setPen(_col(C.TEXT_DIM, 220))
            p.drawText(QRectF(ix, card.y() + 22, iw - 54, 11),
                       Qt.AlignmentFlag.AlignLeft, desc[:32])

            # Status dot: pulsing while working, steady when idle.
            dot_a = int(200 + 55 * math.sin(self._tick * 0.2)) if busy else 120
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_col(acol.name(), dot_a))
            p.drawEllipse(QPointF(ix + iw - 40, card.y() + 11), 3, 3)

            p.setPen(_col(acol.name() if busy else C.TEXT_DIM, 230 if busy else 150))
            p.drawText(QRectF(ix, card.y() + 33, iw - 54, 11),
                       Qt.AlignmentFlag.AlignLeft,
                       ("\u25cf WORKING" if busy else "\u25cb IDLE"))

            run = zones.get(key)
            if run is not None:
                rp = QPainterPath()
                rp.addRoundedRect(run, 4, 4)
                p.fillPath(rp, _col(acol.name(), 215 if hot else 110))
                p.setFont(_F(7, QFont.Weight.Bold))
                p.setPen(_col("#05070c" if hot else C.TEXT, 250))
                p.drawText(run, Qt.AlignmentFlag.AlignCenter,
                           "\u2022\u2022\u2022" if busy else "RUN")
            y += AGENT_ROW
        p.setOpacity(1.0)

    def _paint_panel(self, p: QPainter, C, accent) -> None:
        """The expanded readout: state, gesture channel, recent activity.

        The background now uses a faint hexagonal grid with per-cell pulse
        animation, matching the futuristic data-scan aesthetic of the hub.
        """
        w = self._panel_w
        x0 = ORB_SIZE - 6
        rect = QRectF(x0, 16, w - 10, ORB_SIZE - 32)
        if rect.width() < 12:
            return
        p.setOpacity(min(1.0, w / PANEL_W))

        body = QPainterPath()
        body.addRoundedRect(rect, 7, 7)
        p.fillPath(body, _col(C.PANEL, 232))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_col(accent.name(), 125), 1.0))
        p.drawPath(body)

        # Hex-grid background texture
        p.save()
        p.setClipPath(body)
        hex_r = 9.0
        hex_h = hex_r * math.sqrt(3)
        cols = int(rect.width() / (hex_r * 1.5)) + 2
        rows = int(rect.height() / hex_h) + 2
        for gc in range(cols):
            for gr in range(rows):
                hx = rect.x() + gc * hex_r * 1.5
                hy = rect.y() + gr * hex_h + (hex_h * 0.5 if gc % 2 else 0)
                pulse = 0.5 + 0.5 * math.sin(self._tick * 0.04 + gc * 0.7 + gr * 1.1)
                alpha = int(12 + 10 * pulse)
                hex_path = QPainterPath()
                for k in range(6):
                    ang = math.radians(60 * k - 30)
                    px = hx + hex_r * 0.82 * math.cos(ang)
                    py = hy + hex_r * 0.82 * math.sin(ang)
                    if k == 0:
                        hex_path.moveTo(QPointF(px, py))
                    else:
                        hex_path.lineTo(QPointF(px, py))
                hex_path.closeSubpath()
                p.setPen(QPen(_col(accent.name(), alpha), 0.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(hex_path)
        p.restore()

        pad = 11.0
        tx = rect.x() + pad
        tw = rect.width() - pad * 2
        y = rect.y() + pad

        p.setFont(_F(7, 600))
        p.setPen(_col(C.TEXT, 240))
        p.drawText(QRectF(tx, y, tw, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._name.title() if self._name != "JARVIS" else self._name)
        y += 18
        p.setPen(QPen(_col(C.BORDER, 200), 1.0))
        p.drawLine(QPointF(tx, y), QPointF(tx + tw, y))
        y += 8

        p.setFont(_F(6))
        rows_data = [("State", "Microphone off" if self.muted else str(self.state).capitalize()),
                     ("Hub", "Open" if self.hub_open else "Closed")]
        if self.hands_seen:
            rows_data.append(("Hand", (self.hand_pose or "ready").capitalize()))
        for key, val in rows_data:
            p.setPen(_col(C.TEXT_DIM, 230))
            p.drawText(QRectF(tx, y, 62, 15), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, key)
            p.setPen(_col(C.TEXT, 240))
            p.drawText(QRectF(tx + 64, y, tw - 64, 15), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, str(val)[:22])
            y += 16

        y += 4
        avail = int((rect.bottom() - pad - y) // 15)
        for line in self._log[-max(avail, 0):]:
            p.setPen(_col(C.TEXT_MED, 225))
            p.drawText(QRectF(tx, y, tw, 15), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, int(tw)))
            y += 15
        if not self._log:
            p.setPen(_col(C.TEXT_DIM, 170))
            p.drawText(QRectF(tx, y, tw, 15), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Nothing yet")
        p.setOpacity(1.0)

    def _paint_aurora_ring(self, p: QPainter, cx, cy, rad, accent) -> None:
        """Rim aurora — 3 passes instead of 5 for lower paint cost."""
        listening = self._listening
        power = (0.28 if listening else 0.08) + 0.50 * self._amp_disp + 0.30 * self._flare
        power = min(power, 1.0)

        stops = aurora_ribbon(accent.name())
        grad = QConicalGradient(QPointF(cx, cy), -self._aurora * 360.0)
        for i, col in enumerate(stops + [stops[0]]):
            grad.setColorAt(min(i / len(stops), 1.0), col)

        for i in range(3):              # was 5 passes
            frac = i / 2
            width = rad * (0.04 + frac * 0.28)
            alpha = power * (1.0 - frac) ** 1.5
            if alpha <= 0.01:
                continue
            p.setOpacity(alpha)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(grad, width))
            p.drawEllipse(QPointF(cx, cy), rad * 0.93, rad * 0.93)
        p.setOpacity(1.0)

    def _paint_footer(self, p: QPainter, C, accent) -> None:
        heard = self.caption if len(self.caption) <= 34 else "… " + self.caption[-32:].split(" ", 1)[-1]
        label = self.gesture_hint or heard or self.timer_text or (
            self.hand_pose if self.hand_pose else
            "Hand ready" if self.hands_seen else
            "Microphone off" if self.muted else
            {"SPEAKING": "Speaking", "THINKING": "Thinking", "PROCESSING": "Working",
             "LISTENING": "Listening", "SLEEPING": "Asleep", "INITIALISING": "Starting"}.get(self.state, str(self.state).capitalize())
        )
        label = label.capitalize() if label.isupper() else label
        p.setFont(_F(6.5, 500))

        if self._hover < 0.35:
            p.setPen(_col(C.TEXT, int(215 * (1 - self._hover / 0.35))))
            p.drawText(
                QRectF(0, ORB_SIZE + 4, ORB_SIZE, 22),
                Qt.AlignmentFlag.AlignCenter,
                label,
            )
            if self._hover < 0.05:
                return

        # Hover-revealed action strip.
        p.setOpacity(min(self._hover / 0.6, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)   # see _paint_panel
        for i, (name, rect) in enumerate(self._zones()):
            hot = i == self._zone
            path = QPainterPath()
            path.addRoundedRect(rect, 4, 4)
            p.fillPath(path, _col(C.PANEL2, 225))
            p.setPen(QPen(_col(accent.name() if hot else C.BORDER_B, 220), 1.0))
            p.drawPath(path)
            p.setPen(_col(accent.name() if hot else C.TEXT_MED, 235))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, name)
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
            e.accept()

    def mouseMoveEvent(self, e) -> None:
        zone = self._zone_at(e.position())
        if zone != self._zone:
            self._zone = zone
            self.update()
        az = self._agent_zone_at(e.position())
        if az != self._agent_zone:
            self._agent_zone = az
            self.update()
        if self._drag_from is not None and e.buttons() & Qt.MouseButton.LeftButton:
            target = e.globalPosition().toPoint() - self._drag_from
            if not self._moved:
                start = self.frameGeometry().topLeft()
                if (target - start).manhattanLength() > 4:
                    self._moved = True
            if self._moved:
                self._move_to(target.x(), target.y())
            e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self._drag_from = None
        if self._moved:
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
        if self.pet and zone not in (1, 2, 3):
            self.pet_clicked.emit()                  # a pet: click it to talk (by typing)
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

    def mouseDoubleClickEvent(self, e) -> None:
        if self.pet:                                 # the first click already opened the chat
            return
        self.wake_requested.emit()

    def enterEvent(self, e) -> None:
        if self._tmr.interval() != 33:
            self._tmr.setInterval(33)                # hover fades in at full rate at once
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._zone = -1

    def contextMenuEvent(self, e) -> None:
        C = _C()
        m = QMenu(self)
        m.setStyleSheet(f"""
            QMenu {{
                background: {C.PANEL}; color: {C.TEXT};
                border: 1px solid {C.BORDER_B};
                font-family: 'Rajdhani'; font-size: 11px; padding: 4px;
            }}
            QMenu::item {{ padding: 5px 22px 5px 14px; }}
            QMenu::item:selected {{ background: {C.PRI_GHO}; color: {C.PRI}; }}
            QMenu::separator {{ height: 1px; background: {C.BORDER}; margin: 4px 2px; }}
        """)
        m.addAction("Close hub" if self.hub_open else "Open hub",
                    self.hub_toggled.emit)
        m.addAction("Minimise panel" if self.expanded else "Expand panel",
                    self.toggle_expanded)
        m.addAction("Show the core", lambda: self.core_requested.emit(True))
        m.addAction("Put the core together", lambda: self.core_requested.emit(False))
        m.addAction("Hide orb", lambda: self.set_hidden(True))
        m.addAction("Wake", self.wake_requested.emit)
        m.addAction("Unmute mic" if self.muted else "Mute mic",
                    self.mute_toggled.emit)
        m.addAction("Interrupt", self.interrupt_requested.emit)
        m.addSeparator()
        m.addAction(("✓ " if self.pet else "") + "Pet mode (quiet, click to chat)", self.pet_toggled.emit)
        m.addAction(("✓ " if self.meeting else "") + "Meeting mode", self.meeting_toggled.emit)
        m.addAction(f"Graphics: {self.graphics_mode.upper()}  (click to change)", self.graphics_cycle.emit)
        m.addAction("Resume gestures" if self.gestures_paused else "Pause gestures", self.gestures_toggled.emit)
        m.addSeparator()
        m.addAction(f"Quit {self._name}", self.quit_requested.emit)
        m.exec(e.globalPos())
