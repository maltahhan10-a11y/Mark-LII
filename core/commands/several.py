"""Several requests in one message: do every one of them, and give one answer.

core/commands/compound.py cuts the message up; this carries the pieces out. What the router needs from here is
the Several class; Outcome, Part and Waiting live here because both sides pass them around.
"""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from core.commands import direct, prepare, recipes


@dataclass
class Outcome:
    say: object = None                               # text, or an iterator of sentences; None: a sound is enough
    skill: str = ""
    by: str = ""                                     # direct | apple | gemma | agent | question | reply | none
    ok: bool = True
    sound: str = ""                                  # done | fail | "" for none
    asked: bool = False                              # waiting for the user now
    args: dict = field(default_factory=dict)
    detail: str = ""                                 # what the tool itself said, when a sound is all he gets
    parts: list = field(default_factory=list)        # one Part for each request, when there were several


@dataclass
class Part:
    """One of the requests in a message, and how it went."""
    text: str
    state: str = "waiting"                           # waiting | doing | done | failed | asking | left | stopped
    say: str = ""                                    # the answer, or why not

    @property
    def ok(self) -> bool:
        return self.state == "done"


@dataclass
class Waiting:
    kind: str                                        # yes | detail
    run: object                                      # yes: () -> Outcome; detail: (answer) -> Outcome
    until: float
    event: threading.Event | None = None             # set for an agent step blocked on this
    said_yes: bool = False
    no: object = None                                # () -> Outcome when the answer is no; None: "Left it."


# These end things, so they come after everything else in the message, and after its questions.
_LAST = frozenset({"lock_mac", "shutdown_mac", "restart_mac", "sleep_display", "goodbye"})
# These only read, so several in a row are asked at the same time.
_READS = recipes.from_reading | {"mac_app:list", "timer:list"}
TOGETHER = 4


class Several:
    """The half of the router that deals with more than one request. It uses the router's own _decide() for each."""

    def on_parts(self, parts: list[Part]) -> None:
        """Called whenever one of them moves on. The phone shows it as a list that ticks itself off."""

    def holds(self, tool: str, args: dict) -> bool:
        """Will doing this stop and wait for somebody? Then it waits until the rest is done. Questions that
        JARVIS asks by voice come back as Outcome.asked and are held anyway."""
        return False

    def _all(self, said: str, texts: list[str], snap) -> Outcome:
        """Do every one, in the order given. Look-ups that stand next to each other run side by side; one that fails
        stops nothing; one that needs a yes is asked about when the others are done; locking the Mac and the like
        comes last. One outcome for the lot."""
        parts = [Part(t) for t in texts]
        held: list[tuple] = []                       # (number, the question or "", what runs it: Waiting or a function)
        self.progress(f"{len(parts)} things to do")
        self.on_parts(parts)
        i = 0
        while i < len(parts):
            if self._stopped(parts):
                break
            steps = [(i, *self._plan(parts[i], snap, i))]
            while self._reads(steps[-1][1]) and len(steps) < TOGETHER and (n := i + len(steps)) < len(parts) and direct.match(parts[n].text):
                step = (n, *self._plan(parts[n], snap, n))
                steps.append(step)
                if not self._reads(step[1]):
                    break
            run_now = [x for x in steps if self._reads(x[1])] or steps[:1]
            if len(run_now) == 1:
                self._do(parts, run_now[0], held)
            else:
                with ThreadPoolExecutor(max_workers=len(run_now)) as pool:
                    list(pool.map(lambda x: self._do(parts, x, held), run_now))
            i += len(run_now)
        held.sort(key=lambda h: (h[1] == "last", h[0]))
        return self._held(said, parts, held)

    def _stopped(self, parts: list[Part]) -> bool:
        if not self.cancel.is_set():
            return False
        for p in parts:
            if p.state in ("waiting", "doing"):
                p.state, p.say = "stopped", "stopped"
        return True

    @staticmethod
    def _reads(s) -> bool:
        return s is not None and (s.tool in _READS or f"{s.tool}:{s.fixed.get('action')}" in _READS) and s.reply == "answer"

    def _plan(self, p: Part, snap, n: int):
        """(skill or None, its arguments, the function that does it). Whatever goes wrong here belongs to this request alone."""
        try:
            return self._decide(p.text, snap if n == 0 else None)
        except Exception as exc:
            print(f"[Router] {p.text!r}: {type(exc).__name__}: {exc}")
            return None, None, lambda why=f"I couldn't work that one out ({exc}).": Outcome(why, ok=False)

    def _do(self, parts: list[Part], step, held: list) -> None:
        n, s, args, run = step
        p = parts[n]
        if s is not None and s.name in _LAST:
            held.append((n, "last", run))
            return
        if s is not None and args is not None and self.holds(*prepare.ready(*s.call(args), p.text)):
            held.append((n, "", run))
            return
        p.state = "doing"
        self.progress(f"{n + 1} of {len(parts)}: {p.text}")
        self.on_parts(parts)
        self._finish(p, self._safely(run), n, held)
        self.on_parts(parts)

    def _safely(self, run) -> Outcome:
        try:
            return run()
        except Exception as exc:
            print(f"[Router] {type(exc).__name__}: {exc}")
            return Outcome(f"That one broke: {str(exc)[:120] or type(exc).__name__}", ok=False, sound="fail")

    def _finish(self, p: Part, out: Outcome, n: int, held: list) -> None:
        if out.asked:
            w, self._waiting = self._waiting, None
            p.state = "asking"
            held.append((n, _flat(out.say), w))
            return
        p.say = _flat(out.say) or out.detail
        p.state = "done" if out.ok and p.say != "Left it." else "left" if out.ok else "failed"

    def _held(self, said: str, parts: list[Part], held: list, heard: bool = False) -> Outcome:
        """What was kept for the end: questions one after the other, then the things that end everything."""
        while held:
            n, question, w = held.pop(0)
            p = parts[n]
            if self._stopped(parts):
                break
            if not isinstance(w, Waiting):          # no question of his own: just its turn
                self._do_held(parts, n, w, held)
                continue

            def on(run, *answer):
                self._finish(p, self._safely(lambda: run(*answer)), n, held)
                if p.state == "asking":              # one more detail wanted: it stays at the front
                    held.insert(0, held.pop())
                self.on_parts(parts)
                return self._held(said, parts, held, True)

            def no():
                p.state, p.say = "left", "Left it."
                return self._held(said, parts, held, True)
            self._waiting = Waiting(w.kind, (lambda *a: on(w.run, *a)), self._clock() + self.ask_for, no=no)
            self.on_parts(parts)
            done = "" if heard else told(parts)
            return Outcome(f"{done} {question}".strip(), asked=True, by="ask", parts=parts)
        self.on_parts(parts)
        ok = all(p.state in ("done", "left") for p in parts)
        lines = told(parts)
        self.last_question = (said, "\n".join(f"{p.text}: {p.say or p.state}" for p in parts))
        return Outcome(lines or None, "several", "several", ok, ("done" if ok else "fail") if not lines else "", parts=parts)

    def _do_held(self, parts, n, run, held) -> None:
        p = parts[n]
        p.state = "doing"
        self.progress(f"{n + 1} of {len(parts)}: {p.text}")
        self.on_parts(parts)
        self._finish(p, self._safely(run), n, held)
        if p.state == "asking":
            held.insert(0, held.pop())


def _flat(say) -> str:
    """Words, whether they came whole or as a stream of sentences."""
    if say is None:
        return ""
    return " ".join((say if isinstance(say, str) else " ".join(str(x) for x in say)).split())


def told(parts: list[Part]) -> str:
    """How it went, for the ear: the answers, then what did not work. Actions that worked need no words."""
    said = [p.say for p in parts if p.state == "done" and p.say and worth_saying(p)]
    bad = [p for p in parts if p.state in ("failed", "stopped")]
    if bad:
        did = sum(p.state == "done" for p in parts)
        why = " ".join(f"Not done: {p.text}. {p.say.rstrip('.')}." if p.state == "failed" and p.say else f"Not done: {p.text}." for p in bad)
        return " ".join([*said, f"{did} of {len(parts)} done." if did else "", why]).strip()
    return " ".join(said)


_PLAIN = re.compile(r"^(?:done|opened|closed|hid|hidden|created|added|set|ok(?:ay)?|playing|paused|muted|unmuted|turned|saved|locked|timer|alarm|launched|quit|volume|brightness|switched)\b", re.I)


def worth_saying(p: Part) -> bool:
    """"Opened Safari." is for the list on the phone; the weather is for the ear."""
    return not _PLAIN.match(p.say)
