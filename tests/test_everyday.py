"""Everyday sentences understood at once, and what must still ask, wait or be left alone."""
from datetime import datetime

import pytest

from core.commands import compound, direct, prepare, registry, words
from core.commands.addressed import strip_name
from core.fast import apps, links, notes
from core.voice import ears
from tools import everyday_bench as bench


@pytest.fixture(autouse=True)
def _world(monkeypatch, tmp_path):
    for mod, names in ((apps, ("_apps", "_read_at")), (notes, ("titles",)), (words, ("contacts",))):
        for n in names:
            monkeypatch.setattr(mod, n, getattr(mod, n))         # put back afterwards
    monkeypatch.setattr(links, "STORE", tmp_path / "links.json")
    monkeypatch.setattr(direct, "now", lambda: datetime(2026, 12, 25, 22, 0))
    bench.world()


def test_everyday_sentences_need_no_model():
    r = bench.score(bench.LINES)
    assert not r["wrong"] and not r["later"] and not r["lost"]
    fresh = bench.score(bench.FRESH)
    assert not fresh["wrong"] and fresh["right"] >= 58


@pytest.mark.parametrize("said", bench.NOT + bench.FRESH_NOT)
def test_talk_is_left_alone(said):
    assert direct.match(said) is None


@pytest.mark.parametrize("said, want", bench.SEVERAL)
def test_several_requests(said, want):
    assert compound.split(said) == want


def test_every_rule_points_at_a_real_skill():
    for name in (*direct._EXACT, *direct._LOOSE, *(s for _t, s, _a in bench.LINES + bench.FRESH)):
        assert registry.get(name) is not None, name


def test_every_page_exists():
    import ui
    assert set(direct.PAGES.values()) <= set(ui.MainWindow.section_names())


def test_nothing_with_words_of_its_own_starts_early():
    """More of the sentence may follow: "it's too loud in here", "play drake ... on youtube", "text mum I'll be late ... tonight"."""
    for said in ("it's too loud", "play drake", "text mum i'll be late", "type hello", "remind me to stretch in an hour", "open the planner", "when i do a thumbs up play my music"):
        assert direct.match(said) is not None, said
        assert not direct.complete(said) and not ears.is_command(said), said
    assert ears.is_command("mute my pc") and direct.complete("turn it up")


def test_things_with_two_directions_go_the_way_that_was_said():
    def how(said):
        m = direct.match(said)
        return prepare.ready(*registry.get(m.skill).call(m.args), said)[1]
    assert how("mute my pc")["action"] == "mute" and how("unmute")["action"] == how("turn the sound on")["action"] == "unmute"
    assert how("turn the sound off")["action"] == "mute"
    assert how("switch to light mode")["value"] == "light" and how("put my pc in dark mode")["value"] == "dark" and how("turn off dark mode")["value"] == "light"
    assert how("turn the wifi on")["value"] == "on" and how("turn off the wifi")["value"] == "off" and "value" not in how("toggle the wifi")


def test_times_that_could_be_the_wrong_day():
    assert direct.match("wake me up tomorrow at 7").args == {"time": "07:00"}        # it is ten at night: the next seven is tomorrow's
    direct.now = lambda: datetime(2026, 12, 25, 5, 0)
    assert direct.match("wake me up tomorrow at 7") is None                          # at five in the morning it is today's
    assert direct.match("wake me up at 7").args == {"time": "07:00"}
    assert prepare.stamp("tonight at 9", datetime(2026, 12, 25, 8, 0)) == "2026-12-25 21:00"
    assert prepare.stamp("in an hour", datetime(2026, 12, 25, 8, 0)) == "2026-12-25 09:00"


def test_his_name_can_be_part_of_the_request():
    assert strip_name("Jarvis, use the Jarvis voice") == "use the jarvis voice"
    assert strip_name("open Jarvis settings") == "open jarvis settings"
    assert strip_name("hey Jarvis open settings") == "open settings"
    assert strip_name("change your voice to Jarvis") == "change your voice to jarvis"


def test_only_somebody_known_is_written_to():
    assert direct.match("text sarah i'm late").args == {"to": "sarah", "message": "i'm late"}
    assert direct.match("text bob i'm late") is None
