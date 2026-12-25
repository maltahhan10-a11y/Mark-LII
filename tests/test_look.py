"""The look: readable in both modes, no emoji, and one reactor everywhere."""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u23E9-\u23FA\uFE0F]")


@pytest.fixture
def look():
    import theme
    before = theme.setting(), theme.accent()
    yield theme
    theme.configure(*before)


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("accent", ["", "#3b7cf5", "#ffee00", "#101010", "#ffffff", "#d0334a", "#2f9e6b"])
def test_text_is_readable_whatever_the_accent(look, mode, accent):
    look.configure(mode, accent)
    t = look.tokens()
    assert look.mode() == mode
    for text in ("TEXT", "WHITE", "TEXT_MED", "TEXT_DIM", "PRI", "RED", "GREEN"):
        for ground in ("BG", "PANEL"):
            assert look.contrast(t[text], t[ground]) >= 4.5, (text, ground)
    assert look.contrast(t["ON_FILL"], t["FILL"]) >= 4.5


def test_an_untouched_old_accent_becomes_the_new_default(look):
    look.configure("dark", "#00d4ff")
    assert look.accent() == look.DEFAULT_ACCENT


def test_every_icon_the_interface_names_exists():
    have = {f.stem for f in (ROOT / "assets" / "icons").glob("*.svg")}
    for f in ROOT.glob("*.py"):
        for name in re.findall(r'(?:icon|set_icon|paint_icon)\([^()]*?"([a-z]+(?:-[a-z0-9]+)+)"', f.read_text("utf-8")):
            assert name in have, f"{f.name}: {name}"


def test_no_emoji_in_anything_people_see():
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    bad = []
    for name in files:
        if not re.search(r"\.(py|js|html|css|md|txt)$", name) or re.search(r"min\.js|maplibre|katex|^tests/|^docs/|^core/remote/|^ios/", name):
            continue
        for n, line in enumerate((ROOT / name).read_text("utf-8", "replace").splitlines(), 1):
            if EMOJI.search(line) and not line.lstrip().startswith(("#", "//")) and "drop it on the" not in line:
                bad.append(f"{name}:{n}: {line.strip()[:80]}")
    assert not bad, "\n".join(bad)


def test_the_reactor_ships_with_everything_it_loads():
    for page in ("orb", "hub", "icon"):
        html = (ROOT / "orb3d" / f"{page}.html").read_text("utf-8")
        for src in re.findall(r'(?:src=|url\()"?([\w./-]+)', html):
            assert (ROOT / "orb3d" / src).exists(), (page, src)
    for layer in ("metal", "light", "hot"):
        assert (ROOT / "assets" / "reactor" / f"{layer}.png").stat().st_size > 10_000
    ignored = subprocess.run(["git", "check-ignore", "assets/reactor/metal.png", "orb3d/stage.js"], cwd=ROOT, capture_output=True, text=True)
    assert not ignored.stdout, "git would leave these out of the installer: " + ignored.stdout
    from dashboard.phone import ORB_FILES
    assert {"three.min.js", "fx.js", "reactor.js"} <= set(ORB_FILES)


def test_the_painted_reactor_shows_state(look):
    from PyQt6.QtGui import QColor, QImage, QPainter
    from PyQt6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import presence

    def shot(**kw):
        im = QImage(200, 200, QImage.Format.Format_RGB32)
        im.fill(QColor("#0f1115"))
        p = QPainter(im)
        presence.paint(p, 100, 100, 70, "#24b8ff", **kw)
        p.end()
        c = [im.pixelColor(x, y) for x in range(40, 160, 5) for y in range(40, 160, 5)]
        return sum(k.blue() for k in c) / len(c), sum(k.red() for k in c) / len(c)
    awake, asleep, muted = shot(state="LISTENING"), shot(state="SLEEPING"), shot(state="LISTENING", muted=True)
    assert awake[0] > asleep[0] + 15
    assert muted[1] > muted[0]


@pytest.mark.parametrize("height", [500, 560, 640, 760, 1000])
def test_every_page_is_in_reach_on_a_short_screen(height):
    from PyQt6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import hub_nav
    rail = hub_nav.NavRail()
    rail.resize(rail.width(), height)
    rail.unfold(True)
    assert sum(kind == "item" for kind, *_x in rail._rows()) == sum(len(items) for _g, items in hub_nav.GROUPS)
    bottom = max(r.bottom() for kind, *_x, r in rail._rows() if kind == "item")
    assert bottom <= height - (58 if rail._vitals_fit() else 2)


def test_an_old_saved_copy_of_the_metal_is_not_a_choice(monkeypatch):
    from memory import config_manager as cm
    monkeypatch.setattr(cm, "load_api_keys", lambda: {"reactor_colors": {"copper": "#c46a30", "steel": "#abcdef"}})
    parts = cm.get_reactor_colors()
    assert parts["copper"] == cm.REACTOR_DEFAULTS["copper"] and parts["steel"] == "#abcdef"
