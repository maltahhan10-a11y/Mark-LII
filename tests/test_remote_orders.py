"""Orders from the phone: the rules, the queue, the worker, the bot, the Siri endpoint, staying awake.

No Telegram, no Keychain, no pmset, no real tools: each is a stand-in.
"""
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import httpx
import pytest

from core.commands import router as router_mod
from core.commands.router import Outcome
from core.remote import desk as desk_mod
from core.remote import health, keeper, orders, power, rules, settings, siri, telegram

ME = 4242


@pytest.fixture(autouse=True)
def private(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FOLDER", tmp_path / "remote")
    monkeypatch.setattr(settings, "secret", lambda service: "")
    inbox = tmp_path / "Jarvis Inbox"; inbox.mkdir()
    for m in (settings, rules, telegram):
        monkeypatch.setattr(m, "INBOX", inbox)
    return tmp_path


# ── what the phone may do ───────────────────────────────────────────────────
@pytest.mark.parametrize("tool, args, want", [
    ("weather_report", {"city": "Riyadh"}, "go"), ("apple_notes", {"action": "append_note", "title": "gym"}, "go"), ("timer", {"action": "set"}, "go"),
    ("home_assistant", {"action": "turn_on", "entity_id": "living room light"}, "go"),
    ("imessage", {"action": "latest"}, "go"), ("file_controller", {"action": "find", "name": "essay"}, "go"),
    ("browser_control", {"action": "go_to", "url": "https://flynas.com/en"}, "go"), ("browser_control", {"action": "click", "text": "One way"}, "go"),
    # asks first
    ("imessage", {"action": "send", "to": "Omar", "message": "on my way"}, "ask"), ("send_message", {"receiver": "Mum"}, "ask"),
    ("file_controller", {"action": "delete", "path": "~/Documents", "name": "essay.docx"}, "ask"), ("file_controller", {"action": "move", "path": "desktop", "destination": "documents"}, "ask"),
    ("home_assistant", {"action": "turn_on", "entity_id": "garage door"}, "ask"), ("home_assistant", {"action": "turn_off", "entity_id": "cover.gate"}, "ask"),
    ("browser_control", {"action": "click", "text": "Submit"}, "ask"), ("browser_control", {"action": "press", "key": "Enter"}, "ask"),
    ("browser_control", {"action": "click_ref", "ref": "e12"}, "ask"), ("game_updater", {"action": "install", "name": "Hades"}, "ask"),
    ("computer_settings", {"action": "restart"}, "ask"), ("agent_team", {"task": "x"}, "ask"), ("a_plugin_from_tomorrow", {}, "ask"),
    ("screen_agent", {"action": "do", "goal": "turn on night shift"}, "ask"), ("apple_native", {"action": "mail_send"}, "ask"),
    # never
    ("code_helper", {"action": "run", "code": "rm -rf ~"}, "never"), ("code_helper", {}, "never"), ("dev_agent", {}, "never"), ("computer_control", {"action": "type", "text": "ls"}, "never"),
    ("plugin_creator", {}, "never"), ("self_dev", {"action": "apply"}, "never"), ("guardian", {"action": "unlock"}, "never"), ("voice_lock", {"action": "off"}, "never"),
    ("browser_control", {"action": "go_to", "url": "https://www.alrajhibank.com.sa"}, "never"), ("browser_control", {"action": "go_to", "url": "https://shop.com/checkout"}, "never"),
    ("browser_control", {"action": "go_to", "url": "accounts.google.com/signin"}, "never"), ("browser_control", {"action": "smart_type", "description": "Password", "text": "x"}, "never"),
    ("browser_control", {"action": "type", "selector": "#n", "text": "4242 4242 4242 4242"}, "never"), ("browser_control", {"action": "click", "text": "Pay now"}, "never"),
    ("quick_link", {"action": "open", "site": "paypal.com"}, "never"), ("quick_link", {"action": "open", "site": "my bank website"}, "never"), ("screen_process", {"angle": "camera"}, "never"), ("face_id", {"action": "whoami"}, "never"),
])
def test_every_kind_of_order_lands_on_the_right_side(tool, args, want):
    assert rules.judge(tool, args)[0] == want, rules.judge(tool, args)


def test_ordinary_pages_are_not_mistaken_for_a_bank_or_a_sign_in():
    for url in ("https://en.wikipedia.org/wiki/Riverbank", "https://www.booking.com/hotel/sa/x.html", "https://design.example.com/blog", "https://www.google.com/search?q=loginov"):
        assert not rules.money_or_sign_in(url), url


def test_files_inside_the_inbox_are_his_to_tidy_but_nothing_climbs_out(private):
    box = str(settings.INBOX)
    assert rules.judge("file_controller", {"action": "rename", "path": box, "name": "a.jpg", "new_name": "b.jpg"})[0] == "go"
    for bad in ({"new_name": "../../.zshrc"}, {"name": "../../Documents/essay.docx"}, {"destination": str(private / "elsewhere")}):
        assert rules.judge("file_controller", {"action": "move", "path": box, **bad})[0] == "ask", bad
    (settings.INBOX / "way-out").symlink_to(private)
    assert rules.judge("file_controller", {"action": "delete", "path": f"{box}/way-out"})[0] == "ask"


def test_the_screen_is_off_limits_with_the_lid_shut_or_the_mac_locked():
    for kw, word in (({"lid_shut": True}, "lid"), ({"locked": True}, "locked")):
        for tool, args in (("screen_agent", {"action": "do"}), ("screen_process", {}), ("computer_settings", {"action": "type_text"})):
            verdict, why = rules.judge(tool, args, **kw)
            assert verdict == "never" and word in why
        assert rules.judge("apple_notes", {"action": "read_note"}, **kw)[0] == "go"


# ── the queue and the worker ────────────────────────────────────────────────
class Phone(orders.Phone):
    def __init__(self, yes=True, text="the gym one"):
        self.yes, self.text, self.asked, self.steps, self.reports = yes, text, [], [], []

    def progress(self, o, text): self.steps.append(text)
    def approve(self, o, q, cancel): self.asked.append(q); return self.yes
    def ask(self, o, q, cancel): self.asked.append(q); return self.text
    def report(self, o, text, ok, files=()): self.reports.append((o.id, text, ok, o.status))


def worker(phone, tool=lambda n, a: "Done.", **kw):
    q = orders.Queue(":memory:")
    kw = {"lid": lambda: False, "locked": lambda: False, "log": lambda t: None, **kw}
    return q, orders.Worker(q, phone, tool, **kw)


def answers(monkeypatch, *script):
    """The router's decisions, without a model: each entry is a function of (router, words)."""
    left = list(script)
    monkeypatch.setattr(router_mod.Router, "handle", lambda self, said, snap=None: left.pop(0)(self, said))


def test_an_order_runs_and_reports_and_one_comes_after_the_other(monkeypatch):
    phone, ran = Phone(), []
    q, w = worker(phone, lambda n, a: ran.append((n, a)) or "Added.")
    go = lambda r, said: Outcome(r.execute("apple_notes", {"action": "append_note", "title": said}))        # noqa: E731
    answers(monkeypatch, go, go)
    q.add("telegram", "gym"); q.add("siri", "food")
    w.start()
    assert power.wait_for(lambda: len(phone.reports) == 2, 5)
    w.stop()
    assert [a["title"] for _n, a in ran] == ["gym", "food"] and phone.reports[0] == (1, "Added.", True, "done")
    assert phone.steps[0].startswith("Step 1: apple notes") and q.count("done") == 2


def test_risky_steps_wait_for_the_button_and_no_means_no(monkeypatch):
    for yes in (True, False):
        phone, ran = Phone(yes), []
        q, w = worker(phone, lambda n, a: ran.append(n) or "Sent.")
        answers(monkeypatch, lambda r, said: Outcome(r.execute("imessage", {"action": "send", "to": "Omar", "message": "late"})))
        w.do(q.add("telegram", "text omar i'm late"))
        assert phone.asked == ["Shall I send Omar this: “late”?"] and ran == (["imessage"] if yes else [])


def test_a_yes_to_the_planner_is_good_once_for_that_step_only(monkeypatch):
    from core.commands import agent
    phone = Phone()
    q, w = worker(phone)
    send = {"action": "send", "to": "Omar", "message": "late"}

    def plan(r, said):
        assert r.ask_yes(agent._question("imessage", send, "it can't be taken back"))
        r.execute("imessage", send)                       # the step he just agreed to: not asked about again
        r.execute("imessage", {**send, "to": "Sarah"})    # another person: asked
        r.execute("imessage", send)                       # the same message a second time: asked
        return Outcome("ok")
    answers(monkeypatch, plan)
    w.do(q.add("telegram", "x"))
    assert len(phone.asked) == 3


def test_what_is_never_allowed_does_not_even_ask(monkeypatch):
    phone, ran = Phone(), []
    q, w = worker(phone, lambda n, a: ran.append(n))
    answers(monkeypatch, lambda r, said: Outcome(r.execute("code_helper", {"action": "run"}), ok=False))
    w.do(q.add("telegram", "run this script"))
    assert ran == [] and phone.asked == [] and "from the phone" in phone.reports[0][1]


def test_questions_in_the_middle_go_to_the_phone(monkeypatch):
    phone = Phone(text="the gym one")
    q, w = worker(phone)
    answers(monkeypatch, lambda r, said: r._need_detail("Which note?", lambda more: None), lambda r, said: Outcome(f"Opened {said}."))
    w.do(q.add("telegram", "open my note"))
    assert phone.asked == ["Which note?"] and phone.reports[0][1] == "Opened the gym one."


def test_cancel_stops_it_now_and_a_late_step_cannot_act_for_the_next_order(monkeypatch):
    phone, hold, ran = Phone(), threading.Event(), []
    q, w = worker(phone, lambda n, a: ran.append(a["title"]) or "ok")

    def slow(r, said):
        hold.wait(5)
        return Outcome(r.execute("apple_notes", {"action": "append_note", "title": "late"}))
    answers(monkeypatch, slow, lambda r, said: Outcome(r.execute("apple_notes", {"action": "append_note", "title": "second"})))
    q.add("telegram", "one"); q.add("telegram", "two")
    w.start()
    assert power.wait_for(lambda: w.now is not None, 3)
    assert w.cancel(1) == "Stopping #1."
    assert power.wait_for(lambda: len(phone.reports) == 2, 5)
    hold.set(); time.sleep(.3); w.stop()
    assert phone.reports[0][3] == "cancelled" and ran == ["second"]


def test_a_hanging_step_is_given_up_on(monkeypatch):
    phone, stopped = Phone(), []
    q, w = worker(phone, lambda n, a: time.sleep(3), step_s=.3, stop_tools=lambda: stopped.append(1))
    answers(monkeypatch, lambda r, said: Outcome(r.execute("web_search", {"query": "x"}), ok=False))
    w.do(q.add("telegram", "x"))
    assert "took longer" in phone.reports[0][1] and stopped


def test_after_a_crash_half_done_work_is_asked_about_not_repeated(tmp_path):
    q = orders.Queue(tmp_path / "o.db")
    q.add("telegram", "half done"); q.add("telegram", "still waiting"); q.take(); q.close()
    q = orders.Queue(tmp_path / "o.db")
    assert [o.text for o in q.broken_off()] == ["half done"] and q.get(1).status == "interrupted"
    assert q.take().text == "still waiting" and q.take() is None


# ── the bot ─────────────────────────────────────────────────────────────────
class Telegram:
    """Telegram's side, as an httpx transport."""

    def __init__(self):
        self.sent, self.files, self.n = [], {}, 100

    def __call__(self, request):
        method = request.url.path.rsplit("/", 1)[-1]
        if "/file/" in request.url.path:
            return httpx.Response(200, content=self.files[method])
        body = json.loads(request.content) if request.headers["content-type"].startswith("application/json") else {"multipart": len(request.content)}
        self.sent.append((method, body)); self.n += 1
        if method == "getFile":
            return httpx.Response(200, json={"ok": True, "result": {"file_path": f"x/{body['file_id']}", "file_size": len(self.files[body["file_id"]])}})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": self.n}})

    def said(self):
        return [b["text"] for m, b in self.sent if m in ("sendMessage", "editMessageText")]


class FakeDesk:
    def __init__(self, tmp):
        self.queue, self.lines, self.tmp, self.heard = orders.Queue(":memory:"), [], tmp, ("open my gym note", .9)
        self.worker = orders.Worker(self.queue, orders.Phone(), lambda n, a: "ok", log=self.lines.append)
        self.awake, self.told = power.Awake(run=lambda *a, **k: (0, "")), set()

    wait_for = desk_mod.Desk.wait_for

    def log(self, t): self.lines.append(t)
    def changed(self): pass
    def scratch(self): return self.tmp
    def hear(self, f): return self.heard
    def spoken(self, t): return None
    def lock(self): settings.save(locked=True)
    def status(self): return "Nothing is running."
    logs = staticmethod(lambda n: "a line")


@pytest.fixture
def bot(tmp_path):
    tg = Telegram()
    b = telegram.Bot(telegram.Api("123456789:" + "A" * 35, httpx.MockTransport(tg)), FakeDesk(tmp_path))
    b.tg = tg
    settings.save(user_id=ME)
    return b


def msg(text="", who=ME, chat=None, kind="private", **more):
    m = {"from": {"id": who, "first_name": "Someone"}, "chat": {"id": chat or who, "type": kind}, "date": time.time(), **more}
    return {"update_id": 1, "message": {**m, **({"text": text} if text else {})}}


def press(data, who=ME):
    return {"update_id": 2, "callback_query": {"id": "1", "from": {"id": who}, "message": {"chat": {"id": who, "type": "private"}}, "data": data}}


def test_only_the_paired_account_is_answered(bot):
    bot.take(msg("open safari", who=666)); bot.take(msg("open safari", chat=-5, kind="group")); bot.take(press("yes:1", who=666))
    assert bot.tg.sent == [] and bot.desk.queue.recent() == [] and any("666" in x for x in bot.desk.lines)
    assert not any("open safari" in x for x in bot.desk.lines)
    bot.take(msg("open safari"))
    assert bot.desk.queue.get(1).text == "open safari" and bot.tg.said() == ["Got it, task #1."]


def test_the_first_stranger_is_not_trusted_until_the_mac_says_so(bot):
    settings.save(user_id=0)
    bot.take(msg("lock the mac", who=777))
    assert bot.stranger == (777, "Someone") and bot.tg.sent == [] and bot.desk.queue.recent() == []


def test_voice_notes_are_read_back_and_unsure_ones_are_asked_about(bot):
    bot.tg.files["v1"] = b"ogg"
    bot.take(msg(voice={"file_id": "v1", "duration": 3}))
    assert bot.tg.said()[0] == "I heard: “open my gym note”" and bot.desk.queue.get(1).text == "open my gym note"
    bot.desk.heard = ("open my gin note", .3)
    bot.take(msg(voice={"file_id": "v1", "duration": 3}))
    assert bot.desk.queue.get(2) is None
    bot.take(press(f"heard:{bot._unsure[0]}"))
    assert bot.desk.queue.get(2).text == "open my gin note" and not list(bot.desk.tmp.glob("*.ogg"))


def test_files_go_to_the_inbox_under_a_harmless_name_and_wait_for_the_order(bot):
    bot.tg.files["d1"] = b"hello"
    for _ in range(2):
        bot.take(msg(document={"file_id": "d1", "file_name": "../../.ssh/authorized_keys", "file_size": 5}))
    kept = sorted(p.name for p in settings.INBOX.iterdir())
    assert kept == ["authorized_keys", "authorized_keys 2"]
    bot.take(msg("put these in my physics folder"))
    assert [Path(a).name for a in bot.desk.queue.get(1).attachments] == kept
    bot.take(msg(document={"file_id": "d1", "file_name": "big.zip", "file_size": 50_000_000}))
    assert "20 MB" in bot.tg.said()[-1]


def test_approval_buttons_answer_the_right_question_and_run_out(bot):
    o = bot.desk.queue.add("telegram", "x")
    got = []
    t = threading.Thread(target=lambda: got.append(bot.approve(o, "Shall I?", threading.Event()))); t.start()
    assert power.wait_for(lambda: bot._questions, 2)
    key = next(iter(bot._questions))
    bot.take(press("yes:999999")); assert not got
    bot.take(press(f"yes:{key}")); t.join(3)
    assert got == [True] and bot.tg.said()[-1].endswith("Approved.")
    cancel = threading.Event(); cancel.set()
    assert bot.approve(o, "Shall I?", cancel) is False
    q = telegram._Question(False); q.until = time.time() - 1; bot._questions["7"] = q
    bot.take(press("yes:7"))
    assert not q.done.is_set() and bot.tg.sent[-1][1]["text"] == "That question has run out."


def test_lock_from_the_phone_holds_until_the_mac_unlocks(bot):
    bot.take(msg("/lock")); bot.take(msg("open safari")); bot.take(press("again:1")); bot.take(msg("/awake off")); bot.take(msg("/status"))
    assert bot.desk.queue.recent() == [] and settings.load()["locked"] and settings.load()["awake"]
    assert all("ock" in t for t in bot.tg.said())


def test_the_token_never_shows(bot, caplog):
    def broken(request): raise httpx.ConnectError(f"no route to {request.url}")
    api = telegram.Api("123456789:" + "S" * 35, httpx.MockTransport(broken))
    with caplog.at_level("DEBUG"), pytest.raises(telegram.TelegramError) as e:
        api("getMe")
    assert "SSSS" not in str(e.value) and "SSSS" not in caplog.text and e.value.__cause__ is None
    assert "SSSS" not in settings.scrub("url https://api.telegram.org/bot123456789:" + "S" * 35 + "/getMe")
    assert "hunter2" not in settings.scrub("password: hunter2")


def test_old_orders_and_retries(bot):
    bot.take({"update_id": 3, "message": {**msg("lock my mac")["message"], "date": time.time() - 90_000}})
    assert bot.desk.queue.recent() == []
    bot.desk.queue.add("telegram", "find flights"); bot.desk.queue.set(1, status="failed")
    bot.take(press("again:1"))
    assert bot.desk.queue.get(2).text == "find flights"


# ── Siri ────────────────────────────────────────────────────────────────────
def post(port, body, key="k" * 40, path="/order"):
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body if isinstance(body, bytes) else json.dumps(body).encode(), headers={"X-Jarvis-Key": key})
    try:
        with urllib.request.urlopen(r, timeout=5) as a:
            return a.status, json.loads(a.read())["reply"]
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())["reply"]


def test_siri_needs_the_key_and_a_short_order_and_not_too_often(bot):
    bot.desk.bot = bot
    s = siri.Siri(bot.desk, 0, key=lambda: "k" * 40, find=lambda: "127.0.0.1", allowed=lambda ip: True)
    s.wait_s = .2
    s.start()
    try:
        assert power.wait_for(lambda: s.state == "on", 3)
        assert post(s.port, {"text": "open safari"}, key="wrong")[0] == 401
        assert post(s.port, {"text": "open safari"}) == (200, "I'm on it. The answer comes on Telegram.")      # it takes longer than Siri waits
        assert post(s.port, b"{nope")[0] == 400 and post(s.port, {"text": ""})[0] == 400 and post(s.port, {"text": "x" * 9000})[0] == 413
        assert post(s.port, {"text": "x"}, path="/admin")[0] == 404
        assert [post(s.port, {"text": "x"})[0] for _ in range(5)][-1] == 429
    finally:
        s.stop()
    assert bot.desk.queue.get(1).source == "siri"


def test_siri_only_ever_listens_on_the_private_network():
    class R:
        returncode, stdout = 0, "192.168.1.20\n"
    assert siri.tailscale_ip(lambda *a, **k: R) == ""
    R.stdout = "100.101.102.103\n"
    assert siri.tailscale_ip(lambda *a, **k: R) == "100.101.102.103"
    assert not siri.on_tailnet("127.0.0.1") and not siri.on_tailnet("8.8.8.8")


# ── power, health, keeper ───────────────────────────────────────────────────
def test_battery_guard_warns_then_lets_the_mac_sleep_then_comes_back(monkeypatch):
    ran, said = [], []
    monkeypatch.setattr(power.Awake, "_keep_from_idling", lambda self: None)
    monkeypatch.setattr(power.Awake, "_undo_if_i_die", lambda self: None)
    a = power.Awake(said.append, lambda t: None, run=lambda *c, **k: ran.append(c[-1]) or (0, ""))
    a.set(True)
    for percent, plugged in ((50, False), (19, False), (18, False), (14, False), (13, False), (14, True), (60, True)):
        a.check(percent, plugged)
    assert ran == ["1", "0", "1"] and len(said) == 2 and "14%" in said[1]
    a.check(60, True, "hot: running at 60% speed")
    assert "Give it air" in said[-1]


def test_without_the_permission_it_says_so_and_claims_nothing(monkeypatch):
    monkeypatch.setattr(power.Awake, "_keep_from_idling", lambda self: None)
    a = power.Awake(run=lambda *c, **k: (1, "sudo: a password is required"), log=lambda t: None)
    assert "permission" in a.set(True) and not a.on


def test_reading_what_the_mac_says():
    assert power.battery("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t79%; discharging; 9:18 remaining") == (79, False)
    assert power.battery("Now drawing from 'AC Power'\n -InternalBattery-0\t80%; AC attached; not charging") == (80, True)
    assert power.sleep_disabled(" SleepDisabled\t\t1\n") and not power.sleep_disabled(" SleepDisabled\t\t0\n")
    assert power.heat("CPU_Speed_Limit \t= 60") == "hot: running at 60% speed" and power.heat("Note: No thermal warning level has been recorded") == "cool"
    assert power.lid_closed('"AppleClamshellState" = Yes') and not power.lid_closed('"AppleClamshellState" = No')


class App:
    """`open -W`: stays until JARVIS has gone."""
    def __init__(self, lives): self.lives = lives
    def poll(self): self.lives -= 1; return None if self.lives > 0 else 0


def keep(lives, ask=lambda: True, on_purpose=lambda: False, rounds=3):
    now, started, ended, waits = [0.0], [], [], []
    k = keeper.Keeper(lambda: None, ask, lambda: ended.append(1), on_purpose, lambda s: (waits.append(s), now.__setitem__(0, now[0] + s)), lambda: now[0], lambda t: None)

    def start():
        started.append(1); k.leaving = len(started) > rounds
        return App(lives)
    k._start = start
    k.run()
    return started, ended, [w for w in waits if w != 1]


def test_the_keeper_brings_him_back_more_slowly_each_time_but_not_after_quit():
    started, ended, pauses = keep(5)
    assert len(started) == 4 and not ended and pauses == [4, 8, 16]
    assert len(keep(5, on_purpose=lambda: True)[0]) == 1


def test_the_keeper_ends_a_frozen_jarvis_after_three_misses():
    answers = iter([True, False, False, True] + [False] * 500)
    started, ended, _ = keep(1000, ask=lambda: next(answers), rounds=1)
    assert len(ended) >= 1 and len(started) == 2


def test_health_says_no_when_the_window_thread_hangs(monkeypatch):
    monkeypatch.setenv(health.KEPT, "1"); monkeypatch.setattr(health, "_loop", None)
    s = health.serve(0); port = s.server_address[1]
    try:
        health.beat(); assert health.ask(port)
        monkeypatch.setattr(health, "_beat", time.monotonic() - 60)
        assert not health.ask(port) and s.server_address[0] == "127.0.0.1"
    finally:
        s.shutdown(); s.server_close()
    monkeypatch.delenv(health.KEPT); assert health.serve(0) is None


def test_the_login_item_opens_nothing_by_itself(capsys, monkeypatch, tmp_path):
    p = keeper.plist()
    assert p["RunAtLoad"] and p["ThrottleInterval"] == 15 and p["ProcessType"] == "Interactive" and p["ProgramArguments"][-1] == "run"
    monkeypatch.setattr(keeper, "PLIST", tmp_path / "x.plist"); monkeypatch.setattr(keeper, "APP", tmp_path); monkeypatch.setattr(keeper, "LOGS", tmp_path)
    monkeypatch.setattr(keeper.subprocess, "run", lambda *a, **k: pytest.fail("it ran something"))
    monkeypatch.setattr(keeper, "_login_item", lambda on: "Jarvis.exe")          # not this computer's real sign-in entry
    monkeypatch.setattr(keeper.sys, "argv", ["keeper", "write"])
    assert keeper.main() == 0 and ("At your next sign-in" if keeper.WINDOWS else "launchctl bootstrap") in capsys.readouterr().out


# ── the desk ────────────────────────────────────────────────────────────────
def test_switched_off_it_opens_nothing_and_asks_the_keychain_nothing(monkeypatch):
    monkeypatch.setattr(settings, "secret", lambda s: pytest.fail("read the Keychain"))
    d = desk_mod.Desk(host=None, log=lambda t: None); d.start()
    assert not d.running and d.queue is None


def test_the_queue_lives_with_the_settings(private):
    orders.Queue().close()
    assert (private / "remote" / "orders.db").exists()


def test_without_a_token_it_says_what_is_missing():
    d = desk_mod.Desk(host=None, log=lambda t: None); d.open()
    assert not d.running and "token" in d.problem


def test_reports_attach_only_his_own_new_or_wanted_files(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path)); monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for f in ("Documents/report.pdf", "Documents/.secret/keys.txt", "Library/log.txt", "Desktop/old.pdf"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True); (tmp_path / f).write_text("x")
    import os
    os.utime(tmp_path / "Desktop/old.pdf", (1, 1))
    said = ["Saved ~/Documents/report.pdf, ~/Documents/.secret/keys.txt, ~/Library/log.txt and ~/Desktop/old.pdf"]
    names = lambda text: [p.name for p in desk_mod.files_for(text, said, time.time() - 60)]           # noqa: E731
    assert names("write a report") == ["report.pdf"] and names("send me the old pdf") == ["report.pdf", "old.pdf"]
