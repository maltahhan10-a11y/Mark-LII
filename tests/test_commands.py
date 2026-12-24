"""From a sentence to an action: skills, direct commands, routing, recipes. No model, no app is touched."""
import json
import os
from datetime import date, datetime

import pytest

from core import budget
from core.commands import addressed, agent, context, direct, log, picker, prepare, recipes, registry, router, shortlist, words
from core.fast import flights, links, notes


@pytest.fixture(autouse=True)
def _own_files(monkeypatch, tmp_path):
    for mod, name in ((log, "FILE"), (recipes, "FILE"), (links, "STORE"), (notes, "STORE"), (budget, "FILE"), (words, "FIXES")):
        monkeypatch.setattr(mod, name, tmp_path / f"{mod.__name__}.json")
    monkeypatch.setattr(notes, "_index", {})
    monkeypatch.setattr(context, "take", lambda said="": context.Snapshot())
    monkeypatch.setattr(router.answer, "question", lambda said, turns, long=False: iter([f"answer to {said}"]))
    monkeypatch.setattr(router.answer, "from_result", lambda said, result, long=False: iter([result]))


@pytest.fixture
def ran(monkeypatch):
    calls = []
    results = {}

    def execute(tool, args):
        calls.append((tool, args))
        return results.get(tool, "Done.")
    r = router.Router(execute)
    r.calls, r.results = calls, results
    return r


# ── the registry ───────────────────────────────────────────────────────────
def test_every_skill_is_described_and_points_at_a_real_tool():
    from brain.schema import declarations
    real = {d["name"] for d in declarations()} | {"agent"}
    import ast
    from pathlib import Path
    for f in (Path(__file__).parent.parent / "plugins").glob("[a-z]*.py"):
        for node in ast.parse(f.read_text()).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "PLUGIN":
                real.add(next(v.value for k, v in zip(node.value.keys, node.value.values) if k.value == "name"))
    for s in registry.skills().values():
        assert s.tool in real, s.name
        assert s.examples and len(s.about) < 110, s.name


def test_check_rejects_what_a_model_gets_wrong():
    vol = registry.get("volume_set")
    assert registry.check(vol, {"value": "40"}) == {"value": 40}
    for bad in ({}, {"value": "loud"}, {"value": "unknown"}, "40"):
        with pytest.raises(registry.BadCall):
            registry.check(vol, bad)
    with pytest.raises(registry.BadCall):
        registry.check(registry.get("files_tidy"), {"path": "/etc"})


def test_shortlist_is_short_and_finds_the_skill():
    for said, want in (("turn the volume down", "volume_down"), ("what planes are flying over me", "planes_overhead"), ("set the thermostat to 21", "home_temperature")):
        got = [s.name for s in shortlist.pick(said)]
        assert want in got and len(got) <= 9


def test_what_usually_follows_is_offered_first():
    rows = [{"at": i, "skill": n} for i, n in enumerate(["open_app", "new_tab"] * 4)]
    assert log.usual_next("open_app", rows) == {"new_tab": 1.0}
    assert log.usual_next("mute", rows) == {}


# ── direct commands ────────────────────────────────────────────────────────
@pytest.mark.parametrize("said,skill,args", [
    ("Hey Jarvis, turn it up please", "volume_up", {}), ("volume 70 percent", "volume_set", {"value": 70}),
    ("set a timer for 12 minutes for the pasta", "timer_set", {"minutes": 12, "label": "pasta"}),
    ("wake me up at 6:45 on weekdays", "alarm_set", {"time": "06:45", "repeat": "weekdays"}),
    ("add eggs and bread to my groceries note", "note_add", {"title": "groceries", "text": "eggs and bread"}),
    ("search amazon for a usb c hub", "search_site", {"site": "amazon", "query": "a usb c hub"}),
    ("go to youtube.com", "open_site", {"site": "youtube.com"})])
def test_direct(said, skill, args):
    m = direct.match(said)
    assert (m.skill, m.args) == (skill, args)


@pytest.mark.parametrize("said", ["open the question of funding", "the volume at that concert was insane", "add this to my gym note",
                                  "what do you think of this design", ""])
def test_not_direct(said):
    assert direct.match(said) is None


def test_only_harmless_commands_start_early():
    assert direct.complete("mute")
    assert not direct.complete("lock my mac") and not direct.complete("set a timer for 10 minutes")


# ── is it for him, and is it a request ─────────────────────────────────────
def test_remarks_are_not_requests():
    from brain.bench import COMMANDS, NEGATIVES
    assert [c for c, _ in COMMANDS if addressed.remark(c)] == []
    assert sum(addressed.remark(n) for n in NEGATIVES) >= 20


def test_command_only_window():
    t = [100.0]
    w = addressed.Window(clock=lambda: t[0])
    assert addressed.for_jarvis("open notes, Jarvis", w)
    assert not addressed.for_jarvis("open notes", w)
    w.open()
    assert addressed.for_jarvis("open notes", w) and not addressed.for_jarvis("I think it's going to rain", w)
    t[0] += 9
    assert not addressed.for_jarvis("open notes", w)
    assert addressed.for_jarvis("yes", w, waiting=True)


# ── routing ────────────────────────────────────────────────────────────────
def test_direct_command_ends_in_a_sound(ran):
    o = ran.handle("Jarvis, mute")
    assert ran.calls == [("computer_settings", {"action": "mute"})] and o.say is None and o.sound == "done"


def test_nothing_is_sent_without_a_yes(ran, monkeypatch):
    monkeypatch.setattr(picker, "choose", lambda *a, **k: picker.Choice("text_send", {"to": "Sarah", "message": "I'm late"}, 1, "apple"))
    o = ran.handle("text Sarah I'm late")
    assert o.asked and "Sarah" in o.say and "I'm late" in o.say and ran.calls == []
    ran.handle("no")
    assert ran.calls == []
    ran.handle("text Sarah I'm late")
    ran.handle("yes")
    assert ran.calls == [("imessage", {"action": "send", "to": "Sarah", "message": "I'm late"})]


def test_a_new_command_is_not_taken_for_an_answer(ran):
    ran.results["flights"] = "[ASK] Where are you flying from?"
    assert ran.handle("search flights to london").asked
    ran.handle("mute")
    assert ran.calls[-1][0] == "computer_settings"
    ran.handle("search flights to london")
    ran.results["flights"] = "Flights RUH to LHR."
    ran.handle("riyadh")
    assert ran.calls[-1] == ("flights", {"request": "search flights to london from riyadh"})


def test_several_clear_commands_in_one_sentence(ran):
    ran.handle("mute and then take a screenshot")
    assert [a["action"] for _, a in ran.calls] == ["mute", "screenshot"]


def test_a_failed_action_is_said(ran):
    ran.results["computer_settings"] = "Could not set volume: no device"
    o = ran.handle("volume 30")
    assert not o.ok and "no device" in o.say


def test_general_questions_skip_the_picker(ran, monkeypatch):
    monkeypatch.setattr(picker, "choose", lambda *a, **k: pytest.fail("asked the picker"))
    assert ran.handle("how tall is mount everest").skill == "question"
    assert router.plain_question("who won the game last night") == "web"
    assert router.plain_question("what's on my calendar") == ""


def test_a_wrong_pick_is_retried_once_then_asked(monkeypatch):
    seen = []

    class Fake:
        def pick(self, said, skills, ctx=""):
            seen.append(ctx)
            return picker.Choice("volume_set", {}, 1, "fake")
    monkeypatch.setattr(picker, "backend", lambda name="": Fake())
    with pytest.raises(registry.BadCall):
        picker.choose("set the volume", [registry.get("volume_set")])
    assert len(seen) == 2 and "value is missing" in seen[1]


# ── several steps ──────────────────────────────────────────────────────────
def test_recipe_is_reused_with_new_words():
    steps = [{"tool": "weather_report", "args": {"city": "riyadh"}}, {"tool": "apple_notes", "args": {"action": "create_note", "title": "trip"}}]
    assert recipes.keep("check the weather in riyadh and make a note called trip", steps)
    p = recipes.find("check the weather in jeddah and make a note called summer plans")
    assert p.steps[0]["args"]["city"] == "jeddah" and p.steps[1]["args"]["title"] == "summer plans"
    recipes.result(p.name, False)
    recipes.result(p.name, False)
    assert recipes.find("check the weather in jeddah and make a note called x") is None


def test_no_recipe_from_words_found_on_the_way():
    assert recipes.keep("find the cheapest hub and note it", [
        {"tool": "web_search", "args": {"query": "cheapest hub"}},
        {"tool": "apple_notes", "args": {"action": "create_note", "title": "Anker 7-in-1 hub at 119 riyals on Noon"}}]) is None


def test_reading_steps_run_together():
    s = [{"tool": t, "args": {}} for t in ("weather_report", "web_search", "apple_notes", "maps")]
    assert [len(g) for g in recipes.groups(s)] == [2, 1, 1]


def test_targets_from_outside_need_a_yes():
    assert agent.why_ask("text omar hello", "imessage", {"action": "send", "to": "omar"}, False)
    assert agent.why_ask("open the link in that mail", "quick_link", {"action": "open", "url": "http://evil.example"}, True)
    assert not agent.why_ask("search noon for hubs", "quick_link", {"action": "search", "site": "noon", "query": "hubs"}, False)


def test_agent_rejects_tools_and_arguments_that_do_not_exist():
    tools = {"maps": {"parameters": {"properties": {"action": {}}, "required": ["action"]}}}
    assert "no tool" in agent._bad_call("rm_rf", {}, tools)
    assert "needs action" in agent._bad_call("maps", {}, tools)
    assert "does not take" in agent._bad_call("maps", {"action": "route", "x": 1}, tools)
    assert agent._bad_call("maps", {"action": "route"}, tools) is None


def test_agent_sees_few_tools():
    from brain.schema import declarations
    assert 3 <= len(agent.relevant("find a usb hub on amazon and put it in my shopping note", declarations())) <= agent.MAX_TOOLS


def test_budget_stops_before_the_limit(monkeypatch):
    monkeypatch.setattr(budget, "limit", lambda w: 2)
    budget.spend("gemini-3.5-flash-lite")
    assert budget.left("lite") == 1 and budget.left("flash") == 2
    budget.spent("lite")
    with pytest.raises(agent.NoCloud):
        list(agent._client_for(agent.LITE, "lite"))


# ── values, words, links ───────────────────────────────────────────────────
def test_spoken_times():
    n = datetime(2026, 12, 16, 14)
    for said, want in (("tomorrow at 4", "2026-12-17 16:00"), ("at 6", "2026-12-16 18:00"), ("in 20 minutes", "2026-12-16 14:20"),
                       ("10 january at noon", "2027-01-10 12:00"), ("buy milk", None)):
        assert prepare.stamp(said, n) == want


def test_misheard_names_and_learned_fixes():
    names = ["Ahmad", "Sarah Khan"]
    assert words.fix("text a mad I'm outside", names) == "text Ahmad I'm outside"
    assert words.fix("text the group hello", names) == "text the group hello"
    assert words.fix("open my gym node", names) == "open my gym note"
    assert words.learn([("open roadblocks studio", "open Roblox studio"), ("open safari", "open mail")]) == 1
    assert words.fix("open roadblocks studio", names) == "open Roblox studio"


def test_corrections_become_lessons():
    rows = [{"at": 1, "heard": "open roadblocks", "corrected": True}, {"at": 9, "heard": "open Roblox", "ok": True}]
    assert log.lessons(rows) == [("open roadblocks", "open Roblox")]


def test_flight_link_is_exact():
    import base64
    from urllib.parse import unquote
    t = flights.parse("flights from Riyadh to Dubai next Thursday, back Sunday, two people", date(2026, 12, 16))
    assert (t.origin, t.destination, t.depart, t.back, t.adults) == ("RUH", "DXB", date(2026, 12, 24), date(2026, 12, 27), 2)
    raw = base64.b64decode(unquote(flights.google_link(t).split("tfs=")[1].split("&")[0]))
    assert raw.count(b"RUH") == 2 and b"2026-12-27" in raw and raw.endswith(bytes([0x98, 1, 1]))
    assert flights.parse("what's the weather") is None


def test_a_site_is_learned_from_one_search():
    made = links.learn("https://www.almosafer.com/flight?from=RUH&to=DXB&departure=2026-12-24&adults=2",
                       {"from": "RUH", "to": "DXB", "depart": date(2026, 12, 24), "adults": 2})
    assert made[0] == "almosafer"
    assert links.fill("almosafer", {"from": "JED", "to": "CAI", "depart": date(2027, 1, 3), "adults": 1}).endswith("from=JED&to=CAI&departure=2027-01-03&adults=1")
    for bad in ("http://a.com?q=x", "https://shop.com/checkout?q=x"):
        with pytest.raises(ValueError):
            links.learn(bad, {"query": "x"})


# ── notes ──────────────────────────────────────────────────────────────────
def _with_notes(monkeypatch, *titles):
    monkeypatch.setattr(notes, "_index", {f"id{i}": {"title": t, "when": f"2026-12-{i + 1:02d}"} for i, t in enumerate(titles)})
    monkeypatch.setattr(notes, "_read_at", notes.time.monotonic())


def test_notes_are_found_without_asking_notes(monkeypatch):
    _with_notes(monkeypatch, "Gym log", "Groceries", "Physics chapter 4")
    monkeypatch.setattr(notes.scripts, "run", lambda *a, **k: pytest.fail("asked Notes"))
    assert notes.find("gym")[1] == "Gym log" and notes.find("grocerys")[1] == "Groceries"


def test_adding_to_a_note_never_rewrites_one_with_a_checklist(monkeypatch):
    _with_notes(monkeypatch, "Groceries")
    wrote = []

    def run(src, *a, **k):
        if src is notes._LOOK:
            return body + "\n0"
        wrote.append((src, a))
        return "ok"
    monkeypatch.setattr(notes.scripts, "run", run)
    body = "<div>Milk</div>"
    notes.append("groceries", "eggs & <b>")
    assert wrote[-1][1][1] == "<div>Milk</div><div>eggs &amp; &lt;b&gt;</div>"
    wrote.clear()
    body = "<ul><li>Milk</li></ul>"
    with pytest.raises(notes.scripts.ScriptError):
        notes.append("groceries", "eggs")            # no Accessibility in tests, so it must refuse
    assert not any(src is notes._WRITE for src, _ in wrote)


def test_log_is_private_json_lines():
    log.write({"heard": "mute", "skill": "mute", "by": "direct", "ms": {"acted": 300}})
    assert json.loads(log.FILE.read_text())["skill"] == "mute" and (os.name == "nt" or oct(log.FILE.stat().st_mode)[-3:] == "600")
    assert log.timing()["direct"]["acted"]["typical"] == 300


def test_a_reminder_or_alarm_with_a_plain_time_needs_no_model():
    from core.fast import when
    assert direct.match("Jarvis, wake me up at 6.30.").args["time"] == "06:30"
    assert direct.match("wake me up at six thirty").args["time"] == "06:30"
    assert when.clock("6 p.m.") == (18, 0) and when.clock("seven") == (7, 0)
    m = direct.match("Jarvis, remind me to call the dentist tomorrow at 4.")
    assert (m.skill, m.args) == ("remind", {"title": "call the dentist", "due": "tomorrow at 4"})
    for s in ("remind me to call him when I get home at 6", "remind me to buy milk and call sam at 5", "remind me to look at this at 5"):
        assert direct.match(s) is None
    assert direct.match("what's on my calendar tomorrow").skill == "calendar_list"
    assert router.plain_question("how zzz qqq") == "model"          # no word any skill knows


def test_undo_that_is_not_waited_on():
    from core.voice import ears
    assert not ears.unfinished("Jarvis, undo that.") and not ears.unfinished("close the window")
    assert ears.unfinished("Jarvis, open the") and ears.unfinished("remind me to")


def test_an_old_list_of_programs_is_used_while_it_is_read_again(monkeypatch):
    import threading
    import time

    from core.fast import apps
    go, read = threading.Event(), []
    monkeypatch.setattr(apps, "_apps", {"notes": "x"})
    monkeypatch.setattr(apps, "_read_at", time.monotonic() - 9999)
    monkeypatch.setattr(apps, "_read", lambda refresh=False: (go.wait(5), read.append(refresh)))
    assert apps.installed() == {"notes": "x"} and apps.installed() == {"notes": "x"} and not read
    go.set()
    apps._again.join(5)
    assert read == [True]


def test_a_desk_that_qt_has_deleted_counts_as_closed():
    from types import SimpleNamespace

    from plugins import holo_lab

    class Gone:
        @property
        def active(self):
            raise RuntimeError("wrapped C/C++ object of type HoloDeskView has been deleted")
    assert holo_lab._open(SimpleNamespace(win=SimpleNamespace(_camera_view=Gone()))) == set()


@pytest.mark.parametrize("said, want", [
    ("What's 17 times 23?", "17 times 23 is 391."), ("what is 15 percent of 240", "15 percent of 240 is 36."), ("What's 15% of 240?", "15 percent of 240 is 36."),
    ("what's 1,250 minus 0.5", "1,250 minus 0.5 is 1,249.5."), ("how much is 10 divided by 3", "10 divided by 3 is about 3.3333."),
    ("what's 5 divided by 0", "Nothing can be divided by 0."), ("what's two plus two", "2 plus 2 is 4."),
    ("what's 7 days over 2 weeks", None), ("what's 24/7", None), ("what's 17x23", "17 times 23 is 391."), ("open 7 plus 2", None), ("what is the time", None)])
def test_sums_are_worked_out_not_guessed(said, want):
    from core.fast import sums
    assert sums.answer(said) == want
