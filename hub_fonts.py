"""The hub's type: the Mac's own typeface for words, JetBrains Mono for codes.

Rajdhani and Orbitron, the old look, are still there as the "rajdhani" font
choice (hub_theme). They load from orb3d/fonts on first use, which is always
after the QApplication exists, since only widgets ask. Missing files fall back
to system faces rather than failing.
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtGui import QFont, QFontDatabase

import hub_theme as T

_DIR = Path(__file__).resolve().parent / "orb3d" / "fonts"
UI, MONO, DISPLAY = "Rajdhani", "JetBrains Mono", "Orbitron"
SYSTEM = ".AppleSystemUIFont"
_loaded = False


def load() -> None:
    global _loaded, UI, MONO, DISPLAY, SYSTEM
    if _loaded:
        return
    _loaded = True
    families: set[str] = set()
    for path in sorted(_DIR.glob("*.ttf")):
        fid = QFontDatabase.addApplicationFont(str(path))
        if fid >= 0:
            families.update(QFontDatabase.applicationFontFamilies(fid))
    if UI not in families:
        UI = "Avenir Next Condensed"
    if MONO not in families:
        MONO = "Menlo"
    if DISPLAY not in families:
        DISPLAY = UI
    SYSTEM = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family() or SYSTEM


def _digits(f: QFont) -> None:
    """Figures of one width, so a clock or a percentage does not jitter."""
    try:
        f.setFeature(QFont.Tag("tnum"), 1)
    except Exception:                                          # Qt older than 6.7
        pass


def F(size: float, weight=None, mono: bool = False, display: bool = False) -> QFont:
    """A hub font. `size` keeps the scale the panels were written in: 8 is a label, 9 is body text."""
    load()
    k = float(T.look["scale"])
    if T.look["font"] != "rajdhani":
        f = QFont(MONO if mono else SYSTEM)
        # The old sizes were for a condensed face at +2 points; the small end is lifted so nothing is under 9.5.
        f.setPointSizeF(max(9.5 if not mono else 9.0, size + (1.5 if mono else 3.0 if size < 11 else 2.0)) * k)
        f.setWeight(weight if weight is not None else QFont.Weight.DemiBold if display else QFont.Weight.Normal)
        if weight is not None and weight >= QFont.Weight.Bold:
            f.setWeight(QFont.Weight.DemiBold)                 # SF's semibold carries as much as Rajdhani's bold
        if not mono:
            _digits(f)
        return f
    if mono:
        f = QFont(MONO); f.setPointSizeF(max(6.0, size) * k)
    elif display:
        f = QFont(DISPLAY); f.setPointSizeF(max(6.0, size) * k)
    else:
        f = QFont(UI); f.setPointSizeF((size + 2) * k)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 106)
    if weight is not None:
        f.setWeight(weight)
    elif not mono:
        f.setWeight(QFont.Weight.DemiBold)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def fit(widget, size: float, weight=None, mono: bool = False) -> None:
    """setFont that is done again when the text size or typeface setting changes."""
    T.fonts[widget] = (size, weight, mono)
    widget.setFont(F(size, weight, mono=mono))


def _refit() -> None:
    for w, (size, weight, mono) in list(T.fonts.items()):
        try:
            w.setFont(F(size, weight, mono=mono))
        except RuntimeError:                                   # deleted under us
            pass


T.refit = _refit
