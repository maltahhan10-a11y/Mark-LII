"""The hub's type: Rajdhani for labels, JetBrains Mono for data, Orbitron for
the wordmark. Loaded from orb3d/fonts (shared with the web pages) on first
use -- which is always after the QApplication exists, since only widgets
ask. Missing files fall back to system faces rather than failing."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtGui import QFont, QFontDatabase

_DIR = Path(__file__).resolve().parent / "orb3d" / "fonts"
UI, MONO, DISPLAY = "Rajdhani", "JetBrains Mono", "Orbitron"
_loaded = False


def load() -> None:
    global _loaded, UI, MONO, DISPLAY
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


def F(size: float, weight=None, mono: bool = False, display: bool = False) -> QFont:
    """A hub font. `size` is in the old Courier New scale; Rajdhani is
    condensed, so labels get two points more to read at the same width."""
    load()
    if mono:
        f = QFont(MONO)
        f.setPointSizeF(max(6.0, size))
    elif display:
        f = QFont(DISPLAY)
        f.setPointSizeF(max(6.0, size))
    else:
        f = QFont(UI)
        f.setPointSizeF(size + 2)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 106)
    if weight is not None:
        f.setWeight(weight)
    elif not mono:
        f.setWeight(QFont.Weight.DemiBold)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f
