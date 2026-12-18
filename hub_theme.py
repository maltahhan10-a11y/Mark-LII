"""One place for how JARVIS looks: colours, type size, corners, density.

A theme is ten colours. Everything else (the accent's dim and tinted versions,
the names older panels use) is worked out from those, so a new theme is one
line in THEMES and a new accent is one colour. Surfaces are neutral; the accent
is kept for what is selected, live or pressable.

    C.PRI, C.TEXT ...          read at paint time, so painted panels follow a change
    css(widget, lambda: ...)   a stylesheet that is written again when the look changes
    set_look(theme=..., ...)   change it, everywhere, now

Saved in api_keys.json as ui_theme, ui_color, ui_scale, ui_density, ui_corners,
ui_font, ui_motion, ui_backdrop, ui_side, ui_labels.
"""
from __future__ import annotations

import json
import weakref
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QColor

CONFIG = Path(__file__).resolve().parent / "config" / "api_keys.json"
OLD_DEFAULT = "#00d4ff"                  # the accent every install was saved with before themes existed

#            page       sunken     surface    raised     line       line 2     text       text 2     text 3     accent
THEMES = {
    "graphite": ("#101215", "#0b0d0f", "#16191d", "#1e2227", "#282d34", "#3a414a", "#e9ebee", "#a8afb9", "#727b87", "#6cb2eb"),
    "midnight": ("#0c111d", "#080c15", "#121929", "#1a2338", "#243049", "#35456a", "#e6ebf7", "#a3b0cb", "#6a789a", "#7f9cff"),
    "carbon":   ("#050506", "#000000", "#0d0d0f", "#161619", "#222226", "#36363c", "#f1f1f3", "#a9a9b1", "#70707a", "#d4d7de"),
    "pine":     ("#0e1311", "#090d0b", "#141b18", "#1b2420", "#26312c", "#38473f", "#e7ece9", "#a4b1aa", "#6d7c74", "#5fc49a"),
    "ember":    ("#141110", "#0e0c0b", "#1b1715", "#241f1c", "#312a26", "#483e38", "#efeae6", "#b6aca4", "#80756d", "#e89a62"),
    "paper":    ("#f4f5f7", "#e9ebef", "#fdfdfe", "#ffffff", "#dde0e6", "#c2c8d1", "#171a1f", "#4b535e", "#7a838f", "#2563d6"),
    "classic":  ("#00060a", "#000d14", "#010d14", "#010f18", "#0d3347", "#1a5c7a", "#d8f8ff", "#5ab8cc", "#3a8a9a", "#00d4ff"),
}
NAMES = {"graphite": "Graphite", "midnight": "Midnight", "carbon": "Carbon", "pine": "Pine", "ember": "Ember",
         "paper": "Paper (light)", "classic": "Classic neon"}
ACCENTS = ("#6cb2eb", "#7f9cff", "#a78bfa", "#5fc49a", "#d9b45b", "#e89a62", "#e4717a", "#d4d7de")
DEFAULTS = {"theme": "graphite", "accent": "", "scale": 1.0, "density": "comfortable", "corners": "soft", "font": "system",
            "motion": "full", "backdrop": "clean", "side": "right", "labels": True}
CHOICES = {"density": ("comfortable", "compact"), "corners": ("square", "soft", "round"), "font": ("system", "rajdhani"),
           "motion": ("full", "calm"), "backdrop": ("clean", "grid"), "side": ("right", "left")}
KEYS = {"theme": "ui_theme", "accent": "ui_color", **{k: f"ui_{k}" for k in DEFAULTS if k not in ("theme", "accent")}}


def mix(a: str, b: str, t: float) -> str:
    """`a` moved a fraction `t` of the way to `b`."""
    x, y = QColor(a), QColor(b)
    f = lambda p, q: round(p + (q - p) * t)                    # noqa: E731
    return f"#{f(x.red(), y.red()):02x}{f(x.green(), y.green()):02x}{f(x.blue(), y.blue()):02x}"


def luminance(h: str) -> float:
    c = QColor(h)
    lin = lambda v: v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4     # noqa: E731
    return .2126 * lin(c.redF()) + .7152 * lin(c.greenF()) + .0722 * lin(c.blueF())


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def readable(colour: str, on: str, want: float = 4.5) -> str:
    """`colour`, moved towards white or black just until it can be read on `on`."""
    towards = "#ffffff" if luminance(on) < .4 else "#000000"
    for k in range(0, 21):
        c = mix(colour, towards, k / 20)
        if contrast(c, on) >= want:
            return c
    return towards


class C:
    """The live palette. The short names are the old ones; every panel reads them."""


def palette(theme: str, accent: str = "") -> dict[str, str]:
    bg, sunk, surf, raised, line, line2, text, text2, text3, own = THEMES.get(theme, THEMES["graphite"])
    light = luminance(bg) > .4
    acc = accent or own
    return _distinct({
        "BG": bg, "DARK": sunk, "PANEL": surf, "PANEL2": raised, "BORDER": line, "BORDER_B": line2, "BORDER_A": mix(line, line2, .3),
        "TEXT": text, "TEXT_MED": text2, "TEXT_DIM": text3, "WHITE": text if light else mix(text, "#ffffff", .5),
        "PRI": readable(acc, surf, 4.5 if light else 3.6), "PRI_DIM": mix(acc, bg, .45), "PRI_GHO": mix(surf, acc, .14),
        "ON_PRI": "#ffffff" if luminance(acc) < .32 else "#0b0d0f", "BAR_BG": mix(surf, line2, .45), "SHADOW": mix(sunk, "#000000", .6),
        "ACC": "#c2571c" if light else "#e0915c", "ACC2": "#96690b" if light else "#d8b25c",
        "GREEN": "#1b7f4f" if light else "#58b98a", "GREEN_D": "#5a9c7d" if light else "#3b8462",
        "RED": "#c23440" if light else "#e4717a", "MUTED_C": "#c2333f" if light else "#e4727a",
    })


def _distinct(p: dict[str, str]) -> dict[str, str]:
    """No two names share a colour: a live change swaps old for new by value in stylesheets that were written once."""
    seen: set[str] = set()
    for k, v in p.items():
        n = int(v[1:], 16)
        while f"#{n:06x}" in seen:
            n = n - 1 if n & 0xff else n + 1
        p[k] = f"#{n:06x}"
        seen.add(p[k])
    return p


class _Bus(QObject):
    changed = pyqtSignal()


bus = _Bus()
look: dict = dict(DEFAULTS)
_styled: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
fonts: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()      # widget -> (size, weight, mono), see hub_fonts.fit
refit = lambda: None                                                    # noqa: E731  (hub_fonts sets it)


def read_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def from_config(cfg: dict) -> dict:
    out = dict(DEFAULTS)
    for k, key in KEYS.items():
        v = cfg.get(key)
        if v is None or (k in CHOICES and v not in CHOICES[k]):
            continue
        out[k] = v
    if out["theme"] not in THEMES:
        out["theme"] = DEFAULTS["theme"]
    acc = str(out["accent"] or "").lower()
    if not QColor(acc).isValid() or (acc == OLD_DEFAULT and "ui_theme" not in cfg):
        acc = ""                                              # never chosen: the theme's own accent
    out["accent"] = acc
    try:
        out["scale"] = min(1.4, max(.8, float(out["scale"])))
    except (TypeError, ValueError):
        out["scale"] = 1.0
    return out


def _paint(new: dict) -> None:
    look.clear(); look.update(new)
    for k, v in palette(look["theme"], look["accent"]).items():
        setattr(C, k, v)


def current() -> dict[str, str]:
    return {k: v for k, v in vars(C).items() if not k.startswith("_")}


def css(widget, make) -> None:
    """Style `widget` with make() now, and again whenever the look changes."""
    _styled[widget] = make
    widget.setStyleSheet(make())


def set_look(**kw) -> None:
    """Change any of DEFAULTS' keys live. Saving is the caller's business (save_look)."""
    new = {**look, **{k: v for k, v in kw.items() if k in DEFAULTS}}
    if new == look:
        return
    old, retype = current(), any(new[k] != look[k] for k in ("scale", "font"))
    _paint(new)
    _recolour(old, current())
    if retype:
        refit()
    for w, make in list(_styled.items()):
        try:
            w.setStyleSheet(make())
        except RuntimeError:                                   # deleted under us
            pass
    bus.changed.emit()


def save_look(write) -> None:
    """write(key, value) for every setting that differs from the default, and for the theme always."""
    for k, key in KEYS.items():
        if k == "theme" or look[k] != DEFAULTS[k] or read_config().get(key) is not None:
            write(key, look[k])


def _recolour(old: dict[str, str], new: dict[str, str]) -> None:
    """Stylesheets written once (not through css) get their old colours swapped for the new ones."""
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance()
    pairs = [(old[k], new[k]) for k in old if k in new and old[k] != new[k]]
    if app is None or not pairs:
        return
    import re
    table = dict(pairs)
    rx = re.compile("|".join(re.escape(o) for o in table), re.I)
    for w in app.allWidgets():
        try:
            if w not in _styled:
                ss = w.styleSheet()
                s2 = rx.sub(lambda m: table[m.group(0).lower()], ss) if ss else ss
                if s2 != ss:
                    w.setStyleSheet(s2)
            w.update()
        except RuntimeError:
            pass


def radius(size: str = "m") -> int:
    """Corner radius in px: s (chips, fields), m (cards), l (sheets)."""
    return {"square": {"s": 2, "m": 3, "l": 4}, "soft": {"s": 6, "m": 9, "l": 12}, "round": {"s": 10, "m": 15, "l": 20}}[look["corners"]][size]


def pad(n: float) -> int:
    return round(n * (.78 if look["density"] == "compact" else 1))


def q(hexc: str, a: int = 255) -> QColor:
    c = QColor(hexc); c.setAlpha(a)
    return c


def rgba(hexc: str, a: float) -> str:
    """'#6cb2eb', .2 -> 'rgba(108,178,235,0.200)' for stylesheets."""
    c = QColor(hexc)
    return f"rgba({c.red()},{c.green()},{c.blue()},{a:.3f})"


def web_vars() -> str:
    """The look as JSON, for the web pages' setTheme()."""
    return json.dumps({**{k.lower(): v for k, v in current().items()}, "light": luminance(C.BG) > .4, "radius": radius("m"),
                       "backdrop": look["backdrop"], "calm": look["motion"] == "calm",
                       "font": "Rajdhani" if look["font"] == "rajdhani" else "system"})


_paint(from_config(read_config()))


def md_look() -> dict:
    """The theme's colours for hub_pet_render.md_html()."""
    return {"strong": C.TEXT, "code": C.TEXT, "link": C.PRI, "chip": C.PANEL2, "block": C.DARK}
