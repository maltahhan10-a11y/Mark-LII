from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import psutil

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}

from PyQt6.QtCore import (
    QEasingCurve, QLineF, QPoint, QPointF, QRectF, Qt,
    QTimer, QVariantAnimation, pyqtSignal,
)
from PyQt6.QtGui import (
    QIcon, QBrush, QColor, QDragEnterEvent, QDropEvent, QFont,
    QKeySequence, QPainter, QPainterPath,
    QPen, QPixmap, QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QGridLayout, QMainWindow, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QStackedWidget, QTextBrowser, QTextEdit, QVBoxLayout, QWidget,
)

import overlay as _ov
import presence
import reactor_view
import theme
from hub_fonts import F as _F
import hub_frame
import hub_motion
from hub_nav import CommandPalette, NavRail
from overlay import FloatingOrb, ScreenGlow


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


def _windows_links() -> tuple:
    """The PC's rows for ACTIVE LINKS: (label, set up?, service)."""
    from core import mailbox
    from core.win import office
    outlook = office.has_outlook()
    return (("Reminders", True, "Reminders"), ("Calendar", True, "Outlook" if outlook else "Calendar"),
            ("Mail", outlook or mailbox.configured(), "Mail"), ("Notes", True, "Notes"))


_DEFAULT_W, _DEFAULT_H = 1180, 760
_MIN_W,     _MIN_H     = 860, 580
_LEFT_W  = 210
_RIGHT_W = 320

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"
from config import OWNER_CHECK  # noqa: E402
from core.timefmt import strf  # noqa: E402


from theme import C

_load_theme = theme.load
DEFAULT_UI_COLOR = theme.DEFAULT_ACCENT


def apply_ui_accent(accent_hex: str) -> bool:
    """Use another accent colour. False when it is not a colour."""
    if not theme.valid(accent_hex):
        return False
    theme.configure(accent=accent_hex)
    _load_theme()
    return True


def current_palette() -> dict[str, str]:
    """A copy of every colour in use right now."""
    return {k: getattr(C, k) for k in theme.tokens()}


def retheme_all_widgets(old: dict[str, str], new: dict[str, str]) -> None:
    """Change the look of everything that is already on screen: stylesheets and
    coloured text are rewritten in place, painted widgets repaint, icons follow."""
    app = QApplication.instance()
    if app is None or old == new:
        return
    swap = theme.swapper(old, new)
    for w in app.allWidgets():
        try:
            ss = w.styleSheet()
            if ss:
                s2 = swap(ss)
                if s2 != ss:
                    w.setStyleSheet(s2)
            if isinstance(w, QLabel) and "<" in w.text() and "#" in w.text():
                w.setText(swap(w.text()))
            if hasattr(w, "theme_changed"):
                w.theme_changed()
            w.update()
        except Exception:
            pass
    theme.refresh_icons()
    import hub_theme
    hub_theme.changed()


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
    """The overview: the reactor, what Jarvis is doing, and things to try.

    The reactor is a web view (reactor_view) driven through `_js`, which
    plugins use as well; presence.paint() stands in until it has loaded.
    """
    suggested = pyqtSignal(str)
    IDEAS = ("What's on my calendar today?", "Watch my screen while I work", "Set a 25 minute focus timer",
             "Summarise the file I dropped")

    def __init__(self, face_path: str, assistant_name: str = "JARVIS", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(300, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self._muted, self._speaking, self._state = False, False, "INITIALISING"
        self._assistant_name_v = assistant_name
        self._hands_seen, self._hand_pose = 0, ""
        self._web, self._web_ready, self._web_level, self._web_accent = None, False, 0.0, ""
        self._live_amp = self._amp_disp = 0.0
        from hub_subtitle import Words
        self.words = Words()                    # what is being said, under the reactor
        self._t0 = time.monotonic()
        from hub_instrument import Instrument
        self.dial = Instrument(self)            # the readings round the reactor
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 28)
        lay.addStretch()
        from hub_cards import FlowLayout, button
        self._ideas = QWidget()
        self._ideas.setStyleSheet("background: transparent;")
        flow = FlowLayout(self._ideas, spacing=8, centred=True)
        for text in self.IDEAS:
            b = button(text, h=32)
            b.clicked.connect(lambda _=False, t=text: self.suggested.emit(t))
            flow.addWidget(b)
        lay.addWidget(self._ideas)
        if reactor_view.wanted():
            self._web = reactor_view.make(self, "hub", self._web_up, self._web_lost, background=C.BG)
            if self._web is not None:
                self._web.lower()
        self.dial.raise_()
        self._ideas.raise_()
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(33)

    # ── the 3D reactor ──────────────────────────────────────────────────────
    def _web_up(self) -> None:
        self._web_ready = True
        self._push_all()
        self._js(f"window.hub.setVisible({str(self.isVisible()).lower()})")
        from core import plugin_host
        plugin_host.page_ready("hub", lambda code: self._web and self._web.page().runJavaScript(code))
        self.update()

    def _web_lost(self) -> None:
        view, self._web, self._web_ready = self._web, None, False
        reactor_view.retire(view)
        self.update()

    def _spot(self) -> tuple[float, float]:
        """(middle, radius) of the reactor, from the room above the words."""
        from hub_instrument import REACH, radius
        room = self.height() - self._ideas.height() - 28 - 88
        r = radius(self.width(), room)
        return max(r * REACH + 8, room / 2), r

    def _place(self) -> None:
        cy, r = self._spot()
        self.dial.setGeometry(self.rect())
        self.dial.place(QPointF(self.width() / 2, cy), r)
        if self._web is not None:
            side = int(r / reactor_view.RADIUS)
            self._web.setGeometry((self.width() - side) // 2, int(cy - side / 2), side, side)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self._place)              # after the suggestions have wrapped
        self._place()

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        cy, _ = self._spot()
        self._js(f"window.hub.lookAt({e.position().x() / max(1, self.width()) * 2 - 1:.2f},"
                 f"{(e.position().y() - cy) / max(1, self.height()) * 2:.2f})")

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self._js("window.hub.lookAt(0, 0)")

    def _js(self, code: str) -> None:
        if self._web is not None and self._web_ready:
            try:
                self._web.page().runJavaScript(f"window.hub && ({code})")
            except Exception:
                pass

    def assemble(self, text: str = "ONLINE") -> None:
        """GUI thread: the reactor comes apart, says `text`, and snaps back."""
        import json as _json
        self._js(f"window.hub.assemble({_json.dumps(str(text)[:28])})")

    def explode(self, on: bool = True) -> None:
        """GUI thread: the reactor opens into its layers and stays open, or goes back together."""
        self._js(f"window.hub.pull({int(bool(on))})")

    def set_caption(self, who: str, text: str) -> None:
        self.words.say(who, text)
        if text and self.isVisible():
            self._tmr.start(33)

    def _push_all(self) -> None:
        self._js(f"window.hub.setName({self._assistant_name_v!r})")
        self._js(f"window.hub.setMuted({str(bool(self._muted)).lower()})")
        self._js(f"window.hub.setState({self._state.lower()!r})")
        self._js(f"window.hub.setHands({int(self._hands_seen)}, {self._hand_pose!r})")
        self._web_accent = ""

    def _web_tick(self) -> None:
        lv = round(self._amp_disp, 2)
        if abs(lv - self._web_level) >= 0.02:
            self._web_level = lv
            self._js(f"window.hub.setLevel({lv})")
        if C.BG != getattr(self, "_web_bg", None):               # light or dark was chosen
            self._web_bg = C.BG
            self._web.setStyleSheet(f"background: {C.BG}")
            self._web.page().setBackgroundColor(QColor(C.BG))
        light = theme.glow()
        if light != self._web_accent:
            self._web_accent = light
            self._js(f"window.hub.setAccent({light!r})")
        parts = _ov.reactor_colors()
        if parts != getattr(self, "_web_parts", None):
            self._web_parts = parts
            self._js(f"window.hub.setParts({json.dumps(parts)})")

    # ── state, set by the window ──────────────────────────────────────────
    def showEvent(self, e):
        super().showEvent(e)
        self._tmr.start()
        self.dial.calm = hub_motion._still()
        QTimer.singleShot(0, getattr(self.window(), "_update_metrics", lambda: None))     # its readings, before it has drawn itself
        self.dial.draw_in(1.2 if not self.dial._born else .5)
        self._js("window.hub.setVisible(true)")

    def hideEvent(self, e):
        super().hideEvent(e)
        self._tmr.stop()                    # nothing to animate that nobody can see
        self._js("window.hub.setVisible(false)")

    def _set(self, attr: str, value, js: str) -> None:
        if getattr(self, attr) != value:
            setattr(self, attr, value)
            self._js(js)
            self.update()

    muted = property(lambda self: self._muted,
                     lambda self, v: self._set("_muted", bool(v), f"window.hub.setMuted({str(bool(v)).lower()})"))
    speaking = property(lambda self: self._speaking, lambda self, v: self._set("_speaking", bool(v), "0"))
    state = property(lambda self: self._state,
                     lambda self, v: self._set("_state", v, f"window.hub.setState({str(v).lower()!r})"))
    _assistant_name = property(lambda self: self._assistant_name_v,
                               lambda self, v: self._set("_assistant_name_v", v, f"window.hub.setName({v!r})"))
    hands_seen = property(lambda self: self._hands_seen, lambda self, v: self._set(
        "_hands_seen", int(v), f"window.hub.setHands({int(v)}, {self._hand_pose!r})"))
    hand_pose = property(lambda self: self._hand_pose, lambda self, v: self._set(
        "_hand_pose", v or "", f"window.hub.setHands({self._hands_seen}, {(v or '')!r})"))

    def set_audio_level(self, level: float) -> None:
        """Thread-safe entry point for the audio threads. Stores the louder of
        the pending and new level, so a quiet chunk right after a loud one
        does not make it stutter; _step() decays it back down."""
        try:
            lv = max(0.0, min(1.0, float(level)))
        except (TypeError, ValueError):
            return
        if lv > self._live_amp:
            self._live_amp = lv

    def _step(self) -> None:
        self._live_amp *= 0.80
        self._amp_disp += (self._live_amp - self._amp_disp) * 0.35
        talking = bool(self.words.text)
        if talking:
            self.words.step()
            self.update()
        d = self.dial
        d.state, d.muted, d.level = self._state, self._muted, self._amp_disp
        turning = d.step(self.window().isActiveWindow() or self._amp_disp > .01)
        if self._web_ready:                     # the page draws itself; this only passes the voice on
            self._web_tick()
            want = 25 if talking else 33 if turning else 100
            if self._tmr.interval() != want:
                self._tmr.setInterval(want)
            return
        alive = presence.moving(self._state, self._muted, self._amp_disp)
        want = 33 if alive or talking or turning else 250
        if self._tmr.interval() != want:
            self._tmr.setInterval(want)
        self.update()

    @staticmethod
    def greeting() -> str:
        h = time.localtime().tm_hour
        return "Good morning" if 4 <= h < 12 else "Good afternoon" if h < 18 and h >= 12 else "Good evening"

    def paintEvent(self, _):
        p = QPainter(self)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), qcol(C.BG))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cy, r = self._spot()
        if not self._web_ready:
            presence.paint(p, W / 2, cy, r, theme.glow(), self._state, self._amp_disp,
                           time.monotonic() - self._t0, self._muted, theme.mode() == "dark")
        y = min(cy + r * 1.46 + 10, H - self._ideas.height() - 28 - 80)
        user = str(_read_full_config().get("user_name") or "").strip()
        p.setPen(qcol(C.WHITE)); p.setFont(_F(17, QFont.Weight.Bold))
        p.drawText(QRectF(16, y, W - 32, 34), Qt.AlignmentFlag.AlignCenter, self.greeting() + (f", {user}" if user else ""))
        if self.words.text:
            wide = min(W - 48.0, 620.0)
            self.words.paint(p, QRectF((W - wide) / 2, y + 36, wide, 44), _F(11),
                             qcol(C.TEXT if self.words.who == "ai" else C.TEXT_MED), 2)
            p.end()
            return
        said = {"LISTENING": "Listening. Say something, or type below.", "SPEAKING": "Speaking", "THINKING": "Thinking",
                "SLEEPING": "Standing by. Say my name to begin.", "INITIALISING": "Getting ready"}
        text = "Microphone is off" if self._muted else said.get(self._state, presence.word(self._state))
        if self._hands_seen:
            text = f"Hand gestures: {(self._hand_pose or 'ready').replace('_', ' ')}"
        p.setPen(qcol(C.TEXT_DIM)); p.setFont(_F(10))
        p.drawText(QRectF(16, y + 34, W - 32, 22), Qt.AlignmentFlag.AlignCenter, text)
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
        self.setStyleSheet(f"QTextEdit {{ background: transparent; color: {C.TEXT}; border: none; padding: 0;"
                           f" selection-background-color: {C.FILL}; selection-color: {C.ON_FILL}; }}")
        self.document().setDocumentMargin(0)
        self._palette_used = current_palette()
        self._queue: list[dict] = []
        self._live: dict[str, dict] = {}              # who is being written down while they speak
        self._kept: deque[str] = deque(maxlen=self.MAX_BLOCKS)
        self._entry   = {"tag": "sys", "text": "", "open": False}
        self._typing  = False
        self._pos     = 0
        self._tag     = "sys"
        self._reading = False         # scrolled up: do not pull the page away
        self._ai_name_lc = "jarvis"   # updated when assistant name changes
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._sig.connect(self._enqueue)

    def append_log(self, text: str):
        self._sig.emit(text)

    def lines(self) -> list[str]:
        """Everything still in view, one entry a line, for the Logs page."""
        return list(self._kept)

    def _split(self, raw: str) -> tuple[str, str]:
        """(who, what they said)"""
        tl = raw.lower()
        for tag, prefixes in (("you", ("you:",)), ("ai", (f"{self._ai_name_lc}:", "jarvis:")), ("file", ("file:",)),
                              ("step", ("step:",)), ("sys", ("sys:",)), ("err", ("err:", "error:"))):
            for p in prefixes:
                if tl.startswith(p):
                    return tag, raw[len(p):].strip()
        return ("err" if "err" in tl else "sys"), raw.strip()

    def _enqueue(self, text: str):
        self._kept.append(f"{time.strftime('%H:%M:%S')}  {text}")
        tag, body = self._split(text)
        live = self._live.pop(tag, None)
        if live is not None:                         # it has been on screen since the first word: only finish it
            said, whole = " ".join(live["whole"].split()), " ".join(body.split())
            live["entry"]["open"] = False
            if whole.startswith(said):
                live["entry"]["text"] += whole[len(said):]
                self._go()
                return
        self._queue.append({"tag": tag, "text": body, "open": False})
        self._go()

    def stream(self, who: str, so_far: str) -> None:
        """What `who` ("you" or "ai") has said so far in this turn, as it is said. The finished
        line, when append_log() brings it, completes the same entry. "" ends an unfinished one."""
        live = self._live.get(who)
        if not so_far:
            if live is not None:
                self._live.pop(who)["entry"]["open"] = False
                self._go()
            return
        if live is None or live["entry"].get("done"):      # something else was written since: carry on below it
            entry = {"tag": who, "text": so_far[len(live["whole"]) if live else 0:].strip(), "open": True}
            self._queue.append(entry)
            self._live[who] = {"entry": entry, "whole": so_far}
        else:
            live["entry"]["text"] += so_far[len(live["whole"]):]
            live["whole"] = so_far
        self._go()

    def _go(self) -> None:
        if not self._typing:
            self._next()
        elif not self._tmr.isActive():
            self._tmr.start(14)

    _CHIPS = {"you": "You", "ai": None, "file": "File", "err": "Problem", "sys": "System", "step": "Working"}

    def _next(self):
        if not self._queue:
            self._typing = False
            return
        self._typing = True
        self._entry = self._queue.pop(0)
        self._tag = self._entry["tag"]
        self._pos = 0

        # Each entry is its own block: a coloured chip naming the speaker,
        # then the words. The chip is inserted whole; only the words type.
        from PyQt6.QtGui import QTextBlockFormat, QTextCharFormat, QTextCursor
        # A detached cursor: moving the widget's own cursor while the block
        # limit trims the top is what spewed "setPosition out of range".
        cur = QTextCursor(self.document())
        cur.movePosition(cur.MoveOperation.End)
        bf = QTextBlockFormat()
        bf.setTopMargin(10)
        bf.setLineHeight(128, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        if self.document().isEmpty():
            bf.setTopMargin(0)
            cur.setBlockFormat(bf)
        elif not cur.atBlockStart():
            cur.insertBlock(bf)
        else:
            cur.setBlockFormat(bf)
        # Who, in a small coloured line of its own; then the words.
        chip = QTextCharFormat()
        chip.setForeground(QBrush(self._colour()))
        chip.setFontWeight(QFont.Weight.DemiBold)
        chip.setFontPointSize(8.5)
        plain = QTextCharFormat()
        plain.setForeground(QBrush(qcol(C.TEXT if self._tag in ("ai", "you", "err") else C.TEXT_MED)))
        plain.setFontWeight(QFont.Weight.Normal)
        plain.setFontPointSize(self.font().pointSizeF())
        name = self._CHIPS.get(self._tag) or self._ai_name_lc.title()
        when = QTextCharFormat(chip)
        when.setForeground(QBrush(qcol(C.TEXT_DIM)))
        when.setFontWeight(QFont.Weight.Normal)
        cur.insertText(name, chip)
        cur.insertText(f"   {time.strftime('%H:%M')}\u2028", when)
        self._body_fmt = plain
        self._stick_bottom()
        self._tmr.start(14)

    def _colour(self):
        return {
            "you":  qcol(C.WHITE),
            "ai":   qcol(C.PRI),
            "err":  qcol(C.RED),
            "file": qcol(C.GREEN),
            "step": qcol(C.TEXT_MED),
            "sys":  qcol(C.TEXT_DIM),
        }.get(self._tag, qcol(C.TEXT))

    def _step(self):
        text = self._entry["text"]
        behind = len(text) - self._pos
        if behind > 0:
            # Speech types, faster the further behind it is, so a paragraph never
            # takes longer to appear than to say; system noise appears almost whole.
            from PyQt6.QtGui import QTextCursor
            n = max(1, behind // 22) if self._tag in ("you", "ai") else max(12, behind // 6)
            cur = QTextCursor(self.document())
            cur.movePosition(cur.MoveOperation.End)
            cur.insertText(text[self._pos:self._pos + n], self._body_fmt)
            self._stick_bottom()
            self._pos += n
            return
        self._tmr.stop()
        if self._entry["open"] and not self._queue:
            return                                    # still talking: stream() starts it again
        self._entry["done"] = True
        QTimer.singleShot(20, self._next)

    def theme_changed(self) -> None:
        """Text already written keeps its colours in the document: map them over."""
        from PyQt6.QtGui import QTextCharFormat, QTextCursor
        now = current_palette()
        before, self._palette_used = getattr(self, "_palette_used", now), now
        table = {before[k].lower(): now[k] for k in before if before[k] != now.get(k)}
        if not table:
            return
        cur = QTextCursor(self.document())
        block = self.document().begin()
        while block.isValid():
            spans = [f.fragment() for f in block]
            for f in spans:
                c = table.get(f.charFormat().foreground().color().name())
                if c:
                    cur.setPosition(f.position())
                    cur.setPosition(f.position() + f.length(), QTextCursor.MoveMode.KeepAnchor)
                    fmt = QTextCharFormat(); fmt.setForeground(QBrush(QColor(c)))
                    cur.mergeCharFormat(fmt)
            block = block.next()

    def _stick_bottom(self) -> None:
        """Follow the newest words, unless the user has scrolled up to read."""
        sb = self.verticalScrollBar()
        if not self._reading:
            sb.setValue(sb.maximum())

    def wheelEvent(self, e):
        super().wheelEvent(e)
        sb = self.verticalScrollBar()
        self._reading = sb.value() < sb.maximum() - 30

_FILE_ICONS = {
    "image": "image", "video": "film", "audio": "music", "pdf": "file-text", "word": "file-text",
    "excel": "file-spreadsheet", "code": "file-code", "archive": "archive", "pptx": "presentation",
    "text": "file-text", "data": "braces", "unknown": "file",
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
    """The System page: one card per vital, with its last 45 seconds.

    Fed by the same _SysMetrics instance the rest of the UI uses.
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

    def showEvent(self, e):
        super().showEvent(e)
        self._step()                            # readings from the first picture on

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

    # (key, label, what full means, formatter)
    _CARDS = (
        ("cpu", "Processor", 100, lambda v: (f"{v:.0f}", "%")),
        ("mem", "Memory", 100, lambda v: (f"{v:.0f}", "%")),
        ("gpu", "Graphics", 100, lambda v: (f"{v:.0f}", "%") if v >= 0 else ("", "")),
        ("net", "Network", 10, lambda v: (f"{v*1024:.0f}", "KB/s") if v < 1 else (f"{v:.1f}", "MB/s")),
        ("tmp", "Temperature", 100, lambda v: (f"{v:.0f}", "°C") if v >= 0 else ("", "")),
        ("proc", "Processes", 900, lambda v: (f"{v:.0f}", "")),
    )

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), qcol(C.BG))
        p.setFont(_F(14, QFont.Weight.Bold)); p.setPen(qcol(C.WHITE))
        p.drawText(QRectF(22, 16, W - 44, 26), Qt.AlignmentFlag.AlignVCenter, "System")
        p.setFont(_F(8.5)); p.setPen(qcol(C.TEXT_DIM))
        p.drawText(QRectF(22, 16, W - 44, 26), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   platform.node().split(".")[0])
        vals = getattr(self, "_vals", None)
        if not vals:
            p.setFont(_F(9.5))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Reading the sensors")
            p.end(); return
        cols = 3 if W > 640 else 2
        rows = (len(self._CARDS) + cols - 1) // cols
        gap, top = 12, 56
        cw = (W - 44 - gap * (cols - 1)) / cols
        ch = min(168.0, (H - top - 20 - gap * (rows - 1)) / rows)
        for i, (key, label, vmax, fmt) in enumerate(self._CARDS):
            x = 22 + (i % cols) * (cw + gap); y = top + (i // cols) * (ch + gap)
            v = vals.get(key, 0.0)
            col = C.RED if key in ("cpu", "mem", "gpu", "tmp") and v > 92 else C.PRI
            hub_frame.plate(p, QRectF(x, y, cw, ch))
            p.setFont(_F(8.5)); p.setPen(qcol(C.TEXT_MED))
            p.drawText(QRectF(x + 16, y + 12, cw - 32, 18), Qt.AlignmentFlag.AlignVCenter, label)
            num, unit = fmt(v)
            if not num:
                p.setFont(_F(9)); p.setPen(qcol(C.TEXT_DIM))
                p.drawText(QRectF(x + 16, y + 34, cw - 32, 20), Qt.AlignmentFlag.AlignVCenter, "Not available")
                continue
            p.setFont(_F(21, QFont.Weight.Light, display=True)); p.setPen(qcol(C.WHITE))
            nw = p.fontMetrics().horizontalAdvance(num)
            p.drawText(QRectF(x + 16, y + 30, cw - 32, 32), Qt.AlignmentFlag.AlignVCenter, num)
            p.setFont(_F(9)); p.setPen(qcol(C.TEXT_DIM))
            p.drawText(QRectF(x + 20 + nw, y + 36, 60, 24), Qt.AlignmentFlag.AlignVCenter, unit)
            hist = self._hist.get(key, [])
            sp = QRectF(x + 16, y + 70, cw - 32, ch - 86)
            if sp.height() > 12:                    # a scale to read the line against: four levels, and a tick every five seconds
                p.setPen(QPen(qcol(C.BORDER), 1))
                p.drawLines([QLineF(sp.left(), round(sp.top() + sp.height() * j / 4) + .5, sp.right(), round(sp.top() + sp.height() * j / 4) + .5) for j in range(5)])
                p.setPen(QPen(qcol(C.BORDER_B), 1))
                p.drawLines([QLineF(sp.left() + sp.width() * j / 9, sp.bottom(), sp.left() + sp.width() * j / 9, sp.bottom() + 4) for j in range(10)])
            if len(hist) > 1 and sp.height() > 12:
                top_v = max(max(hist), vmax * 0.25, 1e-6)
                path = QPainterPath()
                for j, hv in enumerate(hist):
                    pt = QPointF(sp.left() + sp.width() * j / (len(hist) - 1), sp.bottom() - sp.height() * min(1.0, hv / top_v))
                    path.moveTo(pt) if j == 0 else path.lineTo(pt)
                fill = QPainterPath(path); fill.lineTo(sp.bottomRight()); fill.lineTo(sp.bottomLeft()); fill.closeSubpath()
                p.fillPath(fill, qcol(col, 28))
                p.setPen(QPen(qcol(col), 1.6, cap=Qt.PenCapStyle.RoundCap, join=Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(qcol(C.WHITE)); p.drawRect(QRectF(path.currentPosition().x() - 2, path.currentPosition().y() - 2, 4, 4))
        p.end()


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
        self.setFixedHeight(44)
        self._current_file: str | None = None
        self._hovering  = False
        self._drag_over = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._canvas = _DropCanvas(self)
        layout.addWidget(self._canvas)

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

    browse, take_file = _browse, _set_file             # the Files page hands files over here too


class _DropCanvas(QWidget):
    def __init__(self, zone: FileDropZone):
        super().__init__(zone)
        self._z = zone

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        z, W, H = self._z, self.width(), self.height()
        rect = QRectF(0.5, 0.5, W - 1, H - 1)
        hot = z._drag_over or z._hovering
        p.setBrush(qcol(C.PRI_GHO if z._drag_over else C.HOVER if z._hovering else C.PANEL2))
        p.setPen(QPen(qcol(C.PRI if z._drag_over else C.BORDER_B), 1,
                      Qt.PenStyle.SolidLine if z._current_file else Qt.PenStyle.DashLine))
        p.drawRoundedRect(rect, 2, 2)
        if z._current_file:
            path = Path(z._current_file)
            theme.paint_icon(p, QRectF(13, H / 2 - 10, 20, 20), _FILE_ICONS.get(_file_category(path), "file"), C.PRI)
            tx, tw = 42, W - 42 - 36
            p.setFont(_F(9, QFont.Weight.Medium)); p.setPen(qcol(C.WHITE))
            p.drawText(QRectF(tx, H / 2 - 18, tw, 18), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(path.name, Qt.TextElideMode.ElideMiddle, int(tw)))
            try:
                size = _fmt_size(path.stat().st_size)
            except OSError:
                size = "no longer there"
            p.setFont(_F(8)); p.setPen(qcol(C.TEXT_DIM))
            p.drawText(QRectF(tx, H / 2, tw, 18), Qt.AlignmentFlag.AlignVCenter,
                       f"{path.suffix.upper().lstrip('.') or 'File'}, {size}")
            theme.paint_icon(p, QRectF(W - 28, H / 2 - 7, 14, 14), "x", C.TEXT_MED)
        else:
            theme.paint_icon(p, QRectF(14, H / 2 - 8, 16, 16), "paperclip", C.PRI if hot else C.TEXT_DIM)
            p.setFont(_F(9)); p.setPen(qcol(C.TEXT if hot else C.TEXT_MED))
            p.drawText(QRectF(40, 0, W - 48, H), Qt.AlignmentFlag.AlignVCenter,
                       "Release to add" if z._drag_over else "Drop a file, or click to choose")
        p.end()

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
        from hub_cards import dialog_qss, icon_button, label
        self.setStyleSheet(dialog_qss("_CameraPreview"))
        self.setFixedWidth(self._W)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 8, 10)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.addWidget(label("What I saw", 9, C.WHITE, display=True))
        hdr.addStretch()
        close_btn = icon_button("x", "Close", 22)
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
            max_w = self._W - 20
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
    """First start: the one thing Jarvis cannot do without, a Gemini API key."""
    done = pyqtSignal(str, str)
    _OW, _OH = 460, 330

    def __init__(self, parent=None):
        super().__init__(parent)
        from hub_cards import button, dialog_head, dialog_qss, label, line_edit
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(dialog_qss("SetupOverlay"))
        self._sel_os = {"darwin": "mac", "windows": "windows"}.get(_OS.lower(), "linux")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 26)
        lay.setSpacing(8)
        dialog_head(lay, "Set up Jarvis", "key-round")
        lay.addWidget(label("Jarvis thinks and speaks through Google's Gemini. Paste your API key to connect it. "
                            "It is stored on this computer only.", 9.5, C.TEXT_MED, wrap=True))
        lay.addSpacing(10)
        lay.addWidget(label("Gemini API key", 9, C.TEXT))
        self._key_input = line_edit("AIza...")
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.returnPressed.connect(self._submit)
        lay.addWidget(self._key_input)
        self._error = label("", 8.5, C.RED)
        lay.addWidget(self._error)
        lay.addStretch()
        row = QHBoxLayout(); row.setSpacing(8)
        get = button("Get a free key", icon="external-link", h=36)
        get.clicked.connect(lambda: __import__("webbrowser").open("https://aistudio.google.com/apikey"))
        row.addWidget(get)
        go = button("Connect", "solid", h=36)
        go.clicked.connect(self._submit)
        row.addWidget(go, 1)
        lay.addLayout(row)

    def _submit(self):
        key = self._key_input.text().strip()
        if not key:
            self._error.setText("Paste a key first.")
            self._key_input.setFocus()
            return
        self.done.emit(key, self._sel_os)


class AccentPicker(QWidget):
    """A row of colours, and a button for any other."""
    picked = pyqtSignal(str)
    CHOICES = (("#3b7cf5", "Follows the voice"), ("#6366f1", "Indigo"), ("#8b5cf6", "Violet"), ("#db4f8f", "Pink"), ("#e05252", "Red"),
               ("#dd7a2c", "Orange"), ("#2f9e6e", "Green"), ("#1593a5", "Teal"), ("#64748b", "Slate"))
    _D, _GAP = 24, 9

    def __init__(self, colour: str, parent=None):
        super().__init__(parent)
        self._colour, self._hover = colour.lower(), -1
        self.setFixedHeight(32)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Accent colour")

    def set_colour(self, colour: str) -> None:
        self._colour = colour.lower()
        self.update()

    def _rects(self):
        return [QRectF(3 + i * (self._D + self._GAP), 4, self._D, self._D) for i in range(len(self.CHOICES) + 1)]

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        known = [c for c, _n in self.CHOICES]
        for i, r in enumerate(self._rects()):
            own = i == len(known)
            mine = self._colour == known[i] if not own else self._colour not in known
            if mine or i == self._hover:
                p.setPen(QPen(qcol(C.TEXT if mine else C.BORDER_B), 1.5)); p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(r.adjusted(-2.5, -2.5, 2.5, 2.5))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.own_accent() if i == 0 else known[i]) if not own else QColor(self._colour) if mine else qcol(C.HOVER))
            p.drawEllipse(r.adjusted(1, 1, -1, -1))
            if own and not mine:
                theme.paint_icon(p, r.adjusted(5, 5, -5, -5), "palette", C.TEXT_MED)
        p.end()

    def mouseMoveEvent(self, e):
        i = next((i for i, r in enumerate(self._rects()) if r.contains(e.position())), -1)
        if i != self._hover:
            self._hover = i
            self.setToolTip([n for _c, n in self.CHOICES][i] if 0 <= i < len(self.CHOICES) else "Another colour" if i > 0 else "")
            self.update()

    def leaveEvent(self, _):
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = next((i for i, r in enumerate(self._rects()) if r.contains(e.position())), -1)
        if i < 0:
            return
        if i < len(self.CHOICES):
            colour = self.CHOICES[i][0]
        else:
            from PyQt6.QtWidgets import QColorDialog
            got = QColorDialog.getColor(QColor(self._colour), self, "Accent colour")
            if not got.isValid():
                return
            colour = got.name()
        self.set_colour(colour)
        self.picked.emit(colour)


class VoiceRow(QWidget):
    """One voice: its name, what it is like, and a button to hear it."""
    picked = pyqtSignal(str)

    def __init__(self, persona, parent=None):
        super().__init__(parent)
        from core import voices
        from hub_cards import icon_button, label
        self.id = persona.id
        self.setObjectName("VoiceRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(54)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{persona.title} voice")
        h = QHBoxLayout(self); h.setContentsMargins(14, 0, 8, 0); h.setSpacing(12)
        words = QVBoxLayout(); words.setSpacing(1)
        words.addStretch()
        words.addWidget(label(persona.title, 10, "WHITE", display=True))
        words.addWidget(label(persona.about, 8.5, "TEXT_MED"))
        words.addStretch()
        h.addLayout(words, 1)
        play = icon_button("play", f"Hear {persona.title}")
        play.clicked.connect(lambda: voices.play_sample(persona))
        h.addWidget(play)

    def set_on(self, on: bool) -> None:
        self.setStyleSheet(f"#VoiceRow {{ background: {C.PRI_GHO if on else C.PANEL}; border: 1px solid "
                           f"{C.PRI if on else C.BORDER_A}; border-radius: 2px; }}"
                           f"#VoiceRow:hover, #VoiceRow:focus {{ border-color: {C.PRI if on else C.BORDER_B}; }}")

    def mouseReleaseEvent(self, e):
        self.picked.emit(self.id)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.picked.emit(self.id)
        else:
            super().keyPressEvent(e)


class CustomizeOverlay(QWidget):
    """Settings: name, look and voice on one tab, keys and switches on the other."""

    saved = pyqtSignal(str, str, str, str)   # assistant_name, user_name, ui_color, voice
    _OW, _OH = 520, 720

    def __init__(self, assistant_name="JARVIS", user_name="",
                 ui_color=DEFAULT_UI_COLOR, voice="", parent=None):
        super().__init__(parent)
        from hub_cards import button, dialog_head, dialog_qss, label, line_edit, scroll_qss
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(dialog_qss("CustomizeOverlay"))
        # Two tabs: GENERAL (name, voice, colours) and CONTROLS (hotkeys and
        # switches, built on first open -- see hub_controls).
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 16, 18)
        outer.setSpacing(8)
        self.on_controls_change = None   # callable(key, value) -- MainWindow binds
        self.on_controls_record = None   # callable(bool) -- suspend hotkeys while recording
        self.on_preview = None           # callable(hex): try an accent colour
        self.on_theme = None             # callable("auto"|"light"|"dark"): applied and saved at once
        self._controls = None
        self._tab_stack = QStackedWidget()
        dialog_head(outer, "Settings", "settings", self._cancel)
        tabs = QHBoxLayout(); tabs.setSpacing(4)
        self._tab_btns: list[QPushButton] = []
        for _i, _name in enumerate(("General", "Controls and shortcuts")):
            _b = button(_name, "quiet", h=30)
            _b.setCheckable(True)
            _b.clicked.connect(lambda _=False, i=_i: self._show_tab(i))
            tabs.addWidget(_b); self._tab_btns.append(_b)
        tabs.addStretch()
        outer.addLayout(tabs)

        _general = QWidget()
        _general.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(_general)
        lay.setContentsMargins(0, 6, 10, 6)
        lay.setSpacing(7)
        _scroll = QScrollArea()
        _scroll.setWidgetResizable(True)
        _scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        _scroll.setStyleSheet(scroll_qss())
        _scroll.setWidget(_general)
        self._tab_stack.addWidget(_scroll)
        outer.addWidget(self._tab_stack, 1)

        def _section(text):
            if lay.count():
                lay.addSpacing(14)
            lay.addWidget(label(text, 10, C.WHITE, display=True))

        def _caption(text):
            lay.addWidget(label(text, 8.5, C.TEXT_MED, wrap=True))

        _section("Names")
        names = QHBoxLayout(); names.setSpacing(10)
        for attr, text, value, hint in (("_name_input", "Assistant", assistant_name, "Jarvis"),
                                        ("_user_input", "You", user_name, "How to address you")):
            col = QVBoxLayout(); col.setSpacing(5)
            col.addWidget(label(text, 8.5, C.TEXT_MED))
            e = line_edit(hint); e.setText(value)
            setattr(self, attr, e)
            col.addWidget(e); names.addLayout(col, 1)
        lay.addLayout(names)

        _section("Appearance")
        self._theme_btns: dict[str, QPushButton] = {}
        row = QHBoxLayout(); row.setSpacing(6)
        for key, text, icon in (("auto", "System", "sun-moon"), ("light", "Light", "sun"), ("dark", "Dark", "moon")):
            b = button(text, icon=icon, h=34)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self._pick_theme(k))
            row.addWidget(b, 1); self._theme_btns[key] = b
        lay.addLayout(row)
        lay.addSpacing(4)
        _caption("Accent colour")
        self._initial_color = theme.accent()
        self._sel_color = self._initial_color
        self._accents = AccentPicker(self._sel_color)
        self._accents.picked.connect(self._set_color)
        lay.addWidget(self._accents)
        _caption("Reactor")
        self._orb_btns: dict[str, QPushButton] = {}
        row = QHBoxLayout(); row.setSpacing(6)
        for key, text, tip in (("reactor", "3D", "The reactor in full, moving in real time"),
                               ("minimal", "Light", "A painted reactor. Easier on the battery")):
            b = button(text, h=34); b.setCheckable(True); b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self._pick_orb(k))
            row.addWidget(b, 1); self._orb_btns[key] = b
        lay.addLayout(row)
        self._orb0 = self._orb = "reactor" if reactor_view.wanted() else "minimal"
        self._build_parts(lay, button)

        from core import voices
        self._sel_voice = voices.find(voice).id
        _section("Voice")
        self._voice_rows: dict[str, VoiceRow] = {}
        for p in voices.ALL.values():
            r = VoiceRow(p)
            r.picked.connect(self._on_voice_pick)
            self._voice_rows[p.id] = r
            lay.addWidget(r)
        self._refresh_voice_btns()
        lay.addSpacing(4)
        from core import crew
        from hub_cards import Switch
        jobs = QHBoxLayout(); jobs.setSpacing(12)
        words = QVBoxLayout(); words.setSpacing(1)
        words.addWidget(label("A job for each voice", 9, C.TEXT))
        words.addWidget(label("EDITH speaks up about your PC, ULTRON when agents or exact control are at work. "
                              "The voice you chose does the rest.", 8.5, C.TEXT_MED, wrap=True))
        jobs.addLayout(words, 1)
        self._jobs = Switch(crew.CREW.on, "A job for each voice")
        jobs.addWidget(self._jobs, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(jobs)
        lay.addSpacing(6)
        self._build_speed(lay, label)
        lay.addStretch()

        btn_row = QHBoxLayout(); btn_row.setSpacing(8); btn_row.setContentsMargins(0, 6, 8, 0)
        btn_row.addStretch()
        cancel_btn = button("Cancel", h=34)
        cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(cancel_btn)
        save_btn = button("Save changes", "solid", h=34)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)
        self._btn_row = QWidget()
        self._btn_row.setStyleSheet("background: transparent;")
        self._btn_row.setLayout(btn_row)
        outer.addWidget(self._btn_row)
        self._paint_choices()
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
            b.setChecked(j == i)

    # ── appearance ──────────────────────────────────────────────────────────
    def _paint_choices(self) -> None:
        for k, b in self._theme_btns.items():
            b.setChecked(k == theme.setting())
        for k, b in self._orb_btns.items():
            b.setChecked(k == self._orb)
        self._parts_box.setVisible(self._orb == "reactor")

    def _pick_theme(self, key: str) -> None:
        if self.on_theme:
            self.on_theme(key)
        self._paint_choices()

    def _pick_orb(self, key: str) -> None:
        self._orb = key
        self._paint_choices()

    def _set_color(self, hx: str, preview: bool = True):
        self._sel_color = hx.strip().lower()
        self._accents.set_colour(self._sel_color)
        if preview and self.on_preview:
            self.on_preview(self._sel_color)

    # ── voice ───────────────────────────────────────────────────────────────
    def _on_voice_pick(self, name: str):
        self._sel_voice = name
        self._refresh_voice_btns()

    def _refresh_voice_btns(self):
        for name, r in self._voice_rows.items():
            r.set_on(name == self._sel_voice)

    # ── the reactor's parts: copper, brass, steel, drum ────────────────────
    def _build_parts(self, lay, button) -> None:
        from memory.config_manager import REACTOR_DEFAULTS, REACTOR_PARTS, get_reactor_colors
        self._parts_initial = get_reactor_colors()
        self._parts = dict(self._parts_initial)
        self._parts_box = QWidget()
        self._parts_box.setStyleSheet("background: transparent;")
        prow = QHBoxLayout(self._parts_box); prow.setSpacing(6); prow.setContentsMargins(0, 0, 0, 0)
        self._part_btns: dict[str, QPushButton] = {}
        for part in REACTOR_PARTS:
            b = QPushButton(part.capitalize())
            b.setFixedHeight(28); b.setFont(_F(8.5))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c, k=part: self._pick_part(k))
            prow.addWidget(b, 1)
            self._part_btns[part] = b
        reset = button("Reset", "quiet", h=28)
        reset.clicked.connect(lambda: self._set_parts(dict(REACTOR_DEFAULTS)))
        prow.addWidget(reset)
        lay.addWidget(self._parts_box)
        self._paint_part_btns()

    def _paint_part_btns(self) -> None:
        for part, b in self._part_btns.items():
            hexc = self._parts.get(part, "#888888")
            text = "#ffffff" if theme.contrast(hexc, "#ffffff") >= 4.5 else "#000000"
            b.setStyleSheet(f"QPushButton {{ background: {hexc}; color: {text}; border: 1px solid {C.BORDER_B};"
                            f" border-radius: 2px; padding: 0 10px; }} QPushButton:hover {{ border-color: {C.PRI}; }}")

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

    def _build_speed(self, lay, label) -> None:
        """How fast he talks. It changes the sound on its way to the speaker, so it is live as it moves."""
        from PyQt6.QtWidgets import QSlider
        from core import voice_style as vs
        self._style0 = vs.get()
        top = QHBoxLayout()
        top.addWidget(label("Speaking speed", 9, C.TEXT))
        top.addStretch()
        val = label("", 9, C.TEXT_MED)
        top.addWidget(val)
        lay.addLayout(top)
        sl = self._speed = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(75, 140)
        sl.setFixedHeight(20)
        sl.setStyleSheet(_slider_qss())
        sl.setAccessibleName("Speaking speed")
        sl.setValue(round(self._style0["speed"] * 100))
        val.setText(f"{sl.value() / 100:.2f}x")
        sl.valueChanged.connect(lambda v: (val.setText(f"{v / 100:.2f}x"), vs.set_live(speed=v / 100)))
        lay.addWidget(sl)

    def _cancel(self):
        from core import voice_style as vs
        vs.set_live(**self._style0)                  # undo the live preview
        if self.on_preview and self._sel_color != self._initial_color:
            self.on_preview(self._initial_color)
        if self._parts != self._parts_initial:
            self._set_parts(self._parts_initial)
        self.hide()

    def _save(self):
        from core import voice_style as vs
        self._style0 = vs.save({"speed": self._speed.value() / 100})
        name = self._name_input.text().strip() or "JARVIS"
        user = self._user_input.text().strip()
        from core import crew
        if self._jobs.isChecked() != crew.CREW.on:
            crew.CREW.on = self._jobs.isChecked()
            _write_config_key("voice_jobs", crew.CREW.on)
        if self._parts != self._parts_initial:
            from memory.config_manager import save_reactor_colors
            save_reactor_colors(self._parts)
            self._parts_initial = dict(self._parts)
        if self._orb != self._orb0:
            _write_config_key("orb_style", self._orb)
            self._orb0 = self._orb
            win = self.window()
            if hasattr(win, "_log"):
                win._log.append_log("SYS: The new reactor style appears the next time Jarvis starts.")
        self.saved.emit(name, user, self._sel_color or DEFAULT_UI_COLOR, self._sel_voice)
        self.hide()


def _slider_qss() -> str:
    return (f"QSlider::groove:horizontal {{ height: 4px; background: {C.BAR_BG}; border-radius: 2px; }}"
            f"QSlider::sub-page:horizontal {{ background: {C.PRI}; border-radius: 2px; }}"
            f"QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -6px 0; border-radius: 2px;"
            f" background: {C.PANEL}; border: 2px solid {C.PRI}; }}"
            f"QSlider::handle:horizontal:hover {{ background: {C.PRI_GHO}; }}")


class PluginManagerOverlay(QWidget):
    """Floating overlay — lists discovered plugins with per-plugin ON/OFF toggles."""

    _OW = 420

    def __init__(self, plugins: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        from hub_cards import dialog_head, dialog_qss, scroll_qss
        self.setStyleSheet(dialog_qss("PluginManagerOverlay"))
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        dialog_head(lay, "Plugins", "puzzle", self.hide)
        if not plugins:
            lay.addWidget(_note("No plugins are installed. Put one in the plugins folder and start Jarvis again."))
        else:
            box = QWidget(); box.setStyleSheet("background: transparent;")
            rows = QVBoxLayout(box); rows.setContentsMargins(0, 0, 8, 0); rows.setSpacing(2)
            for p in plugins:
                rows.addLayout(self._build_row(p))
            rows.addStretch()
            sc = QScrollArea(); sc.setWidgetResizable(True); sc.setStyleSheet(scroll_qss()); sc.setWidget(box)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            room = (parent.height() - 130) if parent is not None else 460
            sc.setFixedHeight(max(120, min(room, 38 * len(plugins) + 6)))
            lay.addWidget(sc)
        self.adjustSize()

    def _build_row(self, p: dict) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(6)

        from hub_cards import button, label
        name = p["name"].replace("_", " ").capitalize()
        lbl = label(name if p["valid"] else f"{name} ({p['file']})", 9.5, C.TEXT if p["valid"] else C.TEXT_DIM)
        lbl.setToolTip(p["description"] if p["valid"] else p["error"])
        row.addWidget(lbl, stretch=1)
        btn = button("", h=28)
        btn.setFixedWidth(84)
        if not p["valid"]:
            btn.setText("Broken")
            btn.setEnabled(False)
        else:
            btn.setCheckable(True)
            self._style_toggle(btn, p["enabled"])
            btn.clicked.connect(lambda _, name=p["name"], b=btn: self._toggle(name, b))
        row.addWidget(btn)
        return row

    def _style_toggle(self, btn: QPushButton, enabled: bool):
        btn.setText("On" if enabled else "Off")
        btn.setChecked(enabled)

    def _toggle(self, name: str, btn: QPushButton):
        from memory.config_manager import get_plugin_enabled, save_plugin_enabled
        new_val = not get_plugin_enabled(name)
        save_plugin_enabled(name, new_val)
        self._style_toggle(btn, new_val)
        from core import plugin_host
        if plugin_host.HOST is not None:          # pages, displays and services follow at once
            plugin_host.HOST.set_enabled(name, new_val)


def _note(text: str) -> QLabel:
    from hub_cards import label
    return label(text, 9, C.TEXT_DIM, wrap=True)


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
        from hub_cards import button, dialog_head, dialog_qss, label
        self.setStyleSheet(dialog_qss("ConfirmBanner"))
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 20)
        lay.setSpacing(8)
        dialog_head(lay, "Are you sure?", "triangle-alert")
        lay.addWidget(label(title, 10.5, C.WHITE, display=True, wrap=True))
        if detail:
            lay.addWidget(label(detail, 9, C.TEXT_MED, wrap=True))
        lay.addSpacing(10)
        row = QHBoxLayout(); row.setSpacing(8)
        row.addStretch()
        no = button("Cancel", h=34)
        no.clicked.connect(lambda: self.answered.emit(False))
        row.addWidget(no)
        yes = button("Confirm", "danger", h=34)
        yes.clicked.connect(lambda: self.answered.emit(True))
        row.addWidget(yes)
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
        from hub_cards import button, dialog_head, dialog_qss, field_qss
        self.setStyleSheet(dialog_qss("AudioDeviceOverlay"))
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 20)
        lay.setSpacing(6)
        dialog_head(lay, "Audio", "headphones", self.hide)

        _combo_css = (
            field_qss("QComboBox") + "QComboBox::drop-down { border: none; width: 26px; }"
            f"QComboBox QAbstractItemView {{ background: {C.PANEL}; color: {C.TEXT}; outline: none; padding: 4px;"
            f" selection-background-color: {C.PRI_GHO}; selection-color: {C.PRI}; border: 1px solid {C.BORDER_B}; }}"
        )

        def _row(label: str, kind: str, current: str) -> QComboBox:
            cap = QLabel(label)
            cap.setFont(_F(9))
            cap.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
            lay.addWidget(cap)

            box = QComboBox()
            box.setFont(_F(9))
            box.setFixedHeight(34)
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

        self._in_box  = _row("Microphone",
                             "input", get_input_device())
        lay.addSpacing(4)
        self._out_box = _row("Speakers",
                             "output", get_output_device())

        lay.addSpacing(6)
        lay.addWidget(_note("Jarvis reconnects for a moment when you apply this. Your conversation is kept."))
        lay.addSpacing(8)
        row = QHBoxLayout(); row.setSpacing(8)
        row.addStretch()
        cancel = button("Cancel", h=34)
        cancel.clicked.connect(self.hide)
        row.addWidget(cancel)
        ok = button("Apply", "solid", h=34)
        ok.clicked.connect(self._apply)
        row.addWidget(ok)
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
        from hub_cards import dialog_qss
        self.setStyleSheet(dialog_qss("MemoryOverlay"))
        self.setFixedWidth(self._OW)

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(24, 18, 24, 20)
        self._lay.setSpacing(8)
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

        from hub_cards import button, icon_button
        head = QWidget(); hl = QVBoxLayout(head); hl.setContentsMargins(0, 0, 0, 0)
        from hub_cards import dialog_head
        dialog_head(hl, "Memory", "brain", self.hide)
        self._lay.addWidget(head)

        # Facts (what it knows about you) | Journal (what you did, by day)
        mode = getattr(self, "_mode", "facts")
        tabs = QHBoxLayout(); tabs.setSpacing(4); tabs.setContentsMargins(0, 0, 0, 0)
        for key, text in (("facts", "Facts"), ("journal", "Journal")):
            b = button(text, "quiet", h=30)
            b.setCheckable(True); b.setChecked(key == mode)
            b.clicked.connect(lambda _=False, k=key: (setattr(self, "_mode", k), QTimer.singleShot(0, self._rebuild)))
            tabs.addWidget(b)
        tabs.addStretch()
        holder_tabs = QWidget(); holder_tabs.setLayout(tabs)
        self._lay.addWidget(holder_tabs)
        if mode == "journal":
            self._build_journal()
            return

        rows = all_entries_for_ui()

        self._lay.addWidget(_note(f"{len(rows)} facts, newest first. They stay on this computer."))
        if not rows:
            self._lay.addWidget(_note("Nothing yet. Tell Jarvis something worth remembering."))
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(min(420, 40 * len(rows) + 10))
            from hub_cards import scroll_qss
            scroll.setStyleSheet(scroll_qss())
            inner = QWidget()
            ilay  = QVBoxLayout(inner)
            ilay.setContentsMargins(6, 6, 6, 6)
            ilay.setSpacing(3)

            for r in rows:
                line = QHBoxLayout(); line.setSpacing(6)
                txt = QLabel(f"<span style='color:{C.TEXT_DIM}'>{r['key'].replace('_', ' ').capitalize()}</span><br>{r['value']}")
                txt.setWordWrap(True)
                txt.setFont(_F(9))
                txt.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
                line.addWidget(txt, 1)

                meta = QLabel(r["updated"] or "")
                meta.setFont(_F(8))
                meta.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
                line.addWidget(meta)

                rm = icon_button("trash-2", "Forget this", 28)
                rm.clicked.connect(
                    lambda _=False, c=r["category"], k=r["key"]: self._forget(c, k))
                line.addWidget(rm)

                holder = QWidget()
                holder.setLayout(line)
                ilay.addWidget(holder)

            ilay.addStretch()
            scroll.setWidget(inner)
            self._lay.addWidget(scroll)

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
        self._lay.addWidget(_note(f"{len(days)} days. A short summary of each conversation, which Jarvis reads only when you ask "
                                  "about the past."))
        if not days:
            self._lay.addWidget(_note("Nothing yet. The first entry appears a few minutes after a conversation."))
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(420)
            from hub_cards import scroll_qss
            scroll.setStyleSheet(scroll_qss())
            inner = QWidget(); ilay = QVBoxLayout(inner)
            ilay.setContentsMargins(0, 4, 8, 4); ilay.setSpacing(16)
            for iso, day in days:
                try:
                    when = strf(datetime.strptime(iso, "%Y-%m-%d"), "%A %-d %B %Y")
                except ValueError:
                    when = iso
                eps = "".join(f"<br><span style='color:{C.TEXT_DIM}'>{e.get('time', '')}</span> "
                              f"<span style='color:{C.TEXT_MED}'>{html.escape(e.get('summary', ''))}</span>"
                              for e in day.get("episodes", [])[-6:])
                tags = ", ".join(day.get("topics", [])[:5])
                t = QLabel(f"<span style='color:{C.WHITE}; font-weight:600'>{when}</span>"
                           + (f" <span style='color:{C.TEXT_DIM}'>&nbsp;{html.escape(tags)}</span>" if tags else "")
                           + f"<br>{html.escape(day.get('summary', ''))}{eps}")
                t.setWordWrap(True)
                t.setTextFormat(Qt.TextFormat.RichText)
                t.setFont(_F(9))
                t.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
                ilay.addWidget(t)
            ilay.addStretch()
            scroll.setWidget(inner)
            self._lay.addWidget(scroll)
        self._settle(before)
        QTimer.singleShot(0, lambda g=before: self._settle(g))

    def _forget(self, category: str, key: str):
        from memory.memory_manager import forget
        forget(key, category)
        # Rebuild on the NEXT event-loop turn, not inside this click handler.
        # The rebuild destroys the very button that emitted this signal, and
        # Qt is entitled to touch the sender after a slot returns; tearing it
        # down mid-emission is how a widget ends up half-alive on screen.
        QTimer.singleShot(0, self._rebuild)


class RemoteKeyOverlay(QWidget):
    """Floating overlay — QR code for instant phone pairing + manual key fallback."""

    closed = pyqtSignal()

    _OW, _OH = 460, 560

    def __init__(self, url: str, key: str, auto_login_url: str = "",
                 manual_url: str = "", expiry_secs: int = 600, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        from hub_cards import button, dialog_head, dialog_qss, label
        self.setStyleSheet(dialog_qss("RemoteKeyOverlay"))
        self._expiry          = time.time() + expiry_secs
        self._on_new_key      = None
        self._auto_login_url  = auto_login_url
        self._manual_url      = manual_url or url

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 20)
        lay.setSpacing(8)
        dialog_head(lay, "Connect your phone", "smartphone", self._do_close)
        # Two ways in: this app's own page over the home network, and orders
        # by Telegram or Siri from anywhere (hub_remote).
        from hub_cards import Segments, scroll_qss
        ways = Segments([("near", "On this Wi-Fi"), ("far", "From anywhere")], "near")
        line = QHBoxLayout(); line.addWidget(ways); line.addStretch(); lay.addLayout(line)
        self._ways = QStackedWidget(); lay.addWidget(self._ways, 1)
        near = QWidget(); far = QScrollArea()
        far.setWidgetResizable(True); far.setStyleSheet(scroll_qss())
        far.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._ways.addWidget(near); self._ways.addWidget(far)

        def pick(way: str) -> None:
            if way == "far" and far.widget() is None:
                from hub_remote import RemoteOrders
                box = QWidget(); col = QVBoxLayout(box); col.setContentsMargins(0, 4, 8, 0)
                col.addWidget(RemoteOrders()); col.addStretch()
                far.setWidget(box)
            self._ways.setCurrentIndex(int(way == "far"))
        ways.picked.connect(pick)
        self.show_orders = lambda: (ways.set_value("far"), pick("far"))
        lay = QVBoxLayout(near)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(8)

        # ── QR code ───────────────────────────────────────────────────────────
        self._qr_label = QLabel()
        self._qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_label.setFixedSize(176, 176)
        self._qr_label.setStyleSheet(
            "background: white; border-radius: 2px; padding: 3px;"
        )
        qr_row = QHBoxLayout()
        qr_row.addStretch()
        qr_row.addWidget(self._qr_label)
        qr_row.addStretch()
        lay.addLayout(qr_row)

        self._update_qr(auto_login_url)

        scan = label(f"Scan this with your phone's camera, then approve it here with {OWNER_CHECK}.", 9, C.TEXT_MED, wrap=True)
        scan.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(scan)
        lay.addSpacing(4)
        lay.addWidget(label("Or open this address and enter the code", 8.5, C.TEXT_DIM))
        self._url_lbl = label(self._manual_url, 9, C.TEXT, mono=True)
        self._url_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._url_lbl)
        self._key_lbl = QLabel(key)
        self._key_lbl.setFont(_F(22, QFont.Weight.Bold, mono=True))
        self._key_lbl.setStyleSheet(self._key_qss())
        self._key_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._key_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._key_lbl)
        self._timer_lbl = label("", 8.5, C.TEXT_DIM)
        self._timer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._timer_lbl)
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        new_btn = button("New code", icon="repeat", h=34)
        new_btn.clicked.connect(self._refresh_key)
        btn_row.addWidget(new_btn, 1)
        close_btn = button("Done", "solid", h=34)
        close_btn.clicked.connect(self._do_close)
        btn_row.addWidget(close_btn, 1)
        lay.addLayout(btn_row)

        self._ctimer = QTimer(self)
        self._ctimer.timeout.connect(self._tick)
        self._ctimer.start(1000)
        self._tick()

    @staticmethod
    def _key_qss(good: bool = False) -> str:
        return (f"color: {C.GREEN if good else C.WHITE}; background: {C.PANEL2}; border: 1px solid "
                f"{C.GREEN_D if good else C.BORDER_A}; border-radius: 2px; padding: 6px 4px; letter-spacing: {2 if good else 8}px;")

    def set_new_key_callback(self, fn) -> None:
        self._on_new_key = fn

    def _update_qr(self, url: str) -> None:
        if not url:
            self._qr_label.setText("")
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
                "color: #888; background: white; border-radius: 2px; padding: 4px;"
            )
        except Exception:
            self._qr_label.setText(url[:28])
            self._qr_label.setFont(_F(7))
            self._qr_label.setStyleSheet(
                f"color: {C.PRI}; background: white; border-radius: 2px; padding: 4px;"
            )

    def _tick(self):
        remaining = max(0, int(self._expiry - time.time()))
        m, s = divmod(remaining, 60)
        self._timer_lbl.setText(f"This code works for another {m:02d}:{s:02d}")
        if remaining == 0:
            self._do_close()

    def mark_connected(self) -> None:
        """Call from any thread when a phone successfully connects."""
        self._ctimer.stop()
        self._key_lbl.setText("Connected")
        self._key_lbl.setStyleSheet(self._key_qss(True))
        self._qr_label.setStyleSheet(f"background: {C.PANEL2}; border-radius: 2px;")
        self._qr_label.setPixmap(theme.pixmap("circle-check", C.GREEN, 72))
        self._timer_lbl.setText("Your phone is connected.")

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
                self._key_lbl.setStyleSheet(self._key_qss())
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
    """A fading outline drawn over whichever section was asked for.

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
        self._target = widget
        self._follow()
        self._label = label.upper()
        self._life = 1.0
        self.show()
        self.raise_()
        if not self._tmr.isActive():
            self._tmr.start(16)

    def _follow(self) -> None:
        """Sit on the target where it is now: views slide and the rail folds
        while the outline is still fading."""
        w = self._target
        try:
            tl = w.mapTo(self.parentWidget(), QPointF(0, 0).toPoint())
            shown = w.isVisible()
        except RuntimeError:                         # the panel was rebuilt meanwhile
            shown = False
        if not shown:
            self._life = 0.0
            return
        pad = 5
        want = QRectF(tl.x() - pad, tl.y() - pad, w.width() + pad * 2, w.height() + pad * 2).toRect()
        if want != self.geometry():
            self.setGeometry(want)

    def _step(self):
        self._phase = (self._phase + 0.012) % 1.0
        self._life -= 0.011          # about 1.5 s from full to gone
        self._follow()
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

        p.setOpacity(fade)
        p.setPen(QPen(qcol(C.PRI), 1.6))
        hub_frame.trace(p, QRectF(2, 2, W - 4, H - 4), min(1.0, (1 - self._life) * 5))
        p.setOpacity(1.0)
        p.end()


def _base_qss() -> str:
    from hub_cards import button_qss
    return button_qss() + f"""
        QLineEdit, QTextEdit, QPlainTextEdit {{ selection-background-color: {C.FILL}; selection-color: {C.ON_FILL}; }}
        QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: {C.BORDER_B}; border-radius: 2px; min-height: 28px; }}
        QScrollBar::handle:vertical:hover {{ background: {C.TEXT_DIM}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
        QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
        QScrollBar::handle:horizontal {{ background: {C.BORDER_B}; border-radius: 2px; min-width: 28px; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        QToolTip {{ background: {C.PANEL}; color: {C.TEXT}; border: 1px solid {C.BORDER_B}; padding: 5px 8px; }}
        QSplitter::handle {{ background: {C.BORDER}; }}
        QSplitter::handle:hover {{ background: {C.PRI}; }}
    """


def _ui_family() -> str:
    import hub_fonts
    hub_fonts.load()
    return hub_fonts.UI


class _OwnParts(QWidget):
    """What Jarvis himself is using: his parts, their memory, today's Gemini requests and how
    quickly he answers. Read on a thread of its own, and only while it is on screen."""
    _got = pyqtSignal(object)
    ROWS = (("ears", "Hearing"), ("voice", "Speaking"), ("brain", "Thinking"), ("own", "Memory in use"),
            ("pressure", "Memory pressure"), ("gemini", "Gemini today"), ("acted", "Commands done in"), ("answer", "Answers in"))

    def __init__(self):
        super().__init__()
        from hub_cards import HoloFrame, label
        self.setStyleSheet("background: transparent;")
        out = QVBoxLayout(self); out.setContentsMargins(0, 0, 0, 0)
        frame = HoloFrame("Jarvis", "bot")
        frame.body.setSpacing(6)
        self._vals: dict[str, QLabel] = {}
        for key, name in self.ROWS:
            row = QHBoxLayout(); row.setSpacing(6)
            row.addWidget(label(name, 9, C.TEXT)); row.addStretch()
            self._vals[key] = label("", 8.5, C.TEXT_DIM)
            row.addWidget(self._vals[key]); frame.body.addLayout(row)
        out.addWidget(frame)
        self._busy = False
        self._got.connect(self._show)
        self._tmr = QTimer(self); self._tmr.timeout.connect(self._read)

    def showEvent(self, e):
        super().showEvent(e); self._read(); self._tmr.start(5000)

    def hideEvent(self, e):
        super().hideEvent(e); self._tmr.stop()

    def _read(self) -> None:
        if self._busy:
            return
        self._busy = True

        def go():
            out: dict[str, tuple[str, str]] = {}
            try:
                from core import budget, memory_watch, services
                from core.commands import log
                from core.turn_timing import TIMER
                for key, h in services.status().items():
                    on = bool(h.get("ok"))
                    out[key] = (f"{h.get('mb', 0):.0f} MB" if on and h.get("mb") else "On" if on else "Off", "GREEN" if on else "TEXT_DIM")
                used = 0.0
                me = psutil.Process()
                for pr in [me] + me.children(recursive=True):
                    try:
                        used += pr.memory_info().rss
                    except psutil.Error:
                        pass
                out["own"] = (f"{used / 1024 ** 3:.1f} GB", "TEXT")
                word = memory_watch.NAMES[memory_watch.pressure()]
                out["pressure"] = ({"green": "Low", "yellow": "Raised"}.get(word, "High"), {"green": "GREEN", "yellow": "ACC2"}.get(word, "RED"))
                g = budget.summary()
                out["gemini"] = (f"{g['lite']['used'] + g['flash']['used']} of {g['lite']['limit'] + g['flash']['limit']}", "TEXT")
                acted = log.timing().get("direct", {}).get("acted", {}).get("typical")
                out["acted"] = (f"{acted / 1000:.1f} s" if acted is not None else "None yet", "TEXT" if acted is not None else "TEXT_DIM")
                wait = TIMER.typical()
                out["answer"] = (f"{wait:.1f} s" if wait else "None yet", "TEXT" if wait else "TEXT_DIM")
            except Exception as exc:
                print(f"[System] {exc}")
            finally:
                try:
                    self._got.emit(out)
                except RuntimeError:                     # the window went meanwhile
                    pass
        threading.Thread(target=go, daemon=True, name="own-usage").start()

    def _show(self, d: dict) -> None:
        self._busy = False
        for key, (text, token) in d.items():
            if key in self._vals:
                self._vals[key].setText(text)
                self._vals[key].setStyleSheet(f"color: {getattr(C, token)}; background: transparent; border: none;")


class _SystemPage(QScrollArea):
    """Charts beside the computer's details; under each other when that is too narrow."""

    def __init__(self, charts: QWidget, side: QWidget):
        super().__init__()
        from PyQt6.QtWidgets import QBoxLayout
        from hub_cards import scroll_qss
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(scroll_qss())
        self._charts, self._side = charts, side
        page = QWidget()
        page.setObjectName("SystemPage")
        page.setStyleSheet(f"QWidget#SystemPage {{ background: {C.BG}; }}")
        self._lay = QBoxLayout(QBoxLayout.Direction.LeftToRight, page)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        self._lay.addWidget(charts, 1)
        self._lay.addWidget(side)
        self.setWidget(page)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        narrow = self.width() < 600
        d = type(self._lay).Direction
        self._lay.setDirection(d.TopToBottom if narrow else d.LeftToRight)
        self._charts.setMinimumHeight(440 if narrow else 0)
        self._side.setMinimumWidth(0 if narrow else _LEFT_W + 22)
        self._side.setMaximumWidth(16777215 if narrow else _LEFT_W + 22)
        self._side.layout().setContentsMargins(22 if narrow else 0, 4 if narrow else 56, 22, 20)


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
    _drag_sig       = pyqtSignal(float, float, float)   # and when; pinch-drag delta in pixels; whole numbers lost slow moves
    _grip_sig       = pyqtSignal(str, bool, float)  # a hand took hold of the orb, or let go
    _twist_sig      = pyqtSignal(float)      # two pinched hands turning, radians
    _aim_sig        = pyqtSignal(object)     # where the hand is, or None
    _dial_sig       = pyqtSignal(str, int)   # (volume|brightness, +1/-1)
    _dial_fb_sig    = pyqtSignal(str)        # dial feedback, from its worker
    _reading_sig    = pyqtSignal(object)     # core.my_gestures.Reading, when it changes
    _mine_sig       = pyqtSignal(object)     # one of the user's own gestures was made
    _hand_sig       = pyqtSignal(int, str)   # (hands seen, pose) — gesture readiness
    _marks_sig      = pyqtSignal(list)       # annotations to draw on screen — from a tool thread
    _hand_ui_sig    = pyqtSignal(str, object)  # (what, value): a gesture's action that needs the window's thread
    _hold_sig       = pyqtSignal(str, bool)  # (held gesture, active) — e.g. fist-mute
    _resize_sig     = pyqtSignal(float)      # two-hand pinch: orb size ratio
    _sleep_sig      = pyqtSignal(bool)       # True = sleep, False = wake
    _ask_sig        = pyqtSignal(str, str, int)  # (highlighted text, app, pid) -- from the hotkey thread
    _hotkey_sig     = pyqtSignal(str, bool)  # (action, key down) -- from the event tap
    _notify_sig     = pyqtSignal(dict)       # heads-up card -- from any thread
    _sched_sig      = pyqtSignal(dict, dict) # (item, event) -- a timer/alarm/focus fired
    _caption_sig    = pyqtSignal(str)        # what the microphone is hearing, as it is heard
    _stream_sig     = pyqtSignal(str, str)   # (you|ai, everything said so far this turn)

    def __init__(self, face_path: str):
        super().__init__()
        self._face_path = face_path

        # Load customization from config
        _cfg = _read_full_config()
        self._assistant_name: str = (_cfg.get("assistant_name") or "JARVIS").strip()
        _display = self._assistant_name.upper()

        # Theme and accent before anything is built, so nothing is painted twice.
        from core import voices
        theme.configure(str(_cfg.get("theme") or "auto"), str(_cfg.get("ui_color") or "") or None, voices.get().id)
        _load_theme()
        import hub_fonts
        QApplication.setFont(hub_fonts.F(9))
        self.setWindowTitle(self._assistant_name)
        self.setMinimumSize(_MIN_W, _MIN_H)
        self.resize(_DEFAULT_W, _DEFAULT_H)

        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(_DEFAULT_W, screen.width() - 40), min(_DEFAULT_H, screen.height() - 60))
        self.move(
            screen.left() + (screen.width()  - self.width()) // 2,
            screen.top() + (screen.height() - self.height()) // 2,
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
        from hub_pages import load_results
        self._results: list[tuple[str, str, float]] = load_results()      # (title, text, when): the Results page
        self._files: list[str] = []                    # handed over this session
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
        self.hud.suggested.connect(self._palette_ask)
        self.hud.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._content_panel = self._build_content_panel()

        # Live camera container — replaces HUD when camera stream is active
        _cam_cont = QWidget()
        _cam_cont.setStyleSheet(f"background: {C.BG};")
        _cam_v = QVBoxLayout(_cam_cont)
        _cam_v.setContentsMargins(0, 0, 0, 0)
        _cam_v.setSpacing(0)
        _cam_hdr = QHBoxLayout()
        _cam_hdr.setContentsMargins(18, 10, 14, 8)
        from hub_cards import button as _button, label as _label
        _cam_hdr.addWidget(_label("Camera", 11, C.WHITE, display=True))
        _cam_hdr.addStretch()
        _cam_x = _button("Close", icon="x", h=30)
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
        from hub_views import ScreenView, TasksView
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
        _sys_page = _SystemPage(self._telemetry, self._left_panel)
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
        # 8 = PLANNER, 9 = SKILLS (both build their contents on first show)
        from hub_planner import PlannerView
        from hub_skills import SkillsView
        self._planner_view = PlannerView(
            run_text=lambda t: self.on_text_command and threading.Thread(
                target=self.on_text_command, args=(t,), daemon=True).start())
        self._hud_cam_stack.addWidget(self._planner_view)
        self._skills_view = SkillsView(
            on_put=self._put_command, on_run=self._palette_ask,
            plugins=lambda: (self.get_plugins() if callable(self.get_plugins) else []))
        self._hud_cam_stack.addWidget(self._skills_view)
        # 10 = AGENT TEAM, 11 = RESULTS, 12 = LOGS, 13 = FILES, 14 = GESTURES: each is made the
        # first time it is opened, and costs nothing until then.
        self._command_view = None                # agent_team puts its mission on it
        for _ in range(5):
            self._hud_cam_stack.addWidget(QWidget())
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
        self._grip_sig.connect(self._on_gesture_grip)
        self._twist_sig.connect(self._on_gesture_twist)
        self._aim_sig.connect(self._on_gesture_aim)
        self._dial_sig.connect(self._on_gesture_dial)
        self._dial_fb_sig.connect(self._on_dial_feedback)
        self._hand_sig.connect(self._on_hand_state)
        self._reading_sig.connect(self._on_reading)
        self._mine_sig.connect(self._on_own_gesture)
        self._hand_ui_sig.connect(self._on_hand_ui)
        self._hold_sig.connect(self._on_gesture_hold)
        self._resize_sig.connect(self._on_gesture_resize)
        self._sleep_sig.connect(self._apply_sleep)
        self._content_sig.connect(self._show_content)
        self._caption_sig.connect(self._on_caption)
        self._stream_sig.connect(self._on_stream)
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

        QApplication.styleHints().colorSchemeChanged.connect(self._system_theme_changed)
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
        # Written once it has come to rest, not for every pixel it travels.
        self._orb_pos_save = QTimer(self)
        self._orb_pos_save.setSingleShot(True)
        self._orb_pos_save.setInterval(500)
        self._orb_pos_save.timeout.connect(
            lambda: _write_config_key("orb_pos", [self.orb.x(), self.orb.y()])
        )
        self.orb.position_changed.connect(lambda *_: self._orb_pos_save.start())
        self.orb.agent_run_requested.connect(self._on_agent_run)
        self.orb.expanded_changed.connect(
            lambda v: _write_config_key("orb_expanded", bool(v))
        )
        self._log_sig.connect(self.orb.push_log)
        cfg0 = _read_full_config()
        if cfg0.get("orb_expanded"):
            self.orb.set_expanded(True)
        try:
            saved_scale = float(cfg0.get("orb_scale", 1.0))
        except (TypeError, ValueError):
            saved_scale = 1.0
        if saved_scale != 1.0:
            self.orb.set_scale(saved_scale)
        self._restore_orb_position()             # after the size: a change of size moves it
        self.orb.show()
        # Written on a timer rather than per frame: a resize gesture emits a
        # ratio every frame it moves, and that must not become a file write
        # every frame it moves.
        self._orb_scale_save = QTimer(self)
        self._orb_scale_save.setSingleShot(True)
        self._orb_scale_save.setInterval(600)
        self._orb_scale_save.timeout.connect(
            lambda: _write_config_key("orb_scale", round(self.orb.scale(), 3))
        )
        self.orb.scaled.connect(self._orb_scale_save.start)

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
        # Pet mode: the orb as a quiet desktop companion, a click opens a typed chat.
        self._pet = False
        self._pet_prev_muted = False
        self._pet_panel_w = None
        self.orb.pet_toggled.connect(lambda: self.set_pet_mode(not self._pet))
        self.orb.pet_clicked.connect(self._toggle_pet_panel)
        if _read_full_config().get("pet_mode"):
            QTimer.singleShot(1000, lambda: self.set_pet_mode(True, save=False))
        # A command for a page that is not up yet (the globe, Sketchlab) opens it, from any thread.
        import hub_panels
        hub_panels.on_want(lambda key: self._hub_sig.emit("show", key))
        QShortcut(QKeySequence("Ctrl+Shift+M"), self).activated.connect(
            lambda: self.set_meeting_mode(not self._meeting))
        for _ms in (2500, 9000):                 # the web pages load after the widgets
            QTimer.singleShot(_ms, lambda: self._power.emit_now(force=True))

        self._awake_tmr = QTimer(self)
        self._awake_tmr.timeout.connect(self._check_awake)
        self._awake_tmr.start(500)

        self._gesture_engine = None
        self._doer = None                            # carries out gesture actions (core/gesture_actions.py)
        self._dial: _SettingsDial | None = None   # built on the first dial step
        if self._ready:                           # the camera stays off until Jarvis has been set up
            QTimer.singleShot(1200, self._start_gestures)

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
        self._headsup.quiet = lambda: self._meeting or self._pet
        # What he is saying, beside the orb, while the window is closed.
        from hub_subtitle import Bubble
        self._bubble = Bubble(anchor=lambda: self.orb.frameGeometry() if self.orb.isVisible() else None,
                              below=lambda: max((c.y + c.height() for c in self._headsup.cards), default=0))
        self._captions = _sc.switch(_cfg, "captions")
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
        x, y = self.orb._keep_on(x, y)           # on whichever screen it was left
        self.orb.blockSignals(True)              # placing it is not the user moving it
        try:
            self.orb.move(round(x), round(y))
        finally:
            self.orb.blockSignals(False)

    AWAKE_TIMEOUT = 14.0    # seconds of quiet before the aurora fades out

    # The hub's subsections. Each is either a panel already on screen (pointed
    # at with the spotlight) or an overlay the hub raises. Voice, the header
    # rail and the orb all go through this one table, so there is a single
    # definition of what a section is.
    SECTIONS = (
        ("overview",  "Overview",  "Jarvis at a glance"),
        ("tasks",     "Tasks",     "What is running, and what just ran"),
        ("screen",    "Screen",    "The desktop as Jarvis sees it"),
        ("camera",    "Holo Desk", "You, your hands, and displays you open with gestures"),
        ("gestures",  "Gestures",  "What the camera reads, and gestures of your own"),
        ("globe",     "Globe",     "Live Earth: aircraft, earthquakes, the ISS"),
        ("command",   "Agent Team", "Agents, their missions and how far they are"),
        ("skills",    "Skills",    "Everything Jarvis can do, with phrases to try"),
        ("planner",   "Planner",   "Timers, alarms, focus, stopwatch and routines"),
        ("telemetry", "System",    "Processor, memory, network, connected services"),
        ("logs",      "Logs",      "Activity and the log files, with a filter"),
        ("files",     "Files",     "Hand over a file, then pick what to do with it"),
        ("sketch",    "Sketchlab", "Draw, paste, import the screen and solve problems together"),
        ("content",   "Results",   "The last twenty briefings, searches and reports"),
        ("memory",    "Memory",    "What Jarvis remembers"),
        ("plugins",   "Plugins",   "Installed plugins"),
        ("audio",     "Audio",     "Microphone and speakers"),
        ("settings",  "Settings",  "Name, look and voice"),
        ("remote",    "Phone",     "Connect your phone"),
        ("controls",  "Controls",  "Start-up, morning brief, shortcut, full screen"),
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
        self._active_section = name
        self._sync_section_rail()

        # Whatever the target, the previous section's overlay comes down
        # first — otherwise it sits over the panel we are about to point at.
        self._close_section_overlays()

        if name in ("screen", "camera", "tasks", "telemetry", "globe", "sketch", "planner", "skills", "command", "content",
                    "logs", "files", "gestures"):
            self._spotlight.hide()
            if name == "content":
                self._content_panel.hide()       # the page has it, larger
            self.show_view(name)                 # a whole page needs no pointing at
            return
        if name == "controls":
            self._drawer_btn.setChecked(not self._quick_drawer.isVisible())
            self._toggle_drawer(self._drawer_btn.isChecked())
            return
        if name == "overview":
            self.show_view("reactor")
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
        if self._active_section != "controls" and getattr(self, "_quick_drawer", None) is not None:
            self._drawer_btn.setChecked(False)
            self._quick_drawer.hide()
        cw = self.centralWidget()
        if cw is None:
            return
        for child in cw.findChildren(QWidget):
            if isinstance(child, kinds) and child.isVisible():
                try:
                    child.close()
                except Exception:
                    child.hide()

    def _sync_section_rail(self) -> None:
        if getattr(self, "_rail", None) is not None:
            self._rail.set_active(self._active_section)

    _ACTIONS = (
        ("mute",       "mic", "Turn the microphone on or off", "F4"),
        ("interrupt",  "circle-stop", "Stop speaking",         "esc"),
        ("theme",      "sun-moon", "Switch between light and dark", "action"),
        ("fullscreen", "maximize", "Full screen",              "F11"),
        ("autostart",  "power", "Start when I sign in: on or off", "action"),
        ("brief",      "sunrise", "Morning brief: on or off",  "action"),
        ("shortcut",   "monitor-down", "Create a desktop shortcut", "action"),
        ("rail",       "panel-left-close", "Fold or unfold the menu", "⌘\\"),
        ("hide",       "chevron-down", "Close this window",    "action"),
        ("meeting",    "headphones", "Meeting mode on or off", "⌘⇧M"),
        ("graphics",   "battery", "Graphics: auto, eco or full", "action"),
        ("gestures",   "hand", "Pause or resume gestures",     "action"),
        ("logs",       "scroll-text", "Open the log file",     "action"),
        ("ask",        "text-select", "Ask about highlighted text", "⌥space"),
        ("focus",      "target", "Focus session on or off",    "⌃⌥F"),
        ("agenda",     "timer", "Timers and alarms",           "⌃⌥T"),
        ("stop_tasks", "square", "Stop running tasks",         "⌃⌥⌫"),
        ("pet",        "cat", "Pet mode: a quiet orb you type to", "⌃⌥P"),
    )

    def _palette_entries(self) -> list[tuple]:
        glyphs = {k: g for _grp, items in __import__("hub_nav").GROUPS for k, g, _l in items}
        out = [(key, glyphs.get(key, "circle-help"), label, desc) for key, label, desc in self.SECTIONS]
        from core.shortcuts import hint
        out += [(f"act:{k}", g, t, hint(h)) for k, g, t, h in self._ACTIONS]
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
            "theme": self._flip_theme,
            "fullscreen": self._toggle_fullscreen, "autostart": self._toggle_autostart,
            "brief": self._toggle_brief, "shortcut": self._create_desktop_shortcut,
            "rail": self._rail.toggle, "hide": lambda: self._apply_hub("hide"),
            "meeting": lambda: self.set_meeting_mode(not self._meeting),
            "graphics": self._cycle_graphics, "gestures": self._toggle_gestures,
            "logs": self._open_logs,
            "ask": self.ask_about_selection,
            "focus": self._toggle_focus, "agenda": self._show_agenda,
            "stop_tasks": self._stop_tasks, "pet": lambda: self.set_pet_mode(not self._pet),
        }.get(key[4:], lambda: None)()

    def _open_logs(self) -> None:
        from core.opener import open_path
        if _OS == "Windows":
            from core.win import log_path
            open_path(log_path())
        else:
            open_path(Path.home() / "Library" / "Logs" / "Jarvis.log")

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
        name = ("Focus" if it.data.get("phase") == "work" else "Break") if it.kind == "focus" else it.label.capitalize()
        paused = it.paused_left is not None
        self.orb.set_timer_text(f"{name[:18]} {sch.clock_text(rem)}{' paused' if paused else ''}")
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
        elif name == "focus":
            self._toggle_focus()
        elif name == "agenda":
            self._show_agenda()
        elif name == "stop_tasks":
            self._stop_tasks()
        elif name == "pet":
            self.set_pet_mode(not self._pet)
        elif name == "pet_chat":
            self._toggle_pet_panel()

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
        elif key == "captions":
            self._captions = bool(value)
            if not value:
                self._bubble.dismiss()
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
        arg = json.dumps({"eco": s["eco"], "paused": s["paused"]})
        self.orb._js(f"window.orb && window.orb.setPower({arg})")
        self.hud._js(f"window.hub.setPower({arg})")
        gv = getattr(self, "_globe_view", None)
        if gv is not None:
            gv._js(f"globe.setPower({arg})")
        if self._command_view is not None:
            self._command_view.set_power_state(s)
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

    # ── pet mode ────────────────────────────────────────────────────────────
    def set_pet_mode(self, on: bool, save: bool = True) -> None:
        """Microphone off, nothing spoken, the orb watches the pointer and a
        click opens the typed chat (hub_pet). Undone exactly."""
        on = bool(on)
        if on == self._pet:
            return
        self._pet = on
        self.orb.set_pet(on)
        if on:
            self._pet_prev_muted = self._muted
            if not self._muted:
                self._toggle_mute()
            self._log.append_log("SYS: Pet mode on. I'm not listening or speaking. Click the orb to type to me.")
        else:
            if self._pet_panel_w is not None:
                self._pet_panel_w.dismiss()
            if self._muted and not self._pet_prev_muted and not self._meeting:
                self._toggle_mute()
            self._log.append_log("SYS: Pet mode off. Voice is back.")
        self.orb.flash_gesture("pet mode" if on else "voice mode")
        self._pet_btn.setText(f"Pet mode: {'on' if on else 'off'}")
        if save:
            _write_config_key("pet_mode", on)

    def _pet_panel(self):
        if self._pet_panel_w is None:
            from hub_pet import PetPanel
            self._pet_panel_w = PetPanel(anchor=lambda: self.orb.frameGeometry() if self.orb.isVisible() else None,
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

    # ── what is being said, as it is said ───────────────────────────────────
    def _on_caption(self, text: str) -> None:
        self.orb.set_caption(text)
        self.hud.set_caption("you", text)

    def _on_stream(self, who: str, text: str) -> None:
        self._log.stream(who, text)
        self.hud.set_caption(who, text)
        if who != "ai" or not self._captions:
            return
        panels = (self._ask_bubble, self._pet_panel_w)
        if self.isVisible() or any(p is not None and p.isVisible() for p in panels):
            self._bubble.dismiss()                   # the window shows it already
        else:
            self._bubble.say(who, text)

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
            if self.focusWidget() in (None, self._theme_btn):
                self._input.setFocus()          # ready to type, and no button lit up for no reason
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
        self._log.append_log("SYS: Hub closed, still listening. Say 'open the hub' to return.")

    def _quit_everything(self) -> None:
        from core import crash_guard, remote
        try:
            remote.stop()                            # the PC may sleep again
        except Exception as exc:
            print(f"[Remote] {exc}")
        try:
            if self._gesture_engine is not None:
                self._gesture_engine.stop()
        except Exception:
            pass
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
            "SYS: Sleeping. " + ("Say Hey Jarvis, clap" if _read_full_config().get("wake_word") else "Clap")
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

        Cheap and idempotent: after the grant exists this is a fraction of a
        second, and if the user refuses, the gesture engine still starts and
        simply reports that it has no camera.
        """
        if _OS != "Darwin":
            return                      # no per-program prompt; opening it here would only cost time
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
                self._log.append_log("SYS: Camera and hand gestures are off. Turn them on in Settings.")
                return
        try:
            from core.gestures import GestureEngine, set_engine
        except Exception as exc:
            print(f"[Gestures] Not available: {exc}")
            return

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

        eng = GestureEngine(
            on_gesture=lambda name, meta: self._gesture_sig.emit(
                name, str(meta.get("direction") or meta.get("via") or "")
            ),
            on_drag=lambda dx, dy: self._drag_sig.emit(dx * _px, dy * _px, time.monotonic()),
            on_grip=lambda how, on: self._grip_sig.emit(how, bool(on), time.monotonic()),
            on_twist=lambda turn: self._twist_sig.emit(float(turn)),
            on_hand=lambda at: self._aim_sig.emit(at),
            on_dial=lambda kind, direction: self._dial_sig.emit(kind, direction),
            on_presence=lambda n, pose: self._hand_sig.emit(n, pose),
            on_reading=self._reading_sig.emit,
            on_mine=self._own_gesture,
            on_follow=self._follow_gesture,
            front=self._front_program,
            on_hold=lambda name, active: self._hold_sig.emit(name, bool(active)),
            on_resize=lambda ratio: self._resize_sig.emit(float(ratio)),
        )
        self._arm_hands(eng)
        if eng.start():
            self._gesture_engine = eng
            self._camera_view.set_engine(eng)
            set_engine(eng)
            self._log.append_log(
                "SYS: Hand gestures are on. Clap to wake Jarvis, push your palm out to stop, swipe to hide. "
                "Hold a fist to mute. Pinch and drag to move the orb, or let go mid-swing to throw it. "
                "Pinch with both hands to resize it, turn it, or keep pulling to open it up. "
                "Two fingers and thumb: turn them for volume, or slide them with the thumb tucked for brightness."
            )
        elif eng.last_error:
            self._log.append_log(f"SYS: Gesture control off ({eng.last_error}).")

    # --- The hand on the desktop: mouse, windows and the actions of gestures ---
    def _arm_hands(self, eng) -> None:
        """Give the engine its hand mouse, and gestures their actions. Windows only: the Mac has no driver for it."""
        self._doer = None
        try:
            from core import desk
            from core.gesture_actions import Doer
            from core.hand_mouse import HandMouse
            d = desk.get()
            if d is None:
                return
            say = lambda what: (lambda value: self._hand_ui_sig.emit(what, value))
            self._doer = Doer(d, ui=self._hand_ui_sig.emit, command=lambda text: self.on_text_command and self.on_text_command(text),
                              allowed=self._hands_allowed)
            d.preview, d.said = say("preview"), say("say")
            m = HandMouse(d, on_state=say("mouse_state"), on_press=lambda k, x, y: self._hand_ui_sig.emit("pressed", (k, x, y)),
                          allowed=self._hands_allowed)
            cfg = _read_full_config()
            m.sensitivity = max(.4, min(2.5, float(cfg.get("hand_mouse_speed", 1.0))))
            m.natural = bool(cfg.get("hand_mouse_natural", True))
            eng.mouse = m
        except Exception as exc:
            print(f"[Gestures] the hand cannot reach the desktop: {type(exc).__name__}: {exc}")

    def _hands_allowed(self) -> bool:
        """May a hand act on the desktop now? Asked from the camera's thread too."""
        from core import guardian
        return not self._holo_active() and not guardian.screen_is_locked()

    _front_seen = ("", 0.0)

    def _front_program(self) -> str:
        """The program in front, looked up at most three times a second."""
        name, at = self._front_seen
        now = time.monotonic()
        if now - at > .33:
            from core.win import IS_WIN, windows
            name = windows.app_name(windows.working()) if IS_WIN else ""
            self._front_seen = (name, now)
        return name

    def _own_gesture(self, g) -> None:
        """One of the user's own was made. Camera thread: an action starts here and now, without waiting for the window."""
        doer = getattr(self, "_doer", None)
        if g.action and (doer is None or not doer.run(g.action, g.value)):
            return
        self._mine_sig.emit(g)

    def _follow_gesture(self, g, what: str, at) -> None:
        doer = getattr(self, "_doer", None)
        if doer is not None:
            doer.follow(g, what, at)
            if what == "start":
                self._mine_sig.emit(g)

    def set_hand_mouse(self, on: bool | None = None) -> bool:
        """Turn the hand mouse on or off (None: the other way). GUI thread. Returns whether it is on."""
        m = getattr(self._gesture_engine, "mouse", None)
        if m is None:
            self.orb.flash_gesture("hand mouse: turn gestures on first")
            return False
        m.set_on(not m.on if on is None else bool(on))
        self.orb.flash_gesture("hand mouse on" if m.on else "hand mouse off")
        self._log.append_log("SYS: Hand mouse is on. Point with an open hand. Thumb and index finger click, middle finger right-clicks, "
                             "ring finger holds the window, two fingers scroll." if m.on else "SYS: Hand mouse is off.")
        page = self._page("gestures")
        if page is not None:
            page.sync_mouse()
        return m.on

    def _overlay(self, which: str):
        """The ring and the light, made when first needed."""
        w = getattr(self, f"_hand_{which}", None)
        if w is None:
            from core import hand_overlay
            from core.win import arrange
            from core.win import input as winput

            def front():
                f = arrange.front()
                return arrange.rect(f.hwnd) if f is not None else None
            w = hand_overlay.Ring(winput.position) if which == "ring" else hand_overlay.Light(front)
            setattr(self, f"_hand_{which}", w)
        return w

    def _on_hand_ui(self, what: str, v) -> None:
        """What gestures ask of the window's thread. GUI thread."""
        if what == "mouse_state":
            self._overlay("ring").set_state(v)
        elif what == "preview":
            self._overlay("light").preview(v)
        elif what == "effect":
            self._overlay("light").effect(*v)
        elif what == "say":
            self.orb.flash_gesture(str(v))
        elif what == "level":
            self._on_dial_feedback(f"{v[0]} {v[1]}%")
        elif what == "orb":
            self._reactors(v)
        elif what == "orb_grip":
            self.orb.grip("one", v, time.monotonic())
        elif what == "orb_move":
            self.orb.nudge(*v)
        elif what == "orb_turn":
            self._reactors(f"twist({v:.4f})")
        elif what == "orb_size":
            self._on_gesture_resize(v)
        elif what == "orb_action":
            self._apply_orb({"panel": "minimize" if self.orb.expanded else "expand",
                             "agents": "hide_agents" if self.orb.agents_mode else "agents"}.get(v, v))
        elif what == "hand_mouse":
            self.set_hand_mouse(v)
        elif what == "hub":
            here = self.isVisible() and self.isActiveWindow() and (not v or self.current_view() == v)
            self._apply_hub("hide" if here else "show", v)
        elif what == "wake":
            self._do_wake()
        elif what == "sleep":
            self._apply_sleep(True)
        elif what == "mic":
            self._toggle_mute()
        elif what == "halt":
            self._do_interrupt()
        elif what == "clear_marks":
            self._overlay("light").wipe()
            self._on_marks([])
        elif what == "voice":
            from core import voices
            from memory.config_manager import get_voice, save_voice
            order = list(voices.ALL)
            now = get_voice()
            new = v or order[(order.index(now) + 1) % len(order) if now in order else 0]
            if new != now:
                save_voice(new)
                self.orb.flash_gesture(f"voice: {voices.ALL[new].title}")
                if self.on_voice_change:
                    threading.Thread(target=self.on_voice_change, daemon=True).start()
        elif what == "pressed":
            self._warn_admin(*v)

    def _warn_admin(self, _finger: int, x: int, y: int) -> None:
        """Windows drops clicks on a program that runs as administrator, and says nothing. So this does, once in a while."""
        def look():
            if self._doer.os.out_of_reach(x, y) and time.monotonic() - getattr(self, "_admin_said", -1e9) > 30:
                self._admin_said = time.monotonic()
                self._hand_ui_sig.emit("say", "that window runs as administrator: Windows keeps my hand off it")
        threading.Thread(target=look, daemon=True).start()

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
            return [f"{r['name'].replace('_', ' ').capitalize()}, {'running' if r['t1'] is None else 'done'}" for r in rows] or ["Idle"]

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
                self.orb.flash_gesture("clap: waking")
                self._do_wake()
            else:
                self._apply_hub("show")
        elif name == "dismiss":
            # The swipe has always known which way it went — the direction was
            # computed and then thrown away. Right opens outward, left folds
            # back, and hiding the hub stays where it was: what a left swipe
            # does once there is nothing left to close.
            self._reactors(f"spin({-1 if detail == 'left' else 1})")
            self._swipe_panels(detail)
        elif name == "wake":
            self._do_wake()
        elif name == "halt":
            self.orb.flash_gesture("halt")
            self._reactors("recoil()")
            self._do_interrupt()

    def _swipe_panels(self, direction: str) -> None:
        """Open or fold the orb's panels with a sideways palm swipe."""
        orb = getattr(self, "orb", None)
        if orb is None:
            self._apply_hub("hide")
            return

        if direction == "right":
            if not orb.expanded and not orb.agents_mode:
                orb.flash_gesture("swipe: panel")
                self._apply_orb("expand")
            elif orb.expanded and not orb.agents_mode:
                orb.flash_gesture("swipe: agents")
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
            orb.flash_gesture("swipe: back to panel")
            self._apply_orb("hide_agents")
            self._apply_orb("expand")
        elif orb.expanded:
            orb.flash_gesture("swipe: minimise")
            self._apply_orb("minimize")
        else:
            self._apply_hub("hide")

    def _on_gesture_drag(self, dx: float, dy: float, at: float) -> None:
        if self._holo_active():
            return                                   # the desk reads pinches itself; the orb stays put
        self.orb.nudge(dx, dy, at)

    def _reactors(self, call: str) -> None:
        """Run `call` on the floating orb's reactor, and the overview's if it shows."""
        self.orb._js(f"window.orb && window.orb.{call}")
        if self.hud.isVisible():
            self.hud._js(f"window.hub.{call}")

    def _on_gesture_grip(self, how: str, on: bool, at: float) -> None:
        if on and self._holo_active():
            return
        self.orb.grip(how, on, at)
        if self.hud.isVisible():
            self.hud._js(f"window.hub.grab({(how if on else '')!r})")
            if not on:
                self.hud._js("window.hub.pull(0)")

    def _on_gesture_twist(self, turn: float) -> None:
        if not self._holo_active():
            self._reactors(f"twist({turn:.4f})")

    def _on_gesture_aim(self, at) -> None:
        """The reactor faces the hand. A direction, never a place on the screen."""
        if at is None or self._holo_active():
            self._reactors("hand(null)")
        else:
            self._reactors("hand({:.3f},{:.3f},{:.3f})".format(*at))

    def _on_gesture_resize(self, ratio: float) -> None:
        """Two pinched hands moving apart or together resize the orb."""
        if self._holo_active():
            self._camera_view.resize_focused(ratio)
            return
        orb = getattr(self, "orb", None)
        if orb is None:
            return
        said = orb.pull(ratio)
        if said:
            orb.flash_gesture(said)
        if self.hud.isVisible():
            self.hud._js(f"window.hub.pull({orb._open:.3f})")

    def _on_gesture_hold(self, name: str, active: bool) -> None:
        """A held gesture began or ended. GUI thread.

        The fist mutes for as long as it is held. It only ever undoes its own
        mute: if the microphone was already muted from the orb, the menu or a
        key before the fist appeared, opening the hand leaves it muted, which
        is what someone who deliberately muted expects.
        """
        if name != "mute":
            return
        self._reactors(f"clench({str(active).lower()})")
        if active:
            self._fist_muted = not self._muted
            if self._fist_muted:
                self.orb.flash_gesture("fist: mic off")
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

    def _on_reading(self, r) -> None:
        """What the hand is being read as, for the words under the orb. GUI thread, and only when it changes."""
        self.orb.set_reading(r.label, r.sure, r.held, bool(r.command) or r.key == r.label)      # a built-in one is its own key
        self.hud.hand_pose = r.label

    def _on_own_gesture(self, g) -> None:
        """One of the user's own gestures: do what it says, the same way as if it had been typed."""
        if self._holo_active():
            return                                   # hands drive the desk there
        from core import guardian
        if guardian.screen_is_locked():
            return
        self.orb.flash_gesture(f"{g.name}: {g.command}")
        if g.repeat and g.id == getattr(self, "_said_gesture", "") and time.monotonic() - self._said_at < 2:
            self._said_at = time.monotonic()
            return self._run_words(g)                # held down and going again: said once
        self._said_gesture, self._said_at = g.id, time.monotonic()
        self._log.append_log(f"SYS: Gesture {g.name}: {g.command}")
        page = self._page("gestures")
        if page is not None:
            page.stage.did(g.name, g.command)
        self._run_words(g)

    def _run_words(self, g) -> None:
        if not g.action and self.on_text_command:    # an action has started already: see _own_gesture
            threading.Thread(target=self.on_text_command, args=(g.command,), daemon=True).start()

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
        level = re.search(r"(\d+)%", text)
        if level:                                    # shown on the ring round the reactor as well
            self._reactors(f"gauge({int(level[1]) / 100:.2f})")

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
    VIEWS = (("reactor", "Overview", 0), ("screen", "Screen", 2), ("camera", "Holo Desk", 3), ("tasks", "Tasks", 4),
             ("telemetry", "System", 5), ("globe", "Globe", 6), ("sketch", "Sketchlab", 7), ("planner", "Planner", 8),
             ("skills", "Skills", 9), ("command", "Agent Team", 10), ("content", "Results", 11), ("logs", "Logs", 12),
             ("files", "Files", 13), ("gestures", "Gestures", 14))

    def _make_page(self, name: str) -> QWidget:
        import hub_pages
        if name == "command":
            from hub_command import CommandCenter
            self._command_view = v = CommandCenter()
            v.set_power_state(self._power.state())
            return v
        if name == "content":
            return hub_pages.ResultsPage(self._results)
        if name == "logs":
            return hub_pages.LogsPage(self._log.lines)
        if name == "gestures":
            from hub_gestures import GesturesPage
            return GesturesPage(lambda: self._gesture_engine, lambda text: self.on_text_command and self.on_text_command(text),
                                do=lambda key, value: self._doer is not None and self._doer.run(key, value), mouse=self.set_hand_mouse,
                                keep=_write_config_key)
        return hub_pages.FilesPage(self._drop_zone, lambda: self._files, self._palette_ask)

    def _page(self, name: str) -> QWidget | None:
        """One of the pages made on demand, if it has been opened."""
        idx = {k: i for k, _l, i in self.VIEWS}[name]
        w = self._hud_cam_stack.widget(idx)
        return None if type(w) is QWidget else w

    def _ensure_page(self, name: str, idx: int) -> None:
        w = self._hud_cam_stack.widget(idx)
        if idx < 10 or type(w) is not QWidget:
            return
        page = self._make_page(name)
        self._hud_cam_stack.insertWidget(idx, page)
        self._hud_cam_stack.removeWidget(w)
        w.deleteLater()

    SECTION_ALIASES = {"holodesk": "camera", "holo": "camera", "desk": "camera", "holo desk": "camera",
                       "monitor": "telemetry", "systems": "telemetry", "system": "telemetry", "timers": "planner",
                       "alarms": "planner", "routines": "planner", "schedule": "planner", "help": "skills",
                       "abilities": "skills", "results": "content", "phone": "remote", "activity": "logs",
                       "agents": "command", "team": "command", "agent team": "command", "command center": "command",
                       "map": "globe", "sketchlab": "sketch", "gesture": "gestures", "my gestures": "gestures", "hand gestures": "gestures", "preferences": "settings"}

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
        b.setToolTip("Hide or show the side panel (Ctrl+])")
        b.setStyleSheet(f"QPushButton {{ background: {C.PANEL}; border: 1px solid {C.BORDER}; border-right: 0; padding: 0;"
                        f" border-top-left-radius: 2px; border-bottom-left-radius: 2px; border-top-right-radius: 0;"
                        f" border-bottom-right-radius: 0; }} QPushButton:hover {{ background: {C.HOVER}; }}")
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
        theme.set_icon(b, "chevron-right" if shown else "chevron-left", "TEXT_MED", 13)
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
        self._ensure_page(name, idx)
        if self._hud_cam_stack.currentIndex() != 1:        # a camera stream owns the stack
            hub_motion.smooth(self._hud_cam_stack.widget(idx))
            hub_motion.turn_to(self._hud_cam_stack, idx)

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
            # The gesture engine holds the webcam for the life of the process;
            # borrow it for the duration of the stream and hand it straight back.
            lease = camera_lease()
            lease.__enter__()
            from core.camera import open_camera
            cap = open_camera(cam_idx) or open_camera(0)
            if cap is None:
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
            sc.Arguments        = f'-X utf8 "{args}"'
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
            f'sc.Arguments = "-X utf8 " & Chr(34) & "{args}" & Chr(34)',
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
                from core.win import program
                target   = program()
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
            self._log.append_log(f"ERR: The shortcut could not be created: {e}")

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _fit_rail(self) -> None:
        """A narrow window folds the menu to icons, and unfolds it again when
        there is room, unless the user has folded it by hand."""
        narrow = self.width() < 1060
        if narrow == getattr(self, "_narrow", False) or getattr(self, "_map_layout_on", False):
            return
        self._narrow = narrow
        if narrow and self._rail._wide:
            self._auto_folded = True
            self._rail.toggle()
        elif not narrow and getattr(self, "_auto_folded", False) and not self._rail._wide:
            self._auto_folded = False
            self._rail.toggle()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.ActivationChange and getattr(self, "hud", None) is not None:
            self.hud._js(f"window.hub.setFront({str(self.isActiveWindow()).lower()})")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_rail()
        if getattr(self, "_panel_tab", None) is not None:
            QTimer.singleShot(0, self._place_panel_tab)
        cw = self.centralWidget()
        self._place_setup()
        if self._overlay is not None:
            QTimer.singleShot(0, self._place_setup)      # and once the layout has settled
        if self._remote_overlay and self._remote_overlay.isVisible():
            ow, oh = RemoteKeyOverlay._OW, RemoteKeyOverlay._OH
            self._remote_overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )
        if self._customize_overlay and self._customize_overlay.isVisible():
            ow, oh = CustomizeOverlay._OW, min(CustomizeOverlay._OH, cw.height() - 16)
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

    def _feed_dial(self, snap: dict, tasks: int) -> None:
        """The readings round the reactor."""
        from core import scheduler
        soon = next((i for i in scheduler.get().items() if i.paused_left is None), None)
        when = ""
        if soon is not None:
            left = soon.remaining(scheduler.get().clock())
            when = scheduler.clock_text(left) if left < 3600 else time.strftime("%a %H:%M", time.localtime(soon.due))
        d = self.hud.dial
        d.cpu, d.mem = float(snap["cpu"]), float(snap["mem"])
        d.left = (("Processor", f"{snap['cpu']:.0f}%"), ("Memory", f"{snap['mem']:.0f}%"))
        d.right = ((soon.label or soon.kind.capitalize(), when) if soon is not None else ("Next in the planner", "Clear"),
                   ("Task running" if tasks == 1 else "Tasks running", str(tasks)))

    def _wear(self, voice: str) -> None:
        """The hub takes the look of the voice that speaks."""
        old = current_palette()
        theme.configure(livery=voice)
        _load_theme()
        retheme_all_widgets(old, current_palette())
        self.setStyleSheet(_base_qss())
        self.hud.dial.draw_in(1.2)
        for view in (self._globe_view, self._sketch_view):
            if hasattr(view, "apply_theme"):
                view.apply_theme()

    def _update_metrics(self):
        if not self.isVisible():
            return                      # nothing on screen to update; the next tick after showing catches up
        snap = _metrics.snapshot()
        self._rail.set_vitals(snap["cpu"], snap["mem"])
        n = max(0, int(getattr(self, "_tasks_running", 0)))
        self._feed_dial(snap, n)
        self._rail.set_badge("tasks", str(n) if n else "")
        if self.isVisible():
            rows = [["CPU", f"{snap['cpu']:3.0f}%", snap["cpu"]], ["MEM", f"{snap['mem']:3.0f}%", snap["mem"]]]
            if snap["gpu"] >= 0:
                rows.append(["GPU", f"{snap['gpu']:3.0f}%", snap["gpu"]])
            net = snap["net"]
            rows.append(["NET", f"{net*1024:.0f}KB/s" if net < 1 else f"{net:.1f}MB/s", min(100, net*10)])
            rows.append(["TASKS", str(n), None])
            self.hud._js(f"window.hub.setTelemetry({json.dumps(rows)})")

        try:
            boot_t  = psutil.boot_time()
            elapsed = time.time() - boot_t
            h = int(elapsed // 3600)
            m = int((elapsed % 3600) // 60)
            self._uptime_lbl.setText(f"This computer has been on for {h} h {m} min")
        except Exception:
            self._uptime_lbl.setText("")

    def _build_header(self) -> QWidget:
        from hub_cards import icon_button, label
        w = QWidget()
        w.setObjectName("Header")
        w.setFixedHeight(52)
        w.setStyleSheet(f"QWidget#Header {{ background: {C.DARK}; border-bottom: 1px solid {C.BORDER}; }}")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(20, 0, 14, 0)
        lay.setSpacing(10)

        self._title_lbl = label(self._assistant_name if self._assistant_name != "JARVIS" else "Jarvis", 12, C.WHITE, display=True)
        lay.addWidget(self._title_lbl)
        lay.addSpacing(6)
        self._state_dot = QLabel()
        self._state_dot.setFixedSize(3, 16)
        lay.addWidget(self._state_dot)
        self._hdr_status_lbl = label("Starting", 9, C.TEXT_MED)
        lay.addWidget(self._hdr_status_lbl)
        self._paint_status()
        lay.addSpacing(10)
        from hub_instrument import VoiceTrace
        self._trace = VoiceTrace()
        lay.addWidget(self._trace)
        lay.addStretch()

        self._weather = ""
        self._date_lbl = label("", 9, C.TEXT_DIM)
        lay.addWidget(self._date_lbl)
        self._clock_lbl = label("", 13, C.WHITE, display=True, weight=QFont.Weight.Light)
        lay.addWidget(self._clock_lbl)
        lay.addSpacing(8)
        self._theme_btn = icon_button("sun-moon", "Switch between light and dark")
        self._theme_btn.clicked.connect(self._flip_theme)
        lay.addWidget(self._theme_btn)
        gear = icon_button("settings", "Settings")
        gear.clicked.connect(lambda: self._open_section("settings"))
        lay.addWidget(gear)
        self._drawer_btn = QPushButton(w)            # the state of the Controls drawer; it opens from the rail
        self._drawer_btn.setCheckable(True)
        self._drawer_btn.clicked.connect(self._toggle_drawer)
        self._drawer_btn.hide()
        self._paint_theme_btn()
        return w

    def _paint_status(self) -> None:
        state = "MUTED" if self._muted else getattr(self, "_state_word", "INITIALISING")
        colour = {"MUTED": C.RED, "SLEEPING": C.TEXT_DIM, "INITIALISING": C.ACC2}.get(state, C.GREEN)
        self._hdr_status_lbl.setText(presence.word(state))
        self._state_dot.setStyleSheet(f"background: {colour};")

    # ── light and dark ───────────────────────────────────────────────────────
    def _paint_theme_btn(self) -> None:
        theme.set_icon(self._theme_btn, "sun" if theme.mode() == "dark" else "moon", "TEXT_MED", 16)

    def _flip_theme(self) -> None:
        self.set_theme("light" if theme.mode() == "dark" else "dark")

    def set_theme(self, setting: str, save: bool = True) -> None:
        """auto, light or dark. Everything on screen follows at once."""
        old = current_palette()
        theme.configure(setting)
        _load_theme()
        retheme_all_widgets(old, current_palette())
        self.setStyleSheet(_base_qss())
        self._paint_theme_btn()
        if save:
            _write_config_key("theme", setting)
        for view in (self._globe_view, self._sketch_view):
            if hasattr(view, "apply_theme"):
                view.apply_theme()

    def _system_theme_changed(self, *_a) -> None:
        if theme.setting() == "auto":
            # The palette in use is the old one; tokens() already answers for the new.
            old = {k: getattr(C, k) for k in theme.tokens()}
            _load_theme()
            retheme_all_widgets(old, current_palette())
            self.setStyleSheet(_base_qss())
            self._paint_theme_btn()
            for view in (self._globe_view, self._sketch_view):
                if hasattr(view, "apply_theme"):
                    view.apply_theme()

    def _tick_clock(self):
        if not self.isVisible():
            return
        from core import voices
        if voices.get().id != theme.livery():
            self._wear(voices.get().id)
        self._clock_lbl.setText(time.strftime("%H:%M"))
        day = strf(__import__("datetime").datetime.now(), "%A, %-d %B")
        self._date_lbl.setText(f"{self._weather}    {day}" if self._weather else day)

    def set_weather(self, words: str) -> None:
        """The weather outside, beside the date ("DUST 12°" from the weather plugin). Empty takes it away."""
        self._weather = str(words or "").split(" · ")[0].capitalize()
        self._tick_clock()

    def _build_left_panel(self) -> QWidget:
        """Beside the System page: what Jarvis uses, and the services Jarvis is connected to."""
        from hub_cards import HoloFrame, label
        w = QWidget()
        w.setObjectName("SystemSide")
        w.setStyleSheet(f"QWidget#SystemSide {{ background: {C.BG}; }}")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 56, 22, 20)
        lay.setSpacing(12)

        lay.addWidget(_OwnParts())
        links = HoloFrame("Connections", "plug")
        links.body.setSpacing(6)
        cfg = _read_full_config()
        try:
            from core.integration_accel import warmup_status as _ws
            status = _ws()
        except Exception:
            status = {}
        mac = _OS == "Darwin"
        rows = [*(_windows_links() if _OS == "Windows" else (
                    ("Reminders", mac, "Apple Reminders"), ("Calendar", mac, "Apple Calendar"), ("Mail", mac, "Apple Mail"),
                    ("iMessage", mac, "iMessage"), ("Notes", mac, "Apple Notes"))),
                ("Todoist", bool(cfg.get("todoist_api_key", "")), "Todoist"),
                ("Smart home", bool(cfg.get("home_assistant_url") and cfg.get("home_assistant_token")), "Home Assistant")]
        for name, on, service in rows:
            raw = status.get(service, "")
            text, col = (("Not set up", C.TEXT_DIM) if not on else ("Limited", C.ACC) if raw == "degraded"
                         else ("Problem", C.RED) if raw == "failed" else ("Connected", C.GREEN))
            row = QHBoxLayout(); row.setSpacing(6)
            row.addWidget(label(name, 9, C.TEXT if on else C.TEXT_MED))
            row.addStretch()
            row.addWidget(label(text, 8.5, col))
            links.body.addLayout(row)
        lay.addWidget(links)
        self._uptime_lbl = label("", 8.5, C.TEXT_DIM)
        lay.addWidget(self._uptime_lbl)
        lay.addStretch()
        return w

    def _build_right_panel(self) -> QWidget:
        from hub_cards import HoloFrame, button, label
        w = QWidget()
        w.setObjectName("RightPanel")
        w.setFixedWidth(_RIGHT_W)
        w.setStyleSheet(f"QWidget#RightPanel {{ background: {C.DARK}; border-left: 1px solid {C.BORDER}; }}")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(13, 12, 12, 12)
        lay.setSpacing(10)

        f_log = HoloFrame("Activity", "message-square")
        f_log.body.setContentsMargins(14, HoloFrame.HEAD, 6, 10)
        self._log = LogWidget()
        f_log.body.addWidget(self._log)
        lay.addWidget(f_log, stretch=1)

        self._drop_zone = FileDropZone()
        self._drop_zone.file_selected.connect(self._on_file_selected)
        self._drop_zone.setToolTip("Documents, images, audio, video, code")
        lay.addWidget(self._drop_zone)
        self._file_hint = label("", 8.5, C.TEXT_MED, wrap=True)
        self._file_hint.hide()
        lay.addWidget(self._file_hint)

        lay.addLayout(self._build_input_row())
        row = QHBoxLayout(); row.setSpacing(8)
        self._mute_btn = button("Microphone on", icon="mic", h=36)
        self._mute_btn.clicked.connect(self._toggle_mute)
        row.addWidget(self._mute_btn, 1)
        self._interrupt_btn = button("Stop", icon="square", h=36)
        self._interrupt_btn.setToolTip("Stop speaking (Esc)")
        self._interrupt_btn.clicked.connect(self._do_interrupt)
        row.addWidget(self._interrupt_btn)
        lay.addLayout(row)
        self._style_mute_btn()
        return w

    def _build_quick_drawer(self) -> QWidget:
        """The Controls menu: a small list that opens beside the rail."""
        from hub_cards import button, label
        w = QWidget(self.centralWidget())
        w.setObjectName("QuickDrawer")
        w.setStyleSheet(f"QWidget#QuickDrawer {{ background: {C.PANEL}; border: 1px solid {C.BORDER_B}; border-radius: 2px; }}")
        w.hide()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(2)
        head = label("Controls", 10, C.WHITE, display=True)
        head.setContentsMargins(10, 0, 0, 6)
        lay.addWidget(head)

        def item(text, icon, fn):
            b = button(text, "quiet", icon=icon, h=34, align="left")
            b.clicked.connect(fn)
            lay.addWidget(b)
            return b
        item("Connect your phone", "smartphone", self._open_remote)
        item("Full screen", "maximize", self._toggle_fullscreen)
        item("Create a desktop shortcut", "monitor-down", self._create_desktop_shortcut)
        self._autostart_btn = item("Start when I sign in: off", "power", self._toggle_autostart)
        self._brief_btn = item("Morning brief: off", "sunrise", self._toggle_brief)
        self._pet_btn = item("Pet mode: off", "cat", lambda: self.set_pet_mode(not self._pet))
        item("Settings", "settings", self._open_customize)
        item("Audio", "headphones", self._open_audio_devices)
        item("Memory", "brain", self._open_memory_panel)
        item("Plugins", "puzzle", self._open_plugin_manager)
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
        _W = 250
        self._quick_drawer.setFixedWidth(_W)
        self._quick_drawer.adjustSize()
        h = self._quick_drawer.sizeHint().height()
        cw = self.centralWidget()
        x = self._rail.width() + 8 if getattr(self, "_rail", None) else 12
        self._quick_drawer.setGeometry(x, max(56, cw.height() - h - 34), _W, h)

    def _build_input_row(self) -> QHBoxLayout:
        from hub_cards import icon_button, line_edit
        row = QHBoxLayout(); row.setSpacing(8)
        self._input = line_edit("Ask anything")
        self._input.setFocus()                      # ready to type as soon as the window is up
        self._input.setFixedHeight(38)
        self._input.setAccessibleName("Message")
        self._input.returnPressed.connect(self._send)
        row.addWidget(self._input)
        send = icon_button("arrow-up", "Send", 38, kind="solid")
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
        from hub_cards import icon_button, label
        w.setStyleSheet(f"QWidget#ContentPanel {{ background: {C.BG}; border-top: 1px solid {C.BORDER}; }}")
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 10, 14, 12)
        lay.setSpacing(6)
        hdr = QHBoxLayout(); hdr.setSpacing(8)
        self._content_title_lbl = label("Results", 11, C.WHITE, display=True)
        hdr.addWidget(self._content_title_lbl)
        self._content_ts_lbl = label("", 8.5, C.TEXT_DIM)
        hdr.addWidget(self._content_ts_lbl)
        hdr.addStretch()
        every = icon_button("newspaper", "All results", 28)
        every.clicked.connect(lambda: (w.hide(), self._open_section("content")))
        hdr.addWidget(every)
        dismiss = icon_button("x", "Close", 28)
        dismiss.clicked.connect(w.hide)
        hdr.addWidget(dismiss)
        lay.addLayout(hdr)

        # ── text display ──────────────────────────────────────────────────────
        self._content_display = QTextBrowser()
        self._content_display.setOpenExternalLinks(True)
        self._content_display.setFont(_F(9.5))
        self._content_display.setMinimumHeight(60)
        self._content_display.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._content_display.setStyleSheet(f"QTextBrowser {{ background: transparent; color: {C.TEXT}; border: none; }}")
        lay.addWidget(self._content_display)

        return w

    def _show_content(self, title: str, text: str):
        """Slot, on the GUI thread: files the result and brings it into view."""
        from hub_pages import MOST_RESULTS, keep_results
        from hub_pet_render import md_html
        title = (title or "Result").strip()
        title = (title.capitalize() if title.isupper() else title)[:60]
        self._results.append((title, text, time.time()))
        del self._results[:-MOST_RESULTS]
        keep_results(self._results)
        page = self._page("content")
        if page is not None:
            page.refresh()                           # an open page always has the newest
        if not self.isVisible():                     # nobody would see it: a card beside the orb says it is there
            plain = re.sub(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+", " · ", text)
            plain = " ".join(re.sub(r"[*_#`>|]+|\]\([^)]*\)|\[", "", plain).split()).lstrip("· ")
            self._headsup.show(title, plain[:170] + ("…" if len(plain) > 170 else ""), "info", timeout=14, key="result",
                               buttons=[("Dismiss", None), ("Open", lambda: self._apply_hub("show", "content"))])
        elif page is not None and page.isVisible():
            return
        self._content_title_lbl.setText(title)
        self._content_ts_lbl.setText(time.strftime("%H:%M"))
        self._content_display.setHtml(md_html(text))
        self._content_display.moveCursor(self._content_display.textCursor().MoveOperation.Start)
        if not self._content_panel.isVisible():
            self._slide_content()

    def _slide_content(self) -> None:
        """The panel comes up from the bottom edge, once, over a quarter of a second."""
        total = self._center_split.height()
        self._content_panel.show()
        self._center_split.setSizes([total, 1] if self.isVisible() else [max(total - 220, 120), 220])
        if not self.isVisible():
            return
        self._content_anim = a = QVariantAnimation(self)
        a.setDuration(240); a.setStartValue(1.0); a.setEndValue(float(min(240, total // 2)))
        a.setEasingCurve(QEasingCurve.Type.OutCubic)
        a.valueChanged.connect(lambda v: self._center_split.setSizes([int(total - v), int(v)]))
        a.start()

    def _on_file_selected(self, path: str):
        self._current_file = path
        self._files = [f for f in self._files if f != path] + [path]
        p    = Path(path)
        size = _fmt_size(p.stat().st_size)
        self._file_hint.setText("Now say what to do with it.")
        self._file_hint.show()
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
            self._log.append_log("SYS: Dashboard not running, remote unavailable.")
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
        self._log.append_log(f"SYS: Phone code ready. Address: {manual or url}")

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
                    from core.win import program
                    exe = program()
                    winreg.SetValueEx(reg, "JARVIS_AI", 0, winreg.REG_SZ,
                                      f'"{exe}" -X utf8 "{script}"')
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
            self._log.append_log(f"ERR: Start-up setting not changed: {e}")

    def _update_autostart_btn(self, enabled: bool):
        if not hasattr(self, '_autostart_btn'):
            return
        self._autostart_btn.setText(f"Start when I sign in: {'on' if enabled else 'off'}")

    def _toggle_brief(self):
        from memory.config_manager import get_brief_enabled, save_brief_enabled
        new_val = not get_brief_enabled()
        save_brief_enabled(new_val)
        self._update_brief_btn(new_val)

    def _update_brief_btn(self, enabled: bool):
        if not hasattr(self, '_brief_btn'):
            return
        self._brief_btn.setText(f"Morning brief: {'on' if enabled else 'off'}")

    # ── Customization ────────────────────────────────────────────────────────────

    def _open_customize(self):
        cfg = _read_full_config()
        if self._customize_overlay:
            self._customize_overlay.hide()
        cw = self.centralWidget()
        ov = CustomizeOverlay(
            cfg.get("assistant_name", "JARVIS") or "JARVIS",
            cfg.get("user_name", ""),
            theme.accent(),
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
        ov.on_theme = self.set_theme
        ov.on_controls_change = self._apply_control
        ov.on_controls_record = lambda on: setattr(self._hotkeys, "suspended", bool(on))
        ov.saved.connect(self._apply_name_update)
        ov.show()
        self._customize_overlay = ov

    def _preview_ui_color(self, hex_color: str):
        """Try an accent colour on the whole interface. Nothing is saved."""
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
        self.setWindowTitle(self._assistant_name)
        self._title_lbl.setText(self._assistant_name if display != "JARVIS" else "Jarvis")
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
            from core import voices
            from memory.config_manager import get_voice, save_voice
            if voice != get_voice():
                save_voice(voice)
                voices.use(voice)
                voice_changed = True

        try:
            data = _read_full_config()
            data["assistant_name"] = self._assistant_name
            data["user_name"] = user_name.strip()
            if ui_color:
                data["ui_color"] = ui_color.strip().lower()
            API_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")
            self._log.append_log("SYS: Settings saved.")
            if color_changed:
                self._log.append_log("SYS: Accent colour changed.")
            if voice_changed:
                self._log.append_log(f"SYS: Voice changed to {voices.find(voice).title}.")
        except Exception as e:
            self._log.append_log(f"ERR: Settings not saved: {e}")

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
            self._log.append_log(f"ERR: Confirmation failed: {e}")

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
        self._bubble.dismiss()
        self.hud.words.clear()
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
        from hub_cards import button_qss
        self._mute_btn.setText("Microphone off" if self._muted else "Microphone on")
        self._mute_btn.setStyleSheet(button_qss("danger" if self._muted else "ghost"))
        theme.set_icon(self._mute_btn, "mic-off" if self._muted else "mic", "RED" if self._muted else "GREEN", 15)

    def _send(self):
        txt = self._input.text().strip()
        if not txt: return
        self._input.clear()
        self._log.append_log(f"You: {txt}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(txt,), daemon=True).start()

    def _apply_state(self, state: str):
        self.hud.state    = state
        self._state_word  = state
        self._paint_status()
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
            return bool(d.get("gemini_api_key"))
        except Exception:
            return False

    def _show_setup(self):
        if self._overlay is None:
            self._overlay = SetupOverlay(self.centralWidget())
            self._overlay.done.connect(self._on_setup_done)
        self._overlay.show()
        self._place_setup()
        if getattr(self, "_key_refused", False):
            self._overlay._error.setText("Google did not accept that key. Check that you copied all of it, or get a new one.")
            self._overlay._error.setWordWrap(True)
            self._overlay._key_input.setFocus()

    def _place_setup(self):
        """The setup card in the middle, above everything: the reactor's page is
        made after it on a first start, and would otherwise cover it."""
        ov, cw = self._overlay, self.centralWidget()
        if ov is not None:
            ow, oh = SetupOverlay._OW, SetupOverlay._OH
            ov.setGeometry((cw.width() - ow) // 2, (cw.height() - oh) // 2, ow, oh)
            ov.raise_()

    def _on_setup_done(self, key: str, os_name: str):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        API_FILE.write_text(
            json.dumps({**_read_full_config(), "gemini_api_key": key, "os_system": os_name}, indent=4),
            encoding="utf-8",
        )
        self._ready = True
        if self._overlay:
            self._overlay.hide()
            self._overlay.deleteLater()
            self._overlay = None
        if self._gesture_engine is None:
            QTimer.singleShot(1200, self._start_gestures)
        self._apply_state("LISTENING")
        self.orb.hub_open = True
        self._assistant_name = _read_full_config().get("assistant_name", "JARVIS") or "JARVIS"
        self._log.append_log(f"SYS: Initialised. OS={os_name.upper()}. {self._assistant_name} online.")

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
        if _OS == "Windows":
            # One taskbar button, with our icon, under the name the shortcut pins.
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MarkLII.Jarvis")
        self._app = QApplication.instance() or QApplication(sys.argv)
        _ico = BASE_DIR / "config" / "jarvis.ico"
        if _ico.exists() and _OS != "Darwin":
            self._app.setWindowIcon(QIcon(str(_ico)))
        self._app.setStyle("Fusion")
        # Closing the hub must not end the process — the orb is the app.
        self._app.setQuitOnLastWindowClosed(False)
        self._win = MainWindow(face_path)
        from core.plugin_host import PluginHost
        self.plugins = PluginHost(self)        # plugin pages, displays, services (GUI thread)
        # First run still needs the window: the API-key setup lives inside it.
        if not self._win._ready:
            self._win.show()
            self._win.orb.hub_open = True
            QTimer.singleShot(0, self._win._place_setup)
            QTimer.singleShot(0, self._win._overlay._key_input.setFocus)
        self.root = _RootShim(self._app)

    def start_quietly(self) -> None:
        """--background: nothing on screen until somebody wants it (starting Jarvis again, or "show yourself").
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

    def hand_mouse(self, on: bool | None = None) -> bool:
        """Thread-safe: switch the hand mouse. False when there is none (gestures are off, or this is a Mac)."""
        self._win._hand_ui_sig.emit("hand_mouse", on)
        return getattr(self._win._gesture_engine, "mouse", None) is not None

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
        """Put to sleep, not merely muted, which is the user's own switch."""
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
        """Pet mode: the typed chat is the way in, and tools must not talk."""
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
            self._win._trace.feed(level)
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

    def live_transcript(self, who: str, so_far: str) -> None:
        """Thread-safe: everything "you" or "ai" has said so far this turn, as it is said; "" when the turn ends."""
        self._win._stream_sig.emit(who, so_far)

    def wait_for_api_key(self):
        while not self._win._ready:
            time.sleep(0.1)

    def show_content(self, title: str, text: str):
        """Thread-safe: display content in the panel below the HUD."""
        self._win._content_sig.emit(title[:48], text[:4000])

    def prompt_reconfig(self):
        """Thread-safe: show the API key setup overlay (e.g. after an auth error)."""
        self._win._ready = False
        self._win._key_refused = True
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