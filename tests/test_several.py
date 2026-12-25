"""One message, several requests: every one is done, in order, with one answer.

On 17 December "close managebac, notes, pages, preview, and finder" closed ManageBac and dropped the other four.
"""
import threading
import time

import pytest

from core import budget
from core.commands import compound, context, log, picker, recipes, registry, router, several, words
from core.commands.compound import split
from core.commands.several import Outcome
from core.fast import apps, links, notes

APPS = ("Safari", "Notes", "Mail", "Finder", "Preview", "Pages", "ManageBac", "Spotify", "Music", "Calculator", "Find My", "Maps", "Food & Drink")


@pytest.fixture(autouse=True)
def _own_world(monkeypatch, tmp_path):
    """Made-up apps, notes and people, and none of his files."""
    for mod, name in ((log, "FILE"), (recipes, "FILE"), (links, "STORE"), (notes, "STORE"), (budget, "FILE"), (words, "FIXES")):
        monkeypatch.setattr(mod, name, tmp_path / f"{mod.__name__}.json")
    monkeypatch.setattr(apps, "_apps", {a.lower(): f"/Applications/{a}.app" for a in APPS})
    monkeypatch.setattr(apps, "_read_at", time.monotonic())
    monkeypatch.setattr(notes, "titles", lambda: ["Gym", "Groceries"])
    monkeypatch.setattr(words, "contacts", lambda: ["Sarah", "Omar Ali", "Mum"])
    monkeypatch.setattr(context, "take", lambda said="": context.Snapshot())
    monkeypatch.setattr(router.answer, "question", lambda said, turns, long=False: iter([f"answer to {said}"]))
    monkeypatch.setattr(router.answer, "from_result", lambda said, result, long=False: iter([result]))


# ── cutting a message up ────────────────────────────────────────────────────
@pytest.mark.parametrize("said, want", [
    ("close managebac, notes, pages, preview, and finder", ["close managebac", "close notes", "close pages", "close preview", "close finder"]),
    ("Jarvis, open Safari, Notes and Mail and close Finder and Preview", ["open Safari", "open Notes", "open Mail", "close Finder", "close Preview"]),
    ("open Spotify then turn the volume down and set a timer for 10 minutes", ["open Spotify", "turn the volume down", "set a timer for 10 minutes"]),
    ("1. open safari\n2. mute\n3. what's on my calendar", ["open safari", "mute", "what's on my calendar"]),
    ("Open Safari. Close Mail. Mute.", ["Open Safari", "Close Mail", "Mute"]),
    ("what's the weather and my battery", ["what's the weather", "what's my battery"]),
    ("check my mail and calendar", ["check my mail", "check my calendar"]),
    ("text Sarah I'm running late and open Maps", ["text Sarah I'm running late", "open Maps"]),
    ("text Sarah and Omar that dinner is at 8", ["text Sarah that dinner is at 8", "text Omar that dinner is at 8"]),
    ("remind me to pay rent on friday and to call mum on sunday", ["remind me to pay rent on friday", "remind me to call mum on sunday"]),
    ("set an alarm for 7 and another for 8", ["set an alarm for 7", "set an alarm for 8"]),
    ("add milk and eggs to my groceries note and remind me to call the dentist", ["add milk and eggs to my groceries note", "remind me to call the dentist"]),
    ("open Find My and Music", ["open Find My", "open Music"]),
    ("go to youtube and search for lofi and mute", ["search youtube for lofi", "mute"]),
    ("افتح سفاري وأغلق الملاحظات", ["افتح سفاري", "أغلق الملاحظات"]),
    ("Safari'yi aç ve Notes'u kapat", ["Safari'yi aç", "Notes'u kapat"]),
])
def test_every_request_is_found(said, want):
    assert split(said) == want


@pytest.mark.parametrize("said", [
    "open notes", "text Sarah I'm late and tired", "remind me to buy milk and eggs", "search amazon for salt and pepper", "take a note: buy milk and call the plumber",
    "play rock and roll", "set a timer for 1 hour and 30 minutes", "what's the difference between rock and roll", "open Food and Drink",
    "find the cheapest usb c hub on amazon and put it in my shopping note", "write me a report on solar and wind power and email it to Omar",       # the second half needs the first
    "if it rains tomorrow remind me to take an umbrella and text Sarah", "what is the capital of france and who wrote hamlet",
    "Text Sarah that I'm outside. I'll be there in five",
])
def test_one_request_stays_one(said):
    assert split(said) == [said]


def test_a_number_left_over_in_front_is_not_part_of_the_request():
    assert split("2. Jarvis, mute") == ["mute"]                             # the recogniser now and then starts with the end of the last sentence


def test_cutting_is_quick_and_never_fails():
    t = time.perf_counter()
    for s in ("", "   ", "and", ", , ,", "and and and then", "\n\n- \n", "a" * 5000, "open safari and " * 60, "🙂 and 🙂"):
        assert isinstance(split(s), list)
    assert time.perf_counter() - t < 2
    assert len(split("open safari and " * 60)) <= max(1, compound.MOST)


# ── doing them ──────────────────────────────────────────────────────────────
@pytest.fixture
def jarvis(monkeypatch):
    calls, results, lock = [], {}, threading.Lock()

    def execute(tool, args):
        with lock:
            calls.append((tool, args.get("action") or "", args.get("name") or args.get("to") or args.get("query") or args.get("city") or ""))
        r = results.get((tool, args.get("name") or args.get("to")), results.get(tool, None))
        if isinstance(r, Exception):
            raise r
        if callable(r):
            return r()
        return r if r is not None else {"open": f"Opened {args.get('name')}.", "close": f"Closed {args.get('name')}."}.get(args.get("action"), "Done.")

    def choose(said, listed, snap="", by=""):                            # the on-device model, for the few that need it
        if said.lower().startswith("text "):
            who, _, what = said[5:].partition(" ")
            return picker.Choice("text_send", {"to": who, "message": what}, 1, "apple")
        if said.lower().startswith(("open ", "close ")):
            return picker.Choice("open_app" if said[0] in "oO" else "close_app", {"name": said.split(" ", 1)[1]}, 1, "apple")
        raise registry.BadCall("nothing fits")
    monkeypatch.setattr(picker, "choose", choose)
    r = router.Router(execute)
    r.calls, r.results, r.seen = calls, results, []
    r.on_parts = lambda parts: r.seen.append([p.state for p in parts])
    return r


def names(r):
    return [(a, n) for _t, a, n in r.calls]


def test_his_own_example_three_opened_and_two_closed(jarvis):
    o = jarvis.handle("open Safari, Notes and Mail and close Finder and Preview")
    assert names(jarvis) == [("open", "Safari"), ("open", "Notes"), ("open", "Mail"), ("close", "Finder"), ("close", "Preview")]
    assert o.ok and o.say is None and o.sound == "done" and [p.state for p in o.parts] == ["done"] * 5            # it all worked: one sound, no speech


def test_one_that_fails_stops_nothing_and_is_named(jarvis):
    jarvis.results[("mac_app", "Blorp")] = "There is no app called Blorp on this Mac."
    jarvis.results[("mac_app", "Notes")] = RuntimeError("the tool fell over")
    o = jarvis.handle("open Safari, Blorp, Notes and Mail, then mute")
    assert len(jarvis.calls) == 5 and not o.ok and [p.state for p in o.parts] == ["done", "failed", "failed", "done", "done"]
    assert "3 of 5 done" in o.say and "no app called Blorp" in o.say and "fell over" in o.say


def test_answers_are_all_said_and_lookups_run_side_by_side(jarvis):
    both = threading.Barrier(2, timeout=3)                                # only passes when two are running at once
    jarvis.results["weather_report"] = lambda: (both.wait(), "24 degrees and clear.")[1]
    jarvis.results["system_status"] = lambda: (both.wait(), "Battery at 80 percent.")[1]
    o = jarvis.handle("what's the weather and my battery and open Safari")
    assert o.say == "24 degrees and clear. Battery at 80 percent." and names(jarvis)[-1] == ("open", "Safari")


def test_a_message_waits_for_the_yes_until_the_rest_is_done(jarvis):
    o = jarvis.handle("open Safari, text Sarah I'm late, close Mail and lock my mac")
    assert o.asked and "Sarah" in o.say and names(jarvis) == [("open", "Safari"), ("close", "Mail")]             # nothing sent, and the Mac not locked yet
    o = jarvis.handle("yes")
    assert [c[0] for c in jarvis.calls[2:]] == ["imessage", "guardian"] and o.ok and all(p.ok for p in o.parts)


def test_no_leaves_that_one_and_asks_about_the_next(jarvis):
    o = jarvis.handle("text Sarah I'm late and then text Omar I'm early and mute")
    assert "Sarah" in o.say and [c[0] for c in jarvis.calls] == ["computer_settings"]
    o = jarvis.handle("no")
    assert o.asked and "Omar" in o.say
    o = jarvis.handle("yes")
    assert [c[2] for c in jarvis.calls if c[0] == "imessage"] == ["Omar"] and [p.state for p in o.parts] == ["left", "done", "done"] and o.ok


def test_a_missing_detail_is_asked_for_at_the_end(jarvis):
    jarvis.results["flights"] = "[ASK] Where are you flying from?"
    o = jarvis.handle("search flights to london, open Safari and mute")
    assert o.asked and "flying from" in o.say and len(jarvis.calls) == 3
    jarvis.results["flights"] = "Flights found."
    assert jarvis.handle("riyadh").ok and jarvis.calls[-1][0] == "flights"


def test_stop_stops_the_rest(jarvis):
    jarvis.results[("mac_app", "Notes")] = lambda: (jarvis.cancel.set(), "Opened Notes.")[1]
    o = jarvis.handle("open Safari, Notes, Mail and Maps")
    assert len(jarvis.calls) == 2 and [p.state for p in o.parts] == ["done", "done", "stopped", "stopped"]


def test_each_step_is_shown_as_it_happens(jarvis):
    steps = []
    jarvis.progress = lambda text, state="running": steps.append(text)
    jarvis.handle("open Safari and close Mail")
    assert steps[0] == "2 things to do" and "1 of 2: open Safari" in steps and "2 of 2: close Mail" in steps
    assert jarvis.seen[0] == ["waiting", "waiting"] and ["done", "waiting"] in jarvis.seen and jarvis.seen[-1] == ["done", "done"]


def test_what_needs_planning_goes_to_the_planner_as_one_piece(jarvis, monkeypatch):
    jobs = []
    monkeypatch.setattr(router.Router, "_task", lambda self, goal, ctx: jobs.append(goal) or Outcome("Found one for 49.", "big_task", "agent"))
    monkeypatch.setattr(picker, "choose", lambda *a, **k: picker.Choice("big_task", {}, 1, "apple"))
    o = jarvis.handle("open Safari, then find the cheapest usb c hub on amazon and put it in my shopping note")
    assert jobs == ["find the cheapest usb c hub on amazon and put it in my shopping note"] and o.say == "Found one for 49."


# ── from the phone ──────────────────────────────────────────────────────────
@pytest.fixture
def phone(jarvis, monkeypatch, tmp_path):
    from core.remote import orders, settings
    monkeypatch.setattr(settings, "FOLDER", tmp_path / "remote")

    class Phone(orders.Phone):
        yes = True
        def __init__(self): self.lists, self.asked, self.reports = [], [], []
        def parts(self, o, parts): self.lists.append(orders.listed(parts))
        def approve(self, o, q, cancel): self.asked.append((q, len(jarvis.calls))); return self.yes
        def report(self, o, text, ok, files=()): self.reports.append((o, text, ok))
    p = Phone()
    q = orders.Queue(":memory:")
    p.worker = orders.Worker(q, p, lambda n, a: jarvis.execute(n, a), log=lambda t: None, lid=lambda: False, locked=lambda: False)
    p.send = lambda text: (p.worker.do(q.add("telegram", text)), p.reports[-1])[1]
    p.jarvis, p.queue = jarvis, q
    return p


def test_one_report_for_five_requests(phone):
    o, text, ok = phone.send("open Safari, Notes and Mail and close Finder and Preview")
    assert ok and o.status == "done" and len(phone.reports) == 1 and phone.asked == []
    assert text.splitlines() == ["✓ Opened Safari", "✓ Opened Notes", "✓ Opened Mail", "✓ Closed Finder", "✓ Closed Preview"]
    assert len(phone.jarvis.calls) == 5 and any("▸" in x for x in phone.lists)


def test_approval_comes_last_and_is_still_needed(phone):
    phone.yes = False
    _o, text, ok = phone.send("text Sarah I'm late, open Safari and what's the weather")
    (question, done_before), = phone.asked
    assert "Sarah" in question and done_before == 2 and "imessage" not in [c[0] for c in phone.jarvis.calls]
    assert "✓ Opened Safari" in text and "user said no" in text


def test_partly_done_says_so_and_only_the_rest_is_retried(phone):
    from core.remote import telegram
    phone.jarvis.results[("mac_app", "Blorp")] = "There is no app called Blorp on this Mac."
    o, text, ok = phone.send("open Safari, Blorp and Mail")
    assert not ok and o.status == "partly done" and o.unfinished == "open Blorp" and "✗ Open Blorp: There is no app called Blorp" in text

    class Desk:
        queue, told, log = phone.queue, set(), staticmethod(lambda t: None)
    sent = []
    bot = telegram.Bot(lambda method, files=None, **d: sent.append((method, d)) or {"message_id": 5}, Desk())
    telegram.settings.save(user_id=7)
    bot.report(o, text, ok)
    assert sent[-1][1]["text"].startswith(f"#{o.id} partly done:\n✓ Opened Safari") and sent[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"rest:{o.id}"
    bot._pressed({"id": "1", "data": f"rest:{o.id}"})
    assert phone.queue.recent(1)[0].text == "open Blorp"


def test_the_telegram_list_ticks_itself_off(phone):
    from core.remote import telegram
    from core.remote.orders import listed
    P = several.Part
    assert listed([P("open Safari", "done", "Opened Safari."), P("what's the weather", "done", "24 and clear."), P("mute", "doing"), P("text mum hi", "asking"), P("open x", "failed", "No such app.")]) == \
        "✓ Opened Safari\n✓ What's the weather: 24 and clear.\n▸ Mute\n? Text mum hi\n✗ Open x: No such app."
    assert set(telegram.QUICK) and all(len(split(order)) == 1 for _w, order in telegram.QUICK.values())           # the /menu buttons are single orders


def test_siri_speaks_the_answer_when_it_comes_in_time(phone):
    from core.remote import desk
    d = desk.Desk(None, log=lambda t: None, queue=phone.queue)
    phone.jarvis.results["weather_report"] = "24 degrees and clear."
    o, _text, _ok = phone.send("open Safari and what's the weather")
    assert d.wait_for(o.id, 1) == "Opened Safari. What's the weather: 24 degrees and clear." and o.id in d.told
    waiting = phone.queue.add("siri", "text mum hi"); phone.queue.set(waiting.id, status="waiting_approval")
    assert "Telegram" in d.wait_for(waiting.id, 1) and waiting.id not in d.told
    slow = phone.queue.add("siri", "plan my trip")
    assert d.wait_for(slow.id, .2) == "I'm on it. The answer comes on Telegram."
    assert desk.spoken_list("✗ Open Blorp: no such app\n– Text mum") == "Not done: Open Blorp: no such app. Left: Text mum."


def test_an_old_orders_file_gets_the_new_column(tmp_path):
    import sqlite3

    from core.remote.orders import Queue
    db = sqlite3.connect(tmp_path / "orders.db")
    db.execute("""create table tasks(id integer primary key autoincrement, source text not null, text text not null, status text not null default 'queued', created_at real not null,
      started_at real, finished_at real, result_text text not null default '', attachments text not null default '[]', progress_message_id integer)""")
    db.execute("insert into tasks(source, text, created_at) values('telegram', 'old one', 1)"); db.commit(); db.close()
    q = Queue(tmp_path / "orders.db")
    assert q.get(1).text == "old one" and q.get(1).unfinished == ""


# ── typed, and in the cloud voice ───────────────────────────────────────────
def test_typed_requests_do_not_go_to_the_one_at_a_time_model(monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS

    main = pytest.importorskip("main")
    sent, ran, done = [], [], threading.Event()
    monkeypatch.setattr(main.asyncio, "run_coroutine_threadsafe", lambda coro, loop: (sent.append(coro), coro.close()))

    class Session:
        async def send_client_content(self, turns, turn_complete): ...
    seen = []
    s = Session(); s.send_client_content = lambda turns, turn_complete: (seen.append(turns["parts"][0]["text"]), asyncio.sleep(0))[1]
    from core.voice import host
    monkeypatch.setattr(host.Host, "run_tool", lambda self, n, a: ran.append((a.get("action"), a.get("name"))) or "Done.")
    monkeypatch.setattr(host.Host, "progress", lambda self, text, state="running": None)
    ui = NS(write_log=lambda t: t.startswith("JARVIS") and done.set(), set_state=lambda t: None)
    me = NS(_loop=object(), _guard=NS(user_spoke=lambda: None), session=s, ui=ui, _try_local=lambda t: pytest.fail("the small model got a list"), _plugin_registry=NS(get_tool_declarations=lambda: []))
    async def _send_text(text):
        seen.append(text)
    me._send_text = lambda text: (seen.append(text), _send_text(text))[1]
    me._several = lambda text, parts: main.JarvisLive._several(me, text, parts)
    me._at_once, me._do_here = main.JarvisLive._at_once, lambda text: main.JarvisLive._do_here(me, text)
    main.JarvisLive._on_text_command(me, "open Safari and Notes and close Mail")                  # plain commands: done here, at once
    assert done.wait(5) and ran == [("open", "Safari"), ("open", "Notes"), ("close", "Mail")] and not seen
    main.JarvisLive._on_text_command(me, "open Safari and text Sarah that I'm late")              # one needs thought: Gemini gets the whole list
    assert "2 requests" in seen[0] and "1. open Safari" in seen[0] and "2. text Sarah that I'm late" in seen[0]
    done.clear(); ran.clear(); seen.clear()
    main.JarvisLive._on_text_command(me, "open Safari")                                          # one plain command: here too
    assert done.wait(5) and ran == [("open", "Safari")] and not seen
    assert not me._at_once(["text Sarah that I'm late"], alone=True) and not me._at_once(["what's the weather"], alone=True)


def test_the_app_tool_takes_several_names(monkeypatch):
    from plugins import mac_app
    opened = []
    monkeypatch.setattr(apps, "open_app", lambda n: opened.append(n) or f"Opened {n}.")
    assert mac_app.run({"action": "open", "name": "Safari, Notes and Mail"}) == "Opened Safari. Opened Notes. Opened Mail." and opened == ["Safari", "Notes", "Mail"]
    opened.clear(); mac_app.run({"action": "open", "name": "Food & Drink"}); assert opened == ["Food & Drink"]
