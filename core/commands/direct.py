"""Clear commands, matched with no model: "open notes", "volume 40", "timer for 10 minutes".

Each rule is a pattern for the whole sentence, so "open the question of funding"
does not open anything: what comes after "open" must be an app that is
installed, a site, or a note. Anything not matched exactly goes to the model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from core.commands.addressed import remark, strip_name
from core.fast import when


@dataclass
class Match:
    skill: str
    args: dict = field(default_factory=dict)


_POLITE = re.compile(r"^(?:(?:can|could|would|will) you\s+|please\s+|just\s+|go ahead and\s+|i want you to\s+|i'd like you to\s+|"
                     r"now\s+|quickly\s+|and\s+|then\s+|also\s+)+|\s+(?:please|for me|now|right now|thanks|thank you|real quick)$", re.I)


def tidy(text: str) -> str:
    s = strip_name(text).replace("’", "'")
    s = re.sub(r"\s*[.!?]+$", "", s)
    for _ in range(3):
        s2 = _POLITE.sub("", s).strip(" ,")
        if s2 == s:
            break
        s = s2
    return s


# Whole sentences with nothing to fill in.
_EXACT = {
    "volume_up": r"(?:turn (?:it|the (?:volume|sound|music)) up|turn up (?:the )?(?:volume|sound|music)|volume up|louder|make it louder)(?: a (?:bit|little))?",
    "volume_down": r"(?:turn (?:it|the (?:volume|sound|music)) down|turn down (?:the )?(?:volume|sound|music)|volume down|quieter|lower the volume|make it quieter)(?: a (?:bit|little))?",
    "mute": r"(?:un)?mute(?: (?:it|the (?:sound|volume|mac|pc|computer)))?|silence the sound",
    "brightness_up": r"(?:turn (?:the )?brightness up|brightness up|brighter|make (?:it|the screen) brighter)",
    "brightness_down": r"(?:turn (?:the )?brightness down|brightness down|dim (?:it|the screen)|dimmer|make (?:it|the screen) (?:dimmer|darker))",
    "music_pause": r"(?:pause|stop|pause it)(?: the)?(?: music| song| spotify)|pause(?: it)?",
    "music_play": r"(?:play|resume|unpause|continue)(?: the| some| my)?(?: music| song)|resume",
    "music_next": r"(?:next|skip)(?: (?:the |this )?(?:song|track|one))?|skip (?:it|this)",
    "music_previous": r"(?:previous|last) (?:song|track)|go back a (?:song|track)",
    "music_now": r"what(?:'s| is) (?:this song|playing|this track)(?: called)?|what song is (?:this|playing)",
    "screenshot": r"(?:take|grab) a screenshot|screenshot(?: this)?",
    "lock_mac": r"lock (?:my |the |this )?(?:mac|macbook|pc|laptop|computer|screen)|lock it",
    "undo": r"undo(?: that| it)?|put (?:it|that) back(?: the way it was)?|take that back",
    "timer_list": r"how (?:long|much time)(?: is)? (?:is )?left(?: on (?:the|my) timer)?|what timers do i have",
    "timer_cancel": r"(?:cancel|stop|end|turn off) (?:the|my) (?:timer|alarm)",
    "system_status": r"(?:how(?:'s| is)|what(?:'s| is)) (?:my|the) battery(?: at| level)?|battery(?: status| level)?",
    "hub_open": r"(?:show|open) (?:me )?(?:the |your )?(?:hub|dashboard)",
    "hub_close": r"(?:hide|close) (?:the |your )?(?:hub|dashboard)",
    "orb_hide": r"hide yourself|hide the orb|go away",
    "orb_show": r"come back|show (?:yourself|the orb)",
    "core_open": r"(?:show|open|explode)(?: me)?(?: up)? (?:the |your )?(?:(?:helix|reactor) )?core(?: up)?|explode the reactor",
    "core_close": r"(?:close|assemble) (?:the |your )?(?:(?:helix|reactor) )?core|put (?:the |your )?(?:core|reactor) (?:back )?together|assemble the reactor",
    "globe": r"(?:show|open)(?: me)? the (?:globe|world map)",
    "close_window": r"close (?:this|the) window", "minimize": r"minimi[sz]e(?: this| it| the window)?",
    "maximize": r"maximi[sz]e(?: this| it| the window)?", "show_desktop": r"show (?:me )?(?:my|the) desktop",
    "full_screen": r"(?:make (?:it|this) |go |exit )?full ?screen", "new_tab": r"(?:open )?a? ?new tab", "close_tab": r"close (?:this|the) tab",
    "next_tab": r"next tab", "prev_tab": r"previous tab", "go_back": r"go back(?: a page)?", "refresh_page": r"(?:refresh|reload)(?: (?:the|this) page)?",
    "scroll_down": r"(?:keep )?scroll(?:ing)?(?: down)?", "scroll_up": r"scroll up", "copy": r"copy (?:this|that|it)", "paste": r"paste(?: (?:it|that|here))?",
    "select_all": r"select all", "save_file": r"save (?:this|it|the (?:file|document))", "dark_mode": r"(?:switch to |turn on |toggle )?(?:dark|light) mode",
    "zoom_in": r"zoom in", "zoom_out": r"zoom out", "focus_start": r"(?:start )?(?:a )?(?:focus (?:mode|session)|pomodoro)",
    "focus_stop": r"(?:stop|end) (?:the )?(?:focus(?: (?:mode|session))?|pomodoro)", "close_camera": r"close the camera",
    "list_open_apps": r"what apps are (?:open|running)", "reminders_list": r"what are my reminders|what(?:'s| is) on my (?:to-?do )?list",
    "mail_unread": r"(?:any|do i have)(?: any)? new (?:e-?mails?|mail)|check my (?:e-?mail|mail)",
    "look_screen": r"what(?:'s| is) on my screen|look at my screen",
}
_EXACT_RE = [(k, re.compile(rf"^(?:{v})$", re.I)) for k, v in _EXACT.items()]
_SHORT_OK = {"resume", "pause", "skip", "next", "louder", "quieter", "mute", "unmute", "undo", "battery", "brighter", "dimmer", "paste"}


_AT = rf"(?:at|by) (?:\d{{1,2}}(?:[:.]\d\d)?|{when.NUM}(?: (?:ten|fifteen|twenty|thirty|forty five|forty|fifty))?)(?: ?(?:[ap]\.?m\.?|o'?clock))?(?: in the (?:morning|afternoon|evening))?"
_ON = r"(?:today|tonight|tomorrow(?: (?:morning|afternoon|evening|night))?|(?:on |next )?(?:mon|tues|wednes|thurs|fri|satur|sun)day)"
_REMIND = re.compile(rf"^remind me to (.+?),? ((?:{_ON} )?{_AT}(?: {_ON})?)$", re.I)


def _open(what: str, close: bool) -> Match | None:
    from core.fast import apps, links, notes
    raw = what.strip()
    w = re.sub(r"^(?:the|my|up)\s+", "", raw, flags=re.I).lower()
    w = re.sub(r"\s+(?:app|application)$", "", w)
    if close:
        hit = apps.find(w)
        return Match("close_app", {"name": hit[0]}) if hit else None
    if m := re.match(r"(.+?)\s+notes?$", w):                     # "my gym note"
        if re.search(r"\bnote\b", w) or re.match(r"^my\b", raw, re.I):
            return Match("note_open", {"title": m[1]})
    if w in links.HOMES and not (apps.find(w, 100) or (None,))[0]:
        return Match("open_site", {"site": w})
    if re.fullmatch(r"[\w-]+(?:\.[\w-]+)+", w):
        return Match("open_site", {"site": w})
    hit = apps.find(w)
    if hit and (hit[2] >= 88 or len(w.split()) <= 2):
        return Match("open_app", {"name": hit[0]})
    for t in notes.titles():
        if t.lower().strip() == w:
            return Match("note_open", {"title": t})
    return None


def _num(s: str) -> float | None:
    v = when.number(s)
    return None if v is None else int(v) if v == int(v) else v


def exact(text: str) -> bool:
    """One of the set phrases, word for word."""
    s = tidy(text).lower()
    return any(p.match(s) for _k, p in _EXACT_RE)


def match(text: str) -> Match | None:
    s = tidy(text)
    low = s.lower()
    if not low or len(low) > 160:
        return None
    for skill, pat in _EXACT_RE:
        if pat.match(low):
            return Match(skill)
    if m := re.match(rf"^(?:open|launch|start|bring up|pull up|show me|go to|افتح)\s+(.+)$", s, re.I):
        if got := _open(m[1], False):
            return got
    if m := re.match(r"^(?:close|quit|exit|kill|shut)\s+(?:down\s+)?(.+)$", s, re.I):
        if got := _open(m[1], True):
            return got
    if m := re.match(rf"^(?:set |turn |put )?(?:the )?(?:volume|sound)(?: up| down)?(?: to| at)? {when.NUM}\s*(?:%|percent)?$", low):
        return Match("volume_set", {"value": _num(m[1])})
    if "timer" in low or low.startswith("time "):
        secs = when.seconds(low)
        if secs and re.match(r"^(?:set|start|make|give me|put on|timer|time|an?|\w+ timer)\b", low):
            label = re.search(r"\bfor (?:the |my )?([a-z ]+)$", low) or re.match(r"^(?:set an? )?([a-z]+) timer\b", low)
            name = label[1].strip() if label else ""
            args = {"minutes": secs // 60, "seconds": secs % 60} if secs % 60 else {"minutes": secs // 60}
            if name and not re.search(rf"\b(?:{when.NUM}|minutes?|hours?|seconds?|an?|set|start|half)\b", name):
                args["label"] = name
            return Match("timer_set", {k: v for k, v in args.items() if v})
    if m := re.match(r"^(?:set an? alarm for|alarm (?:for|at)|wake me(?: up)? at)\s+(.+)$", low):
        if t := when.clock(m[1]):
            rep = next((r for r in ("weekdays", "weekends", "daily") if r in m[1] or (r == "daily" and "every day" in m[1])), None)
            return Match("alarm_set", {"time": f"{t[0]:02d}:{t[1]:02d}", **({"repeat": rep} if rep else {})})
    if m := _REMIND.match(s):
        # Only "do X" and a time. "when I get home" or two things at once need reading, so the model has those.
        if not re.search(r"\b(?:when|if|every|until|unless|and|then|that|this|it)\b", m[1], re.I) and not when.STARTS.search(m[1]):
            return Match("remind", {"title": m[1], "due": " ".join(m[2].split())})
    if m := re.match(r"^(?:what(?:'s| is)|show me what(?:'s| is)) on my calendar(?: (?:for )?(?:today|tomorrow|this week))?$", low):
        return Match("calendar_list")
    if m := re.match(r"^(?:add|put|write|stick)\s+(.+?)\s+(?:to|on|in|into|onto)\s+(?:my |the )?(.+?)\s+note$", s, re.I):
        if not re.fullmatch(r"(?:this|that|it|these|those)", m[1], re.I):
            return Match("note_add", {"title": m[2], "text": m[1]})
    if m := re.match(r"^(?:make|create|start|write)?\s*(?:a )?new note(?: (?:called|named|titled)\s+(.+?))?(?:\s*(?:saying|with|that says|:)\s+(.+))?$", s, re.I):
        if m[1] or m[2]:
            return Match("note_new", {"title": m[1] or " ".join(m[2].split()[:6]), **({"body": m[2]} if m[2] else {})})
    if m := re.match(r"^(?:take a note|note down|make a note)(?: that| of| saying|:|,)?\s+(.+)$", s, re.I):
        if not re.match(r"(?:called|named)\b", m[1], re.I):
            return Match("note_new", {"title": " ".join(m[1].split()[:6]), "body": m[1]})
    if re.search(r"\bflights?\b|\bfly (?:to|from)\b", low) and not remark(s):
        from core.fast import flights
        t = flights.parse(s)
        if t and t.destination and not re.search(r"\b(?:track|status|radar|book|overhead|above)\b", low):
            return Match("flights", {"request": s})
    if m := re.match(r"^(?:search|look|check)\s+(?:on\s+|through\s+)?(\w+)\s+for\s+(.+)$", s, re.I) or None:
        from core.fast import links
        if m[1].lower() in links.SITES or m[1].lower() in links.sites():
            return Match("search_site", {"site": m[1].lower(), "query": m[2]})
    if m := re.match(r"^(?:search|look|find)\s+(?:up\s+|for\s+)?(.+?)\s+on\s+(\w+)$", s, re.I):
        from core.fast import links
        if m[2].lower() in links.SITES:
            return Match("search_site", {"site": m[2].lower(), "query": m[1]})
    if m := re.match(r"^google\s+(.+)$", s, re.I):
        return Match("search_site", {"site": "google", "query": m[1]})
    if m := re.match(r"^play\s+(.+?)\s+on\s+youtube$", s, re.I):
        return Match("youtube_play", {"query": m[1]})
    if m := re.match(r"^(?:what(?:'s| is) the )?weather(?: like)?(?: (?:today|now))?(?: in ([\w ]+?))?(?: today| now)?$", low):
        return Match("weather", {"city": m[1]} if m[1] else {})
    from actions import routines
    key = re.sub(r"^(?:run|start|activate)\s+(?:my |the )?|\s+routine$", "", low)
    data = routines._load()
    if key in data or (key + " mode") in data:
        return Match("routine_run", {"name": key if key in data else key + " mode"})
    return None


def complete(text: str) -> bool:
    """Is this partial sentence already a whole command that more words would not change?
    Used to act before the end-of-sentence silence. Only things that can be undone by saying so."""
    m = match(text)
    if m is None:
        return False
    s = tidy(text).lower()
    return m.skill in ("open_app", "open_site", "volume_up", "volume_down", "mute", "music_pause", "music_next",
                       "brightness_up", "brightness_down") and len(s.split()) >= (1 if s in _SHORT_OK else 2)
