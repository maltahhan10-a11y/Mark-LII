"""Settings → Controls & Hotkeys: the registry, the event tap's matching, and
the page's record / clear / conflict flow. Key events are built but never
posted, and the page runs offscreen."""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from core import shortcuts as sc
from core import hotkey


# ── registry ───────────────────────────────────────────────────────────────
def test_defaults_are_valid_and_unique():
    b = sc.bindings({})
    assert set(b) == set(sc.IDS)
    assert all(sc.validate(c) == "" for c in b.values())
    assert sc.conflicts(b) == {}
    assert b["ask"] == "alt+space" and b["orb"] == "ctrl+alt+o"


def test_saved_overrides_disable_and_legacy_key():
    b = sc.bindings({"hotkeys": {"orb": "", "glow": "Cmd+Shift+G", "camera": "j"}, "ask_hotkey": "ctrl+space"})
    assert b["orb"] == ""                       # disabled
    assert b["glow"] == "shift+cmd+g"           # normalised
    assert b["camera"] == ""                    # invalid (no modifier) is dropped, not bound
    assert b["ask"] == "ctrl+space"             # the older single setting still counts


def test_validation_rules():
    assert sc.validate("") == ""
    assert "modifier" in sc.validate("k")
    assert sc.validate("f5") == ""              # function keys may stand alone
    assert "Shift" in sc.validate("shift+k")
    assert "reserved" in sc.validate("cmd+c")
    assert sc.validate("nonsense+q")


def test_pretty_and_switches():
    assert sc.pretty("ctrl+alt+shift+m") == "⌃⌥⇧M"
    assert sc.pretty("cmd+minus") == "⌘-"
    assert sc.switch({}, "orb_enabled") is True
    assert sc.switch({"glow_enabled": False}, "glow_enabled") is False
    assert sc.mute_mode({"mute_mode": "bogus"}) == "toggle"


# ── the event tap's matching (real CGEvents, never posted) ─────────────────
Quartz = pytest.importorskip("Quartz")


def _ev(code, down, flags=0):
    ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
    Quartz.CGEventSetFlags(ev, flags)
    return ev


def test_hub_matches_swallows_and_reports_release():
    got = []
    hub = hotkey.HotkeyHub(lambda n: got.append(("down", n)), lambda n: got.append(("up", n)))
    hub.rebind({"orb": "ctrl+alt+o", "mute": "ctrl+alt+m"})
    ctl_alt = Quartz.kCGEventFlagMaskControl | Quartz.kCGEventFlagMaskAlternate
    o = hotkey.KEYCODES["o"]
    assert hub._handle(None, Quartz.kCGEventKeyDown, _ev(o, True, ctl_alt), None) is None     # swallowed
    plain = _ev(o, True, 0)
    assert hub._handle(None, Quartz.kCGEventKeyDown, plain, None) is plain                     # typing passes
    assert hub._handle(None, Quartz.kCGEventKeyUp, _ev(o, False, 0), None) is None              # its release too
    time.sleep(0.1)
    assert ("down", "orb") in got and ("up", "orb") in got


def test_hub_suspended_and_rebound():
    got = []
    hub = hotkey.HotkeyHub(got.append)
    hub.rebind({"orb": "ctrl+alt+o"})
    ctl_alt = Quartz.kCGEventFlagMaskControl | Quartz.kCGEventFlagMaskAlternate
    ev = _ev(hotkey.KEYCODES["o"], True, ctl_alt)
    hub.suspended = True
    assert hub._handle(None, Quartz.kCGEventKeyDown, ev, None) is ev
    hub.suspended = False
    hub.rebind({})
    assert hub._handle(None, Quartz.kCGEventKeyDown, ev, None) is ev
    time.sleep(0.05)
    assert got == []


_APP = None


# ── the page ───────────────────────────────────────────────────────────────
@pytest.fixture
def page():
    from PyQt6.QtWidgets import QApplication
    global _APP
    _APP = QApplication.instance() or QApplication([])      # held, or it is collected under the widget
    from hub_controls import ControlsPage
    changes, recs = [], []
    p = ControlsPage({}, on_change=lambda k, v: changes.append((k, v)), on_record=recs.append)
    yield p, changes, recs
    p.deleteLater()


def _key(k, mods):
    from PyQt6.QtCore import QEvent
    from PyQt6.QtGui import QKeyEvent
    return QKeyEvent(QEvent.Type.KeyPress, k, mods)


def test_record_a_new_combo(page):
    from PyQt6.QtCore import Qt
    p, changes, recs = page
    p._start_record("orb")
    assert recs == [True] and p._caps["orb"].text() == "press keys…"
    # Qt on macOS: MetaModifier is the Control key, AltModifier is Option
    p.keyPressEvent(_key(Qt.Key.Key_P, Qt.KeyboardModifier.MetaModifier | Qt.KeyboardModifier.AltModifier))
    assert p.binds["orb"] == "ctrl+alt+p"
    assert changes[-1] == ("hotkeys", p.binds)
    assert recs == [True, False]
    assert p._caps["orb"].text() == "⌃⌥P"


def test_bare_key_is_refused_and_backspace_disables(page):
    from PyQt6.QtCore import Qt
    p, changes, _ = page
    p._start_record("glow")
    p.keyPressEvent(_key(Qt.Key.Key_G, Qt.KeyboardModifier.NoModifier))
    assert p.binds["glow"] == "ctrl+alt+g" and not changes      # unchanged
    p._start_record("glow")
    p.keyPressEvent(_key(Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier))
    assert p.binds["glow"] == "" and p._caps["glow"].text() == "—"


def test_taking_a_used_combo_moves_it(page):
    p, _, _ = page
    p._set("look", "ctrl+alt+o")                # the orb's key
    assert p.binds["look"] == "ctrl+alt+o" and p.binds["orb"] == ""
    assert "moved" in p._msg.text()
    p._reset_all()
    assert p.binds == sc.DEFAULTS


def test_switches_and_mute_mode_report(page):
    p, changes, _ = page
    p._switches["glow_enabled"].setChecked(False)
    p._pick("mute_mode", "hold_talk")
    assert ("glow_enabled", False) in changes and ("mute_mode", "hold_talk") in changes
    assert "hold the key" in p._mute_hint.text()
