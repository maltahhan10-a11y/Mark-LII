"""What the start-up screen (its own process, no Qt) and the hub must agree on.

Where the orb is, and which accent a theme uses. Both read this one place, so the
start-up rings are drawn round the orb itself and in the colour it will have.
Pure Python: core/boot_screen.py imports it before anything heavy.
"""
from __future__ import annotations

ORB_SIZE = 168          # the orb window's square, at scale 1; the reactor is inset in it
ORB_FOOT = 46           # the status strip under it
ORB_INSET = 16          # the reactor's edge from the window's
MARGIN_X, MARGIN_Y = 28, 40                     # the default spot: this far in from the bottom-right corner
SCALE_MIN, SCALE_MAX = 0.55, 2.6

THEME_ACCENT = {"graphite": "#6cb2eb", "midnight": "#7f9cff", "carbon": "#d4d7de", "pine": "#5fc49a", "ember": "#e89a62",
                "paper": "#2563d6", "classic": "#00d4ff"}
OLD_DEFAULT = "#00d4ff"
HELIX_CYAN = "#38e8ff"                          # what the Helix Core glows unless the user picked an accent of their own


def accent(cfg: dict) -> str:
    """The accent the hub will use: the one chosen, else the theme's own."""
    theme = cfg.get("ui_theme") if cfg.get("ui_theme") in THEME_ACCENT else "graphite"
    chosen = str(cfg.get("ui_color") or "").lower()
    if len(chosen) == 7 and chosen.startswith("#") and (chosen != OLD_DEFAULT or "ui_theme" in cfg):
        return chosen
    return THEME_ACCENT[theme]


def glow(colour: str, style: str = "exploded") -> str:
    """The reactor's own light. The Helix Core has its cyan; an accent that is not just a theme's default replaces it."""
    c = str(colour or "").lower()
    return HELIX_CYAN if style == "exploded" and (c in THEME_ACCENT.values() or not c) else colour


def scale(raw) -> float:
    try:
        return min(SCALE_MAX, max(SCALE_MIN, float(raw or 1)))
    except (TypeError, ValueError):
        return 1.0


def orb_origin(pos, s: float, area: tuple[float, float, float, float]) -> tuple[int, int]:
    """Top-left of the orb's window, kept inside `area` (x, y, w, h: the screen minus menu bar and Dock).

    `pos` is what was saved when it was last moved; nothing saved means the bottom-right corner."""
    ax, ay, aw, ah = area
    w, h = ORB_SIZE * s, (ORB_SIZE + ORB_FOOT) * s
    if isinstance(pos, (list, tuple)) and len(pos) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in pos):
        x, y = float(pos[0]), float(pos[1])
    else:
        x, y = ax + aw - w - MARGIN_X, ay + ah - h - MARGIN_Y
    return int(round(max(ax, min(x, ax + aw - w)))), int(round(max(ay, min(y, ay + ah - h))))


def orb_centre(pos, raw_scale, area) -> tuple[float, float, float]:
    """(x, y, radius) of the reactor itself, in the same coordinates as `area`."""
    s = scale(raw_scale)
    x, y = orb_origin(pos, s, area)
    return x + ORB_SIZE * s / 2, y + ORB_SIZE * s / 2, (ORB_SIZE / 2 - ORB_INSET) * s
