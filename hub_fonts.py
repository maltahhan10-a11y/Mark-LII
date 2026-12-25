"""The interface's type: Saira SemiCondensed for headings and readings, Inter for
everything that is read, JetBrains Mono for figures that have to line up. Loaded from orb3d/fonts (shared with the web pages) on first
use, which is always after the QApplication exists, since only widgets ask.
Missing files fall back to the system's own face rather than failing."""
from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtGui import QFont, QFontDatabase

_DIR = Path(__file__).resolve().parent / "orb3d" / "fonts"
UI, MONO, HEAD = "Inter", "JetBrains Mono", "Saira SemiCondensed"
_loaded = False
_USED = ("Inter-", "JetBrainsMono", "SairaSemiCondensed-")
_LARGE = 11                                      # from this size on, words are a heading or a reading


def load() -> None:
    global _loaded, UI, MONO, HEAD
    if _loaded:
        return
    _loaded = True
    families: set[str] = set()
    for path in sorted(_DIR.glob("*.ttf")):
        if path.name.startswith(_USED):
            fid = QFontDatabase.addApplicationFont(str(path))
            if fid >= 0:
                families.update(QFontDatabase.applicationFontFamilies(fid))
    if UI not in families:
        UI = "Segoe UI" if sys.platform == "win32" else "Helvetica Neue"
    if HEAD not in families:
        HEAD = UI
    if MONO not in families:
        MONO = "Consolas" if sys.platform == "win32" else "Menlo"


def F(size: float, weight=None, mono: bool = False, display: bool = False) -> QFont:
    """A font for the interface. `size` is in points on the scale the widgets
    were written in; nothing is ever smaller than 8 points."""
    load()
    head = not mono and (display or size >= _LARGE)
    f = QFont(MONO if mono else HEAD if head else UI)
    f.setPointSizeF(max(8.0, size + (0.0 if mono else 1.5 if head else 0.5)))
    if weight is None:
        weight = QFont.Weight.Medium if display else QFont.Weight.Normal
    elif weight >= QFont.Weight.DemiBold:            # one emphasis, used sparingly; large words need less of it
        weight = QFont.Weight.Medium if head else QFont.Weight.DemiBold
    f.setWeight(QFont.Weight(int(weight)))
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def fit(widget, size: float, weight=None, mono: bool = False) -> None:
    widget.setFont(F(size, weight, mono=mono))
