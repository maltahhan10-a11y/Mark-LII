"""Between a checked skill call and its tool: spoken values become the exact ones tools want."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from core.fast import when


def stamp(words: str, now: datetime | None = None) -> str | None:
    """"tomorrow at 6" -> "2026-12-17 18:00"; None when there is no date or time in it."""
    now = now or datetime.now()
    if re.fullmatch(r"\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d)?", words.strip()):
        return words.strip().replace("T", " ")
    if m := re.search(r"\bin\b.*\b(?:minute|hour)s?\b", words, re.I):
        secs = when.seconds(m[0])
        return (now + timedelta(seconds=secs)).strftime("%Y-%m-%d %H:%M") if secs else None
    d = when.day(words, now.date())
    cut = when.STARTS.sub(" ", words)                # so "10 january" is not read as ten o'clock
    has_time = re.search(r"\d|\b(?:noon|midnight|o'?clock|am|pm|half|quarter|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", cut, re.I)
    t = when.clock(cut, now if d is None or d == now.date() else None) if has_time else None
    if t and 1 <= t[0] < 12 and re.search(r"\b(?:tonight|evening)\b", words, re.I):
        t = (t[0] + 12, t[1])                        # "tonight at 9", said in the morning
    if t is None and re.search(r"\b(?:tonight|this evening)\b", words, re.I):
        t = (20, 0)
    if t is None and re.search(r"\bmorning\b", words, re.I):
        t = (9, 0)
    if t is None and re.search(r"\bafternoon\b", words, re.I):
        t = (15, 0)
    if d is None and t is None:
        return None
    if d is None:
        d = now.date() if t > (now.hour, now.minute) else now.date() + timedelta(days=1)
    # "at 4" for another day means the afternoon: nobody books a dentist at 4 in the morning.
    if t and d != now.date() and t[0] in range(1, 7) and not re.search(r"\b(?:am|morning)\b", words, re.I):
        t = (t[0] + 12, t[1])
    h, m = t or (9, 0)
    return f"{d} {h:02d}:{m:02d}"


def ready(tool: str, args: dict, said: str = "") -> tuple[str, dict]:
    a = dict(args)
    act = a.get("action")
    for k in ("destination", "place", "city"):
        if isinstance(a.get(k), str):
            a[k] = _city(a[k])
    if tool == "computer_settings" and act in ("mute", "dark_mode", "toggle_wifi"):
        # Each of these has two directions, and which one is in the words: "unmute", "light mode", "turn the Wi-Fi on".
        off, on = bool(re.search(r"\boff\b", said, re.I)), bool(re.search(r"\bon\b", said, re.I))
        if act == "mute" and (re.search(r"\bunmute\b", said, re.I) or (on and re.search(r"\b(?:sound|audio)\b", said, re.I))):
            a["action"] = "unmute"
        elif act == "dark_mode" and "toggle" not in said.lower() and re.search(r"\b(?:dark|light)\b", said, re.I):
            a["value"] = "dark" if bool(re.search(r"\bdark\b", said, re.I)) != off else "light"
        elif act == "toggle_wifi" and on != off:
            a["value"] = "on" if on else "off"
    elif tool == "apple_reminders" and act == "add":
        due = stamp(str(a.pop("due", "") or said))
        if due:
            a["due"] = due
    elif tool == "apple_native" and act == "calendar_create":
        start = stamp(str(a.get("start_date") or said))
        if start:
            a["start_date"] = start
            a.setdefault("end_date", (datetime.strptime(start, "%Y-%m-%d %H:%M") + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"))
    elif tool == "apple_native" and act == "calendar_events" and not a.get("days_ahead"):
        a["days_ahead"] = 1 if "today" in said.lower() else 2 if "tomorrow" in said.lower() else 7
    elif tool == "weather_report":
        a["city"] = a.get("city") or "here"
        if d := when.STARTS.search(said):
            a["time"] = d[0]
    elif tool == "timer" and act == "alarm":
        t = when.clock(str(a.get("time") or said), None)
        if t:
            a["time"] = f"{t[0]:02d}:{t[1]:02d}"
        if a.get("repeat") in ("once", None):
            a.pop("repeat", None)
    elif tool == "timer" and act == "set" and not (a.get("minutes") or a.get("seconds") or a.get("hours")):
        if secs := when.seconds(said):
            a["minutes"], a["seconds"] = secs // 60, secs % 60
    elif tool == "home_assistant" and "." not in str(a.get("entity_id") or "."):
        a["entity_id"] = _device(str(a["entity_id"])) or a["entity_id"]
    return tool, a


def _city(words: str) -> str:
    """A misheard city put right ("Damham"), when it is nearly one we know and nothing else."""
    from core.fast.flights import MAIN
    from rapidfuzz import fuzz, process
    low = words.lower().strip(" .,?")
    if low in MAIN or len(low) < 5 or " " in low:
        return words
    hit = process.extractOne(low, [c for c in MAIN if c.isascii()], scorer=fuzz.ratio, score_cutoff=83)
    return hit[0].title() if hit else words


def _device(words: str) -> str | None:
    try:
        from actions.home_assistant import _friendly_name, _get_ha_client
        from rapidfuzz import fuzz, process
        client, _ = _get_ha_client()
        with client:
            states = client.get("/api/states").json()
        names = {e["entity_id"]: _friendly_name(e).lower() for e in states
                 if e["entity_id"].split(".")[0] in ("light", "switch", "climate", "fan", "cover", "lock", "media_player", "scene")}
        hit = process.extractOne(words.lower(), names, scorer=fuzz.WRatio, score_cutoff=75)
        return hit[2] if hit else None
    except Exception:
        return None
