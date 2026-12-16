"""One sentence in, one outcome out: the order things are tried in.

  1  a yes, a no, or the answer to something JARVIS just asked
  2  a clear command, with no model
  3  the on-device model picks a skill from the shortlist and fills it in
  4  several steps: a saved recipe, then Gemini Flash-Lite, then on-device
  5  a question: the on-device model answers in one line

Actions end in a sound, not a sentence. Anything that sends, deletes or buys is
read back first and needs a spoken yes. When two skills fit equally well, or a
detail is missing, he asks one short question instead of guessing.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field

from core import turn_guard
from core.commands import agent, answer, context, direct, log, picker, prepare, recipes, registry, shortlist, words
from core.commands.addressed import strip_name

YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|do it|go ahead|go on|send it|confirm|confirmed|ok(?:ay)?|please do|correct|that's right|نعم|ايوه|evet)\b[\w\s',.]{0,20}$", re.I)
NO = re.compile(r"^\W*(?:no|nope|nah|don't|do not|stop|cancel|never ?mind|leave it|wait|لا|hayır)\b[\w\s',.]{0,24}$", re.I)
STOP = re.compile(r"^\W*(?:stop|stop it|stop talking|quiet|be quiet|shut up|silence|enough|cancel(?: that)?|never ?mind|توقف|dur)\W*$", re.I)
MORE = re.compile(r"^\W*(?:(?:tell me |say )?more(?: about (?:it|that))?|explain(?: (?:it|that|more))?|go on|in (?:more )?detail|the long version)\W*$", re.I)
_AND = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|and also|and)\b\s+", re.I)
ASK_FOR_S = 25.0                                     # how long a question waits for its answer
SURE_GAP = 0.04


# A general question can skip the skill picker altogether: it is the slowest step.
_ASKS = re.compile(r"^(?:what(?:'s| is| are| was| were| does| do)?|who(?:'s)?|how|why|when|where|which|is|are|was|were|does|do|did|can|could|explain|define|"
                   r"tell me (?:about|a (?:joke|story|fact)))\b", re.I)
_MINE = re.compile(r"\b(?:my|me|i|this|that|here|it|we|our)\b", re.I)
_LIVE = re.compile(r"\b(?:today|tonight|yesterday|last night|latest|now|current(?:ly)?|news|score|won|winning|price|cost|how much is|stock|"
                   r"weather|released?|coming out|election|president|this (?:week|month|year)|20[2-9]\d)\b", re.I)
PLAIN = 0.5                                          # no skill fits better than this: it is only a question


def plain_question(said: str) -> str:
    """"model" or "web" when this is a general question no skill covers, else ""."""
    if not _ASKS.match(said) or (_MINE.search(said) and not re.match(r"tell me", said, re.I)):
        return ""
    if shortlist.scores(said)[0][1] >= PLAIN:
        return ""
    return "web" if _LIVE.search(said) else "model"


@dataclass
class Outcome:
    say: object = None                               # text, or an iterator of sentences; None: a sound is enough
    skill: str = ""
    by: str = ""                                     # direct | apple | gemma | agent | question | reply | none
    ok: bool = True
    sound: str = ""                                  # done | fail | "" for none
    asked: bool = False                              # waiting for the user now
    args: dict = field(default_factory=dict)


@dataclass
class _Waiting:
    kind: str                                        # yes | detail
    run: object                                      # yes: () -> Outcome; detail: (answer) -> Outcome
    until: float
    event: threading.Event | None = None             # set for an agent step blocked on this
    said_yes: bool = False


class Router:
    """execute(tool, args) runs one tool and returns its text. Everything else is a hook with a default."""

    def __init__(self, execute, declarations=lambda: [], progress=lambda text, state="running": None, speak=lambda text: None,
                 clock=time.monotonic, ask_for: float = ASK_FOR_S):
        self.ask_for = ask_for                       # seconds a question stays open
        self.execute, self.declarations, self.progress, self.speak = execute, declarations, progress, speak
        self._clock = clock
        self._waiting: _Waiting | None = None
        self.turns: list[str] = []                   # the last few exchanges, for follow-up questions
        self.last_skill = ""
        self.last_question: tuple[str, str] | None = None    # (what was asked, what was found), for "more"
        self.cancel = threading.Event()

    # ── asking the user ────────────────────────────────────────────────────
    @property
    def waiting_for(self) -> str:
        """"yes", "detail" or "": what kind of answer the open question wants."""
        return self._waiting.kind if self.waiting else ""

    @property
    def waiting(self) -> bool:
        w = self._waiting
        if w is not None and self._clock() > w.until:
            self._waiting = None
            if w.event is not None:
                w.event.set()
            return False
        return w is not None

    def ask_yes(self, question: str) -> bool:
        """Blocks an agent step until the user says yes or no, or the question goes stale."""
        w = _Waiting("yes", None, self._clock() + self.ask_for, threading.Event())
        self._waiting = w
        self.speak(question)
        w.event.wait(self.ask_for + 1)
        if self._waiting is w:
            self._waiting = None
        return w.said_yes

    def _need_yes(self, question: str, run) -> Outcome:
        self._waiting = _Waiting("yes", run, self._clock() + self.ask_for)
        return Outcome(question, asked=True, by="ask")

    def _need_detail(self, question: str, run) -> Outcome:
        self._waiting = _Waiting("detail", run, self._clock() + self.ask_for)
        return Outcome(question, asked=True, by="ask")

    def _reply(self, said: str) -> Outcome | None:
        """Is this the answer to what he asked? None: it is a new request."""
        if not self.waiting:
            return None
        w, self._waiting = self._waiting, None
        yes, no = bool(YES.match(said)), bool(NO.match(said))
        if w.event is not None:
            w.said_yes = yes
            w.event.set()
            return Outcome(by="reply", sound="done" if yes else "") if yes or no else None
        if w.kind == "yes":
            if yes:
                return w.run()
            return Outcome("Left it.", by="reply") if no else None
        if no:
            return Outcome(by="reply")
        # A fresh, clear command is not an answer to "which note?".
        return w.run(said) if direct.match(said) is None else None

    # ── the main way in ────────────────────────────────────────────────────
    def handle(self, heard: str, snap: context.Snapshot | None = None) -> Outcome:
        said = words.fix(strip_name(heard))
        if not said:                                 # only his name
            return Outcome(by="name", sound="listen")
        out = self._reply(said)
        if out is None:
            out = self._stop(said) or self._more(said) or self._route(said, snap)
        self._remember(said, out)
        return out

    def _stop(self, said: str) -> Outcome | None:
        if not STOP.match(said):
            return None
        self.cancel.set()
        return Outcome(by="stop")

    def _more(self, said: str) -> Outcome | None:
        if not (MORE.match(said) and self.last_question):
            return None
        asked, found = self.last_question
        return Outcome(answer.from_result(asked, found, True) if len(found) > answer.SHORT else answer.question(asked, self.turns, True),
                       "more", "question")

    def _route(self, said: str, snap) -> Outcome:
        self.cancel.clear()
        if m := direct.match(said):
            return self.run_skill(registry.get(m.skill), m.args, said, "direct")
        if both := self._several(said):
            return both
        if recipes.find(said):
            return self._task(said, "")
        if how := plain_question(said):
            if how == "web":
                return self._look_up(registry.get("web_answer"), {"query": said}, said, "direct")
            self.last_question = (said, "")
            return Outcome(answer.question(said, self.turns), "question", "direct")
        snap = snap or context.take(said)
        listed = shortlist.pick(said, log.usual_next(self.last_skill))
        try:
            c = picker.choose(said, listed, snap.text())
        except registry.BadCall as exc:
            return self._unsure(said, listed, str(exc))
        except Exception as exc:                     # no on-device model on this Mac: Gemini takes the turn
            print(f"[Router] on-device model: {exc}")
            return self._task(said, snap.text())
        if c.skill == picker.CHAT:
            return Outcome(answer.question(said, self.turns), "chat", c.by or "chat")
        if c.skill == picker.QUESTION:
            self.last_question = (said, "")
            return Outcome(answer.question(said, self.turns), "question", "question")
        return self.run_skill(registry.get(c.skill), c.args, said, c.by, snap)

    def _several(self, said: str) -> Outcome | None:
        """ "Open Safari and turn it up": each part a clear command on its own."""
        parts = [p for p in _AND.split(said) if p.strip()]
        if not 2 <= len(parts) <= 5:
            return None
        ms = [direct.match(p) for p in parts]
        if not all(ms):
            return None
        outs = [self.run_skill(registry.get(m.skill), m.args, p, "direct") for m, p in zip(ms, parts)]
        bad = next((o for o in outs if not o.ok or o.asked), None)
        lines = [o.say for o in outs if isinstance(o.say, str)]
        return bad or Outcome(" ".join(lines) or None, "+".join(m.skill for m in ms), "direct", sound="" if lines else "done")

    def _unsure(self, said: str, listed, why: str) -> Outcome:
        s = next((x for x in listed if x.name != "big_task"), None)
        sc = shortlist.scores(said)
        if len(sc) > 1 and sc[0][1] - sc[1][1] < SURE_GAP:
            a, b = (registry.get(n).about.lower() for n, _ in sc[:2])
            q = f"Do you want me to {a}, or {b}?"
        elif "is missing" in why and s is not None:
            q = f"{s.about}. Which {why.split()[0].replace('_', ' ')}?"
        else:
            q = "I didn't follow that. Say it another way?"
        return self._need_detail(q, lambda more: self._route(f"{said}, {more}", None))

    # ── doing ──────────────────────────────────────────────────────────────
    def run_skill(self, s: registry.Skill, args: dict, said: str, by: str, snap=None, sure: bool = False) -> Outcome:
        if s.name == "big_task":
            return self._task(args.get("goal") or said, snap.text() if snap else "")
        if s.name in ("web_answer", "news"):
            return self._look_up(s, args, said, by)
        tool, a = prepare.ready(*s.call(args), said)
        if not sure and turn_guard._in(turn_guard.FINAL, tool, a):
            return self._need_yes(agent._question(tool, a, "it can't be taken back"),
                                  lambda: self.run_skill(s, args, said, by, snap, sure=True))
        self.progress(agent.describe(tool, a))
        result = str(self.execute(tool, a) or "")
        return self._result(s, args, said, by, result)

    def _result(self, s, args, said, by, result: str) -> Outcome:
        if result.startswith("[ASK]"):
            q = result[5:].strip()
            return self._need_detail(q, lambda more: self._fill(s, args, said, more, q))
        if result.startswith("[CONFIRMATION_PENDING]"):
            return self._confirm_on_screen(s, by)
        if result.startswith("[NEEDS_USER]"):
            q = result[12:].split(" -- ")[0].strip()
            tool, a = prepare.ready(*s.call(args), said)
            return self._need_yes(q, lambda: self._result(s, args, said, by, str(self.execute(tool, {**a, "approved": True}) or "")))
        if result.startswith("[VISION_ACTIVE]"):
            return Outcome(skill=s.name, by=by, args=args)          # the session answers when the picture is read
        if answer.failed(result):
            return Outcome(re.sub(r"^\W*sir,\s*", "", result, flags=re.I)[:220], s.name, by, False, "fail", args=args)
        if s.reply == "sound":
            return Outcome(None, s.name, by, True, "done", args=args)
        self.last_question = (said, result)
        return Outcome(answer.from_result(said, result), s.name, by, args=args)

    def _fill(self, s, args, said, more: str, q: str) -> Outcome:
        """The missing piece arrived. "Should I make it?" is a yes-or-no; the rest goes back into the request."""
        if q.endswith("make it?"):
            if YES.match(more) and s.name in ("note_add", "note_open"):
                return self.run_skill(registry.get("note_new"), {"title": args.get("title", ""), "body": args.get("text", "")}, said, "reply")
            return Outcome("Left it.", by="reply")
        if s.tool == "flights":
            word = "from " if "from" in q else "to " if "Where do you" in q else ""
            return self.run_skill(s, {"request": f"{args.get('request', said)} {word}{more}"}, said, "reply")
        first = next((a.name for a in s.args if a.kind == "text"), None)
        return self.run_skill(s, {**args, first: more} if first else args, said, "reply")

    def _confirm_on_screen(self, s, by) -> Outcome:
        """A button is up. The user's own spoken yes presses it: their words, not the model's."""
        from core import confirm
        title = confirm.pending_title()

        def go() -> Outcome:
            confirm.resolve(True)
            return Outcome(None, s.name, "reply", sound="done")
        out = self._need_yes(f"{title or 'That'}. Are you sure?", go)
        out.skill = s.name
        return out

    def _look_up(self, s, args, said, by) -> Outcome:
        q = args.get("query") or said
        self.progress(f"looking up “{q[:50]}”")
        found = answer.web(q, s.name == "news")
        if not found:                                # every free engine refused: the old search asks Gemini
            found = str(self.execute("web_search", {"query": q, "mode": "news" if s.name == "news" else "search"}) or "")
        self.last_question = (said, found)
        return Outcome(answer.from_result(said, found), s.name, by, args=args)

    def _task(self, goal: str, ctx: str) -> Outcome:
        try:
            text = agent.run(goal, declarations=self.declarations(), execute=self._step, approve=self.ask_yes,
                             progress=self.progress, cancel=self.cancel, context=ctx)
            self.last_question = (goal, text)
            return Outcome(text, "big_task", "agent", not answer.failed(text))
        except agent.NoCloud as exc:
            print(f"[Router] no Gemini: {exc}")
            return self._task_here(goal)

    def _step(self, tool: str, args: dict) -> str:
        """One step of a longer job. A tool that stops to ask gets the user's spoken answer and goes on."""
        result = str(self.execute(tool, args) or "")
        if result.startswith("[NEEDS_USER]"):
            if not self.ask_yes(result[12:].split(" -- ")[0].strip()):
                return "The user said no."
            result = str(self.execute(tool, {**args, "approved": True}) or "")
        if result.startswith("[CONFIRMATION_PENDING]"):
            from core import confirm
            if not self.ask_yes(f"{confirm.pending_title() or 'That'}. Are you sure?"):
                confirm.resolve(False)
                return "The user said no."
            confirm.resolve(True)
            return "Done, the user said yes."
        return result

    def _task_here(self, goal: str) -> Outcome:
        """No internet or no budget: split the task up and do the parts that are plain commands."""
        try:
            parts = agent.split(goal)
        except Exception:
            parts = []
        if len(parts) < 2:
            return Outcome(answer.question(goal, self.turns), "question", "question")
        said: list[str] = []
        for p in parts:
            if self.cancel.is_set():
                return Outcome("Stopped.", "big_task", "local")
            self.progress(p)
            try:
                c = picker.choose(p, [x for x in shortlist.pick(p) if x.name != "big_task"])
            except registry.BadCall:
                return Outcome(f"I got as far as: {p}. That part needs Gemini, which isn't available right now.", "big_task", "local", False, "fail")
            if registry.get(c.skill) is None:
                continue
            o = self.run_skill(registry.get(c.skill), c.args, p, "local")
            if o.asked or not o.ok:
                return o
            if o.say:
                said.append(o.say if isinstance(o.say, str) else " ".join(o.say))
        return Outcome(" ".join(said)[:400] or None, "big_task", "local", sound="" if said else "done")

    # ── memory of the conversation ─────────────────────────────────────────
    def _remember(self, said: str, out: Outcome) -> None:
        if out.skill and out.by != "ask":
            self.last_skill = out.skill
        context.note(said, out.skill or out.by, out.say if isinstance(out.say, str) else ("done" if out.ok else "failed"))
        self.turns.append(f"User: {said}")
        if isinstance(out.say, str):
            self.turns.append(f"JARVIS: {out.say}")
        self.turns = self.turns[-8:]

    def said_back(self, text: str) -> None:
        """What he ended up saying, once a streamed answer has finished."""
        if text:
            self.turns = [*self.turns, f"JARVIS: {text}"][-8:]
