"""The queue and its one worker.

An order is a row in SQLite before anything happens with it, so a crash loses nothing. The worker takes
the oldest, hands it to the same router that answers the microphone, and everything that router wants to
do passes one door: rules.judge(). One order at a time keeps a 16 GB Mac inside its memory.

An order can hold several requests ("open three apps, close two, what's the weather"). All of them are
done, what needs a yes is asked about after the rest, and one report says how each of them went.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as TooLong
from dataclasses import dataclass, field
from pathlib import Path

from core.commands import agent, router, several
from core.remote import power, rules, settings
from core.remote.settings import scrub

STEP_S, TASK_S, ASK_S = 300, 1800, 600
OPEN = ("queued", "running", "waiting_approval")
SCHEMA = """create table if not exists tasks(
  id integer primary key autoincrement, source text not null, text text not null, status text not null default 'queued',
  created_at real not null, started_at real, finished_at real, result_text text not null default '',
  attachments text not null default '[]', progress_message_id integer, unfinished text not null default '')"""


@dataclass
class Order:
    id: int
    source: str
    text: str
    status: str = "queued"
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    result_text: str = ""
    attachments: list = field(default_factory=list)
    progress_message_id: int | None = None
    unfinished: str = ""                             # of several requests, the ones that did not work: for "Retry those"


class Queue:
    def __init__(self, path: Path | str | None = None):
        self._lock = threading.RLock()
        path = path or settings.FOLDER / "orders.db"
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        if path != ":memory:":
            self._db.execute("pragma journal_mode=wal")
        self._db.execute(SCHEMA)
        if "unfinished" not in {r["name"] for r in self._db.execute("pragma table_info(tasks)")}:       # a file from before 18 December 2026
            self._db.execute("alter table tasks add column unfinished text not null default ''")
        self.more = threading.Event()

    @staticmethod
    def _order(r) -> Order:
        d = dict(r)
        d["attachments"] = json.loads(d["attachments"] or "[]")
        return Order(**d)

    def add(self, source: str, text: str, attachments=()) -> Order:
        with self._lock:
            cur = self._db.execute("insert into tasks(source, text, created_at, attachments) values(?,?,?,?)",
                                   (source, text.strip()[:4000], time.time(), json.dumps([str(a) for a in attachments])))
            o = self.get(cur.lastrowid)
        self.more.set()
        return o

    def get(self, n: int) -> Order | None:
        with self._lock:
            r = self._db.execute("select * from tasks where id=?", (n,)).fetchone()
        return self._order(r) if r else None

    def set(self, n: int, **what) -> None:
        if "attachments" in what:
            what["attachments"] = json.dumps(what["attachments"])
        with self._lock:
            self._db.execute(f"update tasks set {', '.join(k + '=?' for k in what)} where id=?", (*what.values(), n))

    def take(self) -> Order | None:
        with self._lock:
            r = self._db.execute("select id from tasks where status='queued' order by id limit 1").fetchone()
            if r is None:
                self.more.clear()
                return None
            self.set(r["id"], status="running", started_at=time.time())
            return self.get(r["id"])

    def recent(self, n: int = 10) -> list[Order]:
        with self._lock:
            return [self._order(r) for r in self._db.execute("select * from tasks order by id desc limit ?", (n,))]

    def count(self, *status: str) -> int:
        with self._lock:
            return self._db.execute(f"select count(*) from tasks where status in ({','.join('?' * len(status))})", status).fetchone()[0]

    def broken_off(self) -> list[Order]:
        """After a restart: what was in the middle of running. Never started again without being asked."""
        with self._lock:
            got = [self._order(r) for r in self._db.execute("select * from tasks where status in ('running','waiting_approval')")]
            self._db.execute("update tasks set status='interrupted', finished_at=? where status in ('running','waiting_approval')", (time.time(),))
        return got

    def close(self) -> None:
        with self._lock:
            self._db.close()


class Stopped(Exception):
    """Cancelled from the phone, or out of time."""


class Phone:
    """What the worker needs from whoever gave the order. The Telegram bot is one; tests use another."""

    def progress(self, o: Order, text: str) -> None: ...
    def parts(self, o: Order, parts: list) -> None: ...          # several requests: how each one stands now
    def approve(self, o: Order, question: str, cancel: threading.Event) -> bool: return False
    def ask(self, o: Order, question: str, cancel: threading.Event) -> str | None: return None
    def report(self, o: Order, text: str, ok: bool, files=()) -> None: ...


class _Router(router.Router):
    """The desk's router, with the questions going to the phone. It does not ask about risky steps
    itself: the door in front of every tool does, once, for all of them."""

    def __init__(self, run: "_Run", declarations):
        super().__init__(run.door, declarations, run.progress, ask_for=ASK_S + 30)
        self._run = run

    def ask_yes(self, question: str) -> bool:
        return self._run.approve(question)

    def holds(self, tool: str, args: dict) -> bool:
        """What the door will ask about goes after the rest of the order, so one unanswered button holds up nothing."""
        w = self._run.w
        return rules.judge(tool, args, lid_shut=w.lid(), locked=w.locked())[0] == rules.ASK

    def on_parts(self, parts: list) -> None:
        if not self._run.cancel.is_set():
            self._run.parts = parts
            self._run.w.phone.parts(self._run.o, parts)

    def run_skill(self, s, args, said, by, snap=None, sure=False):
        return super().run_skill(s, args, said, by, snap, sure=True)


def _apart(work, *args) -> Future:
    """Run something on a thread of its own, so a step that hangs holds up nothing but itself."""
    f: Future = Future()

    def go():
        try:
            f.set_result(work(*args))
        except BaseException as exc:
            f.set_exception(exc)
    threading.Thread(target=go, daemon=True, name="order-step").start()
    return f


class _Run:
    """One order being carried out. Its own router and its own Cancel, so a step that is still winding
    down after a cancel can never act for the order that comes next."""

    def __init__(self, worker: "Worker", o: Order):
        self.w, self.o = worker, o
        self.cancel = threading.Event()
        self.deadline = time.monotonic() + worker.task_s
        self.steps, self.last = 0, ""
        self.agreed: set[str] = set()                # questions answered yes and not used yet
        self.results: list[str] = []                 # what the tools said, for the files in it
        self.parts: list = []                        # of an order with several requests: how each one stands
        self.router = _Router(self, worker.declarations)
        self.router.turns = list(worker.turns)

    def stop(self) -> None:
        self.cancel.set(); self.router.cancel.set(); self.w.stop_tools()

    def answer(self) -> tuple[str, bool]:
        from core.commands.context import Snapshot
        said = self.o.text
        if self.o.attachments:
            said += " (the files I sent: " + ", ".join(self.o.attachments) + ")"
        out = self._within(lambda: self.router.handle(said, Snapshot()))
        for _ in range(8):                           # it may ask something, and then something else
            if not out.asked:
                break
            question = _words(out.say)
            if out.parts:                            # the list on the phone already says how the others went
                question = question.removeprefix(several.told(out.parts)).strip()
            if self.router.waiting_for == "yes":
                reply = "yes" if self.approve(question) else "no"
            else:
                reply = self._waiting(lambda: self.w.phone.ask(self.o, question, self.cancel))
                if reply is None:
                    raise Stopped("I needed an answer and didn't get one, so I left it.")
            out = self._within(lambda r=reply: self.router.handle(r, Snapshot()))
        if self.cancel.is_set():
            raise Stopped("Stopped.")
        if out.parts:
            self.parts = out.parts
            self.w.turns = self.router.turns[-8:]
            return listed(out.parts), out.ok
        text = _words(out.say) or (f"{self.last[:1].upper()}{self.last[1:]}." if out.ok and self.last else "Done." if out.ok else "That didn't work.")
        self.w.turns = self.router.turns[-8:]
        return text, out.ok

    def _within(self, work):
        """Run part of an order, watching the clock and the Cancel button. Time spent waiting for
        an answer from the phone does not count."""
        f = _apart(work)
        while True:
            try:
                return f.result(timeout=.2)
            except TooLong:
                if f.done():
                    raise
                if self.cancel.is_set():
                    raise Stopped("Stopped.") from None
                if time.monotonic() > self.deadline:
                    self.stop()
                    raise Stopped(f"That took longer than {self.w.task_s // 60} minutes, so I stopped it.") from None

    def progress(self, text: str, state: str = "running") -> None:
        if text and not self.cancel.is_set():
            self.w.phone.progress(self.o, text)

    def approve(self, question: str) -> bool:
        ok = bool(self._waiting(lambda: self.w.phone.approve(self.o, question, self.cancel)))
        if ok:
            self.agreed.add(question)
        return ok

    def _waiting(self, how):
        if self.cancel.is_set():
            return None
        t0 = time.monotonic()
        self.deadline += ASK_S                       # it cannot run out while the question is open
        self.w.queue.set(self.o.id, status="waiting_approval")
        try:
            return how()
        finally:
            self.deadline += time.monotonic() - t0 - ASK_S
            if not self.cancel.is_set():
                self.w.queue.set(self.o.id, status="running")

    # ── the door ───────────────────────────────────────────────────────────
    def door(self, tool: str, args: dict) -> str:
        """Every tool an order reaches for, whoever chose it."""
        if self.cancel.is_set():
            return "Stopped."
        w = self.w
        verdict, why = rules.judge(tool, args, lid_shut=w.lid(), locked=w.locked())
        if verdict == rules.NEVER:
            w.log(f"[Orders] refused {tool} {args.get('action') or ''}")
            return f"Can't do that from the phone. {why}"
        if verdict == rules.ASK and not self._was_agreed(tool, args):
            if not self.approve(f"Shall I {why}?"):
                return "Cannot go on: the user said no. Do not try it another way."
            if self.cancel.is_set():
                return "Stopped."
        self.steps += 1
        self.last = agent.describe(tool, args)
        self.progress(f"Step {self.steps}: {self.last}")
        if tool == "screen_process":                 # normally answered aloud by the microphone session
            return w.see(str(args.get("text") or "What is on the screen?")) if w.see else "Can't look at the screen from here."
        try:
            got = str(_apart(w.run_tool, tool, args).result(timeout=w.step_s) or "Done.")
            self.results.append(got[:20_000])
            return got
        except TooLong:
            w.stop_tools()
            return f"Failed: that step took longer than {w.step_s // 60} minutes."

    def _was_agreed(self, tool: str, args: dict) -> bool:
        """The planner asks in its own words before some steps. The same step is not asked about twice,
        and a yes is good for exactly the question it was given to, once."""
        for why in ("it can't be taken back", *(f"the {k.replace('_', ' ')} came from something I read, not from you" for k in agent._TARGETS)):
            q = agent._question(tool, args, why)
            if q in self.agreed:
                self.agreed.discard(q)
                return True
        return False


class Worker:
    def __init__(self, queue: Queue, phone: Phone, run_tool, declarations=lambda: [], see=None, stop_tools=lambda: None, log=print,
                 lid=power.lid_closed, locked=power.screen_locked, step_s=STEP_S, task_s=TASK_S):
        self.queue, self.phone, self.run_tool, self.declarations, self.see = queue, phone, run_tool, declarations, see
        self.stop_tools, self.log, self.lid, self.locked, self.step_s, self.task_s = stop_tools, log, lid, locked, step_s, task_s
        self.run: _Run | None = None
        self.turns: list[str] = []                   # the last few exchanges, for "and make it shorter"
        self.paused = False                          # /lock: orders stay in the queue
        self._quit = threading.Event()

    @property
    def now(self) -> Order | None:
        return self.run.o if self.run else None

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="orders").start()

    def stop(self) -> None:
        self._quit.set()
        if self.run:
            self.run.stop()
        self.queue.more.set()

    def _loop(self) -> None:
        while not self._quit.is_set():
            o = None if self.paused else self.queue.take()
            if o is not None:
                self.do(o)
            elif self.paused:
                self._quit.wait(1)
            else:
                self.queue.more.wait(60)

    def cancel(self, n: int) -> str:
        o = self.queue.get(n)
        if o is None:
            return f"There is no task #{n}."
        if self.run is not None and self.run.o.id == n:
            self.run.stop()
            return f"Stopping #{n}."
        if o.status in ("queued", "interrupted"):
            self.queue.set(n, status="cancelled", finished_at=time.time())
            return f"Cancelled #{n}."
        return f"#{n} is already {o.status}."

    def do(self, o: Order) -> None:
        run = self.run = _Run(self, o)
        try:
            text, ok = run.answer()
            status = "done" if ok else "failed"
        except Stopped as exc:
            text, ok, status = str(exc), False, "cancelled" if run.cancel.is_set() and str(exc) == "Stopped." else "failed"
        except Exception as exc:
            self.log(f"[Orders] #{o.id}: {type(exc).__name__}: {scrub(exc)}")
            text, ok, status = f"Something broke: {scrub(exc)[:200]}", False, "failed"
        self.run = None
        if self._quit.is_set():
            return                                   # left as running: the next start asks about it
        for p in run.parts:
            if p.state in ("waiting", "doing", "asking"):
                p.state = "stopped"
        if run.parts and not ok and status != "done":
            done = sum(p.ok for p in run.parts)
            if text.startswith(("Stopped", "That took", "I needed")):       # cut off half-way: say what was done before that
                text = f"{text}\n{listed(run.parts)}"
            elif done:
                status = "partly done"
        left = "\n".join(p.text for p in run.parts if not p.ok and p.state != "left")
        self.queue.set(o.id, status=status, finished_at=time.time(), result_text=text[:8000], unfinished=left[:4000])
        from core.remote.desk import files_for
        some = ok or any(p.ok for p in run.parts)
        self.phone.report(self.queue.get(o.id), text, ok, files_for(o.text, [*run.results, text], o.started_at or 0) if some else [])


def _words(say) -> str:
    if say is None:
        return ""
    return (say if isinstance(say, str) else " ".join(str(x) for x in say)).strip()


MARK = {"done": "✓", "failed": "✗", "left": "–", "stopped": "✗", "doing": "▸", "asking": "?", "waiting": "·"}


def listed(parts: list) -> str:
    """Every request with how it went, a line each."""
    out = []
    for p in parts:
        text, say = p.text[:1].upper() + p.text[1:], p.say.strip()
        if say.lower().rstrip(".") in ("done", "ok", "stopped"):
            say = ""                                         # the tick has said that
        elif p.state == "done" and say and not several.worth_saying(p):
            text, say = say.rstrip("."), ""                  # "Opened Safari" says it all
        out.append(f"{MARK.get(p.state, '·')} {text}" + (f": {say}" if say and say.lower() != text.lower() else ""))
    return "\n".join(out)
