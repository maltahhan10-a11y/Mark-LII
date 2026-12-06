"""Timers, alarms, focus sessions and scheduled routines -- one clock for all.

One daemon thread sleeps until the next thing is due (a Condition wakes it
early when the list changes), so an idle schedule costs nothing. Everything
is saved to config/schedule.json and survives a restart: a timer that came
due while JARVIS was closed fires on the next start, marked late; a repeating
alarm that was missed simply moves on to its next time.

Kinds
    timer     counts down a duration. Pausable, extendable.
    alarm     a wall-clock time, once or repeating (daily, weekdays, weekends,
              or days like "mon,wed,fri").
    focus     a Pomodoro session: work / break phases, a long break every
              fourth cycle. One item that re-arms itself at each phase change.
    routine   runs a saved routine (actions/routines.py) at a time, repeating.

The fire callback gets (item, event) and runs on the scheduler thread; it
must hand anything Qt-shaped to the GUI thread itself.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STORE = BASE_DIR / "config" / "schedule.json"
LATE_LIMIT = 6 * 3600          # a one-off overdue by more than this is dropped, not fired
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass
class Item:
    id: str
    kind: str                   # timer | alarm | focus | routine
    label: str
    due: float                  # epoch seconds; for a paused timer, when it was paused
    duration: float = 0.0       # timer: total seconds (for the progress ring); focus: this phase
    start: float = 0.0          # when the current countdown began
    repeat: str = ""            # "" | daily | weekdays | weekends | "mon,wed"
    at: str = ""                # alarm / routine: "HH:MM"
    paused_left: float | None = None
    data: dict = field(default_factory=dict)

    def remaining(self, now: float) -> float:
        if self.paused_left is not None:
            return self.paused_left
        return max(0.0, self.due - now)

    def view(self, now: float) -> dict:
        d = asdict(self)
        d["remaining"] = round(self.remaining(now), 1)
        d["when"] = datetime.fromtimestamp(self.due).strftime("%a %H:%M")
        return d


# ── time helpers ──────────────────────────────────────────────────────────────
def parse_clock(text: str) -> tuple[int, int] | None:
    """'7:30', '07:30', '7pm', '7:30 pm', '19.30' -> (19, 30)."""
    t = str(text or "").strip().lower().replace(".", ":").replace(" ", "")
    if not t:
        return None
    pm, am = t.endswith("pm"), t.endswith("am")
    if pm or am:
        t = t[:-2]
    h, _, m = t.partition(":")
    try:
        hh, mm = int(h), int(m or 0)
    except ValueError:
        return None
    if am or pm:
        if not 1 <= hh <= 12:
            return None
        hh = (hh % 12) + (12 if pm else 0)
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return hh, mm


def _repeat_days(repeat: str) -> set[int] | None:
    r = (repeat or "").strip().lower()
    if not r:
        return None
    if r in ("daily", "everyday", "every day"):
        return set(range(7))
    if r == "weekdays":
        return {0, 1, 2, 3, 4}
    if r == "weekends":
        return {5, 6}
    days = {_DAYS.index(d[:3]) for d in r.replace(" ", "").split(",") if d[:3] in _DAYS}
    return days or None


def normalise_repeat(repeat: str) -> str:
    r = (repeat or "").strip().lower()
    if r in ("", "once", "none", "no"):
        return ""
    if r in ("daily", "everyday", "every day"):
        return "daily"
    if r in ("weekdays", "weekends"):
        return r
    days = _repeat_days(r)
    return ",".join(_DAYS[d] for d in sorted(days)) if days else ""


def next_at(hh: int, mm: int, repeat: str, now: float) -> float:
    """The next epoch time at hh:mm on an allowed day, strictly after `now`."""
    base = datetime.fromtimestamp(now)
    days = _repeat_days(repeat)
    for add in range(0, 8):
        d = (base + timedelta(days=add)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if d.timestamp() <= now:
            continue
        if days is None or d.weekday() in days:
            return d.timestamp()
    return (base + timedelta(days=1)).replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp()


def fmt_duration(sec: float) -> str:
    sec = int(round(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    parts = [f"{h} hour{'s' * (h != 1)}"] if h else []
    if m:
        parts.append(f"{m} minute{'s' * (m != 1)}")
    if s and not h:
        parts.append(f"{s} second{'s' * (s != 1)}")
    return " ".join(parts) or "0 seconds"


def clock_text(sec: float) -> str:
    sec = max(0, int(sec + 0.999))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# ── the scheduler ─────────────────────────────────────────────────────────────
class Scheduler:
    def __init__(self, path: Path | None = STORE, clock=time.time, on_fire=None):
        self.path = path
        self.clock = clock
        self.on_fire = on_fire              # callable(item, event: dict)
        self._items: dict[str, Item] = {}
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stop = False
        self.stopwatch: dict = {"start": None, "elapsed": 0.0, "laps": []}
        self._late: list[Item] = []
        self._load()

    # ── persistence ──────────────────────────────────────────────────────────
    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        now = self.clock()
        for d in raw.get("items", []):
            try:
                it = Item(**d)
            except TypeError:
                continue
            if it.paused_left is None and it.due <= now:
                if it.repeat and it.at and (hm := parse_clock(it.at)):
                    it.due = next_at(*hm, it.repeat, now)        # missed while closed: move on
                elif now - it.due <= LATE_LIMIT:
                    self._late.append(it)                        # fire on start, marked late
                    continue
                else:
                    continue
            self._items[it.id] = it
        sw = raw.get("stopwatch")
        if isinstance(sw, dict):
            self.stopwatch.update({k: sw[k] for k in ("start", "elapsed", "laps") if k in sw})

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = {"items": [asdict(i) for i in self._items.values()], "stopwatch": self.stopwatch}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except Exception as exc:
            print(f"[Scheduler] save failed: {exc}")

    def _changed(self) -> None:
        self._save()
        self._cv.notify_all()

    # ── thread ───────────────────────────────────────────────────────────────
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="scheduler")
        self._thread.start()

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify_all()

    def _run(self) -> None:
        late, self._late = self._late, []
        for it in late:
            self._emit(it, {"type": "done", "late": True})
        while True:
            with self._cv:
                if self._stop:
                    return
                wait = self._next_wait()
                if wait > 0:
                    self._cv.wait(timeout=min(wait, 3600))
                    continue
                fired = self._collect_due()
            for it, ev in fired:
                self._emit(it, ev)

    def _next_wait(self) -> float:
        now = self.clock()
        dues = [i.due for i in self._items.values() if i.paused_left is None]
        return (min(dues) - now) if dues else 3600.0

    def tick(self) -> int:
        """Fire whatever is due now (the thread does this; tests call it)."""
        with self._cv:
            fired = self._collect_due()
        for it, ev in fired:
            self._emit(it, ev)
        return len(fired)

    def _collect_due(self) -> list[tuple[Item, dict]]:
        now = self.clock()
        out = []
        for it in list(self._items.values()):
            if it.paused_left is not None or it.due > now:
                continue
            if it.kind == "focus":
                out.append((Item(**asdict(it)), self._advance_focus(it, now)))
            elif it.repeat and it.at and (hm := parse_clock(it.at)):
                out.append((Item(**asdict(it)), {"type": "done"}))
                it.due = next_at(*hm, it.repeat, now)
            else:
                out.append((self._items.pop(it.id), {"type": "done"}))
        if out:
            self._save()
        return out

    def _emit(self, it: Item, ev: dict) -> None:
        if self.on_fire:
            try:
                self.on_fire(it, ev)
            except Exception as exc:
                print(f"[Scheduler] fire handler failed: {exc}")

    # ── focus ────────────────────────────────────────────────────────────────
    def _advance_focus(self, it: Item, now: float) -> dict:
        d = it.data
        if d.get("phase") == "work":
            d["done"] = d.get("done", 0) + 1
            if d["done"] >= d.get("cycles", 4):
                self._items.pop(it.id, None)
                return {"type": "focus_complete", "cycles": d["done"]}
            long_ = d["done"] % 4 == 0
            d["phase"] = "long_break" if long_ else "break"
            secs = 60 * (d.get("long_break", 15) if long_ else d.get("break", 5))
        else:
            d["phase"] = "work"
            secs = 60 * d.get("work", 25)
        it.start, it.due, it.duration = now, now + secs, secs
        return {"type": "focus_phase", "phase": d["phase"], "cycle": d.get("done", 0) + (d["phase"] == "work"),
                "cycles": d.get("cycles", 4), "minutes": round(secs / 60)}

    # ── public API ───────────────────────────────────────────────────────────
    def _add(self, it: Item) -> Item:
        with self._cv:
            self._items[it.id] = it
            self._changed()
        return it

    @staticmethod
    def _id() -> str:
        return uuid.uuid4().hex[:8]

    def add_timer(self, seconds: float, label: str = "") -> Item:
        seconds = max(1.0, float(seconds))
        now = self.clock()
        return self._add(Item(self._id(), "timer", (label or fmt_duration(seconds)).strip()[:60],
                              now + seconds, seconds, now))

    def add_alarm(self, hh: int, mm: int, label: str = "", repeat: str = "") -> Item:
        now, rep = self.clock(), normalise_repeat(repeat)
        due = next_at(hh, mm, rep, now)
        return self._add(Item(self._id(), "alarm", (label or "Alarm").strip()[:60], due, 0.0, now,
                              rep, f"{hh:02d}:{mm:02d}"))

    def add_routine(self, name: str, hh: int, mm: int, repeat: str = "daily") -> Item:
        now, rep = self.clock(), normalise_repeat(repeat) or "daily"
        for it in list(self._items.values()):          # one schedule per routine
            if it.kind == "routine" and it.label.lower() == name.lower():
                self._items.pop(it.id)
        return self._add(Item(self._id(), "routine", name.strip()[:60], next_at(hh, mm, rep, now), 0.0, now,
                              rep, f"{hh:02d}:{mm:02d}"))

    def start_focus(self, work: int = 25, brk: int = 5, cycles: int = 4, long_break: int = 15,
                    label: str = "Focus") -> Item:
        self.cancel(kind="focus")
        work, brk = max(1, int(work)), max(1, int(brk))
        now = self.clock()
        return self._add(Item(self._id(), "focus", (label or "Focus").strip()[:60], now + 60 * work, 60.0 * work, now,
                              data={"phase": "work", "work": work, "break": brk, "long_break": max(1, int(long_break)),
                                    "cycles": max(1, int(cycles)), "done": 0}))

    def items(self, kind: str | None = None) -> list[Item]:
        with self._cv:
            its = [i for i in self._items.values() if kind is None or i.kind == kind]
        return sorted(its, key=lambda i: (i.paused_left is not None, i.due))

    def find(self, query: str = "", kind: str | None = None) -> list[Item]:
        """By id, by label (case-insensitive, substring) -- or every item of a kind."""
        q = (query or "").strip().lower()
        its = self.items(kind)
        if not q:
            return its
        exact = [i for i in its if i.id == q or i.label.lower() == q]
        return exact or [i for i in its if q in i.label.lower()]

    def cancel(self, query: str = "", kind: str | None = None) -> list[Item]:
        q = (query or "").strip().lower()
        hits = self.items(kind) if q in ("", "all", "everything") else self.find(q, kind)
        if q == "" and kind is None:
            hits = []                                    # never cancel everything by accident
        with self._cv:
            for i in hits:
                self._items.pop(i.id, None)
            if hits:
                self._changed()
        return hits

    def pause(self, query: str = "") -> list[Item]:
        now, out = self.clock(), []
        with self._cv:
            for i in (self.find(query, "timer") + self.find(query, "focus")):
                if i.paused_left is None:
                    i.paused_left = max(0.0, i.due - now)
                    out.append(i)
            if out:
                self._changed()
        return out

    def resume(self, query: str = "") -> list[Item]:
        now, out = self.clock(), []
        with self._cv:
            for i in (self.find(query, "timer") + self.find(query, "focus")):
                if i.paused_left is not None:
                    left = i.paused_left
                    i.paused_left = None
                    i.due = now + left
                    i.start = i.due - i.duration
                    out.append(i)
            if out:
                self._changed()
        return out

    def extend(self, query: str, seconds: float) -> list[Item]:
        out = []
        with self._cv:
            for i in self.find(query, "timer"):
                if i.paused_left is not None:
                    i.paused_left = max(1.0, i.paused_left + seconds)
                else:
                    i.due = max(self.clock() + 1, i.due + seconds)
                i.duration = max(1.0, i.duration + seconds)
                out.append(i)
            if out:
                self._changed()
        return out

    def skip_phase(self) -> None:
        """End the current focus phase now (e.g. skip a break)."""
        with self._cv:
            for i in self._items.values():
                if i.kind == "focus":
                    i.paused_left = None
                    i.due = self.clock()
            self._changed()

    def snooze(self, label: str, minutes: float = 5) -> Item:
        base = label[:-len(" (snoozed)")] if label.endswith(" (snoozed)") else label
        return self.add_timer(60 * minutes, f"{base} (snoozed)")

    def countdown(self) -> Item | None:
        """The countdown the orb should show: a running timer or focus phase, soonest first."""
        live = [i for i in self.items() if i.kind in ("timer", "focus")]
        return live[0] if live else None

    # ── stopwatch ────────────────────────────────────────────────────────────
    def stopwatch_elapsed(self) -> float:
        sw = self.stopwatch
        return sw["elapsed"] + ((self.clock() - sw["start"]) if sw["start"] else 0.0)

    def stopwatch_start(self) -> float:
        with self._cv:
            if not self.stopwatch["start"]:
                self.stopwatch["start"] = self.clock()
            self._save()
        return self.stopwatch_elapsed()

    def stopwatch_stop(self) -> float:
        with self._cv:
            self.stopwatch["elapsed"] = self.stopwatch_elapsed()
            self.stopwatch["start"] = None
            self._save()
        return self.stopwatch["elapsed"]

    def stopwatch_lap(self) -> float:
        e = self.stopwatch_elapsed()
        with self._cv:
            self.stopwatch["laps"] = (self.stopwatch["laps"] + [round(e, 2)])[-50:]
            self._save()
        return e

    def stopwatch_reset(self) -> None:
        with self._cv:
            self.stopwatch = {"start": None, "elapsed": 0.0, "laps": []}
            self._save()


_instance: Scheduler | None = None
_lock = threading.Lock()


def get() -> Scheduler:
    global _instance
    with _lock:
        if _instance is None:
            _instance = Scheduler()
        return _instance
