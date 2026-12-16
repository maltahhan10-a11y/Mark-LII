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
    QEasingCurve, QMimeData, QObject, QPoint, QPointF, QRectF, QSize, Qt,
    QTimer, QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QConicalGradient, QDragEnterEvent, QDropEvent, QFont,
    QFontDatabase, QKeySequence, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QRadialGradient, QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QStackedWidget, QTextEdit, QVBoxLayout, QWidget, QProgressBar,
)

import overlay as _ov
from hub_fonts import F as _F
from hub_nav import CommandPalette, NavRail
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


_DEFAULT_W, _DEFAULT_H = 980, 700
_MIN_W,     _MIN_H     = 820, 580
_LEFT_W  = 148
_RIGHT_W = 320

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"


class C:
    BG        = "#00060a"
    PANEL     = "#010d14"
    PANEL2    = "#010f18"
    BORDER    = "#0d3347"
    BORDER_B  = "#1a5c7a"
    BORDER_A  = "#0f4060"
    PRI       = "#00d4ff"
    PRI_DIM   = "#007a99"
    PRI_GHO   = "#001f2e"
    ACC       = "#ff6b00"
    ACC2      = "#ffcc00"
    GREEN     = "#00ff88"
    GREEN_D   = "#00aa55"
    RED       = "#ff3355"
    MUTED_C   = "#ff3366"
    TEXT      = "#8ffcff"
    TEXT_DIM  = "#3a8a9a"
    TEXT_MED  = "#5ab8cc"
    WHITE     = "#d8f8ff"
    DARK      = "#000d14"
    BAR_BG    = "#011520"


# Ana renge (accent) bağlı anahtarlar — durum renkleri (ACC, GREEN, RED…) sabit kalır
_HUE_LINKED = (
    "BG", "PANEL", "PANEL2", "BORDER", "BORDER_B", "BORDER_A",
    "PRI", "PRI_DIM", "PRI_GHO", "TEXT", "TEXT_DIM", "TEXT_MED",
    "WHITE", "DARK", "BAR_BG",
)
_PALETTE_DEFAULTS: dict[str, str] = {k: getattr(C, k) for k in _HUE_LINKED}

DEFAULT_UI_COLOR = _PALETTE_DEFAULTS["PRI"]


def apply_ui_accent(accent_hex: str) -> bool:
    """
    Seçilen accent rengine göre tüm turkuaz-ailesi paleti yeniden türetir
    (hue kaydırma — parlaklık/doygunluk oranları korunur, tasarım bozulmaz).
    Boyanan öğeler (HUD, dalga formu, metrikler) bir sonraki karede yeni
    rengi alır; stylesheet tabanlı paneller yeniden kurulduklarında alır.
    """
    import colorsys

    accent_hex = (accent_hex or "").strip().lower()
    if not (accent_hex.startswith("#") and len(accent_hex) == 7):
        return False
    try:
        int(accent_hex[1:], 16)
    except ValueError:
        return False

    def _hsv(h: str) -> tuple[float, float, float]:
        r = int(h[1:3], 16) / 255
        g = int(h[3:5], 16) / 255
        b = int(h[5:7], 16) / 255
        return colorsys.rgb_to_hsv(r, g, b)

    base_h            = _hsv(_PALETTE_DEFAULTS["PRI"])[0]
    acc_h, acc_s, _av = _hsv(accent_hex)
    dh   = acc_h - base_h
    grey = acc_s < 0.08   # griye yakın accent → tüm tema desaturize edilir

    for key, hex0 in _PALETTE_DEFAULTS.items():
        h, s, v = _hsv(hex0)
        if grey:
            s *= 0.15
        r, g, b = colorsys.hsv_to_rgb((h + dh) % 1.0, s, v)
        setattr(C, key, "#{:02x}{:02x}{:02x}".format(
            int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5)))
    return True


def current_palette() -> dict[str, str]:
    """C sınıfındaki accent'e bağlı renklerin anlık kopyası."""
    return {k: getattr(C, k) for k in _HUE_LINKED}


def retheme_all_widgets(old: dict[str, str], new: dict[str, str]) -> None:
    """
    CANLI tam tema değişimi. Uygulamadaki HER widget'ın stylesheet'inde eski
    palet renklerini yenileriyle değiştirir ve yeniden çizdirir. Böylece renk
    değişimi yalnızca boyanan öğelerde değil, panel/buton/kenarlık dahil tüm
    arayüzde ANINDA uygulanır — yeniden başlatma gerekmez.
    """
    mapping = {old[k].lower(): new[k].lower()
               for k in old if old[k].lower() != new.get(k, old[k]).lower()}
    if not mapping:
        return
    app = QApplication.instance()
    if app is None:
        return
    for w in app.allWidgets():
        try:
            ss = w.styleSheet()
            if ss:
                s2 = ss
                for o, n in mapping.items():
                    if o in s2:
                        s2 = s2.replace(o, n)
                if s2 != ss:
                    w.setStyleSheet(s2)
            w.update()
        except Exception:
            pass


def qcol(h: str, a: int = 255) -> QColor:
    c = QColor(h); c.setAlpha(a); return c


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
        self._init_web()
        self._tmr = QTimer(self)
        if self._web is None:
            self._tmr.timeout.connect(self._step)
            self._tmr.start(33)   # 30 fps
        else:
            self._tmr.timeout.connect(self._web_tick)
            self._tmr.start(50)   # 20 Hz: audio level + accent, nothing else

    # ── 3D hub (WebEngine) ────────────────────────────────────────────────
    def _init_web(self) -> None:
        try:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            html = Path(__file__).resolve().parent / "orb3d" / "hub.html"
            if not html.exists():
                return
            v = QWebEngineView(self)
            v.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            v.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(v)
            v.loadFinished.connect(self._on_web_loaded)
            v.setUrl(QUrl.fromLocalFile(str(html)))
            self._web = v
        except Exception as exc:
            print(f"[Hub] 3D hub unavailable ({exc}); using 2D")
            self._web = None

    def _on_web_loaded(self, ok: bool) -> None:
        self._web_ready = bool(ok)
        if ok:
            self._push_all()
            from core import plugin_host
            plugin_host.page_ready("hub", lambda code: self._web.page().runJavaScript(code))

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

    def _push_all(self) -> None:
        self._js(f"window.hub.setName({self._assistant_name_v!r})")
        self._js(f"window.hub.setMuted({str(bool(self._muted)).lower()})")
        self._js(f"window.hub.setState({self._state.lower()!r})")
        self._js(f"window.hub.setHands({int(self._hands_seen)}, {self._hand_pose!r})")
        self._js(f"window.hub.setStyle({_ov.hud_style()!r})")
        self._web_accent = ""

    def _web_tick(self) -> None:
        # audio: decay like the 2D path did, send only when it moved
        self._live_amp *= 0.86
        if abs(self._live_amp - self._web_level) > 0.01:
            self._web_level = self._live_amp
            self._js(f"window.hub.setLevel({self._web_level:.3f})")
        if C.PRI != self._web_accent:
            self._web_accent = C.PRI
            self._js(f"window.hub.setAccent({C.PRI!r})")
        parts = _ov.reactor_colors()
        if parts != getattr(self, "_web_parts", None):
            self._web_parts = parts
            import json as _json
            self._js(f"window.hub.setParts({_json.dumps(parts)})")

    def showEvent(self, e):
        super().showEvent(e)
        self._js("window.hub.setVisible(true)")

    def hideEvent(self, e):
        super().hideEvent(e)
        self._js("window.hub.setVisible(false)")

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


class MetricBar(QWidget):

    def __init__(self, label: str, color: str = C.PRI, parent=None):
        super().__init__(parent)
        self._label  = label
        self._color  = color
        self._value  = 0.0       # 0–100
        self._text   = "--"
        self._history: list[float] = []   # rolling sparkline, last 24 samples
        self.setFixedHeight(40)
        self.setMinimumWidth(80)

    def set_value(self, pct: float, text: str):
        self._value = max(0.0, min(100.0, pct))
        self._text  = text
        self._history.append(self._value)
        del self._history[:-24]
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()

        # Panel background with subtle border
        bg_path = QPainterPath()
        bg_path.addRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), 4, 4)
        p.fillPath(bg_path, qcol(C.PANEL2, 255))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(C.BORDER_A), 1))
        p.drawPath(bg_path)

        # Colour logic
        if self._value > 85:
            bar_col = qcol(C.RED)
        elif self._value > 65:
            bar_col = qcol(C.ACC)
        else:
            bar_col = qcol(self._color)

        # ── Sparkline mini-graph in the background ────────────────────────
        if len(self._history) >= 2:
            sp_x0, sp_x1 = 4, W - 4
            sp_y0, sp_y1 = H - 7, 3
            sp_w = sp_x1 - sp_x0
            sp_h = sp_y0 - sp_y1
            sp_path = QPainterPath()
            step  = sp_w / (len(self._history) - 1)
            for si, sv in enumerate(self._history):
                sx = sp_x0 + si * step
                sy = sp_y0 - (sv / 100.0) * sp_h
                if si == 0:
                    sp_path.moveTo(QPointF(sx, sy))
                else:
                    sp_path.lineTo(QPointF(sx, sy))
            # Closed fill area under the sparkline
            sp_fill = QPainterPath(sp_path)
            sp_fill.lineTo(QPointF(sp_x0 + (len(self._history)-1)*step, sp_y0))
            sp_fill.lineTo(QPointF(sp_x0, sp_y0))
            sp_fill.closeSubpath()
            col_c = QColor(bar_col)
            col_c.setAlpha(18)
            p.fillPath(sp_fill, col_c)
            pen = QPen(bar_col); pen.setWidthF(0.9); pen.setCosmetic(True)
            col_line = QColor(bar_col); col_line.setAlpha(65)
            pen.setColor(col_line)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(sp_path)

        # ── Progress bar ──────────────────────────────────────────────────
        bar_h  = 3
        bar_y  = H - bar_h - 3
        bar_w  = W - 10
        bar_x  = 5
        fill_w = int(bar_w * self._value / 100)

        p.setBrush(QBrush(qcol(C.BAR_BG)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), 1.5, 1.5)

        if fill_w > 0:
            # Glowing fill: a gradient from dim to bright along the bar
            grad = QLinearGradient(QPointF(bar_x, 0), QPointF(bar_x + fill_w, 0))
            grad.setColorAt(0.0, QColor(bar_col.red(), bar_col.green(),
                                        bar_col.blue(), 80))
            grad.setColorAt(0.7, bar_col)
            grad.setColorAt(1.0, QColor(255, 255, 255, 200))
            p.setBrush(QBrush(grad))
            p.drawRoundedRect(QRectF(bar_x, bar_y, fill_w, bar_h), 1.5, 1.5)

        # ── Labels ────────────────────────────────────────────────────────
        p.setFont(_F(7, QFont.Weight.Bold))
        p.setPen(QPen(qcol(C.TEXT_DIM), 1))
        p.drawText(QRectF(6, 4, 44, 14),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self._label)

        p.setFont(_F(9, QFont.Weight.Bold))
        p.setPen(QPen(bar_col if self._text != "--" else qcol(C.TEXT_DIM), 1))
        p.drawText(QRectF(0, 3, W - 5, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   self._text)
        p.end()

class LogWidget(QTextEdit):
    _sig = pyqtSignal(str)

    # A session runs for days and every line stayed in the document, so the
    # widget's memory grew without bound and each repaint had more to lay
    # out. The oldest blocks are dropped instead: 600 entries is far more
    # than anyone scrolls back through, and the file on disk keeps the rest.
    MAX_BLOCKS = 600

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.document().setMaximumBlockCount(self.MAX_BLOCKS)
        self.setFont(_F(9))
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setStyleSheet(f"""
            QTextEdit {{
                background: {C.PANEL};
                color: {C.TEXT};
                border: 1px solid {C.BORDER};
                border-radius: 4px;
                padding: 6px;
                selection-background-color: {C.PRI_GHO};
            }}
            QScrollBar:vertical {{
                background: {C.BG};
                width: 8px;
                border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {C.BORDER_B};
                border-radius: 4px;
                min-height: 20px;
            }}
        """)
        self._queue: list[str] = []
        self._typing  = False
        self._text    = ""
        self._pos     = 0
        self._tag     = "sys"
        self._ai_name_lc = "jarvis"   # updated when assistant name changes
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._sig.connect(self._enqueue)

    def append_log(self, text: str):
        self._sig.emit(text)

    def _enqueue(self, text: str):
        self._queue.append(text)
        if not self._typing:
            self._next()

    _CHIPS = {"you": "YOU", "ai": None, "file": "FILE", "err": "ERROR", "sys": "SYS"}

    def _next(self):
        if not self._queue:
            self._typing = False
            return
        self._typing = True
        raw = self._queue.pop(0)
        tl = raw.lower()
        _ai_pfx = f"{self._ai_name_lc}:"
        if   tl.startswith("you:"):                              self._tag, cut = "you", 4
        elif tl.startswith(_ai_pfx):                             self._tag, cut = "ai", len(_ai_pfx)
        elif tl.startswith("jarvis:"):                           self._tag, cut = "ai", 7
        elif tl.startswith("file:"):                             self._tag, cut = "file", 5
        elif tl.startswith("sys:"):                              self._tag, cut = "sys", 4
        elif tl.startswith("err:") or tl.startswith("error:"):   self._tag, cut = "err", tl.index(":") + 1
        elif "err" in tl:                                        self._tag, cut = "err", 0
        else:                                                    self._tag, cut = "sys", 0
        self._text = raw[cut:].strip()
        self._pos  = 0

        # Each entry is its own block: a coloured chip naming the speaker,
        # then the words. The chip is inserted whole; only the words type.
        from PyQt6.QtGui import QTextBlockFormat, QTextCharFormat, QTextCursor
        # A detached cursor: moving the widget's own cursor while the block
        # limit trims the top is what spewed "setPosition out of range".
        cur = QTextCursor(self.document())
        cur.movePosition(cur.MoveOperation.End)
        bf = QTextBlockFormat()
        bf.setTopMargin(5)
        bf.setLeftMargin(2)
        if self.document().isEmpty() or not cur.atBlockStart():
            cur.insertBlock(bf)
        else:
            cur.setBlockFormat(bf)
        col = self._colour()
        chip = QTextCharFormat()
        chip_name = self._CHIPS.get(self._tag) or self._ai_name_lc.upper()
        chip.setForeground(QBrush(qcol(C.BG)))
        chip.setBackground(QBrush(col))
        chip.setFontWeight(QFont.Weight.Bold)
        chip.setFontPointSize(7.5)
        cur.insertText(f" {chip_name} ", chip)
        plain = QTextCharFormat()
        plain.setForeground(QBrush(qcol(C.TEXT) if self._tag == "ai" else col))
        cur.insertText("  ", plain)
        self._body_fmt = plain
        self._stick_bottom()
        # Speech types; system noise appears whole. Long answers type in
        # bigger steps so a paragraph does not take longer to read than to say.
        n = len(self._text)
        self._chunk = 1 if n < 40 else (3 if n < 220 else 8)
        if self._tag in ("sys", "file", "err"):
            self._chunk = max(self._chunk, 12)
        # Nobody watching, or a backlog (start-up): put the line in whole, so the
        # animation never runs unseen and never holds newer lines back.
        if not self.isVisible() or len(self._queue) > 3:
            self._chunk = max(1, n)
        self._tmr.start(14)

    def _colour(self):
        return {
            "you":  qcol(C.WHITE),
            "ai":   qcol(C.PRI),
            "err":  qcol(C.RED),
            "file": qcol(C.GREEN),
            "sys":  qcol(C.ACC2),
        }.get(self._tag, qcol(C.TEXT))

    def _step(self):
        if self._pos < len(self._text):
            from PyQt6.QtGui import QTextCursor
            piece = self._text[self._pos:self._pos + self._chunk]
            cur = QTextCursor(self.document())
            cur.movePosition(cur.MoveOperation.End)
            cur.insertText(piece, self._body_fmt)
            self._stick_bottom()
            self._pos += len(piece)
        else:
            self._tmr.stop()
            self._stick_bottom()
            QTimer.singleShot(20, self._next)

    def _stick_bottom(self) -> None:
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())

_FILE_ICONS = {                      # category -> (Lucide icon, colour)
    "image":   ("file-image", "#00d4ff"), "video":   ("file-video", "#ff6b00"),
    "audio":   ("file-audio", "#cc44ff"), "pdf":     ("file-text", "#ff4444"),
    "word":    ("file-text", "#4488ff"), "excel":   ("file-spreadsheet", "#44bb44"),
    "code":    ("file-code", "#ffcc00"), "archive": ("file-archive", "#ff8844"),
    "pptx":    ("presentation", "#ff6622"), "text":    ("file-text", "#aaaaaa"),
    "data":    ("database", "#88ddff"), "unknown": ("paperclip", "#888888"),
}
_EXT_TO_CAT = {
    **dict.fromkeys(["jpg","jpeg","png","gif","webp","bmp","tiff","svg","ico"], "image"),
    **dict.fromkeys(["mp4","avi","mov","mkv","wmv","flv","webm","m4v"],         "video"),
    **dict.fromkeys(["mp3","wav","ogg","m4a","aac","flac","wma","opus"],        "audio"),
    **dict.fromkeys(["pdf"],                                                     "pdf"),
    **dict.fromkeys(["doc","docx"],                                              "word"),
    **dict.fromkeys(["xls","xlsx","ods"],                                        "excel"),
    **dict.fromkeys(["ppt","pptx"],                                              "pptx"),
    **dict.fromkeys(["py","js","ts","jsx","tsx","html","css","java","c","cpp",
                     "cs","go","rs","rb","php","swift","kt","sh","sql","lua"],   "code"),
    **dict.fromkeys(["zip","rar","tar","gz","7z","bz2","xz"],                   "archive"),
    **dict.fromkeys(["txt","md","rst","log"],                                    "text"),
    **dict.fromkeys(["csv","tsv","json","xml"],                                  "data"),
}

def _file_category(path: Path) -> str:
    return _EXT_TO_CAT.get(path.suffix.lower().lstrip("."), "unknown")


class TelemetryMatrix(QWidget):
    """A futuristic live telemetry readout: a scrolling matrix of the machine's
    vitals, rendered as glowing columns of data rather than bars.

    This is the hub's "cooler" face — the same CPU / RAM / net data the monitor
    panel shows, but presented as the kind of readout a sci-fi operations deck
    would have. It is fed by the same _SysMetrics instance the rest of the UI
    uses, so the numbers are always real.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._metrics = None
        self._tick = 0
        self._hist: dict[str, list[float]] = {}
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(500)

    def set_metrics(self, metrics) -> None:
        self._metrics = metrics

    def _step(self) -> None:
        if self._metrics is None or not self.isVisible():
            return
        with self._metrics._lock:
            vals = {"cpu": self._metrics.cpu, "mem": self._metrics.mem, "net": self._metrics.net,
                    "gpu": self._metrics.gpu, "tmp": self._metrics.tmp}
        try:
            vals["proc"] = float(len(psutil.pids()))
        except Exception:
            vals["proc"] = 0.0
        self._vals = vals
        for k, v in vals.items():
            h = self._hist.setdefault(k, [])
            h.append(max(0.0, float(v)))
            del h[:-90]
        self._tick += 1
        self.update()

    # (key, label, colour attr or hex, max for the gauge, formatter)
    _CARDS = (
        ("cpu", "PROCESSOR", "PRI", 100, lambda v: (f"{v:.0f}", "%")),
        ("mem", "MEMORY", "ACC2", 100, lambda v: (f"{v:.0f}", "%")),
        ("gpu", "GRAPHICS", "ACC", 100, lambda v: (f"{v:.0f}", "%") if v >= 0 else ("—", "")),
        ("net", "NETWORK", "GREEN", 10, lambda v: (f"{v*1024:.0f}", "KB/s") if v < 1 else (f"{v:.1f}", "MB/s")),
        ("tmp", "THERMAL", "#ff6688", 100, lambda v: (f"{v:.0f}", "°C") if v >= 0 else ("—", "")),
        ("proc", "PROCESSES", "TEXT", 900, lambda v: (f"{v:.0f}", "")),
    )

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        g = QRadialGradient(W / 2, H / 2, max(W, H) * 0.7)
        g.setColorAt(0, qcol(C.PANEL)); g.setColorAt(1, qcol(C.BG))
        p.fillRect(self.rect(), g)
        p.setFont(_F(9, QFont.Weight.Bold)); p.setPen(qcol(C.PRI))
        p.drawText(QRectF(18, 12, W - 36, 20), Qt.AlignmentFlag.AlignLeft, "◈  LIVE TELEMETRY")
        p.setFont(_F(7.5, mono=True)); p.setPen(qcol(C.TEXT_DIM))
        p.drawText(QRectF(18, 12, W - 36, 20), Qt.AlignmentFlag.AlignRight,
                   (f"ANSWERS IN {wait:.1f} s  ·  " if (wait := turn_timer.typical()) else "")
                   + f"{platform.node().split('.')[0].upper()}  ·  T+{self._tick * 0.5:,.0f}s")
        vals = getattr(self, "_vals", None)
        if not vals:
            p.setPen(qcol(C.TEXT_DIM)); p.setFont(_F(9))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Linking telemetry…")
            p.end(); return
        cols = 3 if W > 560 else 2
        rows = (len(self._CARDS) + cols - 1) // cols
        gap, top = 12, 42
        cw = (W - 36 - gap * (cols - 1)) / cols
        ch = min(170.0, (H - top - 18 - gap * (rows - 1)) / rows)
        for i, (key, label, col, vmax, fmt) in enumerate(self._CARDS):
            x = 18 + (i % cols) * (cw + gap); y = top + (i // cols) * (ch + gap)
            color = getattr(C, col, col)
            r = QRectF(x, y, cw, ch)
            p.setPen(QPen(qcol(C.BORDER_A), 1)); p.setBrush(qcol(C.PANEL2, 210)); p.drawRoundedRect(r, 10, 10)
            p.setPen(QPen(qcol(color, 200), 2)); p.drawLine(QPointF(x + 14, y + 1), QPointF(x + 44, y + 1))
            v = vals.get(key, 0.0)
            frac = 0.0 if v < 0 else min(1.0, v / vmax)
            gs = min(ch - 34, cw * 0.36)                    # gauge
            gr = QRectF(x + 14, y + 26, gs, gs)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(_round_pen(qcol(C.BAR_BG), 6)); p.drawArc(gr, 225 * 16, -270 * 16)
            p.setPen(_round_pen(qcol(color, 60), 11)); p.drawArc(gr, 225 * 16, int(-270 * 16 * frac))
            p.setPen(_round_pen(qcol(color), 5)); p.drawArc(gr, 225 * 16, int(-270 * 16 * frac))
            num, unit = fmt(v)
            p.setPen(qcol(C.WHITE)); p.setFont(_F(max(9.0, gs / 5.2), QFont.Weight.Bold))
            p.drawText(gr.adjusted(0, -4, 0, -4), Qt.AlignmentFlag.AlignCenter, num)
            p.setPen(qcol(C.TEXT_DIM)); p.setFont(_F(6.5, mono=True))
            p.drawText(gr.adjusted(0, gs * 0.38, 0, 0), Qt.AlignmentFlag.AlignCenter, unit)
            tx = gr.right() + 14
            p.setFont(_F(8, QFont.Weight.Bold)); p.setPen(qcol(color))
            p.drawText(QRectF(tx, y + 12, cw - (tx - x) - 12, 18), Qt.AlignmentFlag.AlignLeft, label)
            hist = self._hist.get(key, [])
            sp = QRectF(tx, y + 38, x + cw - tx - 14, ch - 56)
            if len(hist) > 1 and sp.width() > 20:
                top_v = max(max(hist), vmax * 0.25, 1e-6)
                path = QPainterPath()
                for j, hv in enumerate(hist):
                    pt = QPointF(sp.left() + sp.width() * j / (len(hist) - 1), sp.bottom() - sp.height() * min(1.0, hv / top_v))
                    if j == 0: path.moveTo(pt)
                    else: path.lineTo(pt)
                fill = QPainterPath(path); fill.lineTo(sp.right(), sp.bottom()); fill.lineTo(sp.left(), sp.bottom()); fill.closeSubpath()
                lg = QLinearGradient(0, sp.top(), 0, sp.bottom()); lg.setColorAt(0, qcol(color, 80)); lg.setColorAt(1, qcol(color, 0))
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(lg); p.drawPath(fill)
                p.setPen(QPen(qcol(color), 1.4)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
                p.setFont(_F(6.5, mono=True)); p.setPen(qcol(C.TEXT_DIM))
                p.drawText(QRectF(sp.left(), sp.bottom() + 2, sp.width(), 12), Qt.AlignmentFlag.AlignRight,
                           f"peak {fmt(max(hist))[0]}{fmt(max(hist))[1]}")
        p.end()

def _round_pen(color, width) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    return pen


def _fmt_size(size: int) -> str:
    if   size < 1024:    return f"{size} B"
    elif size < 1024**2: return f"{size/1024:.1f} KB"
    elif size < 1024**3: return f"{size/1024**2:.1f} MB"
    else:                return f"{size/1024**3:.1f} GB"


class FileDropZone(QWidget):
    file_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(100)
        self._current_file: str | None = None
        self._hovering  = False
        self._drag_over = False
        self._dash_offset = 0.0
        self._anim_tmr = QTimer(self)
        self._anim_tmr.timeout.connect(self._animate)
        self._anim_tmr.start(40)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._canvas = _DropCanvas(self)
        layout.addWidget(self._canvas)

    def _animate(self):
        self._dash_offset = (self._dash_offset + 0.8) % 20
        self._canvas.update()

    # The marching dashes only run while the zone is on screen: the hub
    # spends most of its life hidden behind the orb.
    def showEvent(self, e):
        self._anim_tmr.start(40)
        super().showEvent(e)

    def hideEvent(self, e):
        self._anim_tmr.stop()
        super().hideEvent(e)

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._drag_over = True; self._canvas.update()

    def dragLeaveEvent(self, e):
        self._drag_over = False; self._canvas.update()

    def dropEvent(self, e: QDropEvent):
        self._drag_over = False
        urls = e.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if Path(path).is_file():
                self._set_file(path)
        self._canvas.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._browse()

    def enterEvent(self, e):
        self._hovering = True; self._canvas.update()

    def leaveEvent(self, e):
        self._hovering = False; self._canvas.update()

    def current_file(self) -> str | None:
        return self._current_file

    def clear_file(self):
        self._current_file = None; self._canvas.update()

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select a file for JARVIS", str(Path.home()),
            "All Files (*.*);;"
            "Images (*.jpg *.jpeg *.png *.gif *.webp *.bmp *.svg);;"
            "Documents (*.pdf *.docx *.txt *.md *.pptx);;"
            "Data (*.csv *.xlsx *.json *.xml);;"
            "Code (*.py *.js *.ts *.html *.css *.java *.cpp *.go);;"
            "Audio (*.mp3 *.wav *.ogg *.m4a *.aac *.flac);;"
            "Video (*.mp4 *.avi *.mov *.mkv *.wmv *.webm);;"
            "Archives (*.zip *.rar *.tar *.gz *.7z)",
        )
        if path:
            self._set_file(path)

    def _set_file(self, path: str):
        self._current_file = path
        self._canvas.update()
        self.file_selected.emit(path)


class _DropCanvas(QWidget):
    def __init__(self, zone: FileDropZone):
        super().__init__(zone)
        self._z = zone

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        z    = self._z
        W, H = self.width(), self.height()
        pad  = 6
        rect = QRectF(pad, pad, W - pad * 2, H - pad * 2)

        bg_col = qcol("#001a24" if z._drag_over else ("#001218" if z._hovering else C.PANEL))
        p.setBrush(QBrush(bg_col)); p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 6, 6)

        if z._current_file:   border_col = qcol(C.GREEN, 200)
        elif z._drag_over:    border_col = qcol(C.PRI, 230)
        elif z._hovering:     border_col = qcol(C.BORDER_B, 200)
        else:                 border_col = qcol(C.BORDER, 160)

        pen = QPen(border_col, 1.5, Qt.PenStyle.DashLine)
        pen.setDashOffset(z._dash_offset)
        p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 6, 6)

        if z._current_file:   self._paint_file(p, W, H)
        elif z._drag_over:    self._paint_drag_over(p, W, H)
        else:                 self._paint_idle(p, W, H, z._hovering)

        p.end()

    def _paint_idle(self, p, W, H, hover):
        cx, cy = W / 2, H / 2
        col = qcol(C.PRI_DIM if not hover else C.PRI)
        p.setPen(QPen(col, 2)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(cx, cy - 14), QPointF(cx, cy + 4))
        p.drawLine(QPointF(cx - 8, cy - 6), QPointF(cx, cy - 14))
        p.drawLine(QPointF(cx + 8, cy - 6), QPointF(cx, cy - 14))
        p.drawLine(QPointF(cx - 14, cy + 4), QPointF(cx + 14, cy + 4))
        p.setFont(_F(8))
        p.setPen(QPen(qcol(C.PRI_DIM if not hover else C.TEXT), 1))
        p.drawText(QRectF(0, cy + 8, W, 16), Qt.AlignmentFlag.AlignCenter,
                   "Drop file here  or  Click to Browse")
        p.setFont(_F(7))
        p.setPen(QPen(qcol("#1a4a5a"), 1))
        p.drawText(QRectF(0, cy + 24, W, 14), Qt.AlignmentFlag.AlignCenter,
                   "Images · Video · Audio · PDF · Docs · Code · Data")

    def _paint_drag_over(self, p, W, H):
        cx, cy = W / 2, H / 2
        p.setFont(_F(20))
        p.setPen(QPen(qcol(C.PRI), 1))
        import hub_icons
        hub_icons.paint(p, "file-up", QRectF(W / 2 - 16, cy - 30, 32, 32), qcol(C.PRI))
        p.setFont(_F(8, QFont.Weight.Bold))
        p.setPen(QPen(qcol(C.PRI), 1))
        p.drawText(QRectF(0, cy + 12, W, 16), Qt.AlignmentFlag.AlignCenter, "Release to load")

    def _paint_file(self, p, W, H):
        path = Path(self._z._current_file)
        cat  = _file_category(path)
        icon, icon_col = _FILE_ICONS.get(cat, _FILE_ICONS["unknown"])
        size_str = _fmt_size(path.stat().st_size)
        ext_str  = path.suffix.upper().lstrip(".") or "FILE"

        block_x, block_w = 10, 60
        import hub_icons
        hub_icons.paint(p, icon, QRectF(block_x, H / 2 - 17, block_w, 34), icon_col)

        tx = block_x + block_w + 6
        tw = W - tx - 38

        p.setFont(_F(8, QFont.Weight.Bold))
        p.setPen(QPen(qcol(C.WHITE), 1))
        name = path.name if len(path.name) <= 34 else path.name[:31] + "..."
        p.drawText(QRectF(tx, H * 0.18, tw, 16),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)

        p.setFont(_F(7))
        p.setPen(QPen(qcol(C.TEXT_DIM), 1))
        p.drawText(QRectF(tx, H * 0.18 + 18, tw, 14),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"{ext_str}  ·  {size_str}")

        p.setFont(_F(6))
        p.setPen(QPen(qcol("#1e5c6a"), 1))
        par = str(path.parent)
        if len(par) > 42: par = "…" + par[-41:]
        p.drawText(QRectF(tx, H * 0.18 + 34, tw, 12),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, par)

        p.setFont(_F(9, QFont.Weight.Bold))
        p.setPen(QPen(qcol(C.RED, 180), 1))
        p.drawText(QRectF(W - 34, 0, 28, H), Qt.AlignmentFlag.AlignCenter, "✕")

    def mousePressEvent(self, e):
        z = self._z
        if z._current_file and e.pos().x() > self.width() - 34:
            z.clear_file()
        else:
            z.mousePressEvent(e)


class _CameraPreview(QWidget):
    """Floating overlay that briefly shows what the camera captured."""

    _W, _H = 244, 188

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            _CameraPreview {{
                background: rgba(0, 6, 10, 242);
                border: 1px solid {C.PRI};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._W)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 5, 6, 6)
        lay.setSpacing(4)

        hdr = QHBoxLayout()
        title = QLabel("◈  VISUAL INPUT")
        title.setFont(_F(7, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(title)
        hdr.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(16, 16)
        close_btn.setFont(_F(8))
        close_btn.setStyleSheet(
            f"color: {C.TEXT_DIM}; background: transparent; border: none;"
        )
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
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


class SetupOverlay(QWidget):
    done = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            SetupOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)

        detected = {"darwin": "mac", "windows": "windows"}.get(
            _OS.lower(), "linux"
        )
        self._sel_os = detected

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 22, 30, 22)
        layout.setSpacing(8)

        def _lbl(txt, font_size=9, bold=False, color=C.PRI,
                 align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(_F(font_size,
                            QFont.Weight.Bold if bold else QFont.Weight.Normal))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            return w

        layout.addWidget(_lbl("◈  INITIALISATION REQUIRED", 13, True))
        layout.addWidget(_lbl("Configure J.A.R.V.I.S. before first boot.", 9, color=C.PRI_DIM))
        layout.addSpacing(6)

        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER};"); layout.addWidget(sep)
        layout.addSpacing(4)

        layout.addWidget(_lbl("GEMINI API KEY", 8, color=C.TEXT_DIM,
                               align=Qt.AlignmentFlag.AlignLeft))
        self._key_input = QLineEdit()
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setPlaceholderText("AIza…")
        self._key_input.setFont(_F(10))
        self._key_input.setFixedHeight(32)
        self._key_input.setStyleSheet(f"""
            QLineEdit {{
                background: #000d12; color: {C.TEXT};
                border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px;
            }}
            QLineEdit:focus {{ border: 1px solid {C.PRI}; }}
        """)
        layout.addWidget(self._key_input)
        layout.addSpacing(12)

        sep2 = QFrame(); sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet(f"color: {C.BORDER};"); layout.addWidget(sep2)
        layout.addSpacing(4)

        layout.addWidget(_lbl("OPERATING SYSTEM", 8, color=C.TEXT_DIM,
                               align=Qt.AlignmentFlag.AlignLeft))
        det_name = {"windows": "Windows", "mac": "macOS", "linux": "Linux"}[detected]
        layout.addWidget(_lbl(f"Auto-detected: {det_name}", 8, color=C.ACC2,
                               align=Qt.AlignmentFlag.AlignLeft))

        os_row = QHBoxLayout(); os_row.setSpacing(6)
        self._os_btns: dict[str, QPushButton] = {}
        for key, label in [("windows","⊞  Windows"),("mac","  macOS"),("linux","Linux")]:
            btn = QPushButton(label)
            btn.setFont(_F(9, QFont.Weight.Bold))
            btn.setFixedHeight(32)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self._sel(k))
            os_row.addWidget(btn)
            self._os_btns[key] = btn
        layout.addLayout(os_row)
        self._sel(detected)
        layout.addSpacing(12)

        init_btn = QPushButton("▸  INITIALISE SYSTEMS")
        init_btn.setFont(_F(10, QFont.Weight.Bold))
        init_btn.setFixedHeight(36)
        init_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        init_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px;
            }}
            QPushButton:hover {{
                background: {C.PRI_GHO}; border: 1px solid {C.PRI};
            }}
        """)
        init_btn.clicked.connect(self._submit)
        layout.addWidget(init_btn)

    def _sel(self, key: str):
        self._sel_os = key
        pal = {"windows":(C.PRI,"#001a22"),"mac":(C.ACC2,"#1a1400"),"linux":(C.GREEN,"#001a0d")}
        for k, btn in self._os_btns.items():
            if k == key:
                fg, bg = pal[k]
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background: {fg}; color: {bg};
                        border: none; border-radius: 3px; font-weight: bold;
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background: #000d12; color: {C.TEXT_DIM};
                        border: 1px solid {C.BORDER}; border-radius: 3px;
                    }}
                    QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
                """)

    def _submit(self):
        key = self._key_input.text().strip()
        if not key:
            self._key_input.setStyleSheet(
                self._key_input.styleSheet() +
                f" QLineEdit {{ border: 1px solid {C.RED}; }}"
            )
            return
        self.done.emit(key, self._sel_os)


class HueWheel(QWidget):
    """
    Dairesel renk seçici. Kullanıcı tutamacı (küçük beyaz daire) çarkın
    çevresinde sürükleyerek TÜM renk tonları arasından seçim yapar.
    Merkezdeki dolu daire seçilen rengin canlı önizlemesidir.
    """

    hue_picked    = pyqtSignal(str)   # sürükleme sırasında (canlı)
    hue_committed = pyqtSignal(str)   # tutamaç bırakıldığında

    _RING = 16   # halka kalınlığı (px)

    def __init__(self, initial_hex: str = DEFAULT_UI_COLOR, parent=None):
        super().__init__(parent)
        self.setFixedSize(148, 148)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hue  = 0.53
        self._drag = False
        self.set_color(initial_hex)

    # ── API ──────────────────────────────────────────────────────────────────
    def color(self) -> str:
        return QColor.fromHsvF(self._hue, 1.0, 1.0).name()

    def set_color(self, hex_str: str):
        c = QColor((hex_str or "").strip())
        if c.isValid() and c.hsvHueF() >= 0:
            self._hue = c.hsvHueF()
            self.update()

    # ── geometri yardımcıları ────────────────────────────────────────────────
    def _ring_rect(self) -> QRectF:
        m = self._RING / 2 + 3
        return QRectF(self.rect()).adjusted(m, m, -m, -m)

    def _hue_from_pos(self, pos: QPointF) -> float:
        c  = QRectF(self.rect()).center()
        dx = pos.x() - c.x()
        dy = c.y() - pos.y()          # ekran y'si aşağı — matematiksel eksene çevir
        ang = math.atan2(dy, dx)      # [-π, π], saat yönünün tersi
        return (ang / (2 * math.pi)) % 1.0

    # ── çizim ────────────────────────────────────────────────────────────────
    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect   = self._ring_rect()
        center = rect.center()

        grad = QConicalGradient(center, 0)
        for i in range(0, 361, 20):
            grad.setColorAt(i / 360.0, QColor.fromHsvF((i % 360) / 360.0, 1.0, 1.0))
        p.setPen(QPen(QBrush(grad), self._RING))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

        # merkez önizleme dairesi
        preview = QColor.fromHsvF(self._hue, 1.0, 1.0)
        inner   = rect.adjusted(30, 30, -30, -30)
        p.setPen(QPen(qcol(C.BORDER_B), 1))
        p.setBrush(QBrush(preview))
        p.drawEllipse(inner)

        # sürüklenen tutamaç
        r   = rect.width() / 2
        ang = self._hue * 2 * math.pi
        hx  = center.x() + r * math.cos(ang)
        hy  = center.y() - r * math.sin(ang)
        p.setPen(QPen(QColor("#00060a"), 2))
        p.setBrush(QBrush(QColor("#ffffff")))
        p.drawEllipse(QPointF(hx, hy), 7.5, 7.5)
        p.end()

    # ── fare ─────────────────────────────────────────────────────────────────
    def mousePressEvent(self, e):
        self._drag = True
        self._hue  = self._hue_from_pos(e.position())
        self.update()
        self.hue_picked.emit(self.color())

    def mouseMoveEvent(self, e):
        if self._drag:
            self._hue = self._hue_from_pos(e.position())
            self.update()
            self.hue_picked.emit(self.color())

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = False
            self.hue_committed.emit(self.color())


class CustomizeOverlay(QWidget):
    """Floating overlay — change assistant name, user name, UI colour and voice."""

    saved = pyqtSignal(str, str, str, str)   # assistant_name, user_name, ui_color, voice
    _OW, _OH = 400, 700

    def __init__(self, assistant_name="JARVIS", user_name="",
                 ui_color=DEFAULT_UI_COLOR, voice="", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            CustomizeOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        # Two tabs: GENERAL (name, voice, colours) and CONTROLS (hotkeys and
        # switches, built on first open -- see hub_controls).
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 18)
        outer.setSpacing(8)
        self.on_controls_change = None   # callable(key, value) -- MainWindow binds
        self.on_controls_record = None   # callable(bool) -- suspend hotkeys while recording
        self._controls = None
        self._tab_stack = QStackedWidget()
        _general = QWidget()
        _general.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(_general)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        def _lbl(txt, fs=9, bold=False, color=C.PRI, align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt); w.setAlignment(align)
            w.setFont(_F(fs,
                            QFont.Weight.Bold if bold else QFont.Weight.Normal))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            return w

        _fs = (f"QLineEdit {{ background: #000d12; color: {C.TEXT}; "
               f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px; }}"
               f"QLineEdit:focus {{ border: 1px solid {C.PRI}; }}")

        outer.addWidget(_lbl("SETTINGS", 12, True))
        tabs = QHBoxLayout(); tabs.setSpacing(0)
        self._tab_btns: list[QPushButton] = []
        for _i, _name in enumerate(("GENERAL", "CONTROLS && HOTKEYS")):
            _b = QPushButton(_name)
            _b.setFixedHeight(28)
            _b.setFont(_F(8, QFont.Weight.Bold))
            _b.setCursor(Qt.CursorShape.PointingHandCursor)
            _b.clicked.connect(lambda _=False, i=_i: self._show_tab(i))
            tabs.addWidget(_b); self._tab_btns.append(_b)
        outer.addLayout(tabs)
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        outer.addWidget(sep)
        self._tab_stack.addWidget(_general)
        outer.addWidget(self._tab_stack, 1)

        lay.addWidget(_lbl("ASSISTANT NAME", 8, color=C.TEXT_DIM,
                            align=Qt.AlignmentFlag.AlignLeft))
        self._name_input = QLineEdit(assistant_name)
        self._name_input.setFont(_F(10))
        self._name_input.setFixedHeight(32)
        self._name_input.setStyleSheet(_fs)
        lay.addWidget(self._name_input)

        lay.addSpacing(4)
        lay.addWidget(_lbl("YOUR NAME  (leave blank for default sir / efendim)", 8,
                            color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        self._user_input = QLineEdit(user_name)
        self._user_input.setPlaceholderText("e.g.  Tony   (leave blank for auto)")
        self._user_input.setFont(_F(10))
        self._user_input.setFixedHeight(32)
        self._user_input.setStyleSheet(_fs)
        lay.addWidget(self._user_input)

        # ── Assistant voice — Gemini prebuilt voices ─────────────────────────
        # Names are language-neutral proper nouns, so the row reads the same in
        # every locale. Selecting one and applying rebuilds the Live session.
        from memory.config_manager import (AVAILABLE_VOICES, DEFAULT_VOICE,
                                            JARVIS_VOICES, OTHER_VOICES)
        lay.addSpacing(4)
        lay.addWidget(_lbl("ASSISTANT VOICE", 8, color=C.TEXT_DIM,
                            align=Qt.AlignmentFlag.AlignLeft))
        self._sel_voice   = (voice or DEFAULT_VOICE)
        if self._sel_voice not in AVAILABLE_VOICES:
            self._sel_voice = DEFAULT_VOICE
        self._voice_btns: dict[str, QPushButton] = {}

        # Two rows, because eleven buttons in one leaves each of them too
        # narrow to read. The first row is the set that carries the JARVIS
        # delivery, the second the general-purpose voices.
        def _voice_row(names, caption):
            lay.addWidget(_lbl(caption, 7, color=C.TEXT_DIM,
                               align=Qt.AlignmentFlag.AlignLeft))
            row = QHBoxLayout(); row.setSpacing(4)
            for _v in names:
                b = QPushButton(_v)
                b.setCheckable(True)
                b.setFixedHeight(26)
                b.setFont(_F(7, QFont.Weight.Bold))
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, name=_v: self._on_voice_pick(name))
                self._voice_btns[_v] = b
                row.addWidget(b)
            lay.addLayout(row)

        _voice_row(JARVIS_VOICES, "jarvis — calm, british delivery")
        _voice_row(OTHER_VOICES, "other")
        self._refresh_voice_btns()
        self._build_voice_style(lay, _lbl)

        # ── UI colour — renk çarkı ───────────────────────────────────────────
        lay.addSpacing(4)
        clr_hdr = QHBoxLayout()
        clr_hdr.addWidget(_lbl("UI COLOUR  —  drag the handle", 8,
                               color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        clr_hdr.addStretch()
        df_btn = QPushButton("DEFAULT")
        df_btn.setFixedSize(64, 20)
        df_btn.setFont(_F(7, QFont.Weight.Bold))
        df_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        df_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        df_btn.clicked.connect(lambda: self._set_color(DEFAULT_UI_COLOR))
        clr_hdr.addWidget(df_btn)
        lay.addLayout(clr_hdr)

        self._initial_color = (ui_color or DEFAULT_UI_COLOR).strip().lower()
        self._sel_color     = self._initial_color
        self.on_preview     = None   # callable(hex) — canlı önizleme; MainWindow bağlar

        self._wheel = HueWheel(self._sel_color)
        wheel_row = QHBoxLayout()
        wheel_row.addStretch(); wheel_row.addWidget(self._wheel); wheel_row.addStretch()
        lay.addLayout(wheel_row)
        self._wheel.hue_picked.connect(self._on_wheel_pick)
        self._wheel.hue_committed.connect(self._on_wheel_commit)

        self._hex_input = QLineEdit(self._sel_color)
        self._hex_input.setPlaceholderText("#00d4ff   (custom hex colour)")
        self._hex_input.setFont(_F(10))
        self._hex_input.setFixedHeight(28)
        self._hex_input.setStyleSheet(_fs)
        self._hex_input.textEdited.connect(self._on_hex_edited)
        lay.addWidget(self._hex_input)

        # ── the reactor's parts: copper, brass, steel, drum ───────────────
        from memory.config_manager import REACTOR_DEFAULTS, REACTOR_PARTS, get_reactor_colors
        self._parts_initial = get_reactor_colors()
        self._parts = dict(self._parts_initial)
        parts_lbl = QLabel("REACTOR PARTS  —  click a swatch")
        parts_lbl.setFont(_F(7, QFont.Weight.Bold))
        parts_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; letter-spacing: 1px;")
        lay.addSpacing(8)
        lay.addWidget(parts_lbl)
        prow = QHBoxLayout(); prow.setSpacing(8)
        self._part_btns: dict[str, QPushButton] = {}
        for part in REACTOR_PARTS:
            b = QPushButton(part.upper())
            b.setFixedHeight(26)
            b.setFont(_F(7, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c, k=part: self._pick_part(k))
            prow.addWidget(b)
            self._part_btns[part] = b
        reset = QPushButton("RESET")
        reset.setFixedHeight(26)
        reset.setFont(_F(7))
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.TEXT_DIM}; border: 1px solid {C.BORDER}; border-radius: 3px; padding: 0 8px; }}"
                            f"QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI_DIM}; }}")
        reset.clicked.connect(lambda: self._set_parts(dict(REACTOR_DEFAULTS)))
        prow.addWidget(reset)
        lay.addLayout(prow)
        self._paint_part_btns()

        lay.addSpacing(6)
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)

        save_btn = QPushButton("▸  APPLY CHANGES")
        save_btn.setFixedHeight(34)
        save_btn.setFont(_F(9, QFont.Weight.Bold))
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)

        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFixedHeight(34)
        cancel_btn.setFont(_F(9))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(cancel_btn)
        self._btn_row = QWidget()
        self._btn_row.setStyleSheet("background: transparent;")
        self._btn_row.setLayout(btn_row)
        outer.addWidget(self._btn_row)
        self._show_tab(0)

    # ── tabs ────────────────────────────────────────────────────────────────
    def _show_tab(self, i: int) -> None:
        if i == 1 and self._controls is None:
            from hub_controls import ControlsPage
            self._controls = ControlsPage(_read_full_config(),
                                          on_change=lambda k, v: self.on_controls_change and self.on_controls_change(k, v),
                                          on_record=lambda on: self.on_controls_record and self.on_controls_record(on))
            self._tab_stack.addWidget(self._controls)
        self._tab_stack.setCurrentIndex(i)
        for j, b in enumerate(self._tab_btns):
            on = j == i
            b.setStyleSheet(f"QPushButton {{ background: {C.PRI_GHO if on else 'transparent'}; color: {C.PRI if on else C.TEXT_DIM};"
                            f" border: none; border-bottom: 2px solid {C.PRI if on else C.BORDER}; }}"
                            f"QPushButton:hover {{ color: {C.PRI}; }}")

    # ── ses seçimi ───────────────────────────────────────────────────────────
    def _on_voice_pick(self, name: str):
        self._sel_voice = name
        self._refresh_voice_btns()

    def _refresh_voice_btns(self):
        """Highlight the selected voice pill; dim the rest."""
        for name, b in self._voice_btns.items():
            on = (name == self._sel_voice)
            b.setChecked(on)
            if on:
                b.setStyleSheet(f"""
                    QPushButton {{ background: {C.PRI_GHO}; color: {C.PRI};
                        border: 1px solid {C.PRI}; border-radius: 3px; }}
                """)
            else:
                b.setStyleSheet(f"""
                    QPushButton {{ background: transparent; color: {C.TEXT_MED};
                        border: 1px solid {C.BORDER}; border-radius: 3px; }}
                    QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
                """)

    # ── renk akışı ───────────────────────────────────────────────────────────
    def _set_color(self, hx: str, update_wheel: bool = True, preview: bool = True):
        """Seçili rengi günceller; hex kutusu + çark senkron kalır, tema canlı önizlenir."""
        self._sel_color = hx.strip().lower()
        self._hex_input.blockSignals(True)
        self._hex_input.setText(self._sel_color)
        self._hex_input.blockSignals(False)
        if update_wheel:
            self._wheel.set_color(self._sel_color)
        if preview and self.on_preview:
            self.on_preview(self._sel_color)

    def _on_wheel_pick(self, hx: str):
        # Sürükleme sırasında: hex kutusunu güncelle, temayı henüz uygulama
        self._sel_color = hx
        self._hex_input.blockSignals(True)
        self._hex_input.setText(hx)
        self._hex_input.blockSignals(False)

    def _on_wheel_commit(self, hx: str):
        # Tutamaç bırakıldı → tüm arayüzü canlı önizle
        self._set_color(hx, update_wheel=False)

    def _on_hex_edited(self, text: str):
        t = text.strip().lower()
        if t.startswith("#") and len(t) == 7:
            try:
                int(t[1:], 16)
            except ValueError:
                return
            self._set_color(t, update_wheel=True, preview=True)

    # ── reactor parts ──────────────────────────────────────────────────
    def _paint_part_btns(self) -> None:
        for part, b in self._part_btns.items():
            hexc = self._parts.get(part, "#888888")
            q = QColor(hexc)
            text = "#ffffff" if q.lightness() < 140 else "#000000"
            b.setStyleSheet(f"QPushButton {{ background: {hexc}; color: {text}; border: 1px solid {C.BORDER_B};"
                            f" border-radius: 3px; padding: 0 10px; }} QPushButton:hover {{ border-color: {C.PRI}; }}")

    def _set_parts(self, parts: dict) -> None:
        self._parts = dict(parts)
        self._paint_part_btns()
        _ov.set_reactor_colors_live(self._parts)     # both surfaces pick it up

    def _pick_part(self, part: str) -> None:
        from PyQt6.QtWidgets import QColorDialog
        start = QColor(self._parts.get(part, "#888888"))
        chosen = QColorDialog.getColor(start, self, f"{part.title()} colour")
        if chosen.isValid():
            self._parts[part] = chosen.name().lower()
            self._set_parts(self._parts)

    # ── voice style: four compact sliders ─────────────────────────────────
    # Speed and robotic change the audio on its way to the speaker, so they
    # are live the moment the slider moves. Passion and accent are direction
    # to the voice model and apply when the session is rebuilt on Apply.
    _STYLE = (
        ("speed", "SPEED", 75, 140, lambda v: f"{v / 100:.2f}×"),
        ("passion", "PASSION", 0, 100, lambda v: ("Deadpan" if v <= 15 else "Calm" if v <= 40
                                                  else "Warm" if v <= 70 else "Passionate")),
        ("robotic", "CHARACTER", 0, 100, lambda v: "Human" if v <= 1 else f"Robotic {v}%"),
        ("accent", "BRITISH ACCENT", 0, 100, lambda v: ("Neutral" if v <= 10 else "Light" if v <= 40
                                                        else "RP" if v <= 80 else "Strong")),
    )

    def _build_voice_style(self, lay, _lbl) -> None:
        from PyQt6.QtWidgets import QGridLayout, QSlider
        from core import voice_style as vs
        self._style0 = vs.get()
        hdr = QHBoxLayout()
        hdr.addWidget(_lbl("VOICE STYLE", 8, color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        hdr.addStretch()
        small = (f"QPushButton {{ background: transparent; color: {C.TEXT_MED}; border: 1px solid {C.BORDER};"
                 f" border-radius: 3px; padding: 0 8px; }} QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI_DIM}; }}")
        for text, fn in (("▶ TEST", self._test_voice), ("RESET", self._reset_style)):
            b = QPushButton(text); b.setFixedHeight(20); b.setFont(_F(7, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor); b.setStyleSheet(small); b.clicked.connect(fn)
            hdr.addWidget(b)
        lay.addLayout(hdr)
        grid = QGridLayout(); grid.setHorizontalSpacing(14); grid.setVerticalSpacing(2)
        self._style_sliders: dict = {}
        qss = (f"QSlider::groove:horizontal {{ height: 3px; background: {C.BORDER}; border-radius: 1px; }}"
               f"QSlider::sub-page:horizontal {{ background: {C.PRI}; border-radius: 1px; }}"
               f"QSlider::handle:horizontal {{ width: 12px; height: 12px; margin: -5px 0; border-radius: 6px;"
               f" background: {C.PRI}; border: 2px solid {C.BG}; }}")
        for i, (key, name, lo, hi, fmt) in enumerate(self._STYLE):
            cell = QVBoxLayout(); cell.setSpacing(0)
            top = QHBoxLayout()
            top.addWidget(_lbl(name, 7, color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
            val = _lbl("", 7, True, align=Qt.AlignmentFlag.AlignRight)
            top.addWidget(val)
            cell.addLayout(top)
            sl = QSlider(Qt.Orientation.Horizontal); sl.setRange(lo, hi); sl.setFixedHeight(18); sl.setStyleSheet(qss)
            v0 = self._style0[key] * (100 if key == "speed" else 1)
            sl.setValue(int(round(v0)))
            val.setText(fmt(sl.value()))
            sl.valueChanged.connect(lambda v, k=key, lab=val, f=fmt: self._style_moved(k, v, lab, f))
            cell.addWidget(sl)
            grid.addLayout(cell, i // 2, i % 2)
            self._style_sliders[key] = sl
        lay.addLayout(grid)

    def _style_values(self) -> dict:
        return {k: (sl.value() / 100 if k == "speed" else sl.value()) for k, sl in self._style_sliders.items()}

    def _style_moved(self, key: str, v: int, lab, fmt) -> None:
        lab.setText(fmt(v))
        if key in ("speed", "robotic"):              # signal-side: live immediately
            from core import voice_style as vs
            vs.set_live(**{key: v / 100 if key == "speed" else v})

    def _reset_style(self) -> None:
        from core import voice_style as vs
        for key, sl in self._style_sliders.items():
            sl.setValue(int(round(vs.DEFAULTS[key] * (100 if key == "speed" else 1))))

    def _test_voice(self) -> None:
        """Hear speed/character now; passion/accent are heard after Apply."""
        win = self.window()
        cmd = getattr(win, "on_text_command", None)
        if cmd:
            threading.Thread(target=cmd, args=(
                "Say exactly this one sentence and nothing else: 'Good evening, sir. All systems are "
                "online, and I must say, it is a pleasure to be of service.'",), daemon=True).start()

    def _cancel(self):
        from core import voice_style as vs
        vs.set_live(**self._style0)                  # undo the live preview
        # Önizleme uygulandıysa açılıştaki renge geri dön
        if self.on_preview and self._sel_color != self._initial_color:
            self.on_preview(self._initial_color)
        if self._parts != self._parts_initial:
            self._set_parts(self._parts_initial)
        self.hide()

    def _save(self):
        from core import voice_style as vs
        style = vs.save(self._style_values())
        self.style_needs_session = any(
            abs(style[k] - self._style0[k]) > 0.5 for k in ("passion", "accent"))
        self._style0 = dict(style)
        name = self._name_input.text().strip() or "JARVIS"
        user = self._user_input.text().strip()
        if self._parts != self._parts_initial:
            from memory.config_manager import save_reactor_colors
            save_reactor_colors(self._parts)
            self._parts_initial = dict(self._parts)
        self.saved.emit(name, user, self._sel_color or DEFAULT_UI_COLOR, self._sel_voice)
        self.hide()


class PluginManagerOverlay(QWidget):
    """Floating overlay — lists discovered plugins with per-plugin ON/OFF toggles."""

    _OW = 420

    def __init__(self, plugins: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            PluginManagerOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = QLabel("PLUGIN MANAGER")
        hdr.setFont(_F(12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        if not plugins:
            empty = QLabel("No plugins found in /plugins.")
            empty.setFont(_F(8))
            empty.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(empty)

        for p in plugins:
            lay.addLayout(self._build_row(p))

        lay.addSpacing(4)
        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(30)
        close_btn.setFont(_F(9))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        close_btn.clicked.connect(self.hide)
        lay.addWidget(close_btn)
        self.adjustSize()

    def _build_row(self, p: dict) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(6)

        label_text = p["name"] if p["valid"] else f"{p['name']}  ({p['file']})"
        lbl = QLabel(label_text)
        lbl.setFont(_F(8))
        lbl.setStyleSheet(f"color: {C.TEXT if p['valid'] else C.TEXT_DIM}; background: transparent;")
        lbl.setToolTip(p["description"] if p["valid"] else p["error"])
        lbl.setWordWrap(False)
        row.addWidget(lbl, stretch=1)

        btn = QPushButton()
        btn.setFixedSize(72, 24)
        btn.setFont(_F(7, QFont.Weight.Bold))
        if not p["valid"]:
            btn.setText("BROKEN")
            btn.setEnabled(False)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                }}
            """)
        else:
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._style_toggle(btn, p["enabled"])
            btn.clicked.connect(lambda _, name=p["name"], b=btn: self._toggle(name, b))
        row.addWidget(btn)
        return row

    def _style_toggle(self, btn: QPushButton, enabled: bool):
        if enabled:
            btn.setText("ON")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: #001a08; color: {C.GREEN};
                    border: 1px solid {C.GREEN_D}; border-radius: 3px;
                }}
                QPushButton:hover {{ background: #002010; }}
            """)
        else:
            btn.setText("OFF")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                }}
                QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
            """)

    def _toggle(self, name: str, btn: QPushButton):
        from memory.config_manager import get_plugin_enabled, save_plugin_enabled
        new_val = not get_plugin_enabled(name)
        save_plugin_enabled(name, new_val)
        self._style_toggle(btn, new_val)
        from core import plugin_host
        if plugin_host.HOST is not None:          # pages, displays and services follow at once
            plugin_host.HOST.set_enabled(name, new_val)


class _HudOverlay(QWidget):
    """Base for the floating panels placed by hand over the HUD.

    They are children of the central widget but sit in no layout, so Qt never
    invalidates the region they occupy when they hide or shrink: the HUD keeps
    painting around them and their last frame stays on screen as a ghost. Any
    overlay positioned with _centre_overlay needs this."""

    def hideEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            # Repaint exactly what we were covering, before we stop covering it.
            p.update(self.geometry())
        super().hideEvent(e)

    def closeEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            p.update(self.geometry())
        super().closeEvent(e)


class ConfirmBanner(_HudOverlay):
    """The gate in front of an action that cannot be taken back.

    The old confirmation was a tool parameter the model filled in itself, which
    means it confirmed its own shutdown requests. This is the interface asking,
    and the answer travels from a human finger to core/confirm.py without the
    model in the loop. Nothing blocks while it is up: the assistant keeps
    talking, so this costs no latency — unlike the old gate, which spent two
    tool round trips on every power command."""

    answered = pyqtSignal(bool)
    _OW = 430

    def __init__(self, title: str, detail: str, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            ConfirmBanner {{
                background: rgba(14, 3, 0, 250);
                border: 1px solid {C.ACC};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)

        hdr = QLabel("CONFIRM")
        hdr.setFont(_F(11, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.ACC}; background: transparent;")
        lay.addWidget(hdr)

        ttl = QLabel(title)
        ttl.setWordWrap(True)
        ttl.setFont(_F(10, QFont.Weight.Bold))
        ttl.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
        lay.addWidget(ttl)

        if detail:
            dtl = QLabel(detail)
            dtl.setWordWrap(True)
            dtl.setFont(_F(8))
            dtl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            lay.addWidget(dtl)

        row = QHBoxLayout(); row.setSpacing(8)

        yes = QPushButton("▸  CONFIRM")
        yes.setFixedHeight(32)
        yes.setFont(_F(9, QFont.Weight.Bold))
        yes.setCursor(Qt.CursorShape.PointingHandCursor)
        yes.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.ACC};
                border: 1px solid {C.ACC}; border-radius: 3px; }}
            QPushButton:hover {{ background: rgba(255,107,0,40); }}
        """)
        yes.clicked.connect(lambda: self.answered.emit(True))
        row.addWidget(yes)

        no = QPushButton("CANCEL")
        no.setFixedHeight(32)
        no.setFont(_F(9))
        no.setCursor(Qt.CursorShape.PointingHandCursor)
        no.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        no.clicked.connect(lambda: self.answered.emit(False))
        row.addWidget(no)
        lay.addLayout(row)

        # Default focus on CANCEL: if someone hits Enter without reading, the
        # safe answer wins.
        no.setDefault(True)
        no.setFocus()


class AudioDeviceOverlay(_HudOverlay):
    """Choose which microphone JARVIS listens to and which speakers it uses.

    Both audio streams used to open with no `device=` at all, so they always
    took the OS default — which on Windows moves by itself the moment a headset
    is plugged in. 'JARVIS can't hear me' is usually 'JARVIS is listening to the
    webcam'."""

    picked = pyqtSignal()      # emitted after Apply, when something changed
    _OW = 460

    def __init__(self, parent=None):
        super().__init__(parent)
        from core.audio_devices import list_devices, DEFAULT_LABEL
        from memory.config_manager import get_input_device, get_output_device

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            AudioDeviceOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = QLabel("AUDIO DEVICES")
        hdr.setFont(_F(12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)

        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        _combo_css = (
            f"QComboBox {{ background: #000d12; color: {C.TEXT}; "
            f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px; }}"
            f"QComboBox:hover {{ border-color: {C.BORDER_B}; }}"
            f"QComboBox QAbstractItemView {{ background: #000d12; color: {C.TEXT}; "
            f"selection-background-color: {C.PRI_GHO}; border: 1px solid {C.BORDER}; }}"
        )

        def _row(label: str, kind: str, current: str) -> QComboBox:
            cap = QLabel(label)
            cap.setFont(_F(8))
            cap.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(cap)

            box = QComboBox()
            box.setFont(_F(9))
            box.setFixedHeight(30)
            box.setStyleSheet(_combo_css)
            # The list is served from a cache warmed on a background thread at
            # startup, so opening this panel never blocks the Qt thread on the
            # host audio API.
            box.addItem(DEFAULT_LABEL, "")
            for name in list_devices(kind):
                box.addItem(name, name)
            idx = box.findData(current) if current else 0
            box.setCurrentIndex(idx if idx >= 0 else 0)
            if current and idx < 0:
                # Saved device is not plugged in right now. Show it rather than
                # silently resetting the user's choice to default.
                box.addItem(f"{current}  (not connected)", current)
                box.setCurrentIndex(box.count() - 1)
            lay.addWidget(box)
            return box

        self._in_box  = _row("MICROPHONE — what JARVIS hears you with",
                             "input", get_input_device())
        lay.addSpacing(4)
        self._out_box = _row("SPEAKERS — what JARVIS talks through",
                             "output", get_output_device())

        note = QLabel("Applying reconnects the session. Your conversation is kept.")
        note.setWordWrap(True)
        note.setFont(_F(7))
        note.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addSpacing(6)
        lay.addWidget(note)

        row = QHBoxLayout(); row.setSpacing(8)
        ok = QPushButton("▸  APPLY")
        ok.setFixedHeight(32)
        ok.setFont(_F(9, QFont.Weight.Bold))
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px; }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
        """)
        ok.clicked.connect(self._apply)
        row.addWidget(ok)

        cancel = QPushButton("CLOSE")
        cancel.setFixedHeight(32)
        cancel.setFont(_F(9))
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        cancel.clicked.connect(self.hide)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _apply(self):
        from memory.config_manager import (
            get_input_device, get_output_device,
            save_input_device, save_output_device,
        )
        new_in  = self._in_box.currentData()  or ""
        new_out = self._out_box.currentData() or ""
        changed = (new_in != get_input_device()) or (new_out != get_output_device())
        save_input_device(new_in)
        save_output_device(new_out)
        self.hide()
        # Only rebuild the session if something actually moved — a no-op Apply
        # should not cost a reconnect.
        if changed:
            self.picked.emit()


class MemoryOverlay(_HudOverlay):
    """Everything JARVIS has stored about you, and when it learned it.

    Memory used to be a 2200-character store that deleted its oldest entries
    when full and mentioned it only on stdout. The cap is gone; this panel is
    the other half of that change — a memory you cannot inspect is a memory you
    cannot trust, and 'delete' has to be something the person can do."""

    _OW = 520

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            MemoryOverlay {{
                background: rgba(0, 6, 10, 246);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(20, 16, 20, 16)
        self._lay.setSpacing(5)
        self._rebuild()

    def _clear_layout(self):
        """Take every item out of the layout and detach it from the widget tree
        in this call.

        deleteLater() on its own is not enough: it queues destruction for the
        next event-loop pass, and until then the old rows are still children of
        this widget and still paint — which is what drew half of the previous
        panel over the new one. setParent(None) removes them from the tree now;
        deleteLater() then frees them safely."""
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                # hide() stops it painting in this frame; deleteLater() frees it
                # safely afterwards. setParent(None) would also stop the paint,
                # but it turns the widget into a top-level window for the moment
                # between the two calls, which is not something to leave lying
                # around inside a click handler.
                w.hide()
                w.deleteLater()
                continue
            sub = item.layout()
            if sub is not None:
                while sub.count():
                    si = sub.takeAt(0)
                    sw = si.widget()
                    if sw is not None:
                        sw.hide()
                        sw.deleteLater()
                sub.deleteLater()

    def _settle(self, before):
        """Size the panel to its content, re-centre it, and repaint what the old
        size covered.

        The re-size has to happen here rather than at the end of _rebuild
        because Qt has not polished the freshly-created children at that point,
        so the size hint it would read is the empty-layout one. Measured: a
        first adjustSize() returned 32 px for a panel whose content needed 155,
        and a second call — after the same widgets had been through the event
        loop — returned 155. So this runs twice: once now, once on the next
        turn, from _rebuild.

        The re-centre and the repaint are needed because the overlay is placed
        by hand and is in no layout: shrinking it leaves it off-centre and
        leaves its former pixels on screen, since nothing tells the parent that
        region changed. The repaint has to cover the union of the old and new
        rectangles."""
        self._lay.invalidate()
        self._lay.activate()
        self.updateGeometry()
        self.adjustSize()

        p = self.parentWidget()
        if p is None:
            self.update()
            return
        self.move(max(0, (p.width()  - self.width())  // 2),
                  max(0, (p.height() - self.height()) // 2))
        p.update(before.united(self.geometry()))
        self.update()

    def _rebuild(self):
        before = self.geometry()
        self._clear_layout()

        from memory.memory_manager import all_entries_for_ui

        hdr = QLabel("WHAT JARVIS REMEMBERS")
        hdr.setFont(_F(12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        self._lay.addWidget(hdr)

        # FACTS (what it knows about you) | JOURNAL (what you did, by day)
        mode = getattr(self, "_mode", "facts")
        tabs = QHBoxLayout(); tabs.setSpacing(0)
        for key, text in (("facts", "FACTS"), ("journal", "JOURNAL")):
            b = QPushButton(text)
            b.setFixedHeight(26)
            b.setFont(_F(8, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            on = key == mode
            b.setStyleSheet(f"QPushButton {{ background: {C.PRI_GHO if on else 'transparent'}; color: {C.PRI if on else C.TEXT_DIM};"
                            f" border: none; border-bottom: 2px solid {C.PRI if on else C.BORDER}; }}"
                            f"QPushButton:hover {{ color: {C.PRI}; }}")
            b.clicked.connect(lambda _=False, k=key: (setattr(self, "_mode", k), QTimer.singleShot(0, self._rebuild)))
            tabs.addWidget(b)
        holder_tabs = QWidget(); holder_tabs.setLayout(tabs)
        self._lay.addWidget(holder_tabs)
        if mode == "journal":
            self._build_journal()
            return

        rows = all_entries_for_ui()

        cap = QLabel(f"{len(rows)} stored facts — newest first. "
                     f"Nothing here is sent anywhere; it lives in "
                     f"memory/long_term.json on this machine.")
        cap.setWordWrap(True)
        cap.setFont(_F(7))
        cap.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        self._lay.addWidget(cap)

        if not rows:
            empty = QLabel("Nothing stored yet.")
            empty.setFont(_F(9))
            empty.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            self._lay.addWidget(empty)
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(min(420, 34 * len(rows) + 10))
            scroll.setStyleSheet(
                f"QScrollArea {{ border: 1px solid {C.BORDER}; border-radius: 3px; "
                f"background: transparent; }}"
            )
            inner = QWidget()
            ilay  = QVBoxLayout(inner)
            ilay.setContentsMargins(6, 6, 6, 6)
            ilay.setSpacing(3)

            for r in rows:
                line = QHBoxLayout(); line.setSpacing(6)
                txt = QLabel(f"<b>{r['key'].replace('_', ' ')}</b> "
                             f"<span style='color:{C.TEXT_MED}'>— {r['value']}</span>")
                txt.setWordWrap(True)
                txt.setFont(_F(8))
                txt.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
                line.addWidget(txt, 1)

                meta = QLabel(f"{r['category'][:4]} · {r['updated'] or '—'}")
                meta.setFont(_F(7))
                meta.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
                line.addWidget(meta)

                rm = QPushButton("✕")
                rm.setFixedSize(20, 20)
                rm.setFont(_F(8, QFont.Weight.Bold))
                rm.setCursor(Qt.CursorShape.PointingHandCursor)
                rm.setToolTip("Forget this")
                rm.setStyleSheet(f"""
                    QPushButton {{ background: transparent; color: {C.TEXT_DIM};
                        border: 1px solid {C.BORDER}; border-radius: 3px; }}
                    QPushButton:hover {{ color: {C.RED}; border-color: {C.RED}; }}
                """)
                rm.clicked.connect(
                    lambda _=False, c=r["category"], k=r["key"]: self._forget(c, k))
                line.addWidget(rm)

                holder = QWidget()
                holder.setLayout(line)
                ilay.addWidget(holder)

            ilay.addStretch()
            scroll.setWidget(inner)
            self._lay.addWidget(scroll)

        close = QPushButton("CLOSE")
        close.setFixedHeight(30)
        close.setFont(_F(9))
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        close.clicked.connect(self.hide)
        self._lay.addWidget(close)

        self._settle(before)
        # …and again once Qt has polished the new children, because the size
        # hint is not final until then. Harmless when the first pass already
        # got it right: _settle is idempotent.
        QTimer.singleShot(0, lambda g=before: self._settle(g))

    def _build_journal(self) -> None:
        before = self.geometry()
        import html
        from datetime import datetime
        from memory import journal as _journal
        days = _journal.days_for_ui(60)
        cap = QLabel(f"{len(days)} days filed — a short summary of each conversation, written quietly in the "
                     "background. JARVIS only reads it when you ask about the past (“what did we do on Oct 5?”).")
        cap.setWordWrap(True)
        cap.setFont(_F(7))
        cap.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        self._lay.addWidget(cap)
        if not days:
            empty = QLabel("Nothing filed yet — the first entry appears a few minutes after a conversation.")
            empty.setWordWrap(True)
            empty.setFont(_F(9))
            empty.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            self._lay.addWidget(empty)
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(420)
            scroll.setStyleSheet(f"QScrollArea {{ border: 1px solid {C.BORDER}; border-radius: 3px; background: {C.PANEL}; }}")
            scroll.viewport().setStyleSheet(f"background: {C.PANEL};")
            inner = QWidget(); ilay = QVBoxLayout(inner)
            inner.setStyleSheet(f"background: {C.PANEL};")
            ilay.setContentsMargins(8, 8, 8, 8); ilay.setSpacing(10)
            for iso, day in days:
                try:
                    when = datetime.strptime(iso, "%Y-%m-%d").strftime("%A %-d %B %Y")
                except ValueError:
                    when = iso
                eps = "".join(f"<br><span style='color:{C.TEXT_DIM}'>{e.get('time', '')}</span> "
                              f"<span style='color:{C.TEXT_MED}'>{html.escape(e.get('summary', ''))}</span>"
                              for e in day.get("episodes", [])[-6:])
                tags = " · ".join(day.get("topics", [])[:5])
                t = QLabel(f"<b style='color:{C.PRI}'>{when}</b>"
                           + (f" <span style='color:{C.TEXT_DIM}'>— {html.escape(tags)}</span>" if tags else "")
                           + f"<br>{html.escape(day.get('summary', ''))}{eps}")
                t.setWordWrap(True)
                t.setTextFormat(Qt.TextFormat.RichText)
                t.setFont(_F(8))
                t.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
                ilay.addWidget(t)
            ilay.addStretch()
            scroll.setWidget(inner)
            self._lay.addWidget(scroll)
        close = QPushButton("CLOSE")
        close.setFixedHeight(30)
        close.setFont(_F(9))
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.TEXT_MED}; border: 1px solid {C.BORDER};"
                            f" border-radius: 3px; }} QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}")
        close.clicked.connect(self.hide)
        self._lay.addWidget(close)
        self._settle(before)
        QTimer.singleShot(0, lambda g=before: self._settle(g))

    def _forget(self, category: str, key: str):
        from memory.memory_manager import forget
        forget(key, category)
        # Rebuild on the NEXT event-loop turn, not inside this click handler.
        # The rebuild destroys the very ✕ button that emitted this signal, and
        # Qt is entitled to touch the sender after a slot returns; tearing it
        # down mid-emission is how a widget ends up half-alive on screen.
        QTimer.singleShot(0, self._rebuild)


class RemoteKeyOverlay(QWidget):
    """Floating overlay — QR code for instant phone pairing + manual key fallback."""

    closed = pyqtSignal()

    _OW, _OH = 400, 465

    def __init__(self, url: str, key: str, auto_login_url: str = "",
                 manual_url: str = "", expiry_secs: int = 600, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            RemoteKeyOverlay {{
                background: rgba(0, 4, 12, 0.95);
                border: 1px solid {C.BORDER_B};
                border-radius: 14px;
            }}
        """)
        self._expiry          = time.time() + expiry_secs
        self._on_new_key      = None
        self._auto_login_url  = auto_login_url
        self._manual_url      = manual_url or url

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16)
        lay.setSpacing(5)

        def _lbl(txt, fs=9, bold=False, color=C.PRI,
                 align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(_F(fs,
                            QFont.Weight.Bold if bold else QFont.Weight.Normal))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            w.setWordWrap(True)
            return w

        lay.addWidget(_lbl("◈  REMOTE ACCESS", 12, True))
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 1px 0;")
        lay.addWidget(sep)

        # ── QR code ───────────────────────────────────────────────────────────
        self._qr_label = QLabel()
        self._qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_label.setFixedSize(176, 176)
        self._qr_label.setStyleSheet(
            "background: white; border-radius: 10px; padding: 4px;"
        )
        qr_row = QHBoxLayout()
        qr_row.addStretch()
        qr_row.addWidget(self._qr_label)
        qr_row.addStretch()
        lay.addLayout(qr_row)

        self._update_qr(auto_login_url)

        lay.addWidget(_lbl("Scan with your iPhone camera — then approve the pairing here (Touch ID)", 8, color=C.TEXT_DIM))

        sep2 = QFrame(); sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet(f"color: {C.BORDER}; margin: 1px 0;")
        lay.addWidget(sep2)

        lay.addWidget(_lbl("Or enter manually:", 7, color=C.TEXT_DIM,
                           align=Qt.AlignmentFlag.AlignLeft))

        self._url_lbl = QLabel(self._manual_url)
        self._url_lbl.setFont(_F(8))
        self._url_lbl.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent;")
        self._url_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._url_lbl.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._url_lbl)

        self._key_lbl = QLabel(key)
        self._key_lbl.setFont(_F(28, QFont.Weight.Bold))
        self._key_lbl.setStyleSheet(f"""
            color: {C.ACC};
            background: {C.PANEL2};
            border: 1px solid {C.BORDER_B};
            border-radius: 8px;
            padding: 6px 4px;
            letter-spacing: 10px;
        """)
        self._key_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._key_lbl)

        self._timer_lbl = QLabel()
        self._timer_lbl.setFont(_F(8))
        self._timer_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        self._timer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._timer_lbl)

        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        new_btn = QPushButton("NEW KEY")
        new_btn.setFixedHeight(32)
        new_btn.setFont(_F(8, QFont.Weight.Bold))
        new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        new_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C.PANEL}; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 5px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        new_btn.clicked.connect(self._refresh_key)
        btn_row.addWidget(new_btn)

        close_btn = QPushButton("DISMISS")
        close_btn.setFixedHeight(32)
        close_btn.setFont(_F(8, QFont.Weight.Bold))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 5px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
        """)
        close_btn.clicked.connect(self._do_close)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self._ctimer = QTimer(self)
        self._ctimer.timeout.connect(self._tick)
        self._ctimer.start(1000)
        self._tick()

    def set_new_key_callback(self, fn) -> None:
        self._on_new_key = fn

    def _update_qr(self, url: str) -> None:
        if not url:
            self._qr_label.setText("—")
            return
        try:
            import qrcode as _qrmod
            from io import BytesIO
            qr = _qrmod.QRCode(
                box_size=5, border=2,
                error_correction=_qrmod.constants.ERROR_CORRECT_M,
            )
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buf = BytesIO()
            img.save(buf, format="PNG")
            px = QPixmap()
            px.loadFromData(buf.getvalue())
            self._qr_label.setPixmap(
                px.scaled(170, 170,
                          Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
            )
        except ImportError:
            self._qr_label.setText("pip install\nqrcode[pil]")
            self._qr_label.setFont(_F(8))
            self._qr_label.setStyleSheet(
                "color: #888; background: white; border-radius: 10px; padding: 4px;"
            )
        except Exception:
            self._qr_label.setText(url[:28])
            self._qr_label.setFont(_F(7))
            self._qr_label.setStyleSheet(
                f"color: {C.PRI}; background: white; border-radius: 10px; padding: 4px;"
            )

    def _tick(self):
        remaining = max(0, int(self._expiry - time.time()))
        m, s = divmod(remaining, 60)
        self._timer_lbl.setText(f"Key expires in  {m:02d}:{s:02d}")
        if remaining == 0:
            self._do_close()

    def mark_connected(self) -> None:
        """Call from any thread when a phone successfully connects."""
        self._ctimer.stop()
        self._key_lbl.setText("CONNECTED")
        self._key_lbl.setStyleSheet(f"""
            color: {C.GREEN};
            background: rgba(34,197,94,0.08);
            border: 2px solid rgba(34,197,94,0.4);
            border-radius: 8px;
            padding: 6px 4px;
            letter-spacing: 4px;
        """)
        self._qr_label.setText("✓")
        self._qr_label.setFont(_F(54, QFont.Weight.Bold))
        self._qr_label.setStyleSheet(
            "color: #00ff88; background: #001a0d; border-radius: 10px;"
        )
        self._timer_lbl.setText("Phone connected — JARVIS ready")
        self._timer_lbl.setStyleSheet(f"color: {C.GREEN}; background: transparent;")

    def _refresh_key(self):
        if self._on_new_key:
            result = self._on_new_key()
            if result:
                url    = result[0]
                key    = result[1]
                auto   = result[2] if len(result) >= 3 else ""
                manual = result[3] if len(result) >= 4 else url
                self._manual_url     = manual or url
                self._url_lbl.setText(self._manual_url)
                self._key_lbl.setText(key)
                self._auto_login_url = auto
                self._update_qr(auto or url)
                self._expiry = time.time() + 600
                self._key_lbl.setStyleSheet(f"""
                    color: {C.ACC};
                    background: {C.PANEL2};
                    border: 1px solid {C.BORDER_B};
                    border-radius: 8px;
                    padding: 6px 4px;
                    letter-spacing: 10px;
                """)
                self._timer_lbl.setStyleSheet(
                    f"color: {C.TEXT_MED}; background: transparent;"
                )
                self._ctimer.start(1000)
                self._tick()

    def _do_close(self):
        self._ctimer.stop()
        self.hide()
        self.closed.emit()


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


class _Spotlight(QWidget):
    """A fading aurora outline drawn over whichever section was asked for.

    It is a sibling overlay that never touches the target's stylesheet or the
    layout, so pointing at a panel cannot disturb what that panel does.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        self._life = 0.0
        self._phase = 0.0
        self._label = ""
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)

    def point_at(self, widget: QWidget, label: str = "") -> None:
        if widget is None or not widget.isVisible():
            return
        tl = widget.mapTo(self.parentWidget(), QPointF(0, 0).toPoint())
        pad = 5
        self.setGeometry(
            tl.x() - pad, tl.y() - pad,
            widget.width() + pad * 2, widget.height() + pad * 2,
        )
        self._label = label.upper()
        self._life = 1.0
        self.show()
        self.raise_()
        if not self._tmr.isActive():
            self._tmr.start(16)

    def _step(self):
        self._phase = (self._phase + 0.012) % 1.0
        self._life -= 0.006          # ~2.7s from full to gone
        if self._life <= 0:
            self._tmr.stop()
            self.hide()
            return
        self.update()

    def paintEvent(self, _):
        if self._life <= 0:
            return
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        fade = min(1.0, self._life * 2.2)   # hold, then fall away

        stops = _ov.aurora_ribbon(C.PRI)
        grad = QConicalGradient(QPointF(W / 2, H / 2), -self._phase * 360.0)
        for i, col in enumerate(stops + [stops[0]]):
            grad.setColorAt(min(i / len(stops), 1.0), col)
        for i, (width, alpha) in enumerate(((5.0, 0.16), (2.4, 0.55), (1.2, 1.0))):
            p.setOpacity(alpha * fade)
            p.setPen(QPen(grad, width))
            p.setBrush(Qt.BrushStyle.NoBrush)
            inset = width / 2 + 1
            p.drawRoundedRect(
                QRectF(inset, inset, W - inset * 2, H - inset * 2), 6, 6
            )
        if self._label:
            p.setOpacity(fade)
            p.setFont(_F(7, QFont.Weight.Bold))
            p.setPen(qcol(C.PRI, 235))
            p.drawText(QRectF(8, 2, W - 16, 14),
                       Qt.AlignmentFlag.AlignLeft, f"◈ {self._label}")
        p.setOpacity(1.0)
        p.end()


class _SignalBars(QWidget):
    """Tiny painted signal-strength indicator (like a mobile signal icon).

    `bars`    — total number of bars (default 4)
    `strength`— how many bars are lit (0 = no signal, bars = full)
    Each bar is slightly taller than the previous, left-to-right.
    """

    def __init__(self, bars: int = 4, parent=None):
        super().__init__(parent)
        self._bars     = bars
        self._strength = bars     # default: fully lit
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def set_strength(self, n: int) -> None:
        self._strength = max(0, min(self._bars, n))
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        n = self._bars
        if n < 1:
            return
        gap   = max(1, W // (n * 5))
        bar_w = max(1, (W - gap * (n - 1)) // n)
        for i in range(n):
            bh   = int(H * (i + 1) / n)
            bx   = i * (bar_w + gap)
            by   = H - bh
            lit  = i < self._strength
            col  = qcol(C.PRI if lit else C.BORDER_A, 220 if lit else 80)
            p.setBrush(QBrush(col))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(bx, by, bar_w, bh), 1, 1)
        p.end()


def _base_qss() -> str:
    return f"""
        QPushButton {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {C.PANEL2}, stop:1 {C.BG});
            color: {C.TEXT_MED}; border: 1px solid {C.BORDER_B}; border-radius: 4px;
            padding: 3px 10px; font-family: 'Rajdhani'; font-weight: bold;
        }}
        QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI}; background: {C.PRI_GHO}; }}
        QPushButton:pressed {{ background: {C.PRI_DIM}; color: {C.BG}; }}
        QPushButton:disabled {{ color: {C.TEXT_DIM}; border-color: {C.BORDER}; }}
        QLineEdit, QTextEdit, QPlainTextEdit {{
            selection-background-color: {C.PRI_DIM}; selection-color: {C.BG};
        }}
        QLineEdit:focus {{ border: 1px solid {C.PRI}; }}
        QScrollBar:vertical {{ background: transparent; width: 7px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: {C.BORDER_B}; border-radius: 3px; min-height: 24px; }}
        QScrollBar::handle:vertical:hover {{ background: {C.PRI_DIM}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: 7px; margin: 2px; }}
        QScrollBar::handle:horizontal {{ background: {C.BORDER_B}; border-radius: 3px; min-width: 24px; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        QToolTip {{
            background: {C.PANEL}; color: {C.PRI}; border: 1px solid {C.PRI_DIM};
            font-family: 'Rajdhani'; font-size: 10px; padding: 4px 6px;
        }}
        QSplitter::handle {{ background: {C.BORDER}; }}
        QSplitter::handle:hover {{ background: {C.PRI_DIM}; }}
    """


class MainWindow(QMainWindow):
    _log_sig        = pyqtSignal(str)
    _state_sig      = pyqtSignal(str)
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

    def __init__(self, face_path: str):
        super().__init__()
        self._face_path = face_path

        # Load customization from config
        _cfg = _read_full_config()
        _ov.set_hud_style(_cfg.get("hud_style") or "clean")
        self._assistant_name: str = (_cfg.get("assistant_name") or "JARVIS").strip()
        _display = self._assistant_name.upper()

        # Kayıtlı UI rengini panel/stylesheet'ler kurulmadan ÖNCE uygula
        _ui_color = (_cfg.get("ui_color") or "").strip()
        if _ui_color and _ui_color.lower() != DEFAULT_UI_COLOR:
            apply_ui_accent(_ui_color)

        self.setWindowTitle(f"{_display} — MARK LII")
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
        self._section_btns: dict[str, QPushButton] = {}
        self._current_file: str | None = None
        self._remote_overlay: RemoteKeyOverlay | None = None
        self._customize_overlay: CustomizeOverlay | None = None

        central = QWidget()
        central.setStyleSheet(f"background: {C.BG};")
        # Base look for everything that does not style itself: buttons with
        # a machined gradient and an accent glow on hover, thin scrollbars,
        # tooltips in the hub's own type. Pure stylesheet -- no paint cost.
        self.setStyleSheet(_base_qss())
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self._left_panel = self._build_left_panel()
        self._rail = NavRail()
        self._rail.section_requested.connect(self._open_section)
        self._rail.palette_requested.connect(self._open_palette)
        body.addWidget(self._rail, stretch=0)

        # Center column: HUD + resizable content panel via QSplitter
        self.hud = HudCanvas(face_path, _display)
        self.hud.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._content_panel = self._build_content_panel()

        # Live camera container — replaces HUD when camera stream is active
        _cam_cont = QWidget()
        _cam_cont.setStyleSheet("background: #000308;")
        _cam_v = QVBoxLayout(_cam_cont)
        _cam_v.setContentsMargins(0, 0, 0, 0)
        _cam_v.setSpacing(0)
        _cam_hdr = QHBoxLayout()
        _cam_hdr.setContentsMargins(8, 5, 8, 5)
        _cam_title = QLabel("◈  CAMERA FEED")
        _cam_title.setFont(_F(8, QFont.Weight.Bold))
        _cam_title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        _cam_hdr.addWidget(_cam_title)
        _cam_hdr.addStretch()
        _cam_x = QPushButton("✕  CLOSE")
        _cam_x.setFont(_F(8, QFont.Weight.Bold))
        _cam_x.setCursor(Qt.CursorShape.PointingHandCursor)
        _cam_x.setStyleSheet(f"""
            QPushButton {{
                color: {C.TEXT_DIM}; background: transparent;
                border: none; padding: 2px 6px;
            }}
            QPushButton:hover {{ color: {C.PRI}; }}
        """)
        _cam_x.clicked.connect(self.stop_camera_stream)
        _cam_hdr.addWidget(_cam_x)
        _cam_v.addLayout(_cam_hdr)
        self._cam_live_lbl = QLabel()
        self._cam_live_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cam_live_lbl.setStyleSheet("background: transparent;")
        self._cam_live_lbl.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        _cam_v.addWidget(self._cam_live_lbl, stretch=1)

        # Stack: 0 = reactor, 1 = live camera stream (tool), then the VIEW
        # strip's panels: 2 = screen as the agent sees it, 3 = the gesture
        # engine's camera, 4 = running tasks.
        from hub_views import CameraView, ScreenView, TasksView
        self._hud_cam_stack = QStackedWidget()
        self._hud_cam_stack.addWidget(self.hud)
        self._hud_cam_stack.addWidget(_cam_cont)
        self._screen_view = ScreenView()
        # 3 = HOLO DESK (the old camera view, rebuilt): kept as _camera_view so
        # set_engine() and every "camera" section/voice path still land here.
        from hub_holodesk import HoloDeskView
        self._camera_view = HoloDeskView(providers=self._holo_providers())
        self._tasks_view = TasksView()
        self._tasks_view.stop_requested.connect(self._stop_tasks)
        for v in (self._screen_view, self._camera_view, self._tasks_view):
            self._hud_cam_stack.addWidget(v)
        # 5 = SYSTEMS: the telemetry matrix beside the monitor column
        self._telemetry = TelemetryMatrix()
        self._telemetry.set_metrics(_metrics)
        _sys_page = QWidget()
        _sys_page.setStyleSheet(f"background: {C.BG};")
        _sys_lay = QHBoxLayout(_sys_page)
        _sys_lay.setContentsMargins(0, 0, 0, 0)
        _sys_lay.setSpacing(0)
        _sys_lay.addWidget(self._telemetry, stretch=1)
        _sys_lay.addWidget(self._left_panel, stretch=0)
        self._hud_cam_stack.addWidget(_sys_page)
        # 6 = GLOBE: live Earth with aircraft, earthquakes and the ISS
        from hub_globe import GlobeView
        self._globe_view = GlobeView()
        self._hud_cam_stack.addWidget(self._globe_view)
        # Map mode takes the whole hub: chat, files and mic panels fold away,
        # the menu rail collapses (still expandable), all restored on leaving.
        self._globe_mode = "3d"
        self._map_layout_on = False
        self._globe_view.mode_changed.connect(self._on_globe_mode)
        self._globe_view.fullscreen_requested.connect(self._toggle_fullscreen)
        # 7 = SKETCHLAB: a shared page -- draw, paste, import the screen, solve
        from hub_sketch import SketchView
        self._sketch_view = SketchView()
        self._hud_cam_stack.addWidget(self._sketch_view)
        # 8 = PLANNER, 9 = SKILLS, 10 = COMMAND (both build on first show)
        from hub_planner import PlannerView
        from hub_skills import SkillsView
        from hub_command import CommandCenter
        self._planner_view = PlannerView(
            run_text=lambda t: self.on_text_command and threading.Thread(
                target=self.on_text_command, args=(t,), daemon=True).start())
        self._hud_cam_stack.addWidget(self._planner_view)
        self._skills_view = SkillsView(
            on_put=self._put_command, on_run=self._palette_ask,
            plugins=lambda: (self.get_plugins() if callable(self.get_plugins) else []))
        self._hud_cam_stack.addWidget(self._skills_view)
        self._command_view = CommandCenter()
        self._hud_cam_stack.addWidget(self._command_view)
        self._tasks_running = 0
        self._view_index = 0
        self._center_stack_wrap = self._build_view_strip(self._hud_cam_stack)

        self._center_split = QSplitter(Qt.Orientation.Vertical)
        self._center_split.setStyleSheet(f"""
            QSplitter::handle {{
                background: {C.BORDER};
                height: 4px;
            }}
            QSplitter::handle:hover {{
                background: {C.PRI_DIM};
            }}
        """)
        self._center_split.addWidget(self._center_stack_wrap)
        self._center_split.addWidget(self._content_panel)
        self._center_split.setStretchFactor(0, 3)
        self._center_split.setStretchFactor(1, 1)
        self._center_split.setCollapsible(0, False)
        body.addWidget(self._center_split, stretch=5)

        self._right_panel = self._build_right_panel()
        body.addWidget(self._right_panel, stretch=0)

        root.addLayout(body, stretch=1)
        root.addWidget(self._build_footer())

        # Quick-access drawer (floating overlay, built after central widget layout is done)
        self._quick_drawer = self._build_quick_drawer()
        self._build_panel_tab()
        self._update_autostart_btn(self._check_autostart())
        from memory.config_manager import get_brief_enabled as _gbe
        self._update_brief_btn(_gbe())

        self._clock_tmr = QTimer(self)
        self._clock_tmr.timeout.connect(self._tick_clock)
        self._clock_tmr.start(1000)
        self._tick_clock()

        # Metrik güncelleme timer'ı
        self._metric_tmr = QTimer(self)
        self._metric_tmr.timeout.connect(self._update_metrics)
        self._metric_tmr.start(2000)
        self._update_metrics()

        self._log_sig.connect(self._log.append_log)
        self._state_sig.connect(self._apply_state)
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

        # Section spotlight (child of central widget, positioned on demand)
        self._spotlight = _Spotlight(self.centralWidget())
        self._sync_section_rail()

        # Copying text raises the orb's Ask panel (a quiet peek), not a hub strip.
        QApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)

        self._overlay: SetupOverlay | None = None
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
        _order = [k for _g, items in __import__("hub_nav").GROUPS for k, _gl, _l in items]
        for _i, _key in enumerate(_order[:9]):
            QShortcut(QKeySequence(f"Ctrl+{_i + 1}"), self).activated.connect(
                lambda k=_key: self._open_section(k))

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
        cfg0 = _read_full_config()
        if cfg0.get("orb_expanded"):
            self.orb.set_expanded(True)
        try:
            saved_scale = float(cfg0.get("orb_scale", 1.0))
        except (TypeError, ValueError):
            saved_scale = 1.0
        if saved_scale != 1.0:
            self.orb.set_scale(saved_scale)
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
        pos = _read_full_config().get("orb_pos")
        scr = QApplication.primaryScreen().availableGeometry()
        if isinstance(pos, list) and len(pos) == 2:
            x, y = int(pos[0]), int(pos[1])
        else:
            x = scr.right() - self.orb.width() - 28
            y = scr.bottom() - self.orb.height() - 40
        self.orb.move(
            max(scr.left(), min(x, scr.right() - self.orb.width())),
            max(scr.top(), min(y, scr.bottom() - self.orb.height())),
        )

    AWAKE_TIMEOUT = 14.0    # seconds of quiet before the aurora fades out

    # The hub's subsections. Each is either a panel already on screen (pointed
    # at with the spotlight) or an overlay the hub raises. Voice, the header
    # rail and the orb all go through this one table, so there is a single
    # definition of what a section is.
    SECTIONS = (
        ("overview",  "OVERVIEW",  "The whole hub"),
        ("tasks",     "TASKS",     "Tool calls as they run"),
        ("screen",    "SCREEN",    "The desktop as the agent sees it, marks and all"),
        ("camera",    "HOLO DESK", "You as a hologram: hands, faces, and displays you summon with gestures"),
        ("globe",     "GLOBE",     "Live Earth: aircraft, earthquakes, the ISS"),
        ("skills",    "SKILLS",    "Everything JARVIS can do, with phrases to try"),
        ("command",   "COMMAND",   "The agentic team: roster, mission and activity feed"),
        ("planner",   "PLANNER",   "Timers, alarms, focus, stopwatch and routines"),
        ("telemetry", "SYSTEMS",   "CPU, memory, network, the live system matrix"),
        ("logs",      "LOGS",      "Activity log"),
        ("files",     "FILES",     "Drop and process a file"),
        ("sketch",    "SKETCHLAB", "Draw, paste, import the screen and solve problems together"),
        ("content",   "CONTENT",   "Briefings and results"),
        ("memory",    "MEMORY",    "What the assistant remembers"),
        ("plugins",   "PLUGINS",   "Installed plugins"),
        ("audio",     "AUDIO",     "Input and output devices"),
        ("settings",  "SETTINGS",  "Name, voice, colour"),
        ("remote",    "REMOTE",    "Phone pairing"),
        ("controls",  "CONTROLS",  "Auto-start, morning brief, shortcut, fullscreen"),
    )

    @classmethod
    def section_names(cls) -> list[str]:
        return [key for key, _label, _desc in cls.SECTIONS]

    def _open_section(self, name: str) -> None:
        """Bring one subsection of the hub up. GUI thread only.

        Panel sections spotlight what is already on screen; overlay sections
        raise their overlay. Either way the hub is already visible by the time
        this runs.
        """
        name = (name or "overview").strip().lower()
        name = self.SECTION_ALIASES.get(name, name)
        labels = {k: l for k, l, _d in self.SECTIONS}
        if name not in labels:
            # Never adopt a name that is not a section — the rail and
            # hub_section would then be reporting something that isn't real.
            self._log.append_log(
                f"SYS: No hub section called '{name}'. "
                f"Try: {', '.join(self.section_names())}."
            )
            return
        label = labels[name]
        self._active_section = name
        self._sync_section_rail()

        # Whatever the target, the previous section's overlay comes down
        # first — otherwise it sits over the panel we are about to point at.
        self._close_section_overlays()

        if name in ("screen", "camera", "tasks", "telemetry", "globe", "sketch", "planner", "skills", "command"):
            self.show_view(name)
            self._spotlight.point_at(self._center_stack_wrap, label)
            return
        if name == "controls":
            self._drawer_btn.setChecked(not self._quick_drawer.isVisible())
            self._toggle_drawer(self._drawer_btn.isChecked())
            return
        if name == "overview":
            self.show_view("reactor")

        panels = {
            "logs":    self._log,
            "files":   self._drop_zone,
            "content": self._content_panel,
        }
        if name == "content" and not self._content_panel.isVisible():
            self._show_content("CONTENT", "Nothing to show yet.")

        if name in panels:
            self._spotlight.point_at(panels[name], label)
            return

        # An overlay takes the screen, so a spotlight still fading on some
        # panel behind it would just be noise.
        self._spotlight.hide()

        if name == "audio":
            # Enumerating host audio devices can take a while on macOS and it
            # blocks the GUI thread, so say what is happening first.
            self._log.append_log("SYS: Scanning audio devices…")
            QApplication.processEvents()

        openers = {
            "memory":   self._open_memory_panel,
            "plugins":  self._open_plugin_manager,
            "audio":    self._open_audio_devices,
            "settings": self._open_customize,
            "remote":   self._open_remote,
        }
        if name in openers:
            openers[name]()

    def _close_section_overlays(self) -> None:
        """Take down any section overlay before raising another.

        Only the section panels: a ConfirmBanner is a gate waiting on an
        answer and a SetupOverlay is blocking first-run configuration, so
        neither is ever dismissed from here.
        """
        kinds = (
            MemoryOverlay, PluginManagerOverlay, AudioDeviceOverlay,
            CustomizeOverlay, RemoteKeyOverlay,
        )
        cw = self.centralWidget()
        if cw is None:
            return
        for child in cw.findChildren(QWidget):
            if isinstance(child, kinds) and child.isVisible():
                try:
                    child.close()
                except Exception:
                    child.hide()

    def _build_section_rail(self) -> QWidget:
        """Neon pill tab rail. Active tab gets a filled accent background;
        inactive tabs are ghost outlines that light up on hover."""
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self._section_btns = {}
        for key, label, desc in self.SECTIONS:
            if key in ("screen", "camera", "tasks"):
                continue                      # on the VIEW strip, not the rail
            b = QPushButton(label)
            b.setFont(_F(7, QFont.Weight.Bold))
            b.setFixedHeight(22)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(desc)
            b.clicked.connect(lambda _=False, k=key: self._open_section(k))
            self._section_btns[key] = b
            lay.addWidget(b)
        return w

    def _sync_section_rail(self) -> None:
        """Restyle rail so the active section glows; others are ghost pills."""
        if getattr(self, "_rail", None) is not None:
            self._rail.set_active(self._active_section)
            return
        for key, btn in getattr(self, "_section_btns", {}).items():
            on = key == self._active_section
            if on:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        color: {C.BG};
                        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                            stop:0 {C.PRI_DIM}, stop:1 {C.PRI});
                        border: 1px solid {C.PRI};
                        border-radius: 4px; padding: 0 7px;
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        color: {C.TEXT_DIM};
                        background: transparent;
                        border: 1px solid {C.BORDER};
                        border-radius: 4px; padding: 0 7px;
                    }}
                    QPushButton:hover {{
                        color: {C.PRI}; border-color: {C.PRI_DIM};
                        background: {C.PRI_GHO};
                    }}
                """)


    _ACTIONS = (
        ("mute",       "icon:mic", "Mute / unmute microphone", "F4"),
        ("interrupt",  "icon:hand", "Interrupt",                 "esc"),
        ("fullscreen", "icon:maximize", "Toggle fullscreen",         "F11"),
        ("autostart",  "icon:power", "Toggle auto-start at login", "action"),
        ("brief",      "icon:sun", "Toggle morning brief",      "action"),
        ("shortcut",   "icon:app-window", "Create desktop shortcut",   "action"),
        ("rail",       "icon:panel-left-close", "Collapse / expand the rail", "⌘\\"),
        ("hide",       "icon:chevron-down", "Close the hub (keep the orb)", "action"),
        ("meeting",    "icon:headphones", "Meeting mode on / off",     "⌘⇧M"),
        ("pet",        "icon:paw-print", "Pet mode on / off (quiet orb, click to chat)", "⌃⌥P"),
        ("pet_chat",   "icon:message-circle", "Open the pet chat panel",    "⌃⌥space"),
        ("graphics",   "icon:battery-charging", "Graphics: auto / eco / full", "action"),
        ("gestures",   "icon:hand", "Pause / resume gestures",   "action"),
        ("logs",       "icon:scroll-text", "Open the log file",         "action"),
        ("ask",        "icon:sparkles", "Ask about highlighted text", "⌥space"),
        ("focus",      "icon:target", "Focus session on / off",    "⌃⌥F"),
        ("agenda",     "icon:timer", "Timers & alarms",           "⌃⌥T"),
        ("stop_tasks", "icon:square", "Stop running tasks",        "⌃⌥⌫"),
    )

    def _palette_entries(self) -> list[tuple]:
        glyphs = {k: g for _grp, items in __import__("hub_nav").GROUPS for k, g, _l in items}
        out = [(key, glyphs.get(key, "◦"), label.title(), desc) for key, label, desc in self.SECTIONS]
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
            style = _ov.set_hud_style(value)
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
        arg = json.dumps({"eco": s["eco"], "paused": s["paused"], "calm": s["calm"]})
        self.orb._js(f"window.orb && window.orb.setPower({arg})")
        self.hud._js(f"window.hub.setPower({arg})")
        gv = getattr(self, "_globe_view", None)
        if gv is not None:
            gv._js(f"globe.setPower({arg})")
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
        self.write_log(f"Jarvis: {result}")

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
            self.write_log(f"Jarvis: {agent.prompt}")
            speak = getattr(self, "_speak_text", None) or getattr(self, "speak", None)
            if callable(speak):
                try:
                    speak(agent.prompt)
                except Exception:
                    pass
            return

        # Leave the launcher open for these: the card turns to WORKING, which
        # is the only feedback that the button did anything at all.
        self.write_log(f"Jarvis: Running {agent.name.title()}.")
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
            self._style_mute_btn()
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
        return bool(v is not None and self.isVisible() and self.current_view() == "camera" and getattr(v, "active", False))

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
            cw.width() - _RIGHT_W - pw - 12,
            cw.height() - ph - 28,
            pw, ph,
        )

    # --- The VIEW strip: reactor / screen / camera / tasks -----------------
    VIEWS = (("reactor", "◉  REACTOR", 0), ("screen", "▣  SCREEN", 2),
             ("camera", "◎  HOLO DESK", 3), ("tasks", "≡  TASKS", 4),
             ("telemetry", "◈  SYSTEMS", 5), ("globe", "◍  GLOBE", 6),
             ("sketch", "✎  SKETCHLAB", 7), ("planner", "PLANNER", 8),
             ("skills", "✦  SKILLS", 9), ("command", "⌘  COMMAND", 10))
    # Old or spoken names that land on a current tab.
    SECTION_ALIASES = {"holodesk": "camera", "holo": "camera", "desk": "camera", "holo desk": "camera",
                       "monitor": "telemetry", "systems": "telemetry", "timers": "planner", "alarms": "planner",
                       "routines": "planner", "schedule": "planner", "help": "skills", "abilities": "skills",
                       "team": "command", "command": "command"}

    def _build_view_strip(self, stack: QWidget) -> QWidget:
        wrap = QWidget()
        wrap.setStyleSheet(f"background: {C.BG};")
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        strip = QWidget()
        strip.setFixedHeight(30)
        strip.setStyleSheet(f"background: {C.PANEL}; border-bottom: 1px solid {C.BORDER};")
        h = QHBoxLayout(strip)
        h.setContentsMargins(10, 3, 10, 3)
        h.setSpacing(6)
        lbl = QLabel("VIEW")
        lbl.setFont(_F(7, QFont.Weight.Bold))
        lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; letter-spacing: 2px;")
        h.addWidget(lbl)
        self._view_btns: dict[str, QPushButton] = {}
        for key, label, _idx in self.VIEWS:
            b = QPushButton(label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(_F(8, QFont.Weight.Bold))
            b.setCheckable(True)
            b.clicked.connect(lambda _c, k=key: self.show_view(k))
            h.addWidget(b)
            self._view_btns[key] = b
        h.addStretch()
        strip.hide()
        v.addWidget(strip)
        v.addWidget(stack, stretch=1)
        self._restyle_view_strip()
        return wrap

    def _restyle_view_strip(self) -> None:
        for key, b in self._view_btns.items():
            on = b.isChecked()
            b.setStyleSheet(
                f"QPushButton {{ background: {C.PRI_GHO if on else 'transparent'}; color: {C.PRI if on else C.TEXT_DIM};"
                f" border: 1px solid {C.PRI if on else C.BORDER}; border-radius: 3px; padding: 2px 10px; }}"
                f"QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI_DIM}; }}")
        if "reactor" in self._view_btns and not any(b.isChecked() for b in self._view_btns.values()):
            self._view_btns["reactor"].setChecked(True)
            self._restyle_view_strip()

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
        """Give the map the whole hub (on), or put the panels back (off)."""
        if on == self._map_layout_on:
            return
        self._map_layout_on = on
        if on:
            self._map_restore = {"right": self._right_panel.isVisible(), "content": self._content_panel.isVisible(),
                                 "rail_wide": getattr(self._rail, "_wide", True)}
            self._right_panel.hide()
            self._content_panel.hide()
            if self._map_restore["rail_wide"]:
                self._rail.toggle()
        else:
            r = getattr(self, "_map_restore", {})
            self._right_panel.setVisible(r.get("right", True))
            self._content_panel.setVisible(r.get("content", False))
            if r.get("rail_wide", True) and not getattr(self._rail, "_wide", True):
                self._rail.toggle()
        QTimer.singleShot(0, self._place_panel_tab)

    # ── the side panels (files, chat, mic): fold them away any time ──────────
    def _build_panel_tab(self) -> None:
        """A slim tab on the panels' edge: click (or Ctrl+]) to hide / show them."""
        b = QPushButton(self.centralWidget())
        b.setFixedSize(16, 58)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip("Hide / show files, chat & mic   (Ctrl+])")
        b.setStyleSheet(f"QPushButton {{ background: {C.PANEL}; color: {C.PRI}; border: 1px solid {C.BORDER}; border-right: 0;"
                        f" border-top-left-radius: 7px; border-bottom-left-radius: 7px; font-size: 13px; padding: 0; }}"
                        f"QPushButton:hover {{ background: {C.PRI_DIM}; color: #ffffff; }}")
        b.clicked.connect(lambda: self.toggle_side_panels())
        self._panel_tab = b
        try:
            from PyQt6.QtCore import QSettings
            if QSettings("MarkLII", "hub").value("side_hidden", False, type=bool):
                self._right_panel.hide()
        except Exception:
            pass
        QTimer.singleShot(0, self._place_panel_tab)

    def toggle_side_panels(self, show: bool | None = None) -> None:
        """GUI thread: fold the right-hand panels away, or bring them back."""
        show = (not self._right_panel.isVisible()) if show is None else bool(show)
        self._right_panel.setVisible(show)
        if getattr(self, "_map_layout_on", False):
            self._map_restore["right"] = show                       # leaving the map / desk keeps this choice
        try:
            from PyQt6.QtCore import QSettings
            QSettings("MarkLII", "hub").setValue("side_hidden", not show)
        except Exception:
            pass
        QTimer.singleShot(0, self._place_panel_tab)

    def _place_panel_tab(self) -> None:
        b = getattr(self, "_panel_tab", None)
        if b is None:
            return
        cw = self.centralWidget()
        shown = self._right_panel.isVisible()
        x = self._right_panel.mapTo(cw, QPoint(0, 0)).x() - b.width() if shown else cw.width() - b.width()
        b.move(max(0, x), max(0, cw.height() // 2 - b.height() // 2))
        b.setText("›" if shown else "‹")
        b.raise_()

    def show_view(self, name: str) -> None:
        """Switch the centre of the hub. GUI thread only."""
        name = (name or "reactor").strip().lower()
        idx = {k: i for k, _l, i in self.VIEWS}.get(name)
        if idx is None:
            return
        self._map_layout((name == "globe" and getattr(self, "_globe_mode", "3d") == "2d") or name == "camera")
        self._holo_fullscreen(name == "camera")
        self._view_index = idx
        for k, b in self._view_btns.items():
            b.setChecked(k == name)
        self._restyle_view_strip()
        if self._hud_cam_stack.currentIndex() != 1:        # a camera stream owns the stack
            self._hud_cam_stack.setCurrentIndex(idx)

    def current_view(self) -> str:
        return {i: k for k, _l, i in self.VIEWS}.get(self._view_index, "reactor")

    # --- Live camera stream in HUD area ------------------------------------
    def _on_cam_stream(self, start: bool) -> None:
        if start:
            self._hud_cam_stack.setCurrentIndex(1)
        else:
            self._hud_cam_stack.setCurrentIndex(self._view_index)
            self._cam_live_lbl.clear()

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
        if getattr(self, "_panel_tab", None) is not None:
            QTimer.singleShot(0, self._place_panel_tab)
        cw = self.centralWidget()
        if self._overlay and self._overlay.isVisible():
            ow, oh = 460, 390
            self._overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )
        if self._remote_overlay and self._remote_overlay.isVisible():
            ow, oh = RemoteKeyOverlay._OW, RemoteKeyOverlay._OH
            self._remote_overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )
        if self._customize_overlay and self._customize_overlay.isVisible():
            ow, oh = CustomizeOverlay._OW, CustomizeOverlay._OH
            self._customize_overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )
        # Camera preview — bottom-right corner of the center/HUD area
        pw = _CameraPreview._W
        ph = self._cam_preview.height() or _CameraPreview._H
        self._cam_preview.setGeometry(
            cw.width() - _RIGHT_W - pw - 12,
            cw.height() - ph - 28,
            pw, ph,
        )
        # Quick drawer — reposition if open
        if hasattr(self, '_quick_drawer') and self._quick_drawer.isVisible():
            self._position_quick_drawer()
        if hasattr(self, '_palette') and self._palette.isVisible():
            self._palette.setGeometry(cw.rect())

    def _update_metrics(self):
        if not self.isVisible():
            return                      # nothing on screen to update; the next tick after showing catches up
        snap = _metrics.snapshot()
        self._rail.set_vitals(snap["cpu"], snap["mem"])
        n = max(0, int(getattr(self, "_tasks_running", 0)))
        self._rail.set_badge("tasks", str(n) if n else "")
        if self.isVisible():
            rows = [["CPU", f"{snap['cpu']:3.0f}%", snap["cpu"]], ["MEM", f"{snap['mem']:3.0f}%", snap["mem"]]]
            if snap["gpu"] >= 0:
                rows.append(["GPU", f"{snap['gpu']:3.0f}%", snap["gpu"]])
            net = snap["net"]
            rows.append(["NET", f"{net*1024:.0f}KB/s" if net < 1 else f"{net:.1f}MB/s", min(100, net*10)])
            rows.append(["TASKS", str(n), None])
            self.hud._js(f"window.hub.setTelemetry({json.dumps(rows)})")

        # CPU
        cpu = snap["cpu"]
        self._bar_cpu.set_value(cpu, f"{cpu:.0f}%")

        # MEM
        mem = snap["mem"]
        self._bar_mem.set_value(mem, f"{mem:.0f}%")

        # NET
        net = snap["net"]
        if net < 1.0:
            net_str = f"{net*1024:.0f}KB/s"
        else:
            net_str = f"{net:.1f}MB/s"
        net_pct = min(100, net * 10)  # 10 MB/s = %100
        self._bar_net.set_value(net_pct, net_str)

        # GPU
        gpu = snap["gpu"]
        if gpu >= 0:
            self._bar_gpu.set_value(gpu, f"{gpu:.0f}%")
        else:
            self._bar_gpu.set_value(0, "N/A")

        # TMP
        tmp = snap["tmp"]
        if tmp >= 0:
            tmp_pct = min(100, (tmp / 100) * 100)
            self._bar_tmp.set_value(tmp_pct, f"{tmp:.0f}°C")
        else:
            self._bar_tmp.set_value(0, "N/A")

        try:
            boot_t  = psutil.boot_time()
            elapsed = time.time() - boot_t
            h = int(elapsed // 3600)
            m = int((elapsed % 3600) // 60)
            self._uptime_lbl.setText(f"UP  {h:02d}:{m:02d}")
        except Exception:
            self._uptime_lbl.setText("UP  --:--")

        try:
            proc_count = len(psutil.pids())
            self._proc_lbl.setText(f"PROC  {proc_count}")
        except Exception:
            self._proc_lbl.setText("PROC  --")


    def _build_header(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(52)
        w.setStyleSheet(
            f"background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            f"stop:0 {C.PANEL}, stop:1 {C.DARK});"
            f"border-bottom: 1px solid {C.BORDER_B};"
        )
        lay = QHBoxLayout(w)
        lay.setContentsMargins(14, 0, 14, 0)

        # ── Left: wordmark + settings drawer ─────────────────────────────
        left_col = QVBoxLayout(); left_col.setSpacing(1)
        mark_lbl = QLabel("MARK  LII")
        mark_lbl.setFont(_F(8, QFont.Weight.Bold))
        mark_lbl.setStyleSheet(
            f"color: {C.PRI}; background: transparent; letter-spacing: 2px;"
        )
        left_col.addWidget(mark_lbl)

        # Tiny live-status strip under the wordmark
        self._hdr_status_lbl = QLabel("◉ ONLINE  ·  AI CORE ACTIVE")
        self._hdr_status_lbl.setFont(_F(6))
        self._hdr_status_lbl.setStyleSheet(
            f"color: {C.GREEN}; background: transparent;"
        )
        left_col.addWidget(self._hdr_status_lbl)
        lay.addLayout(left_col)
        lay.addSpacing(6)

        self._drawer_btn = QPushButton()
        from hub_icons import icon as _icon
        self._drawer_btn.setIcon(_icon("settings", C.PRI, 16))
        self._drawer_btn.setFixedSize(28, 28)
        self._drawer_btn.setFont(_F(12))
        self._drawer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._drawer_btn.setToolTip("Settings & Controls")
        self._drawer_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_DIM};
                border: 1px solid {C.BORDER}; border-radius: 5px;
            }}
            QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI_DIM};
                                 background: {C.PRI_GHO}; }}
            QPushButton:checked {{ color: {C.PRI}; border-color: {C.PRI};
                                   background: {C.PRI_GHO}; }}
        """)
        self._drawer_btn.setCheckable(True)
        self._drawer_btn.clicked.connect(self._toggle_drawer)
        self._drawer_btn.hide()
        lay.addStretch()

        # ── Centre: name + subtitle ───────────────────────────────────────
        mid = QVBoxLayout(); mid.setSpacing(2)
        _disp = self._assistant_name.upper()
        self._title_lbl = QLabel(_disp)
        self._title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_lbl.setFont(_F(15, QFont.Weight.Bold, display=True))
        self._title_lbl.setStyleSheet(
            f"color: {C.PRI}; background: transparent; letter-spacing: 6px;"
        )
        mid.addWidget(self._title_lbl)
        _sub_text = (
            "Just A Rather Very Intelligent System"
            if _disp in ("JARVIS", "J.A.R.V.I.S")
            else "Personal AI Assistant"
        )
        self._sub_lbl = QLabel(_sub_text)
        self._sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._sub_lbl.setFont(_F(7))
        self._sub_lbl.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent;")
        mid.addWidget(self._sub_lbl)
        lay.addLayout(mid)
        lay.addStretch()

        # ── Right: clock + signal bars ────────────────────────────────────
        right_col = QVBoxLayout(); right_col.setSpacing(2)
        right_col.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self._clock_lbl = QLabel("00:00:00")
        self._clock_lbl.setFont(_F(15, QFont.Weight.Bold))
        self._clock_lbl.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        self._clock_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        right_col.addWidget(self._clock_lbl)

        self._date_lbl = QLabel("")
        self._date_lbl.setFont(_F(7))
        self._date_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        self._date_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        right_col.addWidget(self._date_lbl)

        lay.addLayout(right_col)
        lay.addSpacing(8)

        # Signal-strength widget (painted, 4 bars)
        self._signal_widget = _SignalBars(parent=w)
        self._signal_widget.setFixedSize(24, 22)
        lay.addWidget(self._signal_widget)

        return w

    def _tick_clock(self):
        if not self.isVisible():
            return
        self._clock_lbl.setText(time.strftime("%H:%M:%S"))
        self._date_lbl.setText(time.strftime("%a %d %b %Y"))

    def _build_left_panel(self) -> QWidget:
        w = QWidget()
        w.setFixedWidth(_LEFT_W)
        w.setStyleSheet(
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            f"stop:0 {C.BG}, stop:1 {C.DARK}); "
            f"border-right: 1px solid {C.BORDER};"
        )
        lay = QVBoxLayout(w)
        lay.setContentsMargins(7, 10, 7, 10)
        lay.setSpacing(5)

        def _section_hdr(txt: str) -> QLabel:
            lbl = QLabel(txt)
            lbl.setFont(_F(7, QFont.Weight.Bold))
            lbl.setStyleSheet(
                f"color: {C.PRI}; background: transparent; "
                f"border-bottom: 1px solid {C.BORDER_A}; padding-bottom: 3px;"
            )
            return lbl

        # ── SYS MONITOR ───────────────────────────────────────────────────
        lay.addWidget(_section_hdr("◈  SYS MONITOR"))
        lay.addSpacing(1)

        self._bar_cpu = MetricBar("CPU", C.PRI)
        self._bar_mem = MetricBar("MEM", C.ACC2)
        self._bar_net = MetricBar("NET", C.GREEN)
        self._bar_gpu = MetricBar("GPU", C.ACC)
        self._bar_tmp = MetricBar("TMP", "#ff6688")

        for bar in (self._bar_cpu, self._bar_mem, self._bar_net,
                    self._bar_gpu, self._bar_tmp):
            lay.addWidget(bar)

        lay.addSpacing(3)

        # Info card with gradient border effect
        info_panel = QWidget()
        info_panel.setStyleSheet(
            f"background: {C.PANEL2}; border: 1px solid {C.BORDER_A}; border-radius: 5px;"
        )
        ip_lay = QVBoxLayout(info_panel)
        ip_lay.setContentsMargins(7, 5, 7, 5)
        ip_lay.setSpacing(3)

        self._uptime_lbl = QLabel("UP  --:--")
        self._uptime_lbl.setFont(_F(8, QFont.Weight.Bold))
        self._uptime_lbl.setStyleSheet(
            f"color: {C.GREEN}; background: transparent; border: none;"
        )
        ip_lay.addWidget(self._uptime_lbl)

        self._proc_lbl = QLabel("PROC  --")
        self._proc_lbl.setFont(_F(8))
        self._proc_lbl.setStyleSheet(
            f"color: {C.TEXT_MED}; background: transparent; border: none;"
        )
        ip_lay.addWidget(self._proc_lbl)

        os_name = {"Windows": "WIN", "Darwin": "macOS", "Linux": "LINUX"}.get(
            _OS, _OS.upper()
        )
        os_lbl = QLabel(f"OS  {os_name}")
        os_lbl.setFont(_F(8))
        os_lbl.setStyleSheet(
            f"color: {C.ACC2}; background: transparent; border: none;"
        )
        ip_lay.addWidget(os_lbl)
        lay.addWidget(info_panel)
        lay.addSpacing(4)

        # ── ACTIVE LINKS — with live warmup status from integration_accel ─
        lay.addWidget(_section_hdr("◈  ACTIVE LINKS"))
        lay.addSpacing(1)

        _link_cfg = _read_full_config()

        # Determine configured/status for each integration.
        # Status colour map: ok=GREEN, degraded=ACC (orange), failed/offline=dim
        try:
            from core.integration_accel import warmup_status as _ws
            _wstatus = _ws()
        except Exception:
            _wstatus = {}

        def _st_to_ui(label: str, is_configured: bool) -> tuple[str, str, str]:
            """Return (dot_color, status_text, status_color)."""
            if not is_configured:
                return "#1a3040", "OFFLINE", C.TEXT_DIM
            raw = _wstatus.get(label, "")
            if raw == "degraded":
                return C.ACC, "DEGRADED", C.ACC
            if raw == "failed":
                return C.RED, "ERROR", C.RED
            if raw in ("ok", "loading", ""):
                return C.GREEN, "LINKED", C.GREEN
            return C.GREEN, "READY", C.GREEN

        _td_ok   = bool(_link_cfg.get("todoist_api_key", ""))
        _ha_ok   = bool(_link_cfg.get("home_assistant_url") and
                        _link_cfg.get("home_assistant_token"))

        _integrations = [
            ("Reminders",   _OS == "Darwin",   "Apple Reminders"),
            ("Calendar",    _OS == "Darwin",   "Apple Calendar"),
            ("Mail",        _OS == "Darwin",   "Apple Mail"),
            ("iMessage",    _OS == "Darwin",   "iMessage"),
            ("Apple Notes", _OS == "Darwin",   "Apple Notes"),
            ("Todoist",     _td_ok,            "Todoist"),
            ("Home Asst",   _ha_ok,            "Home Assistant"),
        ]

        links_panel = QWidget()
        links_panel.setStyleSheet(
            f"background: {C.PANEL2}; border: 1px solid {C.BORDER_A}; border-radius: 5px;"
        )
        lp_lay = QVBoxLayout(links_panel)
        lp_lay.setContentsMargins(6, 5, 6, 5)
        lp_lay.setSpacing(1)

        for _int_name, _configured, _accel_label in _integrations:
            dot_col, st_text, st_col = _st_to_ui(_accel_label, _configured)

            row = QWidget()
            row.setStyleSheet("background: transparent; border: none;")
            r_lay = QHBoxLayout(row)
            r_lay.setContentsMargins(0, 1, 0, 1)
            r_lay.setSpacing(4)

            # Signal-strength indicator: 3 tiny stacked bars
            sig_w = _SignalBars(bars=3, parent=row)
            sig_w.setFixedSize(12, 10)
            sig_w.set_strength(3 if _configured else 0)
            r_lay.addWidget(sig_w)

            name_lbl = QLabel(_int_name)
            name_lbl.setFont(_F(7))
            name_lbl.setStyleSheet(
                f"color: {C.TEXT_MED if _configured else C.TEXT_DIM}; "
                f"background: transparent; border: none;"
            )
            r_lay.addWidget(name_lbl)
            r_lay.addStretch()

            # Status badge pill
            st_lbl = QLabel(st_text)
            st_lbl.setFont(_F(6, QFont.Weight.Bold))
            _bg = C.PRI_GHO if _configured else "transparent"
            st_lbl.setStyleSheet(
                f"color: {st_col}; background: {_bg}; "
                f"border: 1px solid {st_col if _configured else C.BORDER}; "
                f"border-radius: 3px; padding: 0 3px;"
            )
            r_lay.addWidget(st_lbl)

            lp_lay.addWidget(row)

        lay.addWidget(links_panel)
        lay.addSpacing(4)
        lay.addStretch()

        # ── Status chips at the bottom ─────────────────────────────────────
        _chips = [
            ("AI CORE\nONLINE",  C.GREEN,    C.PRI_GHO),
            ("SEC\nCLEARED",     C.PRI,      "#001018"),
            ("PROTO\nXLIX",      C.TEXT_DIM, "transparent"),
        ]
        for _ctxt, _ccol, _cbg in _chips:
            lbl = QLabel(_ctxt)
            lbl.setFont(_F(6, QFont.Weight.Bold))
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet(
                f"color: {_ccol}; background: {_cbg}; "
                f"border: 1px solid {_ccol if _cbg != 'transparent' else C.BORDER}; "
                f"border-radius: 4px; padding: 3px 4px;"
            )
            lay.addWidget(lbl)

        return w
    def _build_right_panel(self) -> QWidget:
        w = QWidget()
        w.setFixedWidth(_RIGHT_W)
        w.setStyleSheet(f"background: {C.DARK}; border-left: 1px solid {C.BORDER};")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # Each section sits in an instrument frame (hub_cards.HoloFrame):
        # glass, corner brackets, a title strip with a live pip and a glint.
        from hub_cards import HoloFrame
        f_log = HoloFrame("ACTIVITY LOG", "≡")
        self._log = LogWidget()
        f_log.body.addWidget(self._log)
        lay.addWidget(f_log, stretch=1)

        f_file = HoloFrame("FILE UPLOAD", "⇪")
        self._drop_zone = FileDropZone()
        self._drop_zone.file_selected.connect(self._on_file_selected)
        f_file.body.addWidget(self._drop_zone)

        self._file_hint = QLabel("No file loaded — drop or click above to upload")
        self._file_hint.setFont(_F(7))
        self._file_hint.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        self._file_hint.setWordWrap(True)
        f_file.body.addWidget(self._file_hint)
        lay.addWidget(f_file)

        f_cmd = HoloFrame("COMMAND", "▸")
        f_cmd.body.addLayout(self._build_input_row())
        lay.addWidget(f_cmd)
        cmd_lay = f_cmd.body

        self._interrupt_btn = QPushButton("INTERRUPT  [ESC]")
        self._interrupt_btn.setFixedHeight(34)
        self._interrupt_btn.setFont(_F(8, QFont.Weight.Bold))
        self._interrupt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._interrupt_btn.setStyleSheet(f"""
            QPushButton {{
                background: #140008; color: {C.MUTED_C};
                border: 1px solid {C.MUTED_C}; border-radius: 3px;
            }}
            QPushButton:hover {{
                background: #200010; border: 1px solid #ff6688;
            }}
            QPushButton:pressed {{
                background: #300018;
            }}
        """)
        self._interrupt_btn.clicked.connect(self._do_interrupt)
        cmd_lay.addWidget(self._interrupt_btn)

        self._mute_btn = QPushButton("MICROPHONE ACTIVE")
        self._mute_btn.setFixedHeight(30)
        self._mute_btn.setFont(_F(8, QFont.Weight.Bold))
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.clicked.connect(self._toggle_mute)
        self._style_mute_btn()
        cmd_lay.addWidget(self._mute_btn)

        return w

    def _build_quick_drawer(self) -> QWidget:
        """Floating overlay panel shown when the header button is toggled."""
        _BTN_STYLE_PRI = f"""
            QPushButton {{
                background: #00091a; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px;
                text-align: left; padding: 0 8px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
        """
        _BTN_STYLE_DIM = f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
                text-align: left; padding: 0 8px;
            }}
            QPushButton:hover {{ color: {C.PRI}; border-color: {C.BORDER_B}; }}
        """

        w = QWidget(self.centralWidget())
        w.setObjectName("QuickDrawer")
        w.setStyleSheet(f"""
            QWidget#QuickDrawer {{
                background: {C.DARK};
                border: 1px solid {C.BORDER_B};
                border-radius: 10px;
            }}
        """)
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(5)

        hdr = QLabel("◈ CONTROLS")
        hdr.setFont(_F(7, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent; "
                          f"border-bottom: 1px solid {C.BORDER}; padding-bottom: 4px;")
        lay.addWidget(hdr)

        remote_btn = QPushButton("◉  REMOTE CONTROL")
        remote_btn.setFixedHeight(30)
        remote_btn.setFont(_F(8, QFont.Weight.Bold))
        remote_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        remote_btn.setStyleSheet(_BTN_STYLE_PRI)
        remote_btn.clicked.connect(self._open_remote)
        lay.addWidget(remote_btn)

        fs_btn = QPushButton("⛶  FULLSCREEN  [F11]")
        fs_btn.setFixedHeight(26)
        fs_btn.setFont(_F(7))
        fs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        fs_btn.setStyleSheet(_BTN_STYLE_DIM)
        fs_btn.clicked.connect(self._toggle_fullscreen)
        lay.addWidget(fs_btn)

        sc_btn = QPushButton("⊞  CREATE DESKTOP SHORTCUT")
        sc_btn.setFixedHeight(26)
        sc_btn.setFont(_F(7))
        sc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sc_btn.setStyleSheet(_BTN_STYLE_DIM)
        sc_btn.clicked.connect(self._create_desktop_shortcut)
        lay.addWidget(sc_btn)

        self._autostart_btn = QPushButton("◉  AUTO-START: OFF")
        self._autostart_btn.setFixedHeight(26)
        self._autostart_btn.setFont(_F(7))
        self._autostart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._autostart_btn.clicked.connect(self._toggle_autostart)
        lay.addWidget(self._autostart_btn)

        cust_btn = QPushButton("CUSTOMISE ASSISTANT")
        cust_btn.setFixedHeight(26)
        cust_btn.setFont(_F(7))
        cust_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cust_btn.setStyleSheet(_BTN_STYLE_DIM)
        cust_btn.clicked.connect(self._open_customize)
        lay.addWidget(cust_btn)

        self._brief_btn = QPushButton()
        self._brief_btn.setFixedHeight(26)
        self._brief_btn.setFont(_F(7))
        self._brief_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._brief_btn.clicked.connect(self._toggle_brief)
        lay.addWidget(self._brief_btn)

        audio_btn = QPushButton("AUDIO DEVICES")
        audio_btn.setFixedHeight(26)
        audio_btn.setFont(_F(7))
        audio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        audio_btn.setStyleSheet(_BTN_STYLE_DIM)
        audio_btn.clicked.connect(self._open_audio_devices)
        lay.addWidget(audio_btn)

        mem_btn = QPushButton("MEMORY")
        mem_btn.setFixedHeight(26)
        mem_btn.setFont(_F(7))
        mem_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        mem_btn.setStyleSheet(_BTN_STYLE_DIM)
        mem_btn.clicked.connect(self._open_memory_panel)
        lay.addWidget(mem_btn)

        plugin_btn = QPushButton("PLUGINS")
        plugin_btn.setFixedHeight(26)
        plugin_btn.setFont(_F(7))
        plugin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        plugin_btn.setStyleSheet(_BTN_STYLE_DIM)
        plugin_btn.clicked.connect(self._open_plugin_manager)
        lay.addWidget(plugin_btn)

        w.adjustSize()
        return w

    def _toggle_drawer(self, checked: bool):
        if checked:
            self._position_quick_drawer()
            self._quick_drawer.show()
            self._quick_drawer.raise_()
        else:
            self._quick_drawer.hide()

    def _position_quick_drawer(self):
        if not hasattr(self, '_quick_drawer'):
            return
        _W = 230
        self._quick_drawer.setFixedWidth(_W)
        self._quick_drawer.adjustSize()
        h = self._quick_drawer.sizeHint().height()
        cw = self.centralWidget()
        x = self._rail.width() + 8 if getattr(self, "_rail", None) else 12
        self._quick_drawer.setGeometry(x, max(56, cw.height() - h - 34), _W, h)

    def _build_input_row(self) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(5)
        self._input = QLineEdit()
        self._input.setPlaceholderText("Type a command or question…")
        self._input.setFont(_F(9))
        self._input.setFixedHeight(30)
        self._input.setStyleSheet(f"""
            QLineEdit {{
                background: #000d14; color: {C.WHITE};
                border: 1px solid {C.BORDER}; border-radius: 3px; padding: 3px 7px;
            }}
            QLineEdit:focus {{ border: 1px solid {C.PRI}; }}
        """)
        self._input.returnPressed.connect(self._send)
        row.addWidget(self._input)

        send = QPushButton("▸")
        send.setFixedSize(30, 30)
        send.setFont(_F(11, QFont.Weight.Bold))
        send.setCursor(Qt.CursorShape.PointingHandCursor)
        send.setStyleSheet(f"""
            QPushButton {{
                background: {C.PANEL}; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        send.clicked.connect(self._send)
        row.addWidget(send)
        return row

    def _build_content_panel(self) -> QWidget:
        """
        Collapsible panel below the HUD — shows search results, news, briefings.
        Hidden by default; appears when show_content() is called.
        """
        w = QWidget()
        w.setObjectName("ContentPanel")
        w.setStyleSheet(f"""
            QWidget#ContentPanel {{
                background: {C.PANEL};
                border-top: 1px solid {C.BORDER_B};
            }}
        """)
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 7, 12, 8)
        lay.setSpacing(5)

        # ── header row ───────────────────────────────────────────────────────
        hdr = QHBoxLayout(); hdr.setSpacing(6)

        dot = QLabel("◈")
        dot.setFont(_F(9, QFont.Weight.Bold))
        dot.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(dot)

        self._content_title_lbl = QLabel("BRIEFING")
        self._content_title_lbl.setFont(_F(8, QFont.Weight.Bold))
        self._content_title_lbl.setStyleSheet(
            f"color: {C.PRI}; background: transparent; letter-spacing: 1px;"
        )
        hdr.addWidget(self._content_title_lbl)
        hdr.addStretch()

        self._content_ts_lbl = QLabel("")
        self._content_ts_lbl.setFont(_F(7))
        self._content_ts_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        hdr.addWidget(self._content_ts_lbl)

        dismiss = QPushButton("DISMISS  ✕")
        dismiss.setFont(_F(7))
        dismiss.setFixedHeight(18)
        dismiss.setCursor(Qt.CursorShape.PointingHandCursor)
        dismiss.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_DIM};
                border: 1px solid {C.BORDER}; border-radius: 2px; padding: 0 5px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        dismiss.clicked.connect(w.hide)
        hdr.addWidget(dismiss)
        lay.addLayout(hdr)

        # ── separator ─────────────────────────────────────────────────────────
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER};"); lay.addWidget(sep)

        # ── text display ──────────────────────────────────────────────────────
        self._content_display = QTextEdit()
        self._content_display.setReadOnly(True)
        self._content_display.setFont(_F(8))
        self._content_display.setMinimumHeight(60)
        self._content_display.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._content_display.setStyleSheet(f"""
            QTextEdit {{
                background: {C.DARK};
                color: {C.TEXT};
                border: 1px solid {C.BORDER};
                border-radius: 3px;
                padding: 6px 8px;
                selection-background-color: {C.PRI_GHO};
            }}
            QScrollBar:vertical {{
                background: {C.BG}; width: 6px; border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {C.BORDER_B}; border-radius: 3px; min-height: 16px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0; border: none;
            }}
        """)
        lay.addWidget(self._content_display)

        return w

    def _show_content(self, title: str, text: str):
        """Slot — runs on Qt main thread. Updates and shows the content panel."""
        import time as _time
        self._content_title_lbl.setText(title.upper()[:48])
        self._content_ts_lbl.setText(_time.strftime("%H:%M:%S"))
        self._content_display.setPlainText(text)
        self._content_display.moveCursor(
            self._content_display.textCursor().MoveOperation.Start
        )
        first_show = not self._content_panel.isVisible()
        self._content_panel.show()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 220, 120), 220])

    def _build_footer(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(22)
        w.setStyleSheet(f"background: {C.DARK}; border-top: 1px solid {C.BORDER};")
        lay = QHBoxLayout(w); lay.setContentsMargins(14, 0, 14, 0)

        def _fl(txt, color=C.TEXT_MED):
            l = QLabel(txt); l.setFont(_F(7))
            l.setStyleSheet(f"color: {color}; background: transparent;")
            return l

        lay.addWidget(_fl("[F4] Mute  ·  [F11] Fullscreen"))
        lay.addStretch()
        lay.addWidget(_fl("By FatihMakes", C.PRI_DIM))
        return w

    def _on_file_selected(self, path: str):
        self._current_file = path
        p    = Path(path)
        cat  = _file_category(p)
        size = _fmt_size(p.stat().st_size)
        self._file_hint.setText(f"{p.name}  ·  {size}  ·  Tell {self._assistant_name} what to do with it")
        self._log.append_log(f"FILE: {p.name} ({size}) loaded")
        if self.on_text_command:
            msg = (
                f"[FILE_UPLOADED] path={path} | name={p.name} | "
                f"type={p.suffix.lstrip('.')} | size={size} | "
                f"Briefly tell the user you can see the file '{p.name}' "
                f"({size}) has been uploaded and ask what they'd like to do with it."
            )
            threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    def notify_phone_connected(self) -> None:
        if self._remote_overlay and self._remote_overlay.isVisible():
            self._remote_overlay.mark_connected()

    def _open_remote(self):
        if not self.on_remote_clicked:
            self._log.append_log("SYS: Dashboard not running — remote unavailable.")
            return
        result = self.on_remote_clicked()
        if not result:
            self._log.append_log("SYS: Could not generate remote key.")
            return
        url    = result[0]
        key    = result[1]
        auto   = result[2] if len(result) >= 3 else ""
        manual = result[3] if len(result) >= 4 else url
        if self._remote_overlay:
            self._remote_overlay._do_close()
        cw  = self.centralWidget()
        ow, oh = RemoteKeyOverlay._OW, RemoteKeyOverlay._OH
        ov  = RemoteKeyOverlay(url, key, auto_login_url=auto, manual_url=manual,
                               expiry_secs=600, parent=cw)
        ov.set_new_key_callback(self.on_remote_clicked)
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.closed.connect(lambda: setattr(self, '_remote_overlay', None))
        ov.show()
        self._remote_overlay = ov
        self._log.append_log(f"SYS: Remote key generated — manual: {manual or url}")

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
            self._update_autostart_btn(enabled)
            self._log.append_log(
                f"SYS: Auto-start {'enabled' if enabled else 'disabled'}.")
        except Exception as e:
            self._log.append_log(f"ERR: Auto-start failed — {e}")

    def _update_autostart_btn(self, enabled: bool):
        if not hasattr(self, '_autostart_btn'):
            return
        if enabled:
            self._autostart_btn.setText("◉  AUTO-START: ON")
            self._autostart_btn.setStyleSheet(f"""
                QPushButton {{
                    background: #001a08; color: {C.GREEN};
                    border: 1px solid {C.GREEN_D}; border-radius: 3px;
                }}
                QPushButton:hover {{ background: #002010; }}
            """)
        else:
            self._autostart_btn.setText("◉  AUTO-START: OFF")
            self._autostart_btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                }}
                QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
            """)

    def _toggle_brief(self):
        from memory.config_manager import get_brief_enabled, save_brief_enabled
        new_val = not get_brief_enabled()
        save_brief_enabled(new_val)
        self._update_brief_btn(new_val)

    def _update_brief_btn(self, enabled: bool):
        if not hasattr(self, '_brief_btn'):
            return
        if enabled:
            self._brief_btn.setText("MORNING BRIEF: ON")
            self._brief_btn.setStyleSheet(f"""
                QPushButton {{
                    background: #001a08; color: {C.GREEN};
                    border: 1px solid {C.GREEN_D}; border-radius: 3px;
                    text-align: left; padding: 0 8px;
                }}
                QPushButton:hover {{ background: #002010; }}
            """)
        else:
            self._brief_btn.setText("MORNING BRIEF: OFF")
            self._brief_btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                    text-align: left; padding: 0 8px;
                }}
                QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
            """)

    # ── Customization ────────────────────────────────────────────────────────────

    def _open_customize(self):
        cfg = _read_full_config()
        if self._customize_overlay:
            self._customize_overlay.hide()
        cw = self.centralWidget()
        ov = CustomizeOverlay(
            cfg.get("assistant_name", "JARVIS") or "JARVIS",
            cfg.get("user_name", ""),
            cfg.get("ui_color", "") or DEFAULT_UI_COLOR,
            cfg.get("voice_name", ""),
            parent=cw,
        )
        ow, oh = CustomizeOverlay._OW, CustomizeOverlay._OH
        oh = min(oh, cw.height() - 16)
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.on_preview = self._preview_ui_color
        ov.on_controls_change = self._apply_control
        ov.on_controls_record = lambda on: setattr(self._hotkeys, "suspended", bool(on))
        ov.saved.connect(self._apply_name_update)
        ov.saved.connect(lambda *_a, o=ov: self._after_style_save(o))
        ov.show()
        self._customize_overlay = ov

    def _after_style_save(self, ov) -> None:
        """Passion and accent are voice-model direction: rebuild the session so
        they take effect (the same path a voice change uses)."""
        if getattr(ov, "style_needs_session", False):
            ov.style_needs_session = False
            if time.monotonic() - getattr(self, "_voice_rebuilt_at", 0.0) < 2.0:
                return                      # the voice change already reconnected, with the new style
            self._log.append_log("SYS: Voice style updated — reconnecting the voice.")
            if self.on_voice_change:
                self.on_voice_change()

    def _preview_ui_color(self, hex_color: str):
        """Canlı önizleme — tüm arayüzü yeni renge boyar (config'e YAZMAZ)."""
        old = current_palette()
        if apply_ui_accent(hex_color):
            retheme_all_widgets(old, current_palette())
            self.setStyleSheet(_base_qss())
            self._restyle_view_strip()

    def _apply_name_update(self, name: str, user_name: str, ui_color: str = "",
                           voice: str = ""):
        """Update all name/theme-dependent UI elements and persist to config."""
        self._assistant_name = name.strip() or "JARVIS"
        display = self._assistant_name.upper()
        self.setWindowTitle(f"{display} — MARK LII")
        self._title_lbl.setText(display)
        if display in ("JARVIS", "J.A.R.V.I.S"):
            self._sub_lbl.setText("Just A Rather Very Intelligent System")
        else:
            self._sub_lbl.setText("Personal AI Assistant")
        self._log._ai_name_lc = self._assistant_name.lower()
        self.hud._assistant_name = display

        color_changed = False
        if ui_color:
            old = current_palette()
            if apply_ui_accent(ui_color):
                # Tüm arayüzü (paneller, butonlar, kenarlıklar, HUD) canlı boya
                retheme_all_widgets(old, current_palette())
                color_changed = old["PRI"] != C.PRI

        # Voice change → persist and, if it actually changed, rebuild the Live
        # session so the new voice takes effect (it's fixed at connect time).
        voice_changed = False
        if voice:
            from memory.config_manager import get_voice, save_voice
            if voice != get_voice():
                save_voice(voice)
                voice_changed = True

        try:
            data = _read_full_config()
            data["assistant_name"] = self._assistant_name
            data["user_name"] = user_name.strip()
            if ui_color:
                data["ui_color"] = ui_color.strip().lower()
            API_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")
            self._log.append_log(f"SYS: Identity updated — {display}")
            if color_changed:
                self._log.append_log(f"SYS: UI colour applied — {ui_color}")
            if voice_changed:
                self._log.append_log(f"SYS: Voice set — {voice}")
        except Exception as e:
            self._log.append_log(f"ERR: Config save failed — {e}")

        if voice_changed and self.on_voice_change:
            self._voice_rebuilt_at = time.monotonic()
            self.on_voice_change()

    def _centre_overlay(self, ov) -> None:
        """Place a floating overlay in the middle of the HUD and show it."""
        cw = self.centralWidget()
        ov.adjustSize()
        ov.setGeometry(
            max(0, (cw.width()  - ov.width())  // 2),
            max(0, (cw.height() - ov.height()) // 2),
            ov.width(), ov.height(),
        )
        ov.show()
        ov.raise_()

    # ── Audio devices ────────────────────────────────────────────────────────

    def _open_audio_devices(self):
        ov = AudioDeviceOverlay(parent=self.centralWidget())
        ov.picked.connect(self._on_audio_devices_applied)
        self._centre_overlay(ov)
        self._audio_overlay = ov            # keep a reference so it isn't GC'd

    def _on_audio_devices_applied(self):
        self._log.append_log("SYS: Audio devices updated.")
        if self.on_audio_device_change:
            self.on_audio_device_change()

    # ── Memory panel ─────────────────────────────────────────────────────────

    def _open_memory_panel(self):
        ov = MemoryOverlay(parent=self.centralWidget())
        self._centre_overlay(ov)
        self._memory_overlay = ov

    # ── Irreversible-action confirmation ─────────────────────────────────────

    def _show_confirm_banner(self, title: str, detail: str):
        self._hide_confirm_banner()
        ov = ConfirmBanner(title, detail, parent=self.centralWidget())
        ov.answered.connect(self._on_confirm_answered)
        self._centre_overlay(ov)
        self._confirm_overlay = ov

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

    def _open_plugin_manager(self):
        plugins = self.get_plugins() if self.get_plugins else []
        cw = self.centralWidget()
        ov = PluginManagerOverlay(plugins, parent=cw)
        ov.adjustSize()
        ov.setGeometry(
            (cw.width()  - ov.width())  // 2,
            (cw.height() - ov.height()) // 2,
            ov.width(), ov.height(),
        )
        ov.show()
        ov.raise_()
        self._plugin_manager_overlay = ov   # keep a reference so it isn't GC'd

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
        self._style_mute_btn()
        if self._muted:
            self._apply_state("MUTED")
            self._log.append_log("SYS: Microphone muted.")
        else:
            self._apply_state("LISTENING")
            self._log.append_log("SYS: Microphone active.")

    def _sync_mute_to_orb(self):
        orb = getattr(self, "orb", None)
        if orb is not None:
            orb.muted = self._muted
        if self._muted:
            self._set_awake(False)
        else:
            self._sync_glow()

    def _style_mute_btn(self):
        if self._muted:
            self._mute_btn.setText("MICROPHONE MUTED")
            self._mute_btn.setStyleSheet(f"""
                QPushButton {{
                    background: #140006; color: {C.MUTED_C};
                    border: 1px solid {C.MUTED_C}; border-radius: 3px;
                }}
            """)
        else:
            self._mute_btn.setText("MICROPHONE ACTIVE")
            self._mute_btn.setStyleSheet(f"""
                QPushButton {{
                    background: #00140a; color: {C.GREEN};
                    border: 1px solid {C.GREEN}; border-radius: 3px;
                }}
                QPushButton:hover {{ background: #001f10; }}
            """)

    def _send(self):
        txt = self._input.text().strip()
        if not txt: return
        self._input.clear()
        self._log.append_log(f"You: {txt}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(txt,), daemon=True).start()

    def _apply_state(self, state: str):
        self.hud.state    = state
        self.hud.speaking = (state == "SPEAKING")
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
        ov = SetupOverlay(self.centralWidget())
        cw = self.centralWidget()
        ow, oh = 460, 390
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.done.connect(self._on_setup_done)
        ov.show()
        self._overlay = ov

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
        return self._win._drop_zone.current_file()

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