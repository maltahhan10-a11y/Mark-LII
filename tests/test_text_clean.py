"""No emoji in what JARVIS shows or says, and no new ones in the code."""
import io
import re
import tokenize
from pathlib import Path

import pytest

from core.text_clean import _RANGES, has_emoji, strip_emoji

ROOT = Path(__file__).resolve().parent.parent


def test_emoji_go_and_typography_stays():
    assert strip_emoji("Done ✅ — all set 🎉!") == "Done — all set!"
    assert strip_emoji("Warning ⚠️ be careful") == "Warning be careful"
    assert strip_emoji("👨‍👩‍👧 family and 🇸🇦 flag") == "family and flag"
    assert strip_emoji("Line one 😀\nLine two") == "Line one\nLine two"
    assert strip_emoji("🧠 JARVIS CORE") == "JARVIS CORE"
    assert strip_emoji("x ✅ ❌ y") == "x y"
    keep = "Price 5 € © 2026 ™ → ↔ ✓ ✕ ✗ ◈ ◉ ▶ ⌘K ⌥ ⇧ ✦ ▪ — “quotes” العربية"
    assert strip_emoji(keep) == keep and not has_emoji(keep)
    assert strip_emoji("") == "" and strip_emoji("plain ascii") == "plain ascii"


def test_table_matches_unicode_properties():
    regex = pytest.importorskip("regex")
    ext, pres = regex.compile(r"\p{Extended_Pictographic}"), regex.compile(r"\p{Emoji_Presentation}")
    typography = set("©®‼⁉™ℹ") | set(range(0x2194, 0x219A)) | {0x21A9, 0x21AA, 0x25AA, 0x25AB, 0x25B6, 0x25C0} | set(range(0x25FB, 0x25FF))
    covered = lambda cp: any(a <= cp <= b for a, b in _RANGES)
    for cp in range(0x2300, 0x110000):
        ch = chr(cp)
        if cp in typography:
            assert not covered(cp), hex(cp)
        elif ext.match(ch) or pres.match(ch):
            assert covered(cp), f"{hex(cp)} {ch} is an emoji and would get through"


def test_no_emoji_in_the_interface_or_its_messages():
    """Strings in the code (not comments) stay emoji-free; icons are Lucide, not characters."""
    skip = {"agent_team.py"}                                       # the owner's own work in progress, edited separately
    bad = []
    for path in sorted(ROOT.glob("*.py")) + sorted(ROOT.glob("*/*.py")):
        if path.name in skip or path.parts[len(ROOT.parts)] in ("venv", "vendor", "tests", "brain", "ios"):
            continue
        text = path.read_text(encoding="utf-8")
        if text.isascii():
            continue
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.STRING and has_emoji(tok.string):
                bad.append(f"{path.relative_to(ROOT)}:{tok.start[0]} {tok.string[:50]}")
    assert not bad, "\n".join(bad)


def test_every_icon_the_interface_names_exists():
    from hub_icons import available
    names = set()
    for f in ("hub_nav.py", "hub_skills.py", "hub_headsup.py", "hub_ask.py", "hub_planner.py", "hub_pet.py", "ui.py"):
        names |= set(re.findall(r'"icon:([a-z0-9-]+)"', (ROOT / f).read_text(encoding="utf-8")))
    names |= set(re.findall(r'(?:icon|pixmap|paint)\((?:p, )?"([a-z0-9-]+)"', "".join((ROOT / f).read_text(encoding="utf-8") for f in ("hub_pet.py", "hub_ask.py", "ui.py"))))
    assert names and not [n for n in names if not available(n)], sorted(n for n in names if not available(n))
    assert (ROOT / "orb3d/icons/lucide/LICENSE").read_text().startswith("ISC License")


def test_icons_render_in_the_requested_colour(tmp_path):
    from PyQt6.QtGui import QColor
    import hub_icons
    px = hub_icons.pixmap("timer", "#ff0000", 24, dpr=1.0)
    img = px.toImage()
    reds = [img.pixelColor(x, y) for x in range(24) for y in range(24) if img.pixelColor(x, y).alpha() > 200]
    assert reds and all(c.red() > 200 and c.green() < 60 for c in reds)


def test_prompts_forbid_emoji():
    assert "Never use emoji" in (ROOT / "core/prompt.txt").read_text(encoding="utf-8")
    from core import pet_agent
    assert "Never use emoji" in pet_agent.SYSTEM_ASK and "Never use emoji" in pet_agent.SYSTEM_DO
