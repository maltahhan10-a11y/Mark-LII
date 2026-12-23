"""The `timer` tool: timers, alarms, a stopwatch and focus (Pomodoro) sessions.

Everything runs on core.scheduler; this module only turns the model's
arguments into calls and answers in one speakable line. When something
fires, main.JarvisLive._on_schedule picks it up (card + chime + a line of
speech), so nothing here blocks or polls.
"""
from __future__ import annotations

from core import scheduler as sch
from core.timefmt import strf
from core.scheduler import clock_text, fmt_duration, parse_clock


def _seconds(p: dict) -> float:
    total = 0.0
    for key, mult in (("hours", 3600), ("minutes", 60), ("seconds", 1)):
        try:
            total += float(p.get(key) or 0) * mult
        except (TypeError, ValueError):
            pass
    return total


def _describe(it, now: float) -> str:
    if it.kind == "timer":
        state = "paused, " if it.paused_left is not None else ""
        return f"{it.label}: {state}{fmt_duration(it.remaining(now))} left"
    if it.kind == "focus":
        ph = it.data.get("phase", "work").replace("_", " ")
        return f"focus ({ph}, cycle {it.data.get('done', 0) + (ph == 'work')} of {it.data.get('cycles')}): {fmt_duration(it.remaining(now))} left"
    rep = f", {it.repeat}" if it.repeat else ""
    return f"{it.label} ({it.kind}) at {strf(sch.datetime.fromtimestamp(it.due), '%a %-I:%M %p')}{rep}"


def timer(parameters: dict | None = None, player=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "set").strip().lower()
    label = str(p.get("label") or "").strip()
    s = sch.get()
    now = s.clock()

    if action == "set":
        secs = _seconds(p)
        if secs <= 0:
            return "How long should the timer be?"
        it = s.add_timer(secs, label)
        return f"Timer set: {it.label}, {fmt_duration(secs)}."

    if action == "alarm":
        hm = parse_clock(p.get("time", ""))
        if not hm:
            return "What time should the alarm go off? Give it as HH:MM."
        it = s.add_alarm(*hm, label or "Alarm", p.get("repeat", ""))
        when = sch.datetime.fromtimestamp(it.due)
        rep = f", repeating {it.repeat}" if it.repeat else ""
        return f"Alarm set for {strf(when, '%-I:%M %p on %A')}{rep} -- {fmt_duration(it.due - now)} from now."

    if action == "list":
        its = s.items()
        sw = s.stopwatch_elapsed()
        lines = [_describe(i, now) for i in its]
        if sw:
            lines.append(f"stopwatch: {clock_text(sw)}{' running' if s.stopwatch['start'] else ' stopped'}")
        return "Nothing scheduled." if not lines else "; ".join(lines) + "."

    if action == "cancel":
        kind = p.get("kind") or None
        query = label or ("all" if kind else "")     # bare "cancel" with no kind matches nothing
        hits = s.cancel(query, kind)
        if not hits and not label and not kind:
            live = s.items("timer")
            if len(live) == 1:                      # "cancel the timer" with only one running
                hits = s.cancel(live[0].id)
        if not hits:
            return "There was nothing matching to cancel."
        return "Cancelled " + ", ".join(f"{h.label} ({h.kind})" for h in hits) + "."

    if action in ("pause", "resume"):
        hits = (s.pause if action == "pause" else s.resume)(label)
        if not hits:
            return f"No running timer to {action}."
        return f"{action.title()}d {', '.join(h.label for h in hits)}."

    if action == "add":
        secs = _seconds(p)
        live = s.find(label, "timer") if label else s.items("timer")
        if not secs or not live:
            return "Which timer, and how much time?"
        hits = s.extend(live[0].id, secs)
        return f"Added {fmt_duration(secs)} to {hits[0].label}: {fmt_duration(hits[0].remaining(now))} left."

    if action == "focus_start":
        it = s.start_focus(p.get("work") or 25, p.get("break") or 5, p.get("cycles") or 4,
                           p.get("long_break") or 15, label or "Focus")
        d = it.data
        return (f"Focus session started: {d['work']} minutes on, {d['break']} off, {d['cycles']} rounds. "
                "I'll keep quiet until the first break.")

    if action == "focus_stop":
        hits = s.cancel(kind="focus")
        return "Focus session ended." if hits else "No focus session is running."

    if action == "stopwatch_start":
        e = s.stopwatch_start()
        return f"Stopwatch running{' from ' + clock_text(e) if e > 1 else ''}."
    if action == "stopwatch_stop":
        return f"Stopwatch stopped at {clock_text(s.stopwatch_stop())}."
    if action == "stopwatch_lap":
        return f"Lap {len(s.stopwatch['laps']) + 1}: {clock_text(s.stopwatch_lap())}."
    if action == "stopwatch_reset":
        s.stopwatch_reset()
        return "Stopwatch reset."
    if action == "stopwatch_read":
        return f"The stopwatch reads {clock_text(s.stopwatch_elapsed())}."

    return f"Unknown timer action '{action}'."
