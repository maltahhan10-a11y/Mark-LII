from __future__ import annotations

import json
import math
import os
import platform
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}

from PyQt6.QtCore import (
    QPointF, QRectF, Qt,
    QTimer, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QFont,
    QKeySequence, QPainter,     QPen, QPixmap, QRadialGradient, QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel,     QMainWindow, QPushButton, QSizePolicy, QSplitter,
    QTextEdit, QVBoxLayout, QWidget, )

import hub_theme as T
import hub_web
import overlay as _ov
from hub_cards import label as _label, icon_button as _icon_button
from hub_fonts import F as _F
from hub_nav import ICONS, LABELS, CommandPalette, NavRail
from hub_panels import PanelHost, Spec
from hub_shell import AssistantPanel, TopBar
from hub_theme import C, q as qcol
from core.turn_timing import TIMER as turn_timer
from overlay import FloatingOrb, ScreenGlow, ORB_SCALE_MIN, ORB_SCALE_MAX


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR   = _base_dir()
CONFIG_DIR = BASE_DIR / "config"
API_FILE   = CONFIG_DIR / "api_keys.json"


def _read_full_config() -> dict:
    """Read api_keys.json config dict. Returns {} on any error."""
    try:
        return json.loads(API_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_config_key(key: str, value) -> None:
    """Merge a single key into api_keys.json. Silent on failure — nothing here
    is important enough to interrupt the UI for."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        cfg = _read_full_config()
        cfg[key] = value
        API_FILE.write_text(json.dumps(cfg, indent=4), encoding="utf-8")
    except Exception:
        pass


_DEFAULT_W, _DEFAULT_H = 1240, 780
_MIN_W,     _MIN_H     = 820, 580

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"





# ── Windows GPU via NVML DLL (no subprocess, no console window) ──────────────
_nvml_lib: object = None   # cached ctypes DLL
_nvml_ok:  object = None   # None=untested, True=works, False=unavailable


def _nvml_gpu_windows() -> float:
    """Return NVIDIA GPU utilisation % using nvml.dll directly — zero subprocess."""
    global _nvml_lib, _nvml_ok
    if _nvml_ok is False:
        return -1.0
    try:
        import ctypes

        class _Util(ctypes.Structure):
            _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

        if _nvml_lib is None:
            for dll_name in ("nvml", r"C:\Windows\System32\nvml.dll"):
                try:
                    lib = ctypes.WinDLL(dll_name)
                    lib.nvmlInit_v2()
                    _nvml_lib = lib
                    break
                except Exception:
                    continue

        if _nvml_lib is None:
            import pynvml  # type: ignore
            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            _nvml_ok = True
            return float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)

        dev = ctypes.c_void_p()
        _nvml_lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
        util = _Util()
        _nvml_lib.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(util))
        _nvml_ok = True
        return float(util.gpu)
    except Exception:
        _nvml_ok = False
        return -1.0


class _SysMetrics:
    def __init__(self):
        self.cpu  = 0.0
        self.mem  = 0.0
        self.net  = 0.0   
        self.gpu  = -1.0  
        self.tmp  = -1.0  
        self._lock = threading.Lock()
        self._last_net = psutil.net_io_counters()
        self._last_net_t = time.time()
        self._running = True
        t = threading.Thread(target=self._loop, daemon=True)
        t.start()

    def _loop(self):
        while self._running:
            try:
                self._update()
            except Exception:
                pass
            time.sleep(1.5)

    def _update(self):
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory().percent

        nc  = psutil.net_io_counters()
        now = time.time()
        dt  = now - self._last_net_t
        if dt > 0:
            sent = (nc.bytes_sent - self._last_net.bytes_sent) / dt
            recv = (nc.bytes_recv - self._last_net.bytes_recv) / dt
            net  = (sent + recv) / (1024 * 1024)
        else:
            net = 0.0
        self._last_net   = nc
        self._last_net_t = now

        gpu = self._get_gpu()

        tmp = self._get_temp()

        with self._lock:
            self.cpu = cpu
            self.mem = mem
            self.net = net
            self.gpu = gpu
            self.tmp = tmp

    def _get_gpu(self) -> float:
        # pynvml — subprocess-free, works on all platforms if installed
        try:
            import pynvml  # type: ignore
            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            return float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)
        except Exception:
            pass

        # Windows: nvml.dll via ctypes (already cached in _nvml_gpu_windows)
        if _OS == "Windows":
            return _nvml_gpu_windows()

        # Linux / macOS: libnvidia-ml shared lib via ctypes
        try:
            import ctypes
            _lib = "libnvidia-ml.so.1" if _OS == "Linux" else "libnvidia-ml.dylib"

            class _Util(ctypes.Structure):
                _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

            nv = ctypes.CDLL(_lib)
            nv.nvmlInit_v2()
            dev = ctypes.c_void_p()
            nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
            u = _Util()
            nv.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(u))
            return float(u.gpu)
        except Exception:
            pass

        return -1.0   # N/A — zero subprocess on all platforms

    def _get_temp(self) -> float:
        # psutil — works on Linux; occasionally Windows with driver support
        try:
            temps = psutil.sensors_temperatures()
            for name in ["coretemp", "k10temp", "cpu_thermal", "acpitz",
                         "cpu-thermal", "zenpower", "it8688"]:
                if name in temps and temps[name]:
                    return temps[name][0].current
            for entries in temps.values():
                if entries:
                    return entries[0].current
        except Exception:
            pass

        # Windows: wmi module (pure Python COM, zero subprocess)
        if _OS == "Windows":
            try:
                import wmi  # type: ignore
                w = wmi.WMI(namespace="root/wmi")
                tz = w.MSAcpi_ThermalZoneTemperature()
                if tz:
                    return (tz[0].CurrentTemperature / 10.0) - 273.15
            except Exception:
                pass

        return -1.0   # N/A — zero subprocess on all platforms

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "cpu": self.cpu,
                "mem": self.mem,
                "net": self.net,
                "gpu": self.gpu,
                "tmp": self.tmp,
            }


_metrics = _SysMetrics()

class HudCanvas(QWidget):
    core_requested = pyqtSignal(bool)            # the button: open the reactor up, or put it together
    voice_bands = None

    def __init__(self, face_path: str, assistant_name: str = "J.A.R.V.I.S", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(300, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._muted    = False
        self._speaking = False
        self._state    = "INITIALISING"
        self._assistant_name_v = assistant_name
        self._hands_seen = 0
        self._hand_pose  = ""
        self._web = None
        self._web_ready = False
        self._web_level = 0.0
        self._web_accent = ""

        self._tick       = 0
        self._scale      = 1.0
        self._tgt_scale  = 1.0
        self._halo       = 55.0
        self._tgt_halo   = 55.0
        self._last_t     = time.time()
        self._scan       = 0.0
        self._scan2      = 180.0
        self._rings      = [0.0, 120.0, 240.0]
        self._pulses: list[float] = [0.0, 50.0, 100.0]
        self._blink      = True
        self._blink_tick = 0
        self._particles: list[list[float]] = []
        self._face_px: QPixmap | None = None
        self._load_face(face_path)

        # Energy field: faint drifting particles across the background. They
        # are the HUD's version of the orb's reaction — the whole panel breathes
        # with the room, not just the core. [x, y, vx, vy, life]
        self._energy_field: list[list[float]] = []

        # Live audio reactivity: _live_amp is written from the audio threads
        # (0.0–1.0), _amp_disp is the smoothed value the paint code reads.
        self._live_amp  = 0.0
        self._amp_disp  = 0.0

        # Gesture readiness, mirrored from the orb so both surfaces say the
        # same thing (see MainWindow._on_hand_state).
        self.hands_seen = 0
        self.hand_pose  = ""
        self._hand_tint = 0.0
        self._base_scale = 1.0    # slow "breathing" target; amp is added per-frame
        self._base_halo  = 55.0

        # The reactor lives in a WebEngine view when one is available (see
        # orb3d/hub.html): Three.js on the GPU, its own frame loop, nothing
        # rendered while the hub is hidden. The QPainter version below is
        # the fallback -- it was the whole hub once, and it is what made a
        # fanless laptop warm: gradients, 36 ticks, an aurora layer and a
        # rescaled face pixmap, 30 times a second, on the CPU.
        # It is made when the overview is first on screen, and unload() gives it
        # back (hub_panels): 460 MB that used to be held with the hub shut.
        self._web_failed = False
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._beat)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        from hub_cards import button
        self._apart = False
        self._core_b = button("Show the core", icon="layers")
        self._core_b.setParent(self)
        self._core_b.hide()
        self._core_b.clicked.connect(lambda: self.core_requested.emit(not self._apart))
        self.setMouseTracking(True)
        T.bus.changed.connect(self._push_theme)

    # ── 3D hub (WebEngine) ────────────────────────────────────────────────
    def _init_web(self) -> None:
        self._web_failed = True                  # until it is there: never tried twice
        try:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            html = _ov.reactor_page("hub")
            if not html.exists():
                return
            v = QWebEngineView(self)
            v.page().setBackgroundColor(QColor(C.BG))          # no white flash while it loads
            v.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            v.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
            self.layout().addWidget(v)
            v.loadFinished.connect(self._on_web_loaded)
            hub_web.watch(v, "hub reactor")
            v.setUrl(self._page_url(html))
            self._web, self._web_failed = v, False
        except Exception as exc:
            print(f"[Hub] 3D hub unavailable ({exc}); using 2D")
            self._web = None

    @staticmethod
    def _page_url(html: Path):
        from PyQt6.QtCore import QUrl
        u = QUrl.fromLocalFile(str(html))
        u.setQuery("hub")                        # the Helix Core is one page for both places
        return u

    def use_page(self, html: Path) -> None:
        if self._web is not None:
            self._web_ready = False
            self._web.setUrl(self._page_url(html))

    keep = True                                  # for PanelHost: closing this only unloads the page

    def unload(self) -> None:
        """Let the page, its renderer process and its textures go. The next showEvent makes it again."""
        self._tmr.stop()
        web, self._web, self._web_ready = self._web, None, False
        if web is not None:
            self.layout().removeWidget(web)
            web.hide()
            web.setParent(None)
            web.deleteLater()

    def _beat(self) -> None:
        self._web_tick() if self._web is not None else self._step()

    def _push_theme(self) -> None:
        self._js(f"window.hub.setTheme && window.hub.setTheme({T.web_vars()})")
        if self._web is not None:
            self._web.page().setBackgroundColor(QColor(C.BG))

    def _on_web_loaded(self, ok: bool) -> None:
        self._web_ready = bool(ok)
        if ok:
            self._push_all()
            from core import plugin_host
            plugin_host.page_ready("hub", lambda code: self._web is not None and self._web.page().runJavaScript(code))

    def _js(self, code: str) -> None:
        if self._web is not None and self._web_ready:
            try:
                self._web.page().runJavaScript(f"window.hub && ({code})")
            except Exception:
                pass

    def assemble(self, text: str = "ONLINE") -> None:
        """GUI thread: the hub's reactor comes apart, says `text`, and snaps back."""
        import json as _json
        self._js(f"window.hub.assemble({_json.dumps(str(text)[:28])})")

    def explode(self, on: bool = True) -> None:
        """GUI thread: open the reactor into its labelled layers and leave it open, or put it together."""
        self._apart = bool(on)
        self._core_b.setText(" Put the core together" if self._apart else " Show the core")
        self._place_core_button()
        on = str(self._apart).lower()
        self._js(f"window.hub.isApart ? window.hub.explode({on}) : {on} && window.hub.assemble('CORE')")

    # ── the pointer ────────────────────────────────────────────────────────
    # The page never sees the mouse (the view lets it through), so it is told: he leans towards the pointer,
    # a click on the middle opens him, and once open he can be pulled round, wheeled apart and looked into.
    def _helix(self) -> bool:
        return self._web is not None and _ov.hud_style() == "exploded"

    def _tell_pointer(self, code: str, every: float = .03) -> None:
        if time.monotonic() - self._told >= every:
            self._told = time.monotonic()
            self._js(code)

    _told, _held = 0.0, None

    def enterEvent(self, e):
        super().enterEvent(e)
        if self._helix():
            self._js("window.hub.setHover(true)")

    def leaveEvent(self, e):
        super().leaveEvent(e)
        if self._helix():
            self._js("window.hub.setHover(false)")

    def mousePressEvent(self, e):
        if self._helix() and e.button() == Qt.MouseButton.LeftButton:
            self._held = [e.position(), 0.0]             # where the last move was told from, and how far it has gone
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if not self._helix():
            return super().mouseMoveEvent(e)
        at = e.position()
        if self._held is not None and e.buttons() & Qt.MouseButton.LeftButton:
            d = at - self._held[0]
            if abs(d.x()) + abs(d.y()) >= 3 and time.monotonic() - self._told >= .016:
                self._held = [at, self._held[1] + abs(d.x()) + abs(d.y())]
                self._tell_pointer(f"window.hub.orbit({d.x():.0f}, {d.y():.0f})", 0)
            return
        w, h = max(1, self.width()), max(1, self.height())
        self._tell_pointer(f"window.hub.setGaze({at.x() / w * 2 - 1:.2f}, {at.y() / h * 2 - 1:.2f})")

    def mouseReleaseEvent(self, e):
        held, self._held = self._held, None
        super().mouseReleaseEvent(e)
        if held is None or held[1] > 6 or not self._helix() or self._apart:
            return
        at, c = e.position(), self.rect().center()
        if (at.x() - c.x()) ** 2 + (at.y() - c.y()) ** 2 < (min(self.width(), self.height()) * .13) ** 2:
            self.core_requested.emit(True)

    def mouseDoubleClickEvent(self, e):
        if self._helix() and self._apart:                # slide that layer out to look at it; again puts it back
            self._js(f"window.hub.pull({e.position().x() / max(1, self.width()):.3f}, {e.position().y() / max(1, self.height()):.3f})")
        else:
            super().mouseDoubleClickEvent(e)

    def wheelEvent(self, e):
        if self._helix() and self._apart and e.angleDelta().y():
            self._js(f"window.hub.amount({max(-.15, min(.15, e.angleDelta().y() / 1200)):.3f})")
            e.accept()
        else:
            super().wheelEvent(e)

    def _place_core_button(self) -> None:
        b = self._core_b
        b.setVisible(_ov.hud_style() == "exploded" and self._web is not None)
        b.adjustSize()
        b.move(self.width() - b.width() - 18, self.height() - b.height() - 18)
        b.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_core_button()

    def _push_all(self) -> None:
        self._push_theme()
        self._apart = False                      # a new page starts whole
        self._core_b.setText(" Show the core")
        self._place_core_button()
        self._js(f"window.hub.setName({self._assistant_name_v!r})")
        self._js(f"window.hub.setMuted({str(bool(self._muted)).lower()})")
        self._js(f"window.hub.setState({self._state.lower()!r})")
        self._js(f"window.hub.setHands({int(self._hands_seen)}, {self._hand_pose!r})")
        self._js(f"window.hub.setStyle({_ov.hud_style()!r})")
        if self._power:
            self._js(f"window.hub.setPower({self._power})")
        self._web_accent = ""
        self._web_parts = None

    _power = ""

    def set_power(self, arg: str) -> None:
        """The power state as JSON; remembered, because the page may be made after it was last said."""
        self._power = arg
        self._js(f"window.hub.setPower({arg})")

    def _web_tick(self) -> None:
        # audio: decay like the 2D path did, send only when it moved
        self._live_amp *= 0.86
        if abs(self._live_amp - self._web_level) > 0.01:
            self._web_level = self._live_amp
            self._js(f"window.hub.setLevel({self._web_level:.3f}), {_ov.bands_js('hub', self.voice_bands)}")
        from core import look
        glow = look.glow(C.PRI, _ov.hud_style())
        if glow != self._web_accent:
            self._web_accent = glow
            self._js(f"window.hub.setAccent({glow!r})")
        parts = _ov.reactor_colors()
        if parts != getattr(self, "_web_parts", None):
            self._web_parts = parts
            import json as _json
            self._js(f"window.hub.setParts({_json.dumps(parts)})")

    def showEvent(self, e):
        super().showEvent(e)
        if self._web is None and not self._web_failed:
            self._init_web()
        self._js("window.hub.setVisible(true)")
        self._tmr.start(50 if self._web is not None else 33)     # with a page: audio level and accent, nothing else

    def hideEvent(self, e):
        super().hideEvent(e)
        self._js("window.hub.setVisible(false)")
        self._tmr.stop()

    # Attributes the main window sets directly; each pushes to the 3D hub.
    @property
    def muted(self) -> bool: return self._muted
    @muted.setter
    def muted(self, v: bool) -> None:
        self._muted = bool(v); self._js(f"window.hub.setMuted({str(self._muted).lower()})")

    @property
    def speaking(self) -> bool: return self._speaking
    @speaking.setter
    def speaking(self, v: bool) -> None:
        self._speaking = bool(v)

    @property
    def state(self) -> str: return self._state
    @state.setter
    def state(self, v: str) -> None:
        self._state = str(v or "IDLE"); self._js(f"window.hub.setState({self._state.lower()!r})")

    @property
    def _assistant_name(self) -> str: return self._assistant_name_v
    @_assistant_name.setter
    def _assistant_name(self, v: str) -> None:
        self._assistant_name_v = v; self._js(f"window.hub.setName({v!r})")

    @property
    def hands_seen(self) -> int: return self._hands_seen
    @hands_seen.setter
    def hands_seen(self, v: int) -> None:
        self._hands_seen = int(v or 0); self._js(f"window.hub.setHands({self._hands_seen}, {self._hand_pose!r})")

    @property
    def hand_pose(self) -> str: return self._hand_pose
    @hand_pose.setter
    def hand_pose(self, v: str) -> None:
        self._hand_pose = str(v or ""); self._js(f"window.hub.setHands({self._hands_seen}, {self._hand_pose!r})")

    def set_audio_level(self, level: float) -> None:
        """Thread-safe entry point for the audio threads. Stores the louder of
        the incoming level and the current value so brief gaps between chunks
        don't make the waveform stutter; _step() decays it back down."""
        try:
            lv = float(level)
        except (TypeError, ValueError):
            return
        if lv < 0.0:
            lv = 0.0
        elif lv > 1.0:
            lv = 1.0
        if lv > self._live_amp:
            self._live_amp = lv

    def _load_face(self, path: str):
        try:
            from PIL import Image, ImageDraw
            import io
            img = Image.open(path).convert("RGBA")
            sz  = min(img.size)
            img = img.resize((sz, sz), Image.LANCZOS)
            mk  = Image.new("L", (sz, sz), 0)
            ImageDraw.Draw(mk).ellipse((2, 2, sz - 2, sz - 2), fill=255)
            img.putalpha(mk)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            px = QPixmap(); px.loadFromData(buf.getvalue())
            self._face_px = px
        except Exception:
            self._face_px = None

    def _step(self):
        self._tick += 1
        now = time.time()

        # ── Live audio reactivity ────────────────────────────────────────────
        # Audio threads push peaks into _live_amp; decay it toward silence so
        # gaps between chunks fade out instead of freezing, then smooth it.
        self._live_amp *= 0.86
        self._amp_disp += (self._live_amp - self._amp_disp) * 0.45
        amp = self._amp_disp

        # Slow "breathing" base target (random shimmer), refreshed on a timer.
        if now - self._last_t > (0.12 if self.speaking else 0.5):
            if self.speaking:
                self._base_scale = 1.03
                self._base_halo  = 122.0
            elif self.muted:
                self._base_scale = random.uniform(0.998, 1.002)
                self._base_halo  = random.uniform(15, 28)
            else:
                self._base_scale = random.uniform(1.001, 1.008)
                self._base_halo  = random.uniform(48, 68)
            self._last_t = now

        # Every frame, the live audio level lifts the target on top of the base
        # — this is what makes the core visibly pulse to the actual voice.
        if self.muted:
            self._tgt_scale, self._tgt_halo = self._base_scale, self._base_halo
        elif self.speaking:
            self._tgt_scale = self._base_scale + amp * 0.13
            self._tgt_halo  = self._base_halo  + amp * 95.0
        else:
            self._tgt_scale = self._base_scale + amp * 0.06
            self._tgt_halo  = self._base_halo  + amp * 75.0

        sp = 0.38 if self.speaking else (0.30 if amp > 0.02 else 0.15)
        self._scale += (self._tgt_scale - self._scale) * sp
        self._halo  += (self._tgt_halo  - self._halo)  * sp

        # Rings/scanners spin faster while speaking, reacting to loudness.
        boost  = 1.0 + amp * 1.6
        speeds = ([1.3, -0.9, 2.0] if self.speaking else [0.55, -0.35, 0.9])
        for i, spd in enumerate(speeds):
            self._rings[i] = (self._rings[i] + spd * boost) % 360

        self._scan  = (self._scan  + (3.0 if self.speaking else 1.3) * boost) % 360
        self._scan2 = (self._scan2 + (-2.0 if self.speaking else -0.75) * boost) % 360

        fw  = min(self.width(), self.height())
        lim = fw * 0.74
        spd = 4.2 if self.speaking else 2.0
        self._pulses = [r + spd for r in self._pulses if r + spd < lim]
        if len(self._pulses) < 3 and random.random() < (0.07 if self.speaking else 0.025):
            self._pulses.append(0.0)

        if self.speaking and random.random() < 0.28:
            cx, cy = self.width() / 2, self.height() / 2
            ang = random.uniform(0, 2 * math.pi)
            r_s = fw * 0.28
            self._particles.append([
                cx + math.cos(ang) * r_s, cy + math.sin(ang) * r_s,
                math.cos(ang) * random.uniform(0.9, 2.4),
                math.sin(ang) * random.uniform(0.9, 2.4) - 0.4, 1.0,
            ])
        self._particles = [
            [p[0]+p[2], p[1]+p[3], p[2]*0.97, p[3]*0.97, p[4]-0.028]
            for p in self._particles if p[4] > 0
        ]

        tgt_tint = (1.0 if self.hands_seen else 0.0) + (0.6 if self.hand_pose else 0.0)
        self._hand_tint += (tgt_tint - self._hand_tint) * 0.10

        self._blink_tick += 1
        if self._blink_tick >= 38:
            self._blink = not self._blink
            self._blink_tick = 0
        self.update()

    def _ef_step(self, amp: float) -> None:
        """Advance background energy field — hard cap at 15 particles."""
        W, H = max(self.width(), 1), max(self.height(), 1)
        want = min(15, int(8 + 12 * amp))   # was 22+55 — way too many
        self._energy_field = [
            e for e in (
                [e[0] + e[2], e[1] + e[3], e[2], e[3], e[4] - 0.008]
                for e in self._energy_field
            ) if e[4] > 0 and -4 < e[0] < W + 4 and -4 < e[1] < H + 4
        ]
        # Spawn at most one per frame to avoid burst allocation
        if len(self._energy_field) < want:
            self._energy_field.append([
                random.uniform(0, W), random.uniform(0, H),
                random.uniform(-0.10, 0.10), random.uniform(-0.10, 0.10),
                random.uniform(0.5, 1.0),
            ])

    def paintEvent(self, _):
        if self._web is not None:
            return                                  # the web view paints
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), qcol(C.BG))

        W, H = self.width(), self.height()
        cx, cy = W / 2, H / 2
        fw = min(W, H)
        amp = self._amp_disp
        pri_col = C.MUTED_C if self.muted else C.PRI

        # ── Background: simple dot grid (cheap, no per-cell math) ────────
        p.setPen(QPen(qcol(C.PRI_GHO), 1))
        for gx in range(0, W, 52):
            for gy in range(0, H, 52):
                p.drawPoint(gx, gy)

        # ── Energy field (max 15 particles) ───────────────────────────────
        self._ef_step(amp)
        p.setPen(Qt.PenStyle.NoPen)
        for ex, ey, _vx, _vy, life in self._energy_field:
            p.setBrush(QBrush(qcol(pri_col, int(24 * life))))
            p.drawEllipse(QPointF(ex, ey), 1.4, 1.4)

        r_face = fw * 0.31

        # ── Halo: single radial gradient (replaces 3×8 circles) ──────────
        halo_g = QRadialGradient(QPointF(cx, cy), r_face * 1.9)
        halo_g.setColorAt(0.0, qcol(pri_col, int(self._halo * 0.22)))
        halo_g.setColorAt(0.6, qcol(pri_col, int(self._halo * 0.07)))
        halo_g.setColorAt(1.0, qcol(pri_col, 0))
        p.setBrush(QBrush(halo_g))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), r_face * 1.9, r_face * 1.9)

        # ── Pulse rings (max 3) ────────────────────────────────────────────
        p.setBrush(Qt.BrushStyle.NoBrush)
        for pr in self._pulses:
            a = max(0, int(220 * (1.0 - pr / (fw * 0.74))))
            p.setPen(QPen(qcol(pri_col, a), 1.3))
            p.drawEllipse(QRectF(cx - pr, cy - pr, pr * 2, pr * 2))

        # ── Spinning arc rings (2 instead of 3) ───────────────────────────
        for idx, (r_frac, w_r, arc_l, gap) in enumerate(
            [(0.48, 2.2, 115, 80), (0.40, 1.5, 78, 56)]
        ):
            ring_r = fw * r_frac
            base   = self._rings[idx]
            a_val  = max(0, min(255, int(self._halo * (1.0 - idx * 0.25))))
            p.setPen(QPen(qcol(pri_col, a_val), w_r))
            angle  = base
            rect   = QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2)
            while angle < base + 360:
                p.drawArc(rect, int(angle * 16), int(arc_l * 16))
                angle += arc_l + gap

        # ── Dual scanners ─────────────────────────────────────────────────
        sr = fw * 0.50
        sa = min(255, int(self._halo * 1.5))
        arc_ext = 75 if self.speaking else 46
        srect = QRectF(cx - sr, cy - sr, sr * 2, sr * 2)
        p.setPen(QPen(qcol(pri_col, sa), 2.2))
        p.drawArc(srect, int(self._scan * 16), int(arc_ext * 16))
        p.setPen(QPen(qcol(C.ACC, sa // 2), 1.4))
        p.drawArc(srect, int(self._scan2 * 16), int(arc_ext * 16))

        # ── Tick marks: 36 (10° steps, two sizes only) ────────────────────
        t_out, t_in_maj, t_in_min = fw * 0.497, fw * 0.474, fw * 0.487
        for deg in range(0, 360, 10):
            major = deg % 30 == 0
            rr    = math.radians(deg)
            inn   = t_in_maj if major else t_in_min
            a_t   = 150 if major else 70
            p.setPen(QPen(qcol(pri_col, a_t), 1.1 if major else 0.7))
            p.drawLine(
                QPointF(cx + t_out * math.cos(rr), cy - t_out * math.sin(rr)),
                QPointF(cx + inn  * math.cos(rr), cy - inn  * math.sin(rr)),
            )

        # ── Crosshair ─────────────────────────────────────────────────────
        ch_r, gap_h = fw * 0.52, fw * 0.17
        ch_a = int(self._halo * 0.50)
        p.setPen(QPen(qcol(pri_col, ch_a), 1))
        p.drawLine(QPointF(cx - ch_r, cy), QPointF(cx - gap_h, cy))
        p.drawLine(QPointF(cx + gap_h, cy), QPointF(cx + ch_r, cy))
        p.drawLine(QPointF(cx, cy - ch_r), QPointF(cx, cy - gap_h))
        p.drawLine(QPointF(cx, cy + gap_h), QPointF(cx, cy + ch_r))

        # ── Corner brackets ───────────────────────────────────────────────
        bl = 26
        bc = qcol(C.PRI, 210)
        hl, hr = cx - fw // 2, cx + fw // 2
        ht, hb = cy - fw // 2, cy + fw // 2
        p.setPen(QPen(bc, 2.0))
        for bx, by, dx, dy in [(hl,ht,1,1),(hr,ht,-1,1),(hl,hb,1,-1),(hr,hb,-1,-1)]:
            p.drawLine(QPointF(bx, by), QPointF(bx + dx * bl, by))
            p.drawLine(QPointF(bx, by), QPointF(bx, by + dy * bl))

        # ── Face / fallback core ──────────────────────────────────────────
        if self._face_px:
            fsz    = int(fw * 0.62 * self._scale)
            scaled = self._face_px.scaled(
                fsz, fsz,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(int(cx - fsz / 2), int(cy - fsz / 2), scaled)
        else:
            orb_r = int(fw * 0.27 * self._scale)
            oc    = (200, 0, 50) if self.muted else (0, 60, 110)
            for i in range(6, 0, -1):   # was 8 layers
                r2  = int(orb_r * i / 6)
                frc = i / 6
                a   = max(0, min(255, int(self._halo * 1.1 * frc)))
                p.setBrush(QBrush(QColor(
                    int(oc[0]*frc), int(oc[1]*frc), int(oc[2]*frc), a)))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QRectF(cx - r2, cy - r2, r2 * 2, r2 * 2))
            p.setPen(QPen(qcol(C.PRI, min(255, int(self._halo * 2))), 1))
            p.setFont(_F(13, QFont.Weight.Bold))
            p.drawText(QRectF(cx - 80, cy - 14, 160, 28),
                       Qt.AlignmentFlag.AlignCenter, self._assistant_name)

        # ── Particles (cap 8) ─────────────────────────────────────────────
        p.setPen(Qt.PenStyle.NoPen)
        for pt in self._particles[:8]:
            a = max(0, min(255, int(pt[4] * 255)))
            p.setBrush(QBrush(qcol(C.PRI, a)))
            p.drawEllipse(QPointF(pt[0], pt[1]), 2.2, 2.2)

        # ── Status badge ──────────────────────────────────────────────────
        sy = cy + fw * 0.40
        if self.muted:
            txt, col = "⊘  MUTED",      qcol(C.MUTED_C)
        elif self.speaking:
            txt, col = "●  SPEAKING",   qcol(C.ACC)
        elif self.state == "THINKING":
            sym = "◈" if self._blink else "◇"
            txt, col = f"{sym}  THINKING",    qcol(C.ACC2)
        elif self.state == "PROCESSING":
            sym = "▷" if self._blink else "▶"
            txt, col = f"{sym}  PROCESSING",  qcol(C.ACC2)
        elif self.state == "LISTENING":
            sym = "●" if self._blink else "○"
            txt, col = f"{sym}  LISTENING",   qcol(C.GREEN)
        else:
            sym = "●" if self._blink else "○"
            txt, col = f"{sym}  {self.state}", qcol(C.PRI)
        p.setBrush(QBrush(qcol(C.PANEL, 195)))
        p.setPen(QPen(col, 1.0))
        p.drawRoundedRect(QRectF(cx - 90, sy, 180, 22), 5, 5)
        p.setFont(_F(10, QFont.Weight.Bold))
        p.drawText(QRectF(cx - 90, sy, 180, 22), Qt.AlignmentFlag.AlignCenter, txt)

        # ── Waveform: 32 bars, cached ribbon, pre-computed trig ───────────
        wy  = sy + 28
        N   = 32
        bw  = 8
        wx0 = (W - N * bw) / 2
        mid = (N - 1) / 2.0
        from overlay import aurora_ribbon as _aurora_ribbon
        ribbon = _aurora_ribbon(C.PRI)
        rl     = len(ribbon) - 1
        t_off  = self._tick * 0.003
        for i in range(N):
            if self.muted:
                hgt = 2
                cl  = qcol(C.MUTED_C, 100)
            else:
                env     = (1.0 - abs(i - mid) / mid) ** 0.65
                idle    = 3.0 + 2.0 * math.sin(self._tick * 0.07 + i * 0.5)
                hgt     = int(max(2, min(26,
                            idle + amp * 24.0 * env *
                            (0.55 + 0.45 * math.sin(self._tick * 0.14 + i * 0.6)))))
                ri  = int(((i / N + t_off) % 1.0) * rl)
                bar_c = ribbon[ri]
                cl  = QColor(bar_c.red(), bar_c.green(), bar_c.blue(),
                             int(85 + 160 * min(hgt / 26, 1.0)))
            p.fillRect(QRectF(wx0 + i * bw, wy + 26 - hgt, bw - 1, hgt), cl)

        self._paint_frame(p, W, H)
        p.end()

    def _paint_frame(self, p: QPainter, W: int, H: int) -> None:
        """Corner brackets, and the same aurora that rims the floating orb.

        The hub gets the listening indicator too, so the two surfaces read as
        one instrument rather than two different apps.
        """
        from PyQt6.QtGui import QConicalGradient as _QCG, QImage as _QImg

        listening = self.state in ("LISTENING", "THINKING") and not self.muted
        power = ((0.34 if listening else 0.0)
                 + (0.42 if self.speaking else 0.0)
                 + 0.5 * self._amp_disp)
        if power > 0.02 and W > 8 and H > 8:
            scale = min(1.0, 360.0 / max(W, H))
            lw, lh = max(int(W * scale), 8), max(int(H * scale), 8)
            layer = _QImg(lw, lh, _QImg.Format.Format_ARGB32_Premultiplied)
            layer.fill(Qt.GlobalColor.transparent)
            lp = QPainter(layer)
            stops = _ov.aurora_ribbon(C.PRI)
            grad = _QCG(QPointF(lw / 2, lh / 2), -(self._tick * 0.35) % 360)
            for i, col in enumerate(stops + [stops[0]]):
                grad.setColorAt(min(i / len(stops), 1.0), col)
            lp.fillRect(0, 0, lw, lh, grad)
            lp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            lp.drawImage(0, 0, ScreenGlow._edge_mask(lw, lh, 34.0 * scale * (0.8 + power)))
            lp.end()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setOpacity(min(0.85, power))
            p.drawImage(QRectF(0, 0, W, H), layer)
            p.setOpacity(1.0)

        # Corner brackets — the fixed frame the aurora breathes against. They
        # brighten and grow while the camera has a hand, which is the hub's
        # version of the orb's readiness collar.
        tint = min(self._hand_tint, 1.6)
        arm, off = int(34 + 14 * tint), 10
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(C.PRI, int(190 + 40 * min(tint, 1.0))), 1.6 + 1.0 * tint))
        for sx, sy, ax, ay in (
            (off, off, 1, 1), (W - off, off, -1, 1),
            (off, H - off, 1, -1), (W - off, H - off, -1, -1),
        ):
            p.drawLine(QPointF(sx, sy), QPointF(sx + arm * ax, sy))
            p.drawLine(QPointF(sx, sy), QPointF(sx, sy + arm * ay))
        p.setPen(QPen(qcol(C.PRI_DIM, 130), 1.0))
        for sx, sy, ax, ay in (
            (off + 6, off + 6, 1, 1), (W - off - 6, off + 6, -1, 1),
            (off + 6, H - off - 6, 1, -1), (W - off - 6, H - off - 6, -1, -1),
        ):
            p.drawLine(QPointF(sx, sy), QPointF(sx + 14 * ax, sy))
            p.drawLine(QPointF(sx, sy), QPointF(sx, sy + 14 * ay))

        if self._hand_tint > 0.02:
            label = (self.hand_pose or "hand ready").upper()
            p.setPen(qcol(C.PRI, int(230 * min(self._hand_tint, 1.0))))
            p.setFont(_F(7, QFont.Weight.Bold))
            p.drawText(QRectF(off + 4, H - off - 20, 220, 14),
                       Qt.AlignmentFlag.AlignLeft, f"{label}")


class _CameraPreview(QWidget):
    """Floating overlay that briefly shows what the camera captured."""

    _W, _H = 244, 188

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            _CameraPreview {{
                background: {C.PANEL2};
                border: 1px solid {C.BORDER_B};
                border-radius: {T.radius("m")}px;
            }}
        """)
        self.setFixedWidth(self._W)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 6, 10)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.addWidget(_label("What the camera saw", 8.5, weight=500))
        hdr.addStretch()
        close_btn = _icon_button("x", "Close", 24)
        close_btn.clicked.connect(self.hide)
        hdr.addWidget(close_btn)
        lay.addLayout(hdr)

        self._img_lbl = QLabel()
        self._img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._img_lbl.setStyleSheet("background: transparent;")
        lay.addWidget(self._img_lbl)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

        self.hide()

    def show_frame(self, img_bytes: bytes) -> None:
        px = QPixmap()
        px.loadFromData(img_bytes)
        if not px.isNull():
            max_w = self._W - 12
            scaled = px.scaled(
                max_w, 160,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._img_lbl.setPixmap(scaled)
            self._img_lbl.setFixedSize(scaled.width(), scaled.height())
            self.adjustSize()
        self.show()
        self.raise_()
        self._timer.start(6_000)   # auto-dismiss after 6 s


class _SettingsDial:
    """Applies volume and brightness steps from the finger dials.

    Several of these calls shell out — osascript, powershell, brightnessctl —
    and cost the better part of a tenth of a second, so none of it may happen
    on the GUI thread or on the camera thread. Steps that arrive faster than
    they can be applied are *coalesced*, not queued: a fast sweep should land
    on the value your hand ended at, not replay every step it passed through
    on the way.
    """

    # Percent applied per dial step, per channel.
    STEPS = {"volume": 4, "brightness": 6}
    REREAD = 3.0             # seconds before a cached level is distrusted

    def __init__(self, on_feedback=None):
        self._on_feedback = on_feedback
        self._pending = {"volume": 0, "brightness": 0}
        self._level: dict[str, int | None] = {"volume": None, "brightness": None}
        self._read_at = {"volume": 0.0, "brightness": 0.0}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = threading.Thread(
            target=self._loop, name="markii-dial", daemon=True
        )
        self._thread.start()

    def step(self, kind: str, direction: int) -> None:
        """Thread-safe: called from the gesture worker via a queued signal."""
        if kind not in self._pending:
            return
        with self._lock:
            self._pending[kind] += direction
        self._wake.set()

    def _take(self, kind: str) -> int:
        with self._lock:
            n, self._pending[kind] = self._pending[kind], 0
        return n

    def _loop(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            for kind in ("volume", "brightness"):
                try:
                    self._apply(kind, self._take(kind))
                except Exception as exc:
                    print(f"[Dial] {kind}: {exc}")

    @staticmethod
    def _channel(kind: str):
        from actions import computer_settings as cs
        if kind == "volume":
            return cs.volume_get, cs.volume_set, cs.volume_up, cs.volume_down
        return cs.brightness_get, cs.brightness_set, cs.brightness_up, cs.brightness_down

    def _apply(self, kind: str, steps: int) -> None:
        """Move one channel by `steps`, absolutely where the level can be read.

        Reading first means a sweep lands on an exact value and the two
        directions are symmetric — the OS media keys are neither. Where the
        platform will not report a level we fall back to the relative keys and
        say only which way it went.
        """
        if not steps:
            return
        get, set_, up, down = self._channel(kind)

        now = time.time()
        if self._level[kind] is None or now - self._read_at[kind] > self.REREAD:
            self._level[kind] = get()
        if self._level[kind] is None:
            for _ in range(min(abs(steps), 6)):
                (up if steps > 0 else down)()
            self._feedback(f"{kind} {'up' if steps > 0 else 'down'}")
            return

        value = max(0, min(100, self._level[kind] + steps * self.STEPS[kind]))
        self._level[kind] = value
        self._read_at[kind] = now
        set_(value)
        self._feedback(f"{kind} {value}%")

    def _feedback(self, text: str) -> None:
        if self._on_feedback:
            try:
                self._on_feedback(text)
            except Exception:
                pass


def _base_qss() -> str:
    """Whatever does not style itself: fields, scrollbars, menus, tooltips."""
    r = T.radius("s")
    return f"""
        QMainWindow {{ background: {C.BG}; }}
        QLineEdit, QTextEdit, QPlainTextEdit {{ selection-background-color: {C.PRI_DIM}; selection-color: {C.WHITE}; }}
        QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: {C.BORDER_B}; border-radius: 2px; min-height: 28px; }}
        QScrollBar::handle:vertical:hover {{ background: {C.TEXT_DIM}; }}
        QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
        QScrollBar::handle:horizontal {{ background: {C.BORDER_B}; border-radius: 2px; min-width: 28px; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
        QToolTip {{ background: {C.PANEL2}; color: {C.TEXT}; border: 1px solid {C.BORDER_B}; padding: 5px 7px; }}
        QMenu {{ background: {C.PANEL2}; color: {C.TEXT}; border: 1px solid {C.BORDER_B}; padding: 5px; }}
        QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: {r}px; }}
        QMenu::item:selected {{ background: {C.BORDER_B}; }}
        QSplitter::handle {{ background: {C.BORDER}; }}
    """


class MainWindow(QMainWindow):
    _log_sig        = pyqtSignal(str)
    _state_sig      = pyqtSignal(str)
    _caption_sig    = pyqtSignal(str)          # the live transcript under the orb
    _content_sig    = pyqtSignal(str, str)   # (title, text) — thread-safe content display
    _reconfig_sig   = pyqtSignal()           # trigger setup overlay from any thread
    _camera_sig     = pyqtSignal(bytes)      # show camera frame preview (small overlay)
    _cam_stream_sig = pyqtSignal(bool)       # True=start live stream, False=stop
    _cam_frame_sig  = pyqtSignal(bytes)      # live camera frame → HUD area
    _clipboard_sig  = pyqtSignal(str)        # clipboard text changed (thread-safe)
    _confirm_sig    = pyqtSignal(str, str)   # (title, detail) — irreversible-action gate
    _confirm_hide_sig = pyqtSignal()
    _hub_sig        = pyqtSignal(str, str)   # (action, section) — hub window
    _agent_done_sig = pyqtSignal(str, str)   # agent key, result
    _orb_sig        = pyqtSignal(str)        # show|hide|expand|minimize|toggle — orb
    _gesture_sig    = pyqtSignal(str, str)   # (gesture, detail) — from the camera thread
    _drag_sig       = pyqtSignal(int, int)   # pinch-drag delta in pixels
    _dial_sig       = pyqtSignal(str, int)   # (volume|brightness, +1/-1)
    _dial_fb_sig    = pyqtSignal(str)        # dial feedback, from its worker
    _hand_sig       = pyqtSignal(int, str)   # (hands seen, pose) — gesture readiness
    _marks_sig      = pyqtSignal(list)       # annotations to draw on screen — from a tool thread
    _gestures_ready_sig = pyqtSignal(object, bool)  # (engine, started) — from its loader thread
    _hold_sig       = pyqtSignal(str, bool)  # (held gesture, active) — e.g. fist-mute
    _resize_sig     = pyqtSignal(float)      # two-hand pinch: orb size ratio
    _sleep_sig      = pyqtSignal(bool)       # True = sleep, False = wake
    _ask_sig        = pyqtSignal(str, str, int)  # (highlighted text, app, pid) -- from the hotkey thread
    _hotkey_sig     = pyqtSignal(str, bool)  # (action, key down) -- from the event tap
    _notify_sig     = pyqtSignal(dict)       # heads-up card -- from any thread
    _sched_sig      = pyqtSignal(dict, dict) # (item, event) -- a timer/alarm/focus fired
    _want_sig       = pyqtSignal(str)        # a command came for a panel that is closed -- from a tool thread

    def __init__(self, face_path: str):
        super().__init__()
        self._face_path = face_path

        # Load customization from config
        _cfg = _read_full_config()
        _ov.set_hud_style(_cfg.get("hud_style") or "exploded")
        self._assistant_name: str = (_cfg.get("assistant_name") or "JARVIS").strip()
        _display = self._assistant_name.upper()

        # The saved look, before anything is painted with it
        T.set_look(**T.from_config(_cfg))

        self.setWindowTitle(self._assistant_name)
        self.setMinimumSize(_MIN_W, _MIN_H)
        self.resize(_DEFAULT_W, _DEFAULT_H)

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(
            (screen.width()  - _DEFAULT_W) // 2,
            (screen.height() - _DEFAULT_H) // 2,
        )

        self.on_text_command   = None
        self.on_remote_clicked = None   # callable: () -> (url, key) | None
        self.on_interrupt      = None   # callable: () -> None — stop JARVIS mid-speech
        self.on_stop_task      = None   # callable: (call_id | None) -> int — STOP in the TASKS view
        self.on_voice_change   = None   # callable: () -> None — rebuild session with new voice
        self.on_audio_device_change = None  # callable: () -> None — reopen audio streams
        self._confirm_overlay  = None   # live ConfirmBanner, if one is on screen
        self.get_plugins       = None   # callable: () -> list[dict], set by JarvisLive
        self._muted            = False
        self._slept            = False   # muted by going to sleep, not by the user's own mute
        # True only while the fist gesture owns the mute, so releasing
        # the fist never undoes a mute the user set deliberately.
        self._fist_muted       = False
        self._active_section   = "overview"

        from hub_pages import load_results
        self._results: list[tuple[str, str, float]] = load_results()      # (title, text, when): the Results panel
        self._files: list[str] = []                           # handed over this session
        self._tasks_running = 0
        self._globe_mode = "3d"
        self._map_layout_on = False
        self._settings_first = "appearance"

        central = QWidget()
        T.css(central, lambda: f"background: {C.BG};")
        T.css(self, _base_qss)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._top = TopBar(_display)
        root.addWidget(self._top)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self._body = body

        self._rail = NavRail()
        self._rail.section_requested.connect(self._open_section)
        self._rail.palette_requested.connect(self._open_palette)
        self._rail.set_wide(bool(T.look["labels"]))

        self.hud = HudCanvas(face_path, _display)
        self.hud.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        # The panels. Views that other code feeds while they are closed (tasks, the
        # screen the agent saw, the desk the gesture engine draws on) are made here
        # and only let go of their heavy part; the rest exist only while open.
        from hub_holodesk import HoloDeskView
        from hub_views import ScreenView, TasksView
        self._screen_view = ScreenView()
        self._camera_view = HoloDeskView(providers=self._holo_providers())
        self._tasks_view = TasksView()
        self._tasks_view.stop_requested.connect(self._stop_tasks)
        for v in (self._screen_view, self._camera_view, self._tasks_view):
            v.keep = True
        self.panels = PanelHost(self._panel_specs(), _display.title() if _display != "JARVIS" else "JARVIS")
        self.panels.sleep_after = float(_cfg.get("ui_panel_sleep", 300) or 0)
        for k, v in (("overview", self.hud), ("screen", self._screen_view), ("camera", self._camera_view), ("tasks", self._tasks_view)):
            self.panels.adopt(k, v)
        self.panels.changed.connect(self._on_tabs)
        self.panels.shown.connect(self._on_panel_shown)
        from hub_panels import on_want
        self._want_sig.connect(self._on_want)
        on_want(self._want_sig.emit)                          # e.g. "fly to Tokyo" with the globe closed
        self._cam_page = self._build_camera_page()

        self._content_panel = self._build_content_panel()
        self._center_split = QSplitter(Qt.Orientation.Vertical)
        T.css(self._center_split, lambda: f"QSplitter::handle {{ background: {C.BORDER}; height: 1px; }} QSplitter::handle:hover {{ background: {C.PRI}; }}")
        self._center_split.setHandleWidth(3)
        self._center_split.addWidget(self.panels)
        self._center_split.addWidget(self._content_panel)
        self._center_split.setStretchFactor(0, 3)
        self._center_split.setStretchFactor(1, 1)
        self._center_split.setCollapsible(0, False)

        self._side = AssistantPanel()
        self._log, self._input = self._side.log, self._side.input
        self._log._ai_name_lc = self._assistant_name.lower()
        self._side.sent.connect(self._send_text)
        self._side.mute_toggled.connect(self._toggle_mute)
        self._side.stop_requested.connect(self._do_interrupt)
        self._side.file_selected.connect(self._on_file_selected)
        self._arrange()
        root.addLayout(body, stretch=1)

        self._top.tabs.picked.connect(self._open_section)
        self._top.tabs.closed.connect(self.panels.close)
        self._top.tabs.popped.connect(self.panels.pop_out)
        self._top.tabs.closed_others.connect(self.panels.close_others)
        self._top.pop_requested.connect(lambda: self.panels.pop_out(self.panels.front))
        self._top.side_toggled.connect(lambda: self.toggle_side_panels())
        try:
            from PyQt6.QtCore import QSettings
            if QSettings("MarkLII", "hub").value("side_hidden", False, type=bool):
                self._side.hide()
        except Exception:
            pass
        self.panels.open("overview")
        if _cfg.get("ui_restore_tabs"):
            for k in (_cfg.get("ui_tabs") or [])[:8]:
                if k in self.panels.specs and k not in self.panels._tabs:
                    self.panels._tabs.append(k)               # a tab without its page: built when it is clicked
            self._on_tabs()
        self._write_tabs = QTimer(self)
        self._write_tabs.setSingleShot(True)
        self._write_tabs.setInterval(1500)
        self._write_tabs.timeout.connect(self._save_tabs)

        self._clock_tmr = QTimer(self)
        self._clock_tmr.timeout.connect(self._tick_clock)
        self._clock_tmr.start(2000)
        self._tick_clock()

        self._metric_tmr = QTimer(self)
        self._metric_tmr.timeout.connect(self._update_metrics)
        self._metric_tmr.start(2000)
        self._update_metrics()

        self._log_sig.connect(self._log.append_log)
        self._state_sig.connect(self._apply_state)
        self._caption_sig.connect(lambda t: self.orb.set_caption(t))
        self._hub_sig.connect(self._apply_hub)
        self._agent_done_sig.connect(self._on_agent_done)
        self._orb_sig.connect(self._apply_orb)
        self._gesture_sig.connect(self._on_gesture)
        self._marks_sig.connect(self._on_marks)
        self._drag_sig.connect(self._on_gesture_drag)
        self._dial_sig.connect(self._on_gesture_dial)
        self._dial_fb_sig.connect(self._on_dial_feedback)
        self._hand_sig.connect(self._on_hand_state)
        self._hold_sig.connect(self._on_gesture_hold)
        self._resize_sig.connect(self._on_gesture_resize)
        self._sleep_sig.connect(self._apply_sleep)
        self._content_sig.connect(self._show_content)
        self._reconfig_sig.connect(self._show_setup)
        self._camera_sig.connect(self._show_camera_frame)
        self._confirm_sig.connect(self._show_confirm_banner)
        self._confirm_hide_sig.connect(self._hide_confirm_banner)
        self._cam_stream_sig.connect(self._on_cam_stream)
        self._cam_frame_sig.connect(self._on_cam_frame)
        self._clipboard_sig.connect(self._show_clipboard_panel)
        self._cam_stop = threading.Event()

        # Camera preview overlay (child of central widget, positioned in resizeEvent)
        self._cam_preview = _CameraPreview(self.centralWidget())

        # Copying text raises the orb's Ask panel (a quiet peek), not a hub strip.
        QApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)

        self._overlay = None                  # the first-run sheet, while it is up
        self._ready = self._check_config()
        if not self._ready:
            self._show_setup()

        sc_mute = QShortcut(QKeySequence("F4"), self)
        sc_mute.activated.connect(self._toggle_mute)
        sc_full = QShortcut(QKeySequence("F11"), self)
        sc_full.activated.connect(self._toggle_fullscreen)
        sc_intr = QShortcut(QKeySequence("Escape"), self)
        sc_intr.activated.connect(self._do_interrupt)
        self._palette = CommandPalette(self._palette_entries(), self.centralWidget())
        self._palette.chosen.connect(self._palette_run)
        self._palette.ask.connect(self._palette_ask)
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(self._open_palette)
        QShortcut(QKeySequence("Ctrl+\\"), self).activated.connect(self._rail.toggle)
        QShortcut(QKeySequence("Ctrl+]"), self).activated.connect(lambda: self.toggle_side_panels())
        for _i in range(9):                                   # the first nine tabs, as in a browser
            QShortcut(QKeySequence(f"Ctrl+{_i + 1}"), self).activated.connect(lambda i=_i: self._open_nth_tab(i))
        QShortcut(QKeySequence("Ctrl+W"), self).activated.connect(lambda: self.panels.close(self.panels.front))
        QShortcut(QKeySequence("Ctrl+Shift+O"), self).activated.connect(lambda: self.panels.pop_out(self.panels.front))
        QShortcut(QKeySequence("Ctrl+Shift+]"), self).activated.connect(lambda: self.panels.cycle(1))
        QShortcut(QKeySequence("Ctrl+Shift+["), self).activated.connect(lambda: self.panels.cycle(-1))

        # ── The floating layer ────────────────────────────────────────────
        # MARK LII lives as an orb, not as a window. The hub (this window) is
        # only raised when it is asked for; everything the assistant actually
        # does runs through JarvisLive, which never touches these widgets.
        self.on_wake = None            # callable: () -> None
        # The aurora is an *engagement* indicator, not a power light: it comes
        # up when the assistant is woken and goes down when the exchange goes
        # quiet. _awake_until is the deadline it fades at.
        self._awake = False
        self._awake_until = 0.0
        self.orb = FloatingOrb(self._assistant_name)
        self.glow = ScreenGlow()
        # The marker JARVIS draws answers with. Registered with the screen
        # agent so a tool running on a worker thread can hand marks over;
        # the signal hop is what keeps the drawing on the GUI thread.
        try:
            from core.screen_marker import ScreenMarker
            from actions.screen_agent import set_marker
            self.marker = ScreenMarker()
            set_marker(lambda marks: self._marks_sig.emit(list(marks)))
            from actions.screen_agent import set_viewer
            set_viewer(self._screen_view.viewer())
        except Exception as _exc:
            self.marker = None
            print(f"[Marker] unavailable: {_exc}")
        self.orb.hub_toggled.connect(lambda: self._apply_hub("toggle", ""))
        self.orb.wake_requested.connect(self._do_wake)
        self.orb.mute_toggled.connect(self._toggle_mute)
        self.orb.interrupt_requested.connect(self._do_interrupt)
        self.orb.quit_requested.connect(self._quit_everything)
        self.orb.core_requested.connect(self._show_core)
        self.hud.core_requested.connect(self._show_core)
        self.orb.position_changed.connect(
            lambda x, y: _write_config_key("orb_pos", [x, y])
        )
        self.orb.agent_run_requested.connect(self._on_agent_run)
        self.orb.expanded_changed.connect(
            lambda v: _write_config_key("orb_expanded", bool(v))
        )
        self._log_sig.connect(self.orb.push_log)
        self._restore_orb_position()
        self.orb.show()
        if _read_full_config().get("orb_expanded"):
            self.orb.set_expanded(True)
        # Written on a timer rather than per frame: a resize gesture emits a
        # ratio every frame it moves, and that must not become a file write
        # every frame it moves.
        self._orb_scale_save = QTimer(self)
        self._orb_scale_save.setSingleShot(True)
        self._orb_scale_save.setInterval(600)
        self._orb_scale_save.timeout.connect(
            lambda: _write_config_key("orb_scale", round(self.orb.scale(), 3))
        )

        # Power: one eco/paused decision for the orb, the hub and the globe.
        from hub_power import PowerWatch
        self._meeting = False
        self._meeting_prev_muted = False
        self._power = PowerWatch(_read_full_config().get("graphics_mode", "auto"), self)
        self._power.changed.connect(self._apply_power)
        self.orb.graphics_mode = self._power.mode
        self.orb.meeting_toggled.connect(lambda: self.set_meeting_mode(not self._meeting))
        self.orb.graphics_cycle.connect(self._cycle_graphics)
        self.orb.gestures_toggled.connect(self._toggle_gestures)
        # Pet mode: the orb as a quiet desktop companion -- click it to type.
        self._pet = False
        self._pet_prev_muted = False
        self._pet_panel_w = None
        self.orb.pet_toggled.connect(lambda: self.set_pet_mode(not self._pet))
        self.orb.pet_clicked.connect(self._toggle_pet_panel)
        if _read_full_config().get("pet_mode"):
            QTimer.singleShot(1500, lambda: self.set_pet_mode(True, save=False))
        QShortcut(QKeySequence("Ctrl+Shift+M"), self).activated.connect(
            lambda: self.set_meeting_mode(not self._meeting))
        for _ms in (2500, 9000):                 # the web pages load after the widgets
            QTimer.singleShot(_ms, lambda: self._power.emit_now(force=True))

        self._awake_tmr = QTimer(self)
        self._awake_tmr.timeout.connect(self._check_awake)
        self._awake_tmr.start(500)

        self._gesture_engine = None
        self._gestures_loading = False           # the engine imports on a worker thread
        self._gestures_want = True               # ...and what to do with the camera when it lands
        self._gestures_ready_sig.connect(self._on_gestures_ready)
        self._dial: _SettingsDial | None = None   # built on the first dial step
        QTimer.singleShot(400, self._start_gestures)

        # Highlight anything, press the ask hotkey (Option+Space by default).
        self._ask_bubble = None
        self._ask_sig.connect(self._show_ask)

        # Global hotkeys + the CONTROLS switches (Settings -> Controls & Hotkeys).
        from core import shortcuts as _sc
        from core.hotkey import HotkeyHub
        self._glow_enabled = _sc.switch(_cfg, "glow_enabled")
        self._mute_mode = _sc.mute_mode(_cfg)
        self._key_muted = False                  # the mute key owns the current mute (hold modes)
        self._hotkey_sig.connect(self._on_hotkey)
        self._hotkeys = HotkeyHub(lambda n: self._hotkey_sig.emit(n, True),
                                  lambda n: self._hotkey_sig.emit(n, False))
        self._rebind_hotkeys(_cfg)
        self._hotkeys.start()
        if not _sc.switch(_cfg, "orb_enabled"):
            self.orb.set_hidden(True)
        if _sc.switch(_cfg, "start_muted") or self._mute_mode == "hold_talk":
            QTimer.singleShot(900, lambda: self._set_muted(True))

        # Location: ask macOS once (permission), then keep a fresh fix for the
        # map, "near me" and routes. The last fix is remembered across launches.
        def _start_geo():
            try:
                from core import geo
                geo.locator().start()
            except Exception as exc:
                print(f"[Geo] not started: {exc}")
        QTimer.singleShot(3000, _start_geo)

        # Heads-up cards beside the orb, and the countdown ring on it.
        from hub_headsup import HeadsUp
        self._headsup = HeadsUp(anchor=lambda: self.orb.frameGeometry() if self.orb.isVisible() else None,
                                parent=self)
        self._headsup.quiet = lambda: self._meeting
        self._notify_sig.connect(lambda d: self._headsup.show(**d))
        self._sched_sig.connect(self._on_sched)
        self._countdown_key = None
        self._countdown_tmr = QTimer(self)
        self._countdown_tmr.timeout.connect(self._tick_countdown)
        self._countdown_tmr.start(1000)

    # ------------------------------------------------------------------
    # Floating layer: hub visibility, gestures, wake
    # ------------------------------------------------------------------
    def _restore_orb_position(self) -> None:
        """Size first, then place, so the orb lands where it was left; the start-up screen worked out the same spot.

        It used to be placed at its small size and grown about its centre afterwards, which moved
        it up and left by the growth, saved that, and so drifted a little further every launch."""
        from core import boot, look
        cfg = _read_full_config()
        self.orb.blockSignals(True)                           # none of this is the user moving it
        try:
            self.orb.set_scale(look.scale(cfg.get("orb_scale", 1.0)))
            g = QApplication.primaryScreen().availableGeometry()
            self.orb.move(*look.orb_origin(cfg.get("orb_pos"), self.orb.scale(), (g.x(), g.y(), g.width(), g.height())))
        finally:
            self.orb.blockSignals(False)
        r = (look.ORB_SIZE / 2) * self.orb.scale()
        boot.orb_at(self.orb.x() + r, self.orb.y() + r, r - look.ORB_INSET * self.orb.scale())

    AWAKE_TIMEOUT = 14.0    # seconds of quiet before the aurora fades out

    # The hub's panels. Voice, the sidebar, the palette and the orb all go through
    # this one table, so there is a single definition of what a section is.
    SECTIONS = tuple((k, LABELS[k], d) for k, d in (
        ("overview",  "The reactor, and what JARVIS is doing"),
        ("globe",     "Live Earth: aircraft, earthquakes, the space station, and maps"),
        ("sketch",    "Draw, paste, import the screen, solve problems and model in 3D"),
        ("camera",    "You as a hologram: hands, faces and displays you summon with gestures"),
        ("command",   "The agents: who is on the team, the mission and its progress"),
        ("planner",   "Timers, alarms, focus, stopwatch and routines"),
        ("tasks",     "Tool calls as they run, with a stop button"),
        ("screen",    "The desktop as the agent sees it"),
        ("content",   "Briefings, search results and reports"),
        ("files",     "Hand over a file"),
        ("telemetry", "Processor, memory, network, connections"),
        ("logs",      "The log files, live"),
        ("skills",    "Everything JARVIS can do, with phrases to try"),
        ("memory",    "What JARVIS remembers about you"),
        ("plugins",   "Installed plugins, on and off"),
        ("audio",     "Microphone and speakers"),
        ("remote",    "Pair a phone"),
        ("controls",  "Meeting mode, graphics, starting at login"),
        ("settings",  "Theme, voice, names, hotkeys"),
    ))

    @classmethod
    def section_names(cls) -> list[str]:
        return [key for key, _label, _desc in cls.SECTIONS]

    def _open_section(self, name: str) -> None:
        """Bring a panel to the front, opening it if it is closed. GUI thread only."""
        name = (name or "overview").strip().lower()
        name = self.SECTION_ALIASES.get(name, name)
        if name not in self.panels.specs:
            # Never adopt a name that is not a section: the sidebar and
            # hub_section would then be reporting something that isn't real.
            self._log.append_log(f"SYS: No hub section called '{name}'. Try: {', '.join(self.section_names())}.")
            return
        fresh = not self.panels.is_open(name)
        self.panels.open(name)
        if fresh and _read_full_config().get("ui_open_in") == "window":
            self.panels.pop_out(name)

    def _open_nth_tab(self, i: int) -> None:
        tabs = self.panels.tabs()
        if i < len(tabs):
            self._open_section(tabs[i]["key"])

    def _panel_specs(self) -> list[Spec]:
        """Every panel and how to make one. Imports happen when it is opened, not at launch."""
        def globe():
            from hub_globe import GlobeView
            v = GlobeView()
            v.mode_changed.connect(self._on_globe_mode)
            v.fullscreen_requested.connect(self._toggle_fullscreen)
            return v

        def sketch():
            from hub_sketch import SketchView
            return SketchView()

        def planner():
            from hub_planner import PlannerView
            return PlannerView(run_text=self._tell)

        def skills():
            from hub_skills import SkillsView
            return SkillsView(on_put=self._put_command, on_run=self._palette_ask,
                              plugins=lambda: (self.get_plugins() if callable(self.get_plugins) else []))

        def command():
            from hub_command import CommandCenter
            v = CommandCenter()
            if hasattr(v, "set_power_state"):
                v.set_power_state(self._power.state())
            return v

        def system():
            from hub_pages import SystemPage
            return SystemPage(_metrics, self._links, turn_timer.typical, self.panels.tabs)

        def logs():
            from hub_pages import LogsPage
            return LogsPage(self._log.lines)

        def files():
            from hub_pages import FilesPage
            return FilesPage(self._side, lambda: self._files, self._palette_ask)

        def results():
            from hub_pages import ResultsPage
            return ResultsPage(self._results)

        def controls():
            from hub_pages import ControlsPage
            return ControlsPage(self)

        def settings():
            from hub_settings import SettingsPage
            first, self._settings_first = self._settings_first, "appearance"
            return SettingsPage(self, first)

        def memory():
            from hub_settings import MemoryPage
            return MemoryPage()

        def plugins():
            from hub_settings import PluginsPage
            return PluginsPage(self.get_plugins() if callable(self.get_plugins) else [])

        def audio():
            from hub_settings import AudioPage
            v = AudioPage()
            v.picked.connect(self._on_audio_devices_applied)
            return v

        def phone():
            from hub_settings import PhonePage
            return PhonePage(self.on_remote_clicked)
        made = {"globe": globe, "sketch": sketch, "planner": planner, "skills": skills, "command": command, "telemetry": system,
                "logs": logs, "files": files, "content": results, "controls": controls, "settings": settings, "memory": memory,
                "plugins": plugins, "audio": audio, "remote": phone}
        fresh = {"controls", "settings", "memory", "plugins", "audio", "remote", "skills"}
        hints = {k: d for k, _l, d in self.SECTIONS}
        return [Spec(k, LABELS[k], ICONS[k], made.get(k, QWidget), hints[k], fresh=k in fresh, wide=k == "camera", pinned=k == "overview")
                for k in LABELS]

    def _on_want(self, key: str) -> None:
        if not self.panels.is_open(key):
            self._open_section(key)
        elif self.panels.widget(key) is None:
            self.panels.ensure(key)

    def _on_tabs(self) -> None:
        tabs = self.panels.tabs()
        self._top.tabs.set_tabs(tabs)
        self._top.pop.setEnabled(self.panels.front != "overview")
        self._active_section = self.panels.front or "overview"
        self._rail.set_active(self._active_section)
        self._rail.set_open([t["key"] for t in tabs] + list(self.panels._windows))
        if getattr(self, "_write_tabs", None) is not None:
            self._write_tabs.start()

    def _save_tabs(self) -> None:
        cfg = _read_full_config()
        tabs = [t["key"] for t in self.panels.tabs()]
        if cfg.get("ui_restore_tabs") and cfg.get("ui_tabs") != tabs:
            _write_config_key("ui_tabs", tabs)

    def _on_panel_shown(self, key: str) -> None:
        docked = not self.panels.popped(key)
        self._map_layout(docked and (key == "camera" or (key == "globe" and self._globe_mode == "2d")))
        self._holo_fullscreen(docked and key == "camera")

    def reload_panel(self, key: str) -> None:
        """Make a panel again in place, e.g. after the spacing changed."""
        if self.panels.front == key:
            QTimer.singleShot(0, lambda: (self.panels._drop(key), self.panels.open(key)))

    def _links(self) -> list[tuple[str, str]]:
        """(service, state) for the System panel."""
        cfg, mac = _read_full_config(), _OS == "Darwin"
        try:
            from core.integration_accel import warmup_status
            seen = warmup_status()
        except Exception:
            seen = {}
        words = {"degraded": "Slow", "failed": "Error"}
        rows = (("Reminders", mac, "Apple Reminders"), ("Calendar", mac, "Apple Calendar"), ("Mail", mac, "Apple Mail"),
                ("Messages", mac, "iMessage"), ("Notes", mac, "Apple Notes"), ("Todoist", bool(cfg.get("todoist_api_key")), "Todoist"),
                ("Home Assistant", bool(cfg.get("home_assistant_url") and cfg.get("home_assistant_token")), "Home Assistant"))
        return [(name, words.get(seen.get(key, ""), "Connected") if on else "Not set up") for name, on, key in rows]


    _ACTIONS = (
        ("mute",       "icon:mic", "Mute / unmute microphone", "F4"),
        ("interrupt",  "icon:hand", "Interrupt",                 "esc"),
        ("fullscreen", "icon:maximize", "Toggle fullscreen",         "F11"),
        ("autostart",  "icon:power", "Open JARVIS at login, on or off", ""),
        ("brief",      "icon:sun", "Morning brief on or off", ""),
        ("shortcut",   "icon:app-window", "Create a desktop shortcut", ""),
        ("rail",       "icon:panel-left-close", "Show or hide names in the sidebar", "⌘\\"),
        ("popout",     "icon:picture-in-picture-2", "Open this panel in its own window", "⌘⇧O"),
        ("closetab",   "icon:x", "Close this panel", "⌘W"),
        ("side",       "icon:panel-right", "Show or hide the conversation", "⌘]"),
        ("hide",       "icon:chevron-down", "Close the hub, keep the orb", ""),
        ("meeting",    "icon:headphones", "Meeting mode on / off",     "⌘⇧M"),
        ("pet",        "icon:paw-print", "Pet mode on / off (quiet orb, click to chat)", "⌃⌥P"),
        ("pet_chat",   "icon:message-circle", "Open the pet chat panel",    "⌃⌥space"),
        ("graphics",   "icon:battery-charging", "Graphics: automatic, low power, full", ""),
        ("gestures",   "icon:hand", "Pause or resume gestures", ""),
        ("logs",       "icon:scroll-text", "Open the log file", ""),
        ("ask",        "icon:sparkles", "Ask about highlighted text", "⌥space"),
        ("focus",      "icon:target", "Focus session on / off",    "⌃⌥F"),
        ("agenda",     "icon:timer", "Timers & alarms",           "⌃⌥T"),
        ("stop_tasks", "icon:square", "Stop running tasks",        "⌃⌥⌫"),
    )

    def _palette_entries(self) -> list[tuple]:
        out = [(key, ICONS[key], label, desc) for key, label, desc in self.SECTIONS]
        out += [(f"act:{k}", g, t, h) for k, g, t, h in self._ACTIONS]
        # Every example phrase from the Skills tab: type "timer" in ⌘K, run it.
        from hub_skills import CATALOGUE
        out += [(f"say:{ex}", glyph, ex, name) for _t, name, glyph, _c, _b, exs in CATALOGUE for ex in exs]
        return out

    def _open_palette(self) -> None:
        if not self.isVisible():
            self._apply_hub("show")
        self._palette.open()

    def _palette_run(self, key: str) -> None:
        if key.startswith("say:"):
            self._palette_ask(key[4:])
            return
        if not key.startswith("act:"):
            self._open_section(key)
            return
        {
            "mute": self._toggle_mute, "interrupt": self._do_interrupt,
            "fullscreen": self._toggle_fullscreen, "autostart": self._toggle_autostart,
            "popout": lambda: self.panels.pop_out(self.panels.front), "closetab": lambda: self.panels.close(self.panels.front),
            "side": lambda: self.toggle_side_panels(),
            "brief": self._toggle_brief, "shortcut": self._create_desktop_shortcut,
            "rail": self._rail.toggle, "hide": lambda: self._apply_hub("hide"),
            "meeting": lambda: self.set_meeting_mode(not self._meeting),
            "pet": lambda: self.set_pet_mode(not self._pet), "pet_chat": self._toggle_pet_panel,
            "graphics": self._cycle_graphics, "gestures": self._toggle_gestures,
            "logs": lambda: subprocess.Popen(["open", str(Path.home() / "Library" / "Logs" / "Jarvis.log")]),
            "ask": self.ask_about_selection,
            "focus": self._toggle_focus, "agenda": self._show_agenda,
            "stop_tasks": self._stop_tasks,
        }.get(key[4:], lambda: None)()

    def _stop_tasks(self, key: str = "*") -> None:
        """STOP from the TASKS view, the palette or the hotkey. GUI thread."""
        cb = self.on_stop_task
        n = cb(None if key in ("*", "", None) else key) if cb else 0
        if n:
            self._log.append_log(f"SYS: Stopped {n} task{'s' * (n != 1)}.")
            self.orb.flash_gesture("task stopped" if n == 1 else f"{n} tasks stopped")
        elif key in ("*", "", None):
            self.orb.flash_gesture("nothing running")

    def _put_command(self, text: str) -> None:
        """Drop a phrase in the command bar, ready to edit or send."""
        self._input.setText(text)
        self._input.setFocus()
        self._input.selectAll()

    def _palette_ask(self, text: str) -> None:
        self._input.setText(text)
        self._send()

    # ── timers, alarms, focus: the countdown ring and the heads-up cards ────
    def _tick_countdown(self) -> None:
        """Once a second: what the orb's ring and footer should say."""
        from core import scheduler as sch
        s = sch.get()
        it = s.countdown()
        if it is None:
            if self._countdown_key is not None:
                self._countdown_key = None
                self.orb._js("window.orb && window.orb.setTimer(null)")
                self.orb.set_timer_text("")
            return
        now = s.clock()
        rem = it.remaining(now)
        name = ("FOCUS" if it.data.get("phase") == "work" else "BREAK") if it.kind == "focus" else it.label.upper()
        paused = it.paused_left is not None
        self.orb.set_timer_text(f"{name[:18]} · {'❚❚ ' if paused else ''}{sch.clock_text(rem)}")
        key = (it.id, round(it.due), paused, round(it.duration))
        if key != self._countdown_key:
            self._countdown_key = key
            if paused:
                arg = {"paused": 1 - rem / max(it.duration, 1)}
            else:
                arg = {"start": (it.due - it.duration) * 1000, "end": it.due * 1000}
            self.orb._js(f"window.orb && window.orb.setTimer({json.dumps(arg)})")

    def _toggle_focus(self) -> None:
        from core import scheduler as sch
        s = sch.get()
        if s.cancel(kind="focus"):
            self._headsup.show("Focus session ended", "", "focus", timeout=4, key="focus")
        else:
            it = s.start_focus()
            self._headsup.show("Focus session", f"{it.data['work']} minutes on, {it.data['break']} off, "
                               f"{it.data['cycles']} rounds. I'll keep quiet until the break.", "focus",
                               timeout=6, sound="Tink", key="focus")
        self._countdown_key = None
        self._tick_countdown()

    def _show_agenda(self) -> None:
        """One card: what is counting down or coming up."""
        from core import scheduler as sch
        s = sch.get()
        now = s.clock()
        lines = []
        for it in s.items()[:6]:
            if it.kind in ("timer", "focus"):
                name = "Focus" if it.kind == "focus" else it.label
                lines.append(f"{name} — {sch.clock_text(it.remaining(now))}{' (paused)' if it.paused_left is not None else ''}")
            else:
                rep = f" · {it.repeat}" if it.repeat else ""
                lines.append(f"{it.label} — {time.strftime('%a %H:%M', time.localtime(it.due))}{rep}")
        if s.stopwatch["start"] or s.stopwatch["elapsed"]:
            lines.append(f"Stopwatch — {sch.clock_text(s.stopwatch_elapsed())}")
        self._headsup.show("Timers & alarms", "\n".join(lines) or "Nothing scheduled. Try “set a timer for 10 minutes”.",
                           "timer", timeout=8, key="agenda")

    def _on_sched(self, item: dict, ev: dict) -> None:
        """A scheduled thing fired: card, chime, and the orb's shockwave. GUI thread."""
        from core import scheduler as sch
        s = sch.get()
        kind, label, et = item.get("kind"), item.get("label") or "Timer", ev.get("type")
        key = f"sched:{item.get('id')}"
        self.orb._js("window.orb && window.orb.timerDone()")
        self._countdown_key = None
        self._tick_countdown()
        late = ev.get("late")
        when = time.strftime("%H:%M", time.localtime(item.get("due") or time.time()))

        def focus_frac():
            f = s.countdown()
            return 1 - f.remaining(s.clock()) / max(f.duration, 1) if f and f.kind == "focus" else 1.0

        if kind == "timer":
            body = (f"Finished at {when} while I was offline." if late
                    else f"Time's up — {sch.fmt_duration(item.get('duration') or 0)}.")
            self._headsup.show(label, body, "timer", sticky=True, sound="Glass", repeat_sound=3, key=key,
                               buttons=[("Snooze 5m", lambda: s.snooze(label, 5)),
                                        ("+1 min", lambda: s.add_timer(60, label)), ("Stop", None)])
        elif kind == "alarm":
            body = f"It's {when}." + (" (missed while I was offline)" if late else "")
            self._headsup.show(label, body, "alarm", sticky=True, sound="Hero", repeat_sound=4, key=key,
                               buttons=[("Snooze 9m", lambda: s.snooze(label, 9)), ("Stop", None)])
        elif et == "focus_phase":
            ph, cyc, cycles, mins = ev.get("phase"), ev.get("cycle"), ev.get("cycles"), ev.get("minutes")
            if ph == "work":
                self._headsup.show("Back to it", f"Round {cyc} of {cycles} — {mins} minutes. I'll keep things quiet.",
                                   "focus", timeout=10, sound="Tink", key="focus", progress=focus_frac,
                                   buttons=[("End session", lambda: s.cancel(kind="focus"))])
            else:
                rest = "Long break" if ph == "long_break" else "Break time"
                self._headsup.show(rest, f"Round {cyc} of {cycles} done. {mins} minutes off — stand up, "
                                   "drink some water, rest your eyes.", "break", timeout=14, sound="Purr", key="focus",
                                   progress=focus_frac,
                                   buttons=[("Skip break", s.skip_phase), ("End session", lambda: s.cancel(kind="focus"))])
        elif et == "focus_complete":
            self._headsup.show("Focus session complete", f"{ev.get('cycles')} rounds done. Good work.", "done",
                               timeout=12, sound="Glass", key="focus")

    # ── global hotkeys and control switches ─────────────────────────────────
    def _rebind_hotkeys(self, cfg: dict | None = None) -> None:
        from core import shortcuts as sc
        cfg = _read_full_config() if cfg is None else cfg
        self._hotkeys.rebind(sc.bindings(cfg) if sc.switch(cfg, "hotkeys_enabled") else {})

    def _set_muted(self, on: bool) -> None:
        if bool(on) != self._muted:
            self._toggle_mute()

    def _on_hotkey(self, name: str, down: bool) -> None:
        """A global hotkey went down (or, for hold modes, came back up). GUI thread."""
        if name == "mute":
            mode = self._mute_mode
            if mode == "toggle":
                if down:
                    self._key_muted = False
                    self._toggle_mute()
            elif mode == "hold_mute":
                if down and not self._muted:
                    self._key_muted = True
                    self._set_muted(True)
                elif not down and self._key_muted:
                    self._key_muted = False
                    self._set_muted(False)
            else:                                            # push to talk
                if down and self._muted:
                    self._key_muted = True
                    self._set_muted(False)
                    self._set_awake(True)
                elif not down and self._key_muted:
                    self._key_muted = False
                    self._set_muted(True)
            return
        if not down:
            return
        if name == "ask":
            self.ask_about_selection()
        elif name == "interrupt":
            self._do_interrupt()
        elif name == "look":
            if self.on_text_command:
                threading.Thread(target=self.on_text_command,
                                 args=("Look at my screen and briefly tell me what you see.",), daemon=True).start()
        elif name == "palette":
            self._open_palette()
        elif name == "hub":
            self._apply_hub("toggle")
        elif name in ("sketch", "globe"):
            self._apply_hub("show", name)
        elif name == "orb":
            self._apply_control("orb_enabled", self.orb.isHidden())
        elif name == "glow":
            self._apply_control("glow_enabled", not self._glow_enabled)
        elif name == "graphics":
            self._cycle_graphics()
        elif name == "camera":
            eng = self._gesture_engine
            self._apply_control("gestures_enabled", eng is None or eng.paused)
        elif name == "meeting":
            self.set_meeting_mode(not self._meeting)
        elif name == "pet":
            self.set_pet_mode(not self._pet)
        elif name == "pet_chat":
            self._toggle_pet_panel()
        elif name == "focus":
            self._toggle_focus()
        elif name == "agenda":
            self._show_agenda()
        elif name == "stop_tasks":
            self._stop_tasks()

    def _apply_control(self, key: str, value) -> None:
        """One switch or hotkey change from the CONTROLS page (or a hotkey): save, then apply live."""
        from core import shortcuts as sc
        _write_config_key(key, value)
        flash = getattr(self.orb, "flash_gesture", lambda _t: None)
        if key in ("hotkeys", "hotkeys_enabled"):
            self._rebind_hotkeys()
        elif key == "orb_enabled":
            self.orb.set_hidden(not value)
            if value:
                flash("orb on")
        elif key == "glow_enabled":
            self._glow_enabled = bool(value)
            self._sync_glow()
            flash("glow on" if value else "glow off")
        elif key == "gestures_enabled":
            if value and self._gesture_engine is None:
                self._start_gestures(force=True)
            else:
                self._toggle_gestures(not value)
            flash("camera on" if value else "camera off")
            self._log.append_log("SYS: Camera + gestures on." if value else "SYS: Camera + gestures off -- camera released.")
        elif key == "mute_mode":
            self._mute_mode = str(value)
            self._key_muted = False
            self._set_muted(self._mute_mode == "hold_talk")
        elif key == "graphics_mode":
            self._power.set_mode(value)
            self.orb.graphics_mode = value
        elif key == "hud_style":
            was = _ov.reactor_page("orb")
            style = _ov.set_hud_style(value)
            if _ov.reactor_page("orb") != was:
                self.orb.use_page(_ov.reactor_page("orb"))
                self.hud.use_page(_ov.reactor_page("hub"))
            self.orb._js(f"window.orb && window.orb.setStyle({style!r})")
            self.hud._js(f"window.hub.setStyle({style!r})")
        elif key in sc.AUDIO_KEYS:
            if self.on_audio_device_change:              # reopen the mic with the new setting
                threading.Thread(target=self.on_audio_device_change, daemon=True).start()
        # start_muted only matters at launch: saving it is enough

    # ── ask about the highlighted text ──────────────────────────────────────
    def ask_about_selection(self) -> None:
        """Read what is highlighted in the front app (off the GUI thread: the copy
        fallback waits on the pasteboard), then raise the Ask bubble."""
        def work():
            from core.selection import front_app, read_selection
            pid, _name = front_app()
            text, app = read_selection()
            self._ask_sig.emit(text, app, pid)
        threading.Thread(target=work, daemon=True, name="ask-select").start()

    def _ask_panel(self):
        """The orb's Ask panel, built on first use."""
        if self._ask_bubble is None:
            from hub_ask import OrbAskPanel
            self._ask_bubble = OrbAskPanel(
                on_speak=self._ask_speak,
                anchor=lambda: self.orb.frameGeometry() if self.orb.isVisible() else None,
                on_thinking=self._ask_thinking)
        return self._ask_bubble

    def _ask_thinking(self, busy: bool) -> None:
        """The orb thinks along with the panel."""
        state = "thinking" if busy else (self.orb.state or "listening").lower()
        self.orb._js(f"window.orb && window.orb.setState({json.dumps(state)})")
        if not busy:
            self.orb._js("window.orb && window.orb.pulse()")

    def _show_ask(self, text: str, app: str, pid: int) -> None:
        if app.upper().startswith(("JARVIS", "PYTHON")):
            app, pid = "", 0                          # our own window: nothing to paste back into
        source = "highlight"
        if not text.strip():                          # nothing highlighted: offer the clipboard instead
            text = (QApplication.clipboard().text() or "").strip()[:20000]
            source, pid = "clipboard", 0
        self._ask_panel().open_for(text, app if source == "highlight" else "", pid, source=source)

    def _ask_speak(self, text: str) -> None:
        if self.on_text_command and text:
            msg = f"Read this aloud exactly as written, adding nothing: {text[:3000]}"
            threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    # ── power, meeting mode, gestures ───────────────────────────────────────
    def _apply_power(self, s: dict) -> None:
        arg = json.dumps({k: s.get(k, False) for k in ("eco", "low", "paused", "calm")})
        self.orb._js(f"window.orb && window.orb.setPower({arg})")
        self.hud.set_power(arg)
        for key in ("globe", "command"):
            v = self.panels.widget(key)
            if v is not None and hasattr(v, "set_power_state"):
                v.set_power_state(s)
        # Locked/asleep -> awake after a real break: a quiet welcome-back card.
        was = getattr(self, "_paused_since", None)
        if s["paused"] and was is None:
            self._paused_since = time.time()
        elif not s["paused"] and was is not None:
            self._paused_since = None
            if time.time() - was >= self.WELCOME_AFTER:
                QTimer.singleShot(1500, self._welcome_back)

    WELCOME_AFTER = 15 * 60          # seconds locked before unlocking earns a welcome-back

    def _welcome_back(self) -> None:
        from core import scheduler as sch
        from core import shortcuts as sc
        cfg = _read_full_config()
        if not sc.switch(cfg, "welcome_back") or self._meeting:
            return
        h = time.localtime().tm_hour
        part = "morning" if 5 <= h < 12 else "afternoon" if h < 17 else "evening" if h < 22 else "night"
        name = (cfg.get("user_name") or "").strip()
        s = sch.get()
        now = s.clock()
        nxt = []
        for it in s.items()[:3]:
            if it.kind in ("timer", "focus"):
                nxt.append(f"{'Focus' if it.kind == 'focus' else it.label} — {sch.clock_text(it.remaining(now))} left")
            else:
                nxt.append(f"{it.label} — {time.strftime('%a %H:%M', time.localtime(it.due))}")
        body = (f"It's {time.strftime('%H:%M')}. " + ("Coming up: " + " · ".join(nxt) if nxt else "Nothing scheduled."))
        title = f"Good {part}" + (f", {name}" if name else "") if part != "night" else f"Welcome back{', ' + name if name else ''}"
        self._headsup.show(title, body, "info", timeout=8, key="welcome")
        self.orb._js("window.orb && window.orb.pulse()")

    def _show_core(self, on: bool) -> None:
        """The orb and the hub open and close together, so either one can be used to close it."""
        self.orb.explode(on)
        self.hud.explode(on)

    def _cycle_graphics(self) -> None:
        from hub_power import MODES
        mode = MODES[(MODES.index(self._power.mode) + 1) % len(MODES)]
        self._power.set_mode(mode)
        self.orb.graphics_mode = mode
        _write_config_key("graphics_mode", mode)
        self._log.append_log(f"SYS: {self._power.summary()}.")
        self.orb.flash_gesture(f"graphics {mode}")

    def _toggle_gestures(self, force: bool | None = None) -> None:
        eng = self._gesture_engine
        if eng is None:
            if force is not None and self._gestures_loading:
                self._gestures_want = not force       # applied when the engine lands
            return
        pause = (not eng.paused) if force is None else force
        # pause() blocks until the camera is released; never on the GUI thread
        threading.Thread(target=eng.pause if pause else eng.resume, daemon=True).start()
        self.orb.gestures_paused = pause
        if force is None:
            self._log.append_log("SYS: Gestures paused -- camera off." if pause else "SYS: Gestures resumed.")

    def set_meeting_mode(self, on: bool) -> None:
        """Mic muted, camera off, graphics calm -- one switch, undone exactly."""
        on = bool(on)
        if on == self._meeting:
            return
        self._meeting = on
        self.orb.meeting = on
        if on:
            self._meeting_prev_muted = self._muted
            if not self._muted:
                self._toggle_mute()
            self._toggle_gestures(True)
            self._log.append_log("SYS: Meeting mode on -- mic muted, camera off, graphics calm. "
                                 "Click the orb or press Cmd+Shift+M to end it.")
        else:
            if self._muted and not self._meeting_prev_muted and not self._pet:
                self._toggle_mute()
            self._toggle_gestures(False)
            self._log.append_log("SYS: Meeting mode off.")
        self._power.set_meeting(on)
        self.orb.flash_gesture("meeting mode" if on else "meeting over")

    def set_pet_mode(self, on: bool, save: bool = True) -> None:
        """Pet mode: mic muted, nothing spoken, the orb bobs and watches the cursor,
        and a click opens the typed chat panel (hub_pet). Undone exactly."""
        on = bool(on)
        if on == self._pet:
            return
        self._pet = on
        self.orb.set_pet(on)
        if on:
            self._pet_prev_muted = self._muted
            if not self._muted:
                self._toggle_mute()
            self._log.append_log("SYS: Pet mode on -- not listening or speaking. Click the orb to chat by typing.")
        else:
            if self._pet_panel_w is not None:
                self._pet_panel_w.dismiss()
            if self._muted and not self._pet_prev_muted and not self._meeting:
                self._toggle_mute()
            self._log.append_log("SYS: Pet mode off -- voice is back.")
        self.orb.flash_gesture("pet mode" if on else "voice mode")
        if save:
            _write_config_key("pet_mode", on)

    def _pet_panel(self):
        if self._pet_panel_w is None:
            from hub_pet import PetPanel
            self._pet_panel_w = PetPanel(
                anchor=lambda: self.orb.frameGeometry() if self.orb.isVisible() else None,
                on_thinking=self._pet_thinking)
        return self._pet_panel_w

    def _toggle_pet_panel(self) -> None:
        if self.orb.isHidden():
            self.orb.set_hidden(False)
        self._pet_panel().toggle()

    def _pet_thinking(self, busy: bool) -> None:
        """The orb thinks while the panel works, then settles back to its real state."""
        if busy:
            self.orb._js("window.orb && window.orb.setState('thinking')")
        else:
            self._apply_state("MUTED" if self._muted else "LISTENING")
            self.orb._js("window.orb && window.orb.pulse()")

    def _set_awake(self, awake: bool) -> None:
        """Arm or disarm the engagement aurora."""
        self._awake = bool(awake) and not self._muted
        self._awake_until = time.time() + self.AWAKE_TIMEOUT if self._awake else 0.0
        self._sync_glow()

    def _touch_awake(self) -> None:
        """Push the fade-out deadline back — the exchange is still live."""
        if self._awake:
            self._awake_until = time.time() + self.AWAKE_TIMEOUT

    def _check_awake(self) -> None:
        if self._awake and time.time() > self._awake_until:
            self._set_awake(False)

    def _sync_glow(self) -> None:
        glow = getattr(self, "glow", None)
        if glow is None:
            return
        glow.set_active(
            self._awake and not self._muted and getattr(self, "_glow_enabled", True),
            speaking=(self.hud.state == "SPEAKING"),
        )

    def _apply_orb(self, action: str) -> None:
        """show | hide | expand | minimize | toggle — GUI thread only."""
        orb = self.orb
        if action == "hide":
            orb.set_hidden(True)
        elif action == "show":
            orb.set_hidden(False)
        elif action == "expand":
            orb.set_hidden(False)
            orb.set_expanded(True)
        elif action == "agents":
            from actions import agents as _agents
            orb.set_hidden(False)
            orb.set_agents([(a.key, a.name, a.description)
                            for a in _agents.catalogue()], True)
        elif action in ("hide_agents", "close_agents"):
            orb.hide_agents()
        elif action in ("minimize", "minimise", "collapse"):
            orb.set_expanded(False)
            orb.hide_agents()
        elif action == "toggle":
            orb.set_hidden(orb.isVisible())
        else:
            orb.toggle_expanded()

    def _on_agent_done(self, key: str, result: str) -> None:
        """An agent finished. GUI thread only — the worker emits, never calls."""
        try:
            self.orb.set_agent_busy(key, False)
        except Exception:
            pass
        self._log.append_log(f"Jarvis: {result}")

    def _on_agent_run(self, key: str) -> None:
        """A RUN button was pressed on the agent launcher.

        The work happens on a worker thread: several of these agents take
        minutes, and running one on the GUI thread would freeze the orb, the
        overlay and the gesture feedback along with it.
        """
        from actions import agents as _agents

        agent = _agents.get(key)
        if agent is None:
            return

        # An agent that needs to be told what to do cannot be started by a
        # button alone, so the button asks the question and hands the
        # conversation back to the voice loop.
        if agent.prompt:
            # This one needs telling what to do, so the launcher gets out of
            # the way and the question goes to the voice loop.
            self.orb.hide_agents()
            self._log.append_log(f"Jarvis: {agent.prompt}")
            speak = getattr(self, "_speak_text", None) or getattr(self, "speak", None)
            if callable(speak):
                try:
                    speak(agent.prompt)
                except Exception:
                    pass
            return

        # Leave the launcher open for these: the card turns to WORKING, which
        # is the only feedback that the button did anything at all.
        self._log.append_log(f"Jarvis: Running {agent.name.title()}.")
        self.orb.set_agent_busy(key, True)

        def work():
            try:
                out = _agents.run(key, "", self)
            except Exception as exc:
                out = f"{agent.name.title()} failed: {exc}"
            try:
                self._agent_done_sig.emit(key, str(out))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True,
                         name=f"agent-{key}").start()

    def _apply_hub(self, action: str, section: str = "") -> None:
        """Show/hide the hub, optionally landing on a section.

        Runs on the GUI thread only.
        """
        want = {"show": True, "hide": False}.get(action, not self.isVisible())
        if want:
            self.showNormal()
            self.raise_()
            self.activateWindow()
            self._open_section(section or self._active_section)
            self._tick_clock()           # these skip while hidden: catch up at once
            self._update_metrics()
        else:
            self.hide()
        self.orb.hub_open = want
        self.orb.flash_gesture("hub open" if want else "hub closed")

    def closeEvent(self, e):
        """Closing the hub hides it — the assistant keeps running in the orb.

        Quitting for real goes through the orb's menu, the shutdown tool, or
        the tray-less _quit_everything below.
        """
        e.ignore()
        self.hide()
        self.orb.hub_open = False
        self._log.append_log("SYS: Hub closed — still listening. Say 'open the hub' to return.")

    def _quit_everything(self) -> None:
        from core import remote
        try:
            remote.stop()                        # the Mac may sleep again
        except Exception as exc:
            print(f"[Remote] {exc}")
        try:
            if self._gesture_engine is not None:
                self._gesture_engine.stop()
        except Exception:
            pass
        from core import crash_guard
        crash_guard.clean_exit()
        QApplication.instance().quit()
        os._exit(0)

    def _apply_sleep(self, asleep: bool) -> None:
        """Go off duty, or come back. GUI thread only.

        Sleeping mutes the microphone, which is the point — but it also means
        no voice command can wake it again, because nothing is listening. The
        ways back are a clap, a pinch tap, the orb, or F4. Every integration,
        watch and timer keeps running throughout; this is only about whether
        the assistant is taking input.
        """
        if not asleep:
            self._do_wake()
            return

        if not self._muted:
            self._muted = True
            self._slept = True
            self.hud.muted = True
            self._sync_mute_to_orb()
        self._set_awake(False)
        self._apply_state("SLEEPING")
        self.orb.flash_gesture("sleeping")
        self._log.append_log(
            "SYS: Sleeping. " + ("Say “Hey Jarvis”, clap" if _read_full_config().get("wake_word") else "Clap")
            + ", pinch-tap, click the orb or press F4 to wake me."
        )

    def _do_wake(self) -> None:
        if getattr(self, "_meeting", False):
            self.set_meeting_mode(False)
        if getattr(self, "_pet", False):
            self.set_pet_mode(False)
        if self._muted:
            self._toggle_mute()
        self._apply_state("LISTENING")
        self._set_awake(True)
        self.orb.flash_gesture("awake")
        if self.on_wake:
            threading.Thread(target=self.on_wake, daemon=True).start()

    def _authorise_camera(self) -> None:
        """Open the camera once on the GUI thread so macOS can ask the user.

        Only while the question is still unanswered. Opening the camera (and
        importing OpenCV to do it) used to happen here on every launch, in the
        middle of the start-up animation; macOS will say whether it has been
        asked without any of that. If the user refuses, the gesture engine
        still starts and simply reports that it has no camera.
        """
        from core import camera_access
        if camera_access.status() in ("authorized", "denied", "restricted"):
            return                                   # already answered: nothing to ask, nothing to open
        try:
            import cv2
        except Exception:
            return
        try:
            cam = int(_read_full_config().get("camera_index") or 0)
        except Exception:
            cam = 0
        cap = None
        try:
            cap = cv2.VideoCapture(cam, cv2.CAP_AVFOUNDATION)
            if cap.isOpened():
                cap.read()
                print("[Gestures] Camera authorised.")
            else:
                print("[Gestures] Camera not authorised yet — "
                      "allow it in System Settings > Privacy & Security > Camera.")
        except Exception as exc:
            print(f"[Gestures] Camera check failed: {exc}")
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass

    def _start_gestures(self, force: bool = False) -> None:
        """Arm bare-hand control. Failure here is never fatal — the orb, the
        hub and every integration work exactly the same without a camera."""
        if not force:
            from core import shortcuts as _sc
            if not _sc.switch(_read_full_config(), "gestures_enabled"):
                self._log.append_log("SYS: Camera + gestures are off (Settings → Controls).")
                from core import boot
                boot.step("tracking", "off")
                return
        if self._gesture_engine is not None or self._gestures_loading:
            return
        self._gestures_loading = True
        self._gestures_want = True

        # Ask for the camera here, on the Qt main thread, before the engine's
        # worker wants it. macOS raises the permission dialog on the main run
        # loop only; OpenCV attempting it from the capture thread fails with
        # "can not spin main run loop from other thread" and the camera never
        # initialises. Running from a terminal hid this, because the terminal
        # already held the grant -- a fresh .app bundle is a new identity to
        # TCC and starts with nothing.
        self._authorise_camera()
        # Gesture deltas arrive in barehands' isotropic width units. Convert
        # them to pixels here, on the GUI thread, and capture the factor: the
        # callbacks below run on the camera worker, which must not touch Qt
        # beyond emitting a queued signal.
        _px = QApplication.primaryScreen().geometry().width() * 1.6

        def load():
            """Worker thread: OpenCV, MediaPipe and the pose model take more
            than a second to import. Done on the GUI thread that was one long
            freeze, right in the start-up animation."""
            eng = None
            try:
                from core.gestures import GestureEngine
                eng = GestureEngine(
                    on_gesture=lambda name, meta: self._gesture_sig.emit(
                        name, str(meta.get("direction") or meta.get("via") or "")
                    ),
                    on_drag=lambda dx, dy: self._drag_sig.emit(int(dx * _px), int(dy * _px)),
                    on_dial=lambda kind, direction: self._dial_sig.emit(kind, direction),
                    on_presence=lambda n, pose: self._hand_sig.emit(n, pose),
                    on_hold=lambda name, active: self._hold_sig.emit(name, bool(active)),
                    on_resize=lambda ratio: self._resize_sig.emit(float(ratio)),
                )
                ok = eng.start()
            except Exception as exc:
                print(f"[Gestures] Not available: {exc}")
                ok = False
            self._gestures_ready_sig.emit(eng, ok)

        threading.Thread(target=load, daemon=True, name="gestures-load").start()

    def _on_gestures_ready(self, eng, ok: bool) -> None:
        """GUI thread: the engine finished loading (or could not)."""
        from core import boot
        self._gestures_loading = False
        if not ok:
            why = getattr(eng, "last_error", "") or ""
            boot.step("tracking", "fail" if why else "off")
            if why:
                self._log.append_log(f"SYS: Gesture control off ({why}).")
            return
        from core.gestures import set_engine
        self._gesture_engine = eng
        self._camera_view.set_engine(eng)
        set_engine(eng)
        boot.step("tracking", "ok")
        self._log.append_log(
            "SYS: Bare-hand control armed — clap: wake / hub, palm swipe: "
            "hide, pinch tap: wake, palm push: stop, pinch-drag: move the "
            "orb, two fingers + thumb out turned like a knob: volume, "
            "two fingers + thumb tucked slid up-down: brightness, "
            "closed fist: hold to mute, both hands pinched and pulled "
            "apart: resize the orb."
        )
        if self._meeting or not self._gestures_want:
            self._toggle_gestures(True)               # the camera was switched off while this loaded

    def _asleep(self) -> bool:
        """Is the assistant off duty rather than merely idle?"""
        return self._muted or self.hud.state in (
            "SLEEPING", "MUTED", "INITIALISING",
        )

    def _on_marks(self, marks: list) -> None:
        """Draw (or clear) the screen annotations. GUI thread."""
        if getattr(self, "marker", None) is None:
            return
        from core.screen_marker import marks_from
        parsed = marks_from(marks) if marks else []
        self._screen_view.set_marks(parsed)
        if not marks:
            self.marker.clear()
        else:
            self.marker.show_marks(parsed)

    def _holo_active(self) -> bool:
        v = getattr(self, "_camera_view", None)
        return bool(v is not None and self.panels.on_screen("camera") and getattr(v, "active", False))

    def _holo_providers(self) -> dict:
        """Live data for the Holo Desk's displays (cheap, called at paint time)."""
        def system():
            s = _metrics.snapshot()
            rows = [("CPU", s["cpu"], f"{s['cpu']:.0f}%"), ("MEMORY", s["mem"], f"{s['mem']:.0f}%")]
            if s.get("gpu", -1) >= 0:
                rows.append(("GPU", s["gpu"], f"{s['gpu']:.0f}%"))
            rows.append(("NETWORK", min(100, s["net"] * 10), f"{s['net']:.1f} MB/s"))
            return rows

        def planner():
            from core import scheduler as sch
            sc = sch.get(); now = sc.clock()
            out = []
            for it in sc.items()[:5]:
                if it.kind in ("timer", "focus"):
                    out.append(f"{'Focus' if it.kind == 'focus' else it.label} — {sch.clock_text(it.remaining(now))}")
                else:
                    out.append(f"{it.label} — {time.strftime('%a %H:%M', time.localtime(it.due))}")
            return out or ["Nothing scheduled"]

        def tasks():
            rows = list(getattr(self._tasks_view, "_rows", []))[:5]
            return [f"{'● ' if r['t1'] is None else '✓ '}{r['name'].replace('_', ' ')}" for r in rows] or ["Idle"]

        def today():
            try:
                from datetime import date
                from memory import journal
                d = journal.get_day(date.today()) or {}
                s = d.get("summary") or "Nothing filed yet today."
            except Exception:
                s = "Journal unavailable."
            words, lines, cur = s.split(), [], ""
            for w in words:
                if len(cur) + len(w) > 36:
                    lines.append(cur); cur = w
                else:
                    cur = f"{cur} {w}".strip()
            return (lines + [cur])[:5]

        def people():
            faces = getattr(self._camera_view, "_faces", []) if hasattr(self, "_camera_view") else []
            here = [f"{f['name']} — here now" for f in faces if f.get("name")]
            try:
                from actions import face_id
                rest = [n for n in face_id._load_faces() if n not in {f.get('name') for f in faces}]
            except Exception:
                rest = []
            return (here + rest)[:5] or ["Nobody enrolled yet"]
        return {"system": system, "planner": planner, "tasks": tasks, "today": today, "people": people}

    def _on_gesture(self, name: str, detail: str) -> None:
        """Map a detected gesture onto an action. GUI thread."""
        if self._holo_active() and self._camera_view.on_gesture(name, detail):
            return                                   # on the Holo Desk, gestures drive the desk
        if name == "summon":
            # A clap means "attend to me". If the assistant is asleep or muted
            # that means wake it; if it is already listening there is nothing
            # to wake, so the clap brings the hub up instead.
            if self._asleep():
                self.orb.flash_gesture("clap — waking")
                self._do_wake()
            else:
                self._apply_hub("show")
        elif name == "dismiss":
            # The swipe has always known which way it went — the direction was
            # computed and then thrown away. Right opens outward, left folds
            # back, and hiding the hub stays where it was: what a left swipe
            # does once there is nothing left to close.
            self._swipe_panels(detail)
        elif name == "wake":
            self._do_wake()
        elif name == "halt":
            self.orb.flash_gesture("halt")
            self._do_interrupt()

    def _swipe_panels(self, direction: str) -> None:
        """Open or fold the orb's panels with a sideways palm swipe."""
        orb = getattr(self, "orb", None)
        if orb is None:
            self._apply_hub("hide")
            return

        if direction == "right":
            if not orb.expanded and not orb.agents_mode:
                orb.flash_gesture("swipe — panel")
                self._apply_orb("expand")
            elif orb.expanded and not orb.agents_mode:
                orb.flash_gesture("swipe — agents")
                self._apply_orb("agents")
            else:
                orb.flash_gesture("already open")
            return

        # Left: undo the last thing the right swipe opened, one layer at a
        # time, so a person can always get back to a bare orb by repeating it.
        if orb.agents_mode:
            # Back to the status panel, not straight to a bare orb. Opening
            # the agents view clears `expanded` because the two share the same
            # space, so unwinding has to put it back deliberately or the left
            # swipe skips a rung the right swipe climbed.
            orb.flash_gesture("swipe — back to panel")
            self._apply_orb("hide_agents")
            self._apply_orb("expand")
        elif orb.expanded:
            orb.flash_gesture("swipe — minimise")
            self._apply_orb("minimize")
        else:
            self._apply_hub("hide")

    def _on_gesture_drag(self, dx: int, dy: int) -> None:
        if self._holo_active():
            return                                   # the desk reads pinches itself; the orb stays put
        self.orb.nudge(dx, dy)

    def _on_gesture_resize(self, ratio: float) -> None:
        """Two pinched hands moving apart or together resize the orb."""
        if self._holo_active():
            self._camera_view.resize_focused(ratio)
            return
        orb = getattr(self, "orb", None)
        if orb is None:
            return
        before = orb.scale()
        after = orb.scale_by(ratio)
        # Only announce when it actually moved, and only at the ends of the
        # range, so a continuous resize does not spam the readout.
        if after == before:
            return
        if after in (ORB_SCALE_MIN, ORB_SCALE_MAX):
            orb.flash_gesture("smallest" if after == ORB_SCALE_MIN else "largest")
        else:
            orb.flash_gesture(f"orb {after:.0%}")
        saver = getattr(self, "_orb_scale_save", None)
        if saver is not None:
            saver.start()

    def _on_gesture_hold(self, name: str, active: bool) -> None:
        """A held gesture began or ended. GUI thread.

        The fist mutes for as long as it is held. It only ever undoes its own
        mute: if the microphone was already muted from the orb, the menu or a
        key before the fist appeared, opening the hand leaves it muted, which
        is what someone who deliberately muted expects.
        """
        if name != "mute":
            return
        if active:
            self._fist_muted = not self._muted
            if self._fist_muted:
                self.orb.flash_gesture("fist — mic off")
                self._toggle_mute()
            return

        if getattr(self, "_fist_muted", False):
            self._fist_muted = False
            if self._muted:
                self.orb.flash_gesture("mic on")
                self._toggle_mute()

    def _on_hand_state(self, hands: int, pose: str) -> None:
        """Gesture readiness from the camera worker. GUI thread.

        Deliberately no position: see GestureEngine._emit_presence. All the
        gestures are relative — a pinch-drag anywhere in frame moves the orb by
        however far the hand travels — so what is worth showing is that the
        camera has you, not a coordinate it cannot get right.
        """
        self.orb.set_hand_state(hands, pose)
        self.hud.hands_seen = hands
        self.hud.hand_pose = pose
        key = (int(hands), bool(pose))
        if key != getattr(self, "_reticle_key", None):          # only on change: no JS per camera frame
            self._reticle_key = key
            self.orb._js(f"window.orb && window.orb.setHands({key[0]}, {json.dumps(bool(pose))})")

    def _on_gesture_dial(self, kind: str, direction: int) -> None:
        """A finger-dial step. Hand it to the worker and return immediately —
        applying it shells out, and this is the GUI thread."""
        if self._dial is None:
            self._dial = _SettingsDial(
                on_feedback=lambda text: self._dial_fb_sig.emit(text)
            )
        self._dial.step(kind, direction)

    def _on_dial_feedback(self, text: str) -> None:
        self.orb.flash_gesture(text)

    def _show_camera_frame(self, img_bytes: bytes):
        """Slot — display camera preview overlay (main thread)."""
        self._cam_preview.show_frame(img_bytes)
        cw = self.centralWidget()
        pw = _CameraPreview._W
        ph = self._cam_preview.height()
        self._cam_preview.setGeometry(
            cw.width() - self._side.WIDTH - pw - 16,
            cw.height() - ph - 28,
            pw, ph,
        )

    # --- The VIEW strip: reactor / screen / camera / tasks -----------------
    # Old or spoken names that land on a current tab.
    SECTION_ALIASES = {"holodesk": "camera", "holo": "camera", "desk": "camera", "holo desk": "camera", "reactor": "overview", "home": "overview",
                       "monitor": "telemetry", "systems": "telemetry", "system": "telemetry", "timers": "planner", "alarms": "planner",
                       "routines": "planner", "schedule": "planner", "help": "skills", "abilities": "skills", "map": "globe", "maps": "globe",
                       "team": "command", "agents": "command", "agent team": "command", "sketchlab": "sketch", "sketch lab": "sketch",
                       "results": "content", "briefings": "content", "phone": "remote", "pairing": "remote", "log": "logs", "file": "files",
                       "preferences": "settings", "appearance": "settings", "theme": "settings", "voice": "settings", "hotkeys": "settings"}

    def _on_globe_mode(self, mode: str) -> None:
        self._globe_mode = mode
        self._map_layout(mode == "2d" and self.current_view() == "globe")

    def _holo_fullscreen(self, on: bool) -> None:
        """The Holo Desk takes the whole screen; leaving it puts the window back."""
        if on and not self.isFullScreen() and self.isVisible():
            self._holo_fs = True
            self.showFullScreen()
        elif not on and getattr(self, "_holo_fs", False):
            self._holo_fs = False
            if self.isFullScreen():
                self.showNormal()

    def _map_layout(self, on: bool) -> None:
        """Give the map or the desk the whole hub (on), or put the rest back (off)."""
        if on == self._map_layout_on:
            return
        self._map_layout_on = on
        if on:
            self._map_restore = {"right": self._side.isVisible(), "content": self._content_panel.isVisible(),
                                 "rail_wide": getattr(self._rail, "_wide", True)}
            self._side.hide()
            self._content_panel.hide()
            self._rail.set_wide(False)
        else:
            r = getattr(self, "_map_restore", {})
            self._side.setVisible(r.get("right", True))
            self._content_panel.setVisible(r.get("content", False))
            self._rail.set_wide(r.get("rail_wide", True))

    def _arrange(self) -> None:
        """Sidebar, panels, conversation; the conversation on the side the user chose."""
        while self._body.count():
            self._body.takeAt(0)
        order = [(self._rail, 0), (self._center_split, 5), (self._side, 0)]
        if T.look["side"] == "left":
            order = [order[0], order[2], order[1]]
        for w, stretch in order:
            self._body.addWidget(w, stretch=stretch)

    # ── the look, names and voice: what the Settings panel calls ─────────────
    _save_key = staticmethod(lambda k, v: _write_config_key(k, v))

    def set_look(self, **kw) -> None:
        """Theme, accent, text size and the rest: shown now, saved now."""
        T.set_look(**kw)
        for k, v in kw.items():
            _write_config_key(T.KEYS[k], v)
        if "side" in kw:
            self._arrange()
        if "labels" in kw and not self._map_layout_on:
            self._rail.set_wide(bool(kw["labels"]))
        if "motion" in kw:
            self._power.emit_now(force=True)
        self._side.update(); self._top.update(); self._rail.update()

    def set_identity(self, name: str, user_name: str) -> None:
        name = name.strip() or "JARVIS"
        cfg = _read_full_config()
        if name == (cfg.get("assistant_name") or "JARVIS") and user_name.strip() == (cfg.get("user_name") or ""):
            return
        self._assistant_name = name
        self.setWindowTitle(name)
        self._top.set_name(name)
        self._log._ai_name_lc = name.lower()
        self.hud._assistant_name = name.upper()
        _write_config_key("assistant_name", name)
        _write_config_key("user_name", user_name.strip())
        self._log.append_log(f"SYS: Names saved. I'm {name}" + (f", you're {user_name.strip()}." if user_name.strip() else "."))

    def set_voice(self, voice: str) -> None:
        from memory.config_manager import get_voice, save_voice
        if voice != get_voice():
            save_voice(voice)
            self.rebuild_voice(f"Voice: {voice}")

    def rebuild_voice(self, why: str) -> None:
        """The voice is fixed when the session connects, so a new one means a new session."""
        self._log.append_log(f"SYS: {why}. Reconnecting the voice.")
        if self.on_voice_change:
            self.on_voice_change()

    def set_panel_sleep(self, seconds: int) -> None:
        self.panels.sleep_after = float(seconds)
        _write_config_key("ui_panel_sleep", int(seconds))

    def _recording_hotkey(self, on: bool) -> None:
        self._hotkeys.suspended = bool(on)

    def _set_graphics(self, mode: str) -> None:
        self._apply_control("graphics_mode", mode)

    def _focus_on(self) -> bool:
        from core import scheduler as sch
        return any(it.kind == "focus" for it in sch.get().items())

    def _toggle_brief(self) -> None:
        from memory.config_manager import get_brief_enabled, save_brief_enabled
        on = not get_brief_enabled()
        save_brief_enabled(on)
        self._log.append_log(f"SYS: Morning brief {'on' if on else 'off'}.")

    def _tell(self, text: str) -> None:
        """Give JARVIS an instruction as if it had been said, without showing it."""
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(text,), daemon=True).start()


    def toggle_side_panels(self, show: bool | None = None) -> None:
        """GUI thread: fold the conversation away, or bring it back."""
        show = (not self._side.isVisible()) if show is None else bool(show)
        self._side.setVisible(show)
        if self._map_layout_on:
            self._map_restore["right"] = show                       # leaving the map / desk keeps this choice
        try:
            from PyQt6.QtCore import QSettings
            QSettings("MarkLII", "hub").setValue("side_hidden", not show)
        except Exception:
            pass

    def show_view(self, name: str) -> None:
        """Older name for _open_section, kept for plugins and gestures."""
        self._open_section(name)

    def current_view(self) -> str:
        return self.panels.front

    # --- Live camera stream in HUD area ------------------------------------
    def _on_cam_stream(self, start: bool) -> None:
        if start:
            self.panels.show_guest(self._cam_page)
        else:
            self.panels.hide_guest()
            self._cam_live_lbl.clear()

    def _build_camera_page(self) -> QWidget:
        """The live camera tool borrows the panel space while it runs."""
        w = QWidget()
        T.css(w, lambda: f"background: {C.DARK};")
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        h = QHBoxLayout()
        h.setContentsMargins(18, 8, 10, 8)
        h.addWidget(_label("Camera", 9.5, weight=600))
        h.addStretch()
        x = _icon_button("x", "Close the camera")
        x.clicked.connect(self.stop_camera_stream)
        h.addWidget(x)
        v.addLayout(h)
        self._cam_live_lbl = QLabel()
        self._cam_live_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cam_live_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        v.addWidget(self._cam_live_lbl, stretch=1)
        return w

    def _on_cam_frame(self, data: bytes) -> None:
        px = QPixmap()
        px.loadFromData(data)
        if not px.isNull():
            w, h = self._cam_live_lbl.width(), self._cam_live_lbl.height()
            if w > 1 and h > 1:
                self._cam_live_lbl.setPixmap(
                    px.scaled(w, h,
                              Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
                )

    def start_camera_stream(self) -> None:
        self._cam_stop.clear()
        self._cam_stream_sig.emit(True)
        t = threading.Thread(target=self._cam_loop, daemon=True, name="cam-stream")
        t.start()

    def _cam_loop(self) -> None:
        lease = None
        try:
            import cv2
            from core.gestures import camera_lease
            # Reuse camera index detected by screen_processor (cached in api_keys.json)
            cam_idx = 0
            try:
                import json as _j
                cfg = _j.loads((CONFIG_DIR / "api_keys.json").read_text())
                cam_idx = int(cfg.get("camera_index", 0))
            except Exception:
                pass
            try:
                backend = cv2.CAP_DSHOW if _OS == "Windows" else cv2.CAP_ANY
            except AttributeError:
                backend = 0
            # The gesture engine holds the webcam for the life of the process;
            # borrow it for the duration of the stream and hand it straight back.
            lease = camera_lease()
            lease.__enter__()
            cap = cv2.VideoCapture(cam_idx, backend)
            if not cap.isOpened():
                cap = cv2.VideoCapture(0)
            if not cap.isOpened():
                return
            # warm-up frames
            for _ in range(5):
                cap.read()
            while not self._cam_stop.wait(0.033) and cap.isOpened():
                ret, frame = cap.read()
                if ret and frame is not None:
                    _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 65])
                    self._cam_frame_sig.emit(buf.tobytes())
            cap.release()
        except Exception as e:
            print(f"[Camera] Stream error: {e}")
        finally:
            if lease is not None:
                try:
                    lease.__exit__(None, None, None)
                except Exception:
                    pass
            self._cam_stream_sig.emit(False)

    def stop_camera_stream(self) -> None:
        self._cam_stop.set()

    # ------------------------------------------------------------------
    # Icon generation — arc-reactor style, rendered with Pillow
    # ------------------------------------------------------------------
    @staticmethod
    def _build_jarvis_icon(out_path: Path) -> bool:
        """
        Render a JARVIS arc-reactor icon at 4× resolution and downsample
        for crisp results at all sizes. Saves a multi-res .ico to out_path.
        Returns True on success.
        """
        try:
            import math
            import PIL.Image
            import PIL.ImageDraw
            import PIL.ImageFilter
        except ImportError:
            return False

        CYAN   = (0, 212, 255)
        DIM    = (0, 100, 140)
        DARK   = (0, 6, 10)
        GLOW   = (0, 160, 200)
        WHITE  = (220, 240, 255)

        def _render(sz: int) -> PIL.Image.Image:
            S  = sz * 4                     # draw at 4× then downscale
            img = PIL.Image.new("RGBA", (S, S), (0, 0, 0, 0))
            d   = PIL.ImageDraw.Draw(img)
            cx = cy = S // 2

            # ── filled background circle ──────────────────────────────────
            R = S // 2 - 2
            d.ellipse([cx-R, cy-R, cx+R, cy+R], fill=(*DARK, 255))

            # ── outer border ring ─────────────────────────────────────────
            lw = max(2, S // 40)
            d.ellipse([cx-R, cy-R, cx+R, cy+R],
                      outline=(*CYAN, 220), width=lw)

            # ── mid decorative ring ───────────────────────────────────────
            R2 = int(R * 0.72)
            d.ellipse([cx-R2, cy-R2, cx+R2, cy+R2],
                      outline=(*DIM, 180), width=max(1, lw // 2))

            # ── 6 radial spokes (hex bolt) ────────────────────────────────
            R_inner = int(R * 0.30)
            R_outer = int(R * 0.62)
            spoke_w = max(1, S // 80)
            for i in range(6):
                angle = math.radians(i * 60 - 30)
                x1 = cx + int(R_inner * math.cos(angle))
                y1 = cy + int(R_inner * math.sin(angle))
                x2 = cx + int(R_outer * math.cos(angle))
                y2 = cy + int(R_outer * math.sin(angle))
                d.line([x1, y1, x2, y2], fill=(*GLOW, 200), width=spoke_w)

            # ── 6 tick marks on outer ring ────────────────────────────────
            for i in range(6):
                angle = math.radians(i * 60)
                for dr in range(lw * 2):
                    rx = (R - lw - dr)
                    d.point(
                        [cx + int(rx * math.cos(angle)),
                         cy + int(rx * math.sin(angle))],
                        fill=(*WHITE, 220),
                    )

            # ── inner glowing ring ────────────────────────────────────────
            Ri = int(R * 0.26)
            d.ellipse([cx-Ri, cy-Ri, cx+Ri, cy+Ri],
                      outline=(*CYAN, 255), width=max(2, lw))

            # ── bright glow soft blur applied before core ─────────────────
            # (draw a slightly larger cyan circle on a separate layer)
            glow_layer = PIL.Image.new("RGBA", (S, S), (0, 0, 0, 0))
            gd = PIL.ImageDraw.Draw(glow_layer)
            Rc = int(R * 0.13)
            gd.ellipse([cx-Rc*2, cy-Rc*2, cx+Rc*2, cy+Rc*2],
                       fill=(*CYAN, 110))
            glow_layer = glow_layer.filter(PIL.ImageFilter.GaussianBlur(S // 14))
            img = PIL.Image.alpha_composite(img, glow_layer)
            d   = PIL.ImageDraw.Draw(img)

            # ── core dot ──────────────────────────────────────────────────
            d.ellipse([cx-Rc, cy-Rc, cx+Rc, cy+Rc], fill=(*WHITE, 255))

            # ── downscale to target size ──────────────────────────────────
            return img.resize((sz, sz), PIL.Image.LANCZOS)

        try:
            sizes  = [256, 128, 64, 48, 32, 16]
            frames = [_render(s) for s in sizes]
            frames[0].save(
                out_path,
                format="ICO",
                append_images=frames[1:],
                sizes=[(s, s) for s in sizes],
            )
            return True
        except Exception as e:
            print(f"[Shortcut] Icon generation failed: {e}")
            return False

    @staticmethod
    def _create_lnk_windows(lnk: str, target: str, args: str,
                             work_dir: str, icon_loc: str) -> None:
        """
        Create a Windows .lnk shortcut WITHOUT launching PowerShell or cmd.
        Tries win32com (pywin32) first; falls back to wscript.exe + VBScript.
        wscript.exe is a GUI-mode host — it never opens a console window.
        """
        # ── Option 1: pywin32 (pure Python COM, zero subprocess) ──────────
        try:
            from win32com.client import Dispatch   # type: ignore
            sh = Dispatch("WScript.Shell")
            sc = sh.CreateShortCut(lnk)
            sc.TargetPath       = target
            sc.Arguments        = f'"{args}"'
            sc.WorkingDirectory = work_dir
            sc.Description      = "J.A.R.V.I.S AI Assistant"
            sc.IconLocation     = icon_loc
            sc.save()
            return
        except ImportError:
            pass

        # ── Option 2: wscript.exe + VBScript (always available on Windows,
        #    GUI-mode executable — never opens a console window) ────────────
        vbs = "\n".join([
            'Set ws = CreateObject("WScript.Shell")',
            f'Set sc = ws.CreateShortcut("{lnk}")',
            f'sc.TargetPath = "{target}"',
            f'sc.Arguments = Chr(34) & "{args}" & Chr(34)',
            f'sc.WorkingDirectory = "{work_dir}"',
            'sc.Description = "J.A.R.V.I.S AI Assistant"',
            f'sc.IconLocation = "{icon_loc}"',
            'sc.Save',
        ])
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".vbs")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(vbs)
            proc = subprocess.Popen(
                ["wscript.exe", "/nologo", tmp],
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW,
            )
            proc.wait(timeout=10)
        finally:
            try:
                os.unlink(tmp)
            except Exception:
                pass

    @staticmethod
    def _get_desktop_dir() -> Path:
        """
        Resolve the user's REAL desktop directory instead of assuming
        ~/Desktop, which breaks when:
          • OneDrive "Known Folder Move" relocates the desktop
            (C:/Users/x/OneDrive/Desktop) — very common on Win 10/11;
          • the XDG desktop is localized on Linux (~/Masaüstü,
            ~/Schreibtisch, ~/Bureau, …).
        Falls back to ~/Desktop only as a last resort.
        """
        home = Path.home()
        _os = platform.system()

        if _os == "Windows":
            # ── 1) SHGetKnownFolderPath(FOLDERID_Desktop) — the canonical
            #       answer; follows OneDrive redirection. No dependencies. ──
            try:
                import ctypes
                from ctypes import wintypes

                class _GUID(ctypes.Structure):
                    _fields_ = [("Data1", wintypes.DWORD),
                                ("Data2", wintypes.WORD),
                                ("Data3", wintypes.WORD),
                                ("Data4", ctypes.c_ubyte * 8)]

                # FOLDERID_Desktop {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}
                fid = _GUID(0xB4BFCC3A, 0xDB2C, 0x424C,
                            (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9,
                                                 0x9A, 0x87, 0xC6, 0x41))
                buf = ctypes.c_wchar_p()
                if ctypes.windll.shell32.SHGetKnownFolderPath(
                        ctypes.byref(fid), 0, None, ctypes.byref(buf)) == 0:
                    p = Path(buf.value)
                    ctypes.windll.ole32.CoTaskMemFree(buf)
                    if p.is_dir():
                        return p
            except Exception:
                pass

            # ── 2) Registry: User Shell Folders (may contain %VARS%) ──────
            try:
                import winreg
                with winreg.OpenKey(
                        winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion"
                        r"\Explorer\User Shell Folders") as key:
                    val, _t = winreg.QueryValueEx(key, "Desktop")
                p = Path(os.path.expandvars(val))
                if p.is_dir():
                    return p
            except Exception:
                pass

        elif _os == "Linux":
            # ── xdg-user-dir honours localized names (~/Masaüstü, …) ──────
            try:
                out = subprocess.run(["xdg-user-dir", "DESKTOP"],
                                     capture_output=True, text=True, timeout=5)
                p = Path(out.stdout.strip())
                if out.stdout.strip() and p != home and p.is_dir():
                    return p
            except Exception:
                pass
            try:
                cfg = home / ".config" / "user-dirs.dirs"
                for line in cfg.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line.startswith("XDG_DESKTOP_DIR"):
                        val = line.split("=", 1)[1].strip().strip('"')
                        p = Path(val.replace("$HOME", str(home)))
                        if p != home and p.is_dir():
                            return p
            except Exception:
                pass

        # macOS: ~/Desktop is always the real path (localization is
        # display-only). Everything else lands here as a last resort.
        return home / "Desktop"

    def _create_desktop_shortcut(self):
        """
        Create a desktop shortcut on Windows / macOS / Linux.
        Never opens a terminal, console, or PowerShell window on any platform.
        """
        import stat as _stat
        script  = Path(__file__).resolve().parent / "main.py"
        python  = Path(sys.executable)
        desktop = self._get_desktop_dir()

        # Arc-reactor icon (.ico — also exported as .png for Linux/macOS)
        ico_path = Path(__file__).resolve().parent / "config" / "jarvis.ico"
        if not ico_path.exists():
            self._build_jarvis_icon(ico_path)

        try:
            _os = platform.system()

            # ── Windows ───────────────────────────────────────────────────────
            if _os == "Windows":
                pythonw  = python.parent / "pythonw.exe"
                target   = str(pythonw if pythonw.exists() else python)
                lnk      = str(desktop / "J.A.R.V.I.S.lnk")
                icon_loc = str(ico_path) if ico_path.exists() else f"{target},0"
                self._create_lnk_windows(lnk, target, str(script),
                                         str(script.parent), icon_loc)

            # ── macOS — proper .app bundle (no Terminal window) ───────────────
            elif _os == "Darwin":
                app     = desktop / "J.A.R.V.I.S.app"
                mac_dir = app / "Contents" / "MacOS"
                res_dir = app / "Contents" / "Resources"
                mac_dir.mkdir(parents=True, exist_ok=True)
                res_dir.mkdir(exist_ok=True)

                # Launcher executable (bash — runs as background process,
                # macOS does NOT open Terminal for executables inside .app bundles)
                launcher = mac_dir / "JARVIS"
                launcher.write_text(
                    "#!/usr/bin/env bash\n"
                    f'cd "{script.parent}"\n'
                    f'exec "{python}" "{script}"\n'
                )
                launcher.chmod(launcher.stat().st_mode
                               | _stat.S_IEXEC | _stat.S_IXGRP | _stat.S_IXOTH)

                # Minimal Info.plist (required for .app recognition)
                (app / "Contents" / "Info.plist").write_text(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                    '<plist version="1.0"><dict>\n'
                    '  <key>CFBundleExecutable</key><string>JARVIS</string>\n'
                    '  <key>CFBundleIdentifier</key>'
                    '<string>com.jarvis.assistant</string>\n'
                    '  <key>CFBundleName</key><string>J.A.R.V.I.S</string>\n'
                    '  <key>CFBundlePackageType</key><string>APPL</string>\n'
                    '  <key>CFBundleVersion</key><string>1.0</string>\n'
                    '</dict></plist>\n'
                )

                # Optional: copy icon as .icns (skip silently if Pillow is missing)
                try:
                    import PIL.Image
                    icns = res_dir / "AppIcon.icns"
                    PIL.Image.open(ico_path).save(icns, format="ICNS")
                    # Inject icon reference into plist
                    plist = app / "Contents" / "Info.plist"
                    txt = plist.read_text()
                    plist.write_text(
                        txt.replace(
                            '</dict></plist>',
                            '  <key>CFBundleIconFile</key>'
                            '<string>AppIcon</string>\n</dict></plist>\n',
                        )
                    )
                except Exception:
                    pass  # icon is optional

            # ── Linux — .desktop file (Terminal=false, no console) ────────────
            else:
                # Export .ico → .png for better desktop integration
                png_path = ico_path.with_suffix(".png")
                if not png_path.exists() and ico_path.exists():
                    try:
                        import PIL.Image
                        PIL.Image.open(ico_path).resize(
                            (256, 256), PIL.Image.LANCZOS
                        ).save(png_path, format="PNG")
                    except Exception:
                        png_path = ico_path  # fallback to .ico

                icon_line = f"Icon={png_path}\n" if png_path.exists() else ""
                desk = desktop / "J.A.R.V.I.S.desktop"
                desk.write_text(
                    "[Desktop Entry]\n"
                    "Name=J.A.R.V.I.S\n"
                    f"Exec={python} {script}\n"
                    f"Path={script.parent}\n"
                    "Type=Application\n"
                    "Terminal=false\n"
                    "Categories=Utility;\n"
                    + icon_line
                )
                desk.chmod(desk.stat().st_mode | 0o755)

            self._log.append_log("SYS: Desktop shortcut created.")
        except Exception as e:
            self._log.append_log(f"ERR: Shortcut failed — {e}")

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cw = self.centralWidget()
        for sheet in (self._overlay, self._confirm_overlay):
            if sheet is not None and sheet.isVisible():
                sheet.place()
        if hasattr(self, "_cam_preview"):
            pw, ph = _CameraPreview._W, self._cam_preview.height() or _CameraPreview._H
            self._cam_preview.setGeometry(cw.width() - self._side.WIDTH - pw - 16, cw.height() - ph - 16, pw, ph)
        if hasattr(self, "_palette") and self._palette.isVisible():
            self._palette.setGeometry(cw.rect())

    def showEvent(self, e):
        super().showEvent(e)
        self.panels.hub_visible(True)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.panels.hub_visible(False)

    def _update_metrics(self):
        if not self.isVisible():
            return                      # nothing on screen to update; the next tick after showing catches up
        snap = _metrics.snapshot()
        self._rail.set_vitals(snap["cpu"], snap["mem"])
        n = max(0, int(getattr(self, "_tasks_running", 0)))
        self._rail.set_badge("tasks", str(n) if n else "")

    def _tick_clock(self):
        if self.isVisible():
            self._top.tick()

    def _build_content_panel(self) -> QWidget:
        """What JARVIS just found, under whatever is open. The Results panel keeps the last twenty."""
        w = QWidget()
        w.setObjectName("ContentPanel")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(w, lambda: f"QWidget#ContentPanel {{ background: {C.PANEL}; border-top: 1px solid {C.BORDER}; }}")
        w.hide()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 10, 12, 10)
        lay.setSpacing(6)
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self._content_title_lbl = _label("", 9.5, weight=600)
        self._content_ts_lbl = _label("", 8.5, "TEXT_DIM")
        hdr.addWidget(self._content_title_lbl)
        hdr.addWidget(self._content_ts_lbl)
        hdr.addStretch()
        big = _icon_button("maximize", "Open in Results")
        big.clicked.connect(lambda: (w.hide(), self._open_section("content")))
        x = _icon_button("x", "Close")
        x.clicked.connect(w.hide)
        hdr.addWidget(big)
        hdr.addWidget(x)
        lay.addLayout(hdr)
        self._content_display = QTextEdit()
        self._content_display.setReadOnly(True)
        self._content_display.setFrameShape(QFrame.Shape.NoFrame)
        from hub_fonts import fit
        fit(self._content_display, 9)
        self._content_display.setMinimumHeight(60)
        T.css(self._content_display, lambda: f"QTextEdit {{ background: transparent; color: {C.TEXT_MED}; border: none; }}")
        lay.addWidget(self._content_display)
        return w

    def _show_content(self, title: str, text: str):
        """Slot — runs on Qt main thread. Files the result and shows it."""
        title = (title or "Result").strip()
        title = title.capitalize() if title.isupper() else title
        self._results.append((title[:60], text, time.time()))
        from hub_pages import MOST_RESULTS, keep_results
        del self._results[:-MOST_RESULTS]
        keep_results(self._results)
        page = self.panels.widget("content")
        if page is not None and hasattr(page, "refresh"):      # an open tab, in front or not, always has the newest
            page.refresh()
            if self.panels.on_screen("content"):
                return
        self._content_title_lbl.setText(title[:60])
        self._content_ts_lbl.setText(time.strftime("%H:%M"))
        from hub_pet_render import md_html
        self._content_display.setHtml(md_html(text, T.md_look()))
        self._content_display.moveCursor(self._content_display.textCursor().MoveOperation.Start)
        first_show = not self._content_panel.isVisible()
        self._content_panel.show()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 220, 120), 220])

    def _on_file_selected(self, path: str):
        from hub_pages import file_size
        p, size = Path(path), file_size(Path(path))
        self._files = [x for x in self._files if x != path][-15:] + [path]
        self._log.append_log(f"FILE: {p.name} ({size})")
        self._tell(f"[FILE_UPLOADED] path={path} | name={p.name} | "
                   f"type={p.suffix.lstrip('.')} | size={size} | "
                   f"Briefly tell the user you can see the file '{p.name}' "
                   f"({size}) has been uploaded and ask what they'd like to do with it.")

    def notify_phone_connected(self) -> None:
        page = self.panels.widget("remote")
        if page is not None:
            page.mark_connected()

    # ── Auto-start ──────────────────────────────────────────────────────────────

    def _check_autostart(self) -> bool:
        """Returns True if auto-start is currently registered on this OS."""
        try:
            if _OS == "Windows":
                import winreg
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ)
                try:
                    winreg.QueryValueEx(key, "JARVIS_AI")
                    return True
                except FileNotFoundError:
                    return False
                finally:
                    winreg.CloseKey(key)
            elif _OS == "Darwin":
                return (Path.home() / "Library" / "LaunchAgents"
                        / "com.jarvis.assistant.plist").exists()
            else:
                return (Path.home() / ".config" / "autostart" / "jarvis.desktop").exists()
        except Exception:
            return False

    def _toggle_autostart(self):
        currently_on = self._check_autostart()
        try:
            script = str(Path(__file__).resolve().parent / "main.py")
            if _OS == "Windows":
                import winreg
                reg = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS)
                if currently_on:
                    winreg.DeleteValue(reg, "JARVIS_AI")
                else:
                    pythonw = Path(sys.executable).parent / "pythonw.exe"
                    exe = str(pythonw if pythonw.exists() else sys.executable)
                    winreg.SetValueEx(reg, "JARVIS_AI", 0, winreg.REG_SZ,
                                      f'"{exe}" "{script}"')
                winreg.CloseKey(reg)
            elif _OS == "Darwin":
                plist_dir = Path.home() / "Library" / "LaunchAgents"
                plist_dir.mkdir(parents=True, exist_ok=True)
                plist = plist_dir / "com.jarvis.assistant.plist"
                if currently_on:
                    plist.unlink(missing_ok=True)
                else:
                    plist.write_text(
                        '<?xml version="1.0" encoding="UTF-8"?>\n'
                        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                        '<plist version="1.0"><dict>\n'
                        '  <key>Label</key><string>com.jarvis.assistant</string>\n'
                        '  <key>ProgramArguments</key><array>\n'
                        f'    <string>{sys.executable}</string>\n'
                        f'    <string>{script}</string>\n'
                        '  </array>\n'
                        '  <key>RunAtLoad</key><true/>\n'
                        '</dict></plist>\n'
                    )
            else:
                desk_dir = Path.home() / ".config" / "autostart"
                desk_dir.mkdir(parents=True, exist_ok=True)
                desk = desk_dir / "jarvis.desktop"
                if currently_on:
                    desk.unlink(missing_ok=True)
                else:
                    desk.write_text(
                        "[Desktop Entry]\n"
                        f"Name={self._assistant_name}\n"
                        f"Exec={sys.executable} {script}\n"
                        "Type=Application\nTerminal=false\n"
                        "X-GNOME-Autostart-enabled=true\n"
                    )
            enabled = not currently_on
            self._log.append_log(
                f"SYS: Auto-start {'enabled' if enabled else 'disabled'}.")
        except Exception as e:
            self._log.append_log(f"ERR: Auto-start failed — {e}")

    # ── Customization ────────────────────────────────────────────────────────────

    # ── Audio devices ────────────────────────────────────────────────────────

    def _on_audio_devices_applied(self):
        self._log.append_log("SYS: Audio devices updated.")
        if self.on_audio_device_change:
            self.on_audio_device_change()

    # ── Memory panel ─────────────────────────────────────────────────────────

    # ── Irreversible-action confirmation ─────────────────────────────────────

    def _show_confirm_banner(self, title: str, detail: str):
        from hub_settings import ConfirmSheet
        self._hide_confirm_banner()
        ov = ConfirmSheet(title, detail, parent=self.centralWidget())
        ov.answered.connect(self._on_confirm_answered)
        self._confirm_overlay = ov
        ov.show()
        ov.raise_()

    def _hide_confirm_banner(self):
        ov = getattr(self, "_confirm_overlay", None)
        if ov is not None:
            ov.hide()
            ov.deleteLater()
            self._confirm_overlay = None

    def _on_confirm_answered(self, accepted: bool):
        # Tear the banner down first: core.confirm.resolve() may be about to
        # shut the machine down, and a live widget mid-callback is not where you
        # want to be when that happens.
        self._hide_confirm_banner()
        try:
            from core.confirm import resolve
            resolve(bool(accepted))
        except Exception as e:
            self._log.append_log(f"ERR: Confirmation failed — {e}")

    # ── Clipboard intelligence ───────────────────────────────────────────────────

    def _on_clipboard_changed(self):
        try:
            text = QApplication.clipboard().text().strip()
            if len(text) >= 10:
                self._clipboard_sig.emit(text)
        except Exception:
            pass

    def _show_clipboard_panel(self, text: str):
        """Something was copied: offer it from the orb, quietly."""
        from core import selection
        from core import shortcuts as sc
        if selection.own_clipboard() or self._meeting or not sc.switch(_read_full_config(), "clipboard_panel"):
            return
        panel = self._ask_panel()
        if panel.isVisible() and (panel._busy or not panel._peek):
            return                               # don't yank away something the user is using
        panel.open_for(text, "", 0, source="clipboard", peek=True)

    # ────────────────────────────────────────────────────────────────────────────

    def _do_interrupt(self):
        # Interrupting ends the exchange, so the aurora goes down with it.
        self._set_awake(False)
        if self.on_interrupt:
            self.on_interrupt()

    def _toggle_mute(self):
        self._muted = not self._muted
        self._slept = False
        self.hud.muted = self._muted
        self._sync_mute_to_orb()
        if self._muted:
            self._apply_state("MUTED")
            self._log.append_log("SYS: Microphone muted.")
        else:
            self._apply_state("LISTENING")
            self._log.append_log("SYS: Microphone active.")

    def _sync_mute_to_orb(self):
        self._side.set_muted(self._muted)
        orb = getattr(self, "orb", None)
        if orb is not None:
            orb.muted = self._muted
        if self._muted:
            self._set_awake(False)
        else:
            self._sync_glow()

    def _send(self):
        self._side._send()

    def _send_text(self, txt: str) -> None:
        self._log.append_log(f"You: {txt}")
        self._tell(txt)

    def _apply_state(self, state: str):
        self.hud.state    = state
        self.hud.speaking = (state == "SPEAKING")
        self._top.set_state("MUTED" if self._muted and state not in ("SLEEPING", "SPEAKING", "THINKING") else state)
        self._side.set_state(state)
        # The floating layer mirrors the same state, so the orb and the
        # screen-edge aurora stay truthful while the hub is hidden.
        orb = getattr(self, "orb", None)
        if orb is not None:
            orb.muted = self._muted
            orb.set_state(state)
        # THINKING means the assistant heard something and is acting on it —
        # as good a wake signal as the gesture, and the only one this app gets
        # without a dedicated hotword engine. Plain LISTENING is idle standby
        # and deliberately does not light the aurora.
        if state == "THINKING" and not self._muted:
            self._set_awake(True)
        elif state == "SPEAKING":
            self._touch_awake()
        if self._muted:
            self._set_awake(False)
        else:
            self._sync_glow()

    def _check_config(self) -> bool:
        if not API_FILE.exists(): return False
        try:
            d = json.loads(API_FILE.read_text(encoding="utf-8"))
            return bool(d.get("gemini_api_key")) and bool(d.get("os_system"))
        except Exception:
            return False

    def _show_setup(self):
        from hub_settings import SetupSheet
        if self._overlay is not None:
            return
        ov = SetupSheet({"Darwin": "mac", "Windows": "windows"}.get(_OS, "linux"), self.centralWidget())
        ov.done.connect(self._on_setup_done)
        self._overlay = ov
        ov.show()
        ov.raise_()

    def _on_setup_done(self, key: str, os_name: str):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        API_FILE.write_text(
            json.dumps({"gemini_api_key": key, "os_system": os_name}, indent=4),
            encoding="utf-8",
        )
        self._ready = True
        if self._overlay:
            self._overlay.hide()
            self._overlay = None
        self._apply_state("LISTENING")
        self.orb.hub_open = True
        self._assistant_name = _read_full_config().get("assistant_name", "JARVIS") or "JARVIS"
        self._log.append_log(f"SYS: Initialised. OS={os_name.upper()}. {self._assistant_name} online.")

def _stay_awake() -> None:
    """Tell macOS this app is working even when its windows are covered or
    hidden. Otherwise App Nap may stretch its timers, and the orb, the clock
    and the reminders wake up late. The Mac itself may still sleep."""
    global _ACTIVITY
    if sys.platform != "darwin":
        return
    try:
        from Foundation import NSProcessInfo
        _ACTIVITY = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            0x00EFFFFF, "Listening, timers and the orb")     # NSActivityUserInitiatedAllowingIdleSystemSleep
    except Exception as exc:
        print(f"[UI] App Nap guard unavailable: {exc}")


_ACTIVITY = None                 # held for the life of the process


class _RootShim:
    def __init__(self, app: QApplication):
        self._app = app
    def mainloop(self):
        self._app.exec()
    def protocol(self, *_):
        pass


class JarvisUI:
    """The only surface JarvisLive talks to.

    Nothing below depends on the hub window being visible: state, logs,
    confirmations and content all land on widgets that exist whether or not
    the window is on screen, so every integration and tool behaves identically
    with the hub closed.
    """

    def __init__(self, face_path: str, size=None):
        # QtWebEngine (the 3D orb) must be imported, and OpenGL context
        # sharing enabled, BEFORE the QApplication exists -- afterwards it
        # refuses to start. Guarded so a machine without WebEngine simply
        # gets the 2D orb.
        if QApplication.instance() is None:
            try:
                from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
                QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
            except Exception:
                pass
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._app.setStyle("Fusion")
        _stay_awake()
        # Closing the hub must not end the process — the orb is the app.
        self._app.setQuitOnLastWindowClosed(False)
        self._win = MainWindow(face_path)
        from core.plugin_host import PluginHost
        self.plugins = PluginHost(self)        # plugin pages, displays, services (GUI thread)
        # First run still needs the window: the API-key setup lives inside it.
        if not self._win._ready:
            self._win.show()
            self._win.orb.hub_open = True
        self.root = _RootShim(self._app)

    def start_quietly(self) -> None:
        """--background: nothing on screen until somebody wants it (the Dock icon, or "show yourself").
        Also the tick that tells the keeper this thread is alive."""
        from core.remote import health
        self._win.orb.set_hidden(True)
        self._app.applicationStateChanged.connect(self._came_forward)
        health.serve()
        self._alive = QTimer(self._win)
        self._alive.timeout.connect(health.beat)
        self._alive.start(5000)

    def _came_forward(self, state) -> None:
        if state == Qt.ApplicationState.ApplicationActive and self._win.orb.isHidden():
            self._win.orb.set_hidden(False)
            self.show_hub()

    # ── hub visibility ──────────────────────────────────────────────────
    def show_hub(self, section: str = "") -> None:
        """Thread-safe: raise the hub, optionally landing on a subsection."""
        self._win._hub_sig.emit("show", section or "")

    def hide_hub(self) -> None:
        """Thread-safe: drop back to the floating orb."""
        self._win._hub_sig.emit("hide", "")

    def toggle_hub(self, section: str = "") -> None:
        self._win._hub_sig.emit("toggle", section or "")

    @property
    def hub_visible(self) -> bool:
        return self._win.isVisible()

    def task_started(self, name: str, args: dict | None = None, call_id: str = "") -> None:
        """A tool call began (any thread) — the TASKS view shows it running."""
        self._win._tasks_running = getattr(self._win, "_tasks_running", 0) + 1
        try:
            self._win._tasks_view.started(name, args, call_id)
        except Exception:
            pass

    def task_finished(self, name: str, result: str = "", ok: bool = True, call_id: str = "") -> None:
        self._win._tasks_running = max(0, getattr(self._win, "_tasks_running", 1) - 1)
        try:
            self._win._tasks_view.finished(name, result, ok, call_id)
        except Exception:
            pass

    @property
    def on_stop_task(self):
        return self._win.on_stop_task

    @on_stop_task.setter
    def on_stop_task(self, cb):
        self._win.on_stop_task = cb

    @property
    def hub_sections(self) -> list[str]:
        return MainWindow.section_names()

    @property
    def hub_section(self) -> str:
        return self._win._active_section

    # ── the floating orb ────────────────────────────────────────────────
    def orb_action(self, action: str) -> None:
        """Thread-safe: show | hide | expand | minimize | toggle."""
        self._win._orb_sig.emit((action or "toggle").strip().lower())

    @property
    def orb_visible(self) -> bool:
        return self._win.orb.isVisible()

    @property
    def orb_expanded(self) -> bool:
        return self._win.orb.expanded

    # ── sleep ───────────────────────────────────────────────────────────
    def sleep(self) -> None:
        """Thread-safe: mute and go off duty, without shutting anything down."""
        self._win._sleep_sig.emit(True)

    def wake(self) -> None:
        """Thread-safe: come back on duty."""
        self._win._sleep_sig.emit(False)

    @property
    def asleep(self) -> bool:
        return self._win._asleep()

    @property
    def sleeping(self) -> bool:
        """Put to sleep -- not merely muted, which is the user's own switch."""
        return bool(self._win._muted and self._win._slept)

    @property
    def on_wake(self):
        return self._win.on_wake

    @on_wake.setter
    def on_wake(self, cb):
        self._win.on_wake = cb

    @property
    def muted(self) -> bool:
        return self._win._muted

    @muted.setter
    def muted(self, v: bool):
        if v != self._win._muted:
            self._win._toggle_mute()

    @property
    def current_file(self) -> str | None:
        return self._win._side.current_file()

    @property
    def on_text_command(self):
        return self._win.on_text_command

    @on_text_command.setter
    def on_text_command(self, cb):
        self._win.on_text_command = cb

    @property
    def on_remote_clicked(self):
        return self._win.on_remote_clicked

    @on_remote_clicked.setter
    def on_remote_clicked(self, cb):
        self._win.on_remote_clicked = cb

    @property
    def on_interrupt(self):
        return self._win.on_interrupt

    @on_interrupt.setter
    def on_interrupt(self, cb):
        self._win.on_interrupt = cb

    @property
    def on_voice_change(self):
        return self._win.on_voice_change

    @on_voice_change.setter
    def on_voice_change(self, cb):
        self._win.on_voice_change = cb

    @property
    def on_audio_device_change(self):
        return self._win.on_audio_device_change

    @on_audio_device_change.setter
    def on_audio_device_change(self, cb):
        self._win.on_audio_device_change = cb

    def notify(self, title: str, body: str = "", kind: str = "info", **kw) -> None:
        """A heads-up card beside the orb. Thread-safe. kw: sticky, timeout, sound."""
        allowed = {k: v for k, v in kw.items() if k in ("sticky", "timeout", "sound", "key")}
        self._win._notify_sig.emit({"title": str(title), "body": str(body), "kind": kind, **allowed})

    def schedule_fired(self, item, ev: dict) -> None:
        from dataclasses import asdict
        self._win._sched_sig.emit(asdict(item), dict(ev))

    @property
    def quiet(self) -> bool:
        """Meeting or pet mode: show, don't speak."""
        return bool(getattr(self._win, "_meeting", False) or getattr(self._win, "_pet", False))

    @property
    def pet(self) -> bool:
        """Pet mode: the typed chat panel is the way in; tools must not talk."""
        return bool(getattr(self._win, "_pet", False))

    def show_confirm(self, title: str, detail: str) -> None:
        """Thread-safe: raise the irreversible-action gate. Called from action
        handlers running in executor threads, so it goes through a signal."""
        self._win._confirm_sig.emit(str(title)[:120], str(detail)[:300])

    def hide_confirm(self) -> None:
        """Thread-safe: take the gate down."""
        self._win._confirm_hide_sig.emit()

    @property
    def get_plugins(self):
        return self._win.get_plugins

    @get_plugins.setter
    def get_plugins(self, cb):
        self._win.get_plugins = cb

    def set_voice_bands(self, bands) -> None:
        """Thread-safe like set_audio_level: eighteen levels of his voice, or None. The reactor's cells follow them."""
        self._win.hud.voice_bands = self._win.orb.voice_bands = bands

    def set_audio_level(self, level: float) -> None:
        """Thread-safe: feed a 0.0–1.0 live audio level to the HUD waveform.
        Called from the audio threads; a plain float store is atomic under the
        GIL, so no signal/lock is needed for this cosmetic value."""
        try:
            self._win.hud.set_audio_level(level)
            self._win.orb.set_audio_level(level)
            self._win.glow.set_audio_level(level)
            # Sound extends a live exchange but never starts one, so ambient
            # room noise cannot light the aurora on its own.
            if level > 0.08:
                self._win._touch_awake()
        except Exception:
            pass

    def notify_phone_connected(self) -> None:
        self._win.notify_phone_connected()

    def set_state(self, state: str):
        self._win._state_sig.emit(state)

    def write_log(self, text: str):
        self._win._log_sig.emit(text)

    def live_caption(self, text: str) -> None:
        """Thread-safe: what is being heard, as it is heard."""
        self._win._caption_sig.emit(text)

    def wait_for_api_key(self):
        while not self._win._ready:
            time.sleep(0.1)

    def show_content(self, title: str, text: str):
        """Thread-safe: display content in the panel below the HUD."""
        self._win._content_sig.emit(title[:48], text[:4000])

    def prompt_reconfig(self):
        """Thread-safe: show the API key setup overlay (e.g. after an auth error)."""
        self._win._ready = False
        self._win._hub_sig.emit("show", "")
        self._win._reconfig_sig.emit()

    def show_camera_frame(self, img_bytes: bytes):
        """Thread-safe: show a webcam frame in the small overlay (screen captures)."""
        self._win._camera_sig.emit(img_bytes)

    def start_camera_stream(self) -> None:
        """Thread-safe: start live camera feed in the full HUD area."""
        self._win.start_camera_stream()

    def stop_camera_stream(self) -> None:
        """Thread-safe: stop the live camera feed."""
        self._win.stop_camera_stream()

    @property
    def assistant_name(self) -> str:
        return self._win._assistant_name

    def start_speaking(self):
        self.set_state("SPEAKING")

    def stop_speaking(self):
        if not self.muted:
            self.set_state("LISTENING")
