"""Colour, icons and the light and dark look. The one place they are decided.

Every surface of the interface takes its colours from the tokens here, by way
of the class `C` in ui.py. Neutrals are neutral: only the accent family
follows the colour chosen in Settings, and it is adjusted until text on it and
text in it can be read (WCAG AA, 4.5 to 1).

    mode()        "light" or "dark", after resolving "auto" against the system
    tokens()      name -> "#rrggbb" for the current mode and accent
    icon(name)    a QIcon / QPixmap from assets/icons (Lucide, ISC licence)

No two tokens of one palette share a value: a live change of theme rewrites
the stylesheets already in place, and has to know which token a colour was.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

ICONS = Path(__file__).resolve().parent / "assets" / "icons"
DEFAULT_ACCENT = "#3b7cf5"
_OLD_DEFAULT = "#00d4ff"                 # what an untouched config from before says

DARK = {
    "BG": "#0f1115", "DARK": "#12151a", "PANEL": "#171a21", "PANEL2": "#1d212a", "HOVER": "#262b36",
    "BAR_BG": "#2a303c", "BORDER": "#282d38", "BORDER_A": "#303643", "BORDER_B": "#3e4656",
    "TEXT_DIM": "#8790a2", "TEXT_MED": "#abb3c2", "TEXT": "#d7dce5", "WHITE": "#f4f6f9",
    "GREEN": "#46b981", "GREEN_D": "#2d7a55", "RED": "#ec6474", "MUTED_C": "#e96a7a",
    "ACC": "#e3934a", "ACC2": "#d6b04c", "SHADOW": "#000000",
}
LIGHT = {
    "BG": "#f6f7f9", "DARK": "#eff1f4", "PANEL": "#ffffff", "PANEL2": "#f8f9fb", "HOVER": "#e9ecf1",
    "BAR_BG": "#e3e7ed", "BORDER": "#e0e4ea", "BORDER_A": "#d6dbe3", "BORDER_B": "#bfc6d2",
    "TEXT_DIM": "#636b7b", "TEXT_MED": "#4a5261", "TEXT": "#272c36", "WHITE": "#0d1016",
    "GREEN": "#14794a", "GREEN_D": "#8cc7a9", "RED": "#c22f48", "MUTED_C": "#c02d4d",
    "ACC": "#a9540f", "ACC2": "#836205", "SHADOW": "#1b2333",
}

_setting = "auto"
_accent = DEFAULT_ACCENT


# ── colour arithmetic ───────────────────────────────────────────────────────

def rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def _hex(c) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02x}" for v in c)


def mix(a: str, b: str, t: float) -> str:
    """`a` with `t` of `b` in it."""
    return _hex(x + (y - x) * t for x, y in zip(rgb(a), rgb(b)))


def _luminance(h: str) -> float:
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(v) for v in rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    x, y = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def _until_readable(colour: str, on: str, towards: str, ratio: float = 4.5) -> str:
    for step in range(21):
        c = mix(colour, towards, step / 20)
        if contrast(c, on) >= ratio:
            return c
    return towards


# ── choosing ────────────────────────────────────────────────────────────────

def valid(colour: str) -> bool:
    return bool(re.fullmatch(r"#[0-9a-fA-F]{6}", str(colour or "").strip()))


def configure(setting: str | None = None, accent: str | None = None) -> None:
    """`setting` is auto, light or dark; `accent` any #rrggbb."""
    global _setting, _accent
    if setting is not None:
        _setting = setting if setting in ("auto", "light", "dark") else "auto"
    if accent is not None and valid(accent):
        accent = accent.strip().lower()
        _accent = DEFAULT_ACCENT if accent == _OLD_DEFAULT else accent


def setting() -> str:
    return _setting


def accent() -> str:
    return _accent


def system_is_dark() -> bool:
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is not None:
            scheme = app.styleHints().colorScheme()
            if scheme != Qt.ColorScheme.Unknown:
                return scheme == Qt.ColorScheme.Dark
    except Exception:
        pass
    return True


def mode() -> str:
    return _setting if _setting != "auto" else ("dark" if system_is_dark() else "light")


def tokens(which: str | None = None, accent_colour: str | None = None) -> dict[str, str]:
    which = which or mode()
    t = dict(DARK if which == "dark" else LIGHT)
    raw = accent_colour or _accent
    if which == "dark":
        pri = _until_readable(raw, t["PANEL2"], "#ffffff")
        t.update(PRI=pri, PRI_DIM=mix(pri, t["PANEL"], 0.42), PRI_GHO=mix(t["PANEL"], pri, 0.16))
    else:
        pri = _until_readable(raw, t["DARK"], "#000000")
        t.update(PRI=pri, PRI_DIM=mix(pri, t["PANEL"], 0.45), PRI_GHO=mix(t["PANEL"], pri, 0.10))
    # Filled buttons: the accent itself, with whichever of black and white reads on it.
    t["FILL"] = _until_readable(raw, "#fefefe", "#000000") if contrast(raw, "#ffffff") >= 2.4 else raw
    t["ON_FILL"] = "#fefefe" if contrast(t["FILL"], "#fefefe") >= 4.5 else "#0b0d11"
    # A neutral accent (grey, black) can land on another token: keep them apart.
    seen: set[str] = set()
    for k, v in t.items():
        while v in seen:
            r, g, b = rgb(v)
            v = _hex((r, g, b + 1 if b < 255 else b - 3))
        seen.add(v)
        t[k] = v
    return t


def swapper(old: dict[str, str], new: dict[str, str]):
    """A function that turns text styled with `old` into text styled with `new`:
    "#rrggbb" and "r,g,b" alike, all in one pass so nothing is replaced twice."""
    table = {}
    for k, o in old.items():
        n = new.get(k, o)
        if o != n:
            table[o.lower()] = n
            table[",".join(map(str, rgb(o)))] = ",".join(map(str, rgb(n)))
    if not table:
        return lambda s: s
    pattern = re.compile("|".join(sorted((re.escape(k) + r"(?![0-9a-f])" for k in table), key=len, reverse=True)), re.I)
    return lambda s: pattern.sub(lambda m: table[m.group(0).lower()], s)


def web_vars() -> str:
    """JavaScript that gives a page the same colours: --bg, --panel, --text, ...
    and data-theme on <html> for the few things that need to know which."""
    names = {"BG": "bg", "DARK": "dark", "PANEL": "panel", "PANEL2": "panel2", "HOVER": "hover", "BORDER": "line",
             "BORDER_B": "line2", "TEXT": "text", "TEXT_DIM": "dim", "TEXT_MED": "med", "WHITE": "strong", "PRI": "pri",
             "PRI_GHO": "ghost", "FILL": "fill", "ON_FILL": "onfill", "GREEN": "green", "RED": "red", "ACC": "amber"}
    t = tokens()
    sets = "".join(f"s.setProperty('--{css}','{t[k]}');" for k, css in names.items())
    return (f"(()=>{{const e=document.documentElement,s=e.style;{sets}e.dataset.theme='{mode()}';"
            "window.dispatchEvent(new Event('themechange'));})()")


class C:
    """The colours in use right now. They change with the theme: read them when
    painting, not once at import."""


def load() -> None:
    for k, v in tokens().items():
        setattr(C, k, v)


# ── icons ───────────────────────────────────────────────────────────────────

@lru_cache(maxsize=256)
def svg(name: str) -> str:
    try:
        return (ICONS / f"{name}.svg").read_text(encoding="utf-8")
    except OSError:
        return (ICONS / "circle-help.svg").read_text(encoding="utf-8")


def paint_icon(p, rect, name: str, colour, weight: float = 1.75) -> None:
    """Draw an icon into `rect` with an open QPainter. `colour`: "#rrggbb" or QColor."""
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QColor
    c = QColor(colour)
    r = _renderer(name, c.name(), weight)
    p.save()
    p.setOpacity(p.opacity() * c.alphaF())
    side = min(rect.width(), rect.height())
    r.render(p, QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side))
    p.restore()


@lru_cache(maxsize=512)
def _renderer(name: str, colour: str, weight: float):
    from PyQt6.QtCore import QByteArray
    from PyQt6.QtSvg import QSvgRenderer
    text = svg(name).replace("currentColor", colour).replace('stroke-width="2"', f'stroke-width="{weight}"')
    return QSvgRenderer(QByteArray(text.encode()))


def pixmap(name: str, colour: str, size: int = 16, ratio: float = 2.0):
    from PyQt6.QtCore import QRectF, Qt
    from PyQt6.QtGui import QPainter, QPixmap
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint_icon(p, QRectF(0, 0, size, size), name, colour)
    p.end()
    return pm


def icon(name: str, colour: str, size: int = 16):
    from PyQt6.QtGui import QIcon
    return QIcon(pixmap(name, colour, size, 3.0))


_dressed: dict[int, tuple] = {}


def set_icon(widget, name: str, token: str = "TEXT_MED", size: int = 16):
    """Give a button (icon) or label (pixmap) an icon that follows the theme."""
    import weakref

    from PyQt6.QtCore import QSize
    colour = tokens()[token]
    if hasattr(widget, "setIcon"):
        widget.setIcon(icon(name, colour, size))
        widget.setIconSize(QSize(size, size))
    else:
        widget.setPixmap(pixmap(name, colour, size))
    _dressed[id(widget)] = (weakref.ref(widget), name, token, size)
    return widget


def refresh_icons() -> None:
    for key, (ref, name, token, size) in list(_dressed.items()):
        w = ref()
        try:
            if w is None:
                raise RuntimeError
            set_icon(w, name, token, size)
        except RuntimeError:                         # deleted by Qt
            _dressed.pop(key, None)


configure("dark")
load()
