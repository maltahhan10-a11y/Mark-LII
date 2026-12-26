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
    loose: bool = False                              # said as a remark ("it's too loud"): more may follow, so never act early


_POLITE = re.compile(r"^(?:(?:can|could|would|will) you\s+|please\s+|just\s+|go ahead and\s+|i want you to\s+|i'd like you to\s+|"
                     r"i need you to\s+|i want to\s+|i'd like to\s+|let's\s+|now\s+|quickly\s+|and\s+|then\s+|also\s+)+|\s+(?:please|for me|now|right now|thanks|thank you|real quick)$", re.I)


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
    "volume_up": r"(?:turn (?:it|the (?:volume|sound|music)) up|turn up (?:the )?(?:volume|sound|music)|volume up|louder|make it (?:a (?:bit|little) )?louder|(?:crank|bump) (?:it|the (?:volume|sound|music)) up|turn (?:that|this) up|(?:raise|increase) the (?:volume|sound)|bring the (?:volume|sound) up)(?: a (?:bit|little))?|a (?:bit|little) louder",
    "volume_down": r"(?:turn (?:it|the (?:volume|sound|music)) down|turn down (?:the )?(?:volume|sound|music)|volume down|quieter|make it (?:a (?:bit|little) )?quieter|turn (?:that|this) down|(?:lower|decrease|reduce) the (?:volume|sound)|bring the (?:volume|sound) down)(?: a (?:bit|little))?|a (?:bit|little) quieter",
    "mute": r"(?:un)?mute(?: (?:it|this|that|everything|(?:the|my) (?:sound|volume|audio|mac|pc|computer|laptop)))?|silence the sound|turn (?:the|my) (?:sound|audio) (?:off|on)|turn (?:off|on) (?:the|my) (?:sound|audio)|(?:kill|cut|shush) the sound|(?:give me|turn) the sound back(?: on)?|sound (?:on|off)",
    "brightness_up": r"(?:turn (?:the |my )?(?:screen )?brightness up|turn up (?:the |my )?(?:screen )?brightness|(?:raise|increase) (?:the |my )?(?:screen )?brightness|brightness up|brighter|make (?:it|the screen|my screen) (?:a (?:bit|little) )?brighter|brighten (?:it|the screen|my screen))(?: a (?:bit|little))?",
    "brightness_down": r"(?:turn (?:the |my )?(?:screen )?brightness down|turn down (?:the |my )?(?:screen )?brightness|(?:lower|reduce|decrease) (?:the |my )?(?:screen )?brightness|brightness down|dim (?:it|the screen|my screen)|dimmer|make (?:it|the screen|my screen) (?:a (?:bit|little) )?(?:dimmer|darker))(?: a (?:bit|little))?",
    "music_pause": r"(?:pause|stop|pause it)(?: the)?(?: music| song| spotify| playing)?|(?:pause|stop|hold) (?:this|that|the) (?:song|music)|pause (?:it|this|that)|stop playing(?: (?:music|the music))?",
    "music_play": r"(?:play|resume|unpause|continue)(?: the| some| my)?(?: music| song)|resume|(?:put|turn) (?:some |the |my )?music on|(?:put|turn) on (?:some |the |my )?music|(?:keep|start) playing",
    "music_next": r"(?:next|skip)(?: (?:the |this |that )?(?:song|track|one))?|skip (?:it|this|that)|(?:play|go to|skip to|put on) the next (?:song|track|one)|skip to the next(?: one)?",
    "music_previous": r"(?:the )?(?:previous|last) (?:song|track)|go back a (?:song|track)|(?:play|go back to|put on|go to) the (?:previous|last) (?:song|track|one)(?: again)?",
    "music_now": r"what(?:'s| is) (?:this song|playing|this track)(?: called)?|what song is (?:this|playing|on)(?: (?:right )?now)?|who(?:'s| is)? (?:sings|singing|sang) this(?: song)?|(?:what(?:'s| is)) the name of (?:this|the) (?:song|track)|name (?:this|that) (?:song|track)",
    "screenshot": r"(?:take|grab|get|make|snap) (?:a |me a )?screen ?shot(?: of (?:this|that|it|my screen|the screen))?|screen ?shot(?: (?:this|that|it|my screen|the screen))?|(?:capture|snip) (?:this|my screen|the screen)",
    "lock_mac": r"lock (?:my |the |this )?(?:mac|macbook|pc|laptop|computer|screen)|lock (?:it|up)|lock everything",
    "undo": r"undo(?: that| it)?|put (?:it|that) back(?: the way it was)?|take that back|undo (?:what you (?:just )?did|the last thing(?: you did)?)|(?:change|turn) (?:it|that) back|revert (?:that|it)",
    "timer_list": r"how (?:long|much time|much longer|much)(?: is| does| do i have)?(?: is)?(?: left)?(?: on)? (?:the|my) timer(?: have)?(?: left)?|how (?:long|much time)(?: is| do i have)? (?:is )?left(?: on (?:the|my) timer)?|check (?:the|my) timers?|time left on (?:the|my) timer|what timers do i have",
    "timer_cancel": r"(?:cancel|stop|end|turn off|kill|delete|clear|forget) (?:the|my|that) (?:timer|alarm)",
    "system_status": r"(?:how(?:'s| is)|what(?:'s| is)) (?:my|the) battery(?: at| level)?|battery(?: status| level)?|(?:what(?:'s| is)|how(?:'s| is)) (?:my|the) (?:cpu|ram|memory|gpu|processor)(?: (?:usage|use|at|doing|load|temperature|temp))?|how much (?:ram|memory|cpu) (?:am i using|is being used|is (?:in use|used|free|left)|do i have (?:left|free))|(?:is|how hot is) (?:my|the) (?:pc|computer|laptop|cpu|gpu)(?: (?:hot|overheating|too hot))?",
    "system_report": r"how(?:'s| is) (?:my|the) (?:pc|computer|laptop|mac|machine|system) (?:doing|running|holding up|looking)|(?:run |give me |do )?(?:a |the )?(?:full )?(?:check )?(?:system|computer|pc) (?:status|report|check|scan|diagnostics?)(?: report| check)?|status report|(?:run )?(?:a )?diagnostics?|(?:hey )?edith,? (?:status|report)(?: report)?",
    "hub_open": r"(?:show|open) (?:me )?(?:the |your )?(?:hub|dashboard)",
    "hub_close": r"(?:hide|close) (?:the |your )?(?:hub|dashboard)",
    "orb_hide": r"hide yourself|hide the orb|go away",
    "orb_show": r"come back|show (?:yourself|the orb)",
    "core_open": r"(?:show|open|explode)(?: me)?(?: up)? (?:the |your )?(?:(?:helix|reactor) )?core(?: up)?|explode the reactor",
    "core_close": r"(?:close|assemble) (?:the |your )?(?:(?:helix|reactor) )?core|put (?:the |your )?(?:core|reactor) (?:back )?together|assemble the reactor",
    "globe": r"(?:show|open)(?: me)? the (?:globe|world map)",
    "close_window": r"close (?:this|it|(?:this|the|that|my)(?: current| front)? window)", "minimize": r"minimi[sz]e(?: this| it| (?:this|the|that|my)(?: current)? window)?",
    "maximize": r"maximi[sz]e(?: this| it| (?:this|the|that|my)(?: current)? window)?|make (?:this|the|that|my) window (?:bigger|as big as possible)", "show_desktop": r"show (?:me )?(?:my|the) desktop|(?:minimi[sz]e|hide) (?:everything|all(?: (?:of )?(?:my |the )?windows)?)|(?:take me|go) to (?:my|the) desktop",
    "full_screen": r"(?:make (?:it|this|that|the video) |go |exit |leave |enter |get out of |come out of )?full ?screen(?: (?:this|it|that))?", "new_tab": r"(?:open |give me )?(?:a |another )?new tab|open another tab", "close_tab": r"close (?:this|the|that)(?: current)? tab",
    "next_tab": r"next tab", "prev_tab": r"previous tab", "go_back": r"go back(?: a page)?", "refresh_page": r"(?:refresh|reload)(?: (?:it|this|(?:the|this|my) (?:page|tab|site)))?",
    "scroll_down": r"(?:keep )?scroll(?:ing)?(?: down)?(?: a (?:bit|little)| more| further)?", "scroll_up": r"scroll (?:back )?up(?: a (?:bit|little)| more| further)?", "copy": r"copy (?:this|that|it)", "paste": r"paste(?: (?:it|that|here))?",
    "select_all": r"select all", "save_file": r"save(?: (?:this|it|(?:the|my|this) (?:file|document|work)))?", "dark_mode": r"(?:switch to |go to |turn on |turn off |toggle |use )?(?:dark|light) mode|(?:put|switch) (?:it|(?:my|the) (?:pc|computer|laptop|mac|screen)) (?:in|into|to|on) (?:dark|light) mode",
    "zoom_in": r"zoom in", "zoom_out": r"zoom out", "focus_start": r"(?:start )?(?:a )?(?:focus (?:mode|session)|pomodoro)",
    "focus_stop": r"(?:stop|end) (?:the )?(?:focus(?: (?:mode|session))?|pomodoro)", "close_camera": r"close the camera",
    "list_open_apps": r"what apps are (?:open|running)", "reminders_list": r"what are my reminders|what(?:'s| is) on my (?:to-?do )?list|(?:read|show|tell)(?: me)? my reminders|what do i (?:have|need) to do(?: today)?",
    "mail_unread": r"(?:any|do i have|have i got|got|are there)(?: any)? new (?:e-?mails?|mail)|(?:check|read)(?: me)? my (?:new |unread )?(?:e-?mails?|mail|inbox)|do i have (?:any )?(?:e-?mails?|mail)|what(?:'s| is) in my inbox",
    "look_screen": r"what(?:'s| is) on my screen|(?:look at|read) (?:my|the) screen|what can you see on (?:my|the) screen|(?:read|tell me) what(?:'s| is) on (?:my|the) screen|what am i looking at|(?:look at|have a look at) this",
    "sleep_display": r"turn (?:off )?(?:the|my) (?:screen|display|monitor)(?: off)?|turn off (?:the|my) (?:screen|display|monitor)|sleep the (?:screen|display)",
    "wifi": r"turn (?:the |my )?wi-?fi (?:off|on)|turn (?:off|on) (?:the |my )?wi-?fi|toggle (?:the |my )?wi-?fi|wi-?fi (?:off|on)",
    "restart_mac": r"(?:restart|reboot)(?: (?:my|the|this) (?:pc|computer|laptop|mac|machine))?",
    "shutdown_mac": r"(?:shut ?down|turn off|power off) (?:my|the|this) (?:pc|computer|laptop|mac|machine)|(?:shut|turn|power) (?:my|the|this) (?:pc|computer|laptop|mac|machine) (?:down|off)",
    "snap_left": r"(?:snap|put|move) (?:it|this|(?:this|the) window)(?: to| on| onto| over to)?(?: the)? left(?: side| half)?",
    "snap_right": r"(?:snap|put|move) (?:it|this|(?:this|the) window)(?: to| on| onto| over to)?(?: the)? right(?: side| half)?",
    "space_station": r"where(?:'s| is) the (?:iss|(?:international )?space station)(?: (?:right )?now)?",
    "planes_overhead": r"what planes? (?:is|are) (?:that|above me|overhead)|what(?:'s| is) that plane",
    "record_gesture": r"(?:add|make|create|record|teach you|show you) (?:a |another )?(?:new |custom )?gesture",
    "list_gestures": r"what(?: are my)? gestures(?: do i have| are there)?|(?:list|show me) my gestures",
}
_EXACT_RE = [(k, re.compile(rf"^(?:{v})$", re.I)) for k, v in _EXACT.items()]
# Said as a complaint; the wish is plain. A longer sentence is somebody talking, so nothing starts before the end.
_LOOSE = {
    "volume_down": r"(?:it|this|that|the (?:music|sound|volume))(?:'s| is) (?:way |a bit |a little )?too loud",
    "volume_up": r"(?:it|this|that|the (?:music|sound|volume))(?:'s| is) (?:way |a bit |a little )?too (?:quiet|low)|i can(?:'t|not| barely) hear (?:it|this|that|anything)",
    "brightness_down": r"(?:it|this|(?:the|my) screen)(?:'s| is) (?:way |a bit |a little )?too bright",
    "brightness_up": r"(?:it|this|(?:the|my) screen)(?:'s| is) (?:way |a bit |a little )?too (?:dark|dim)",
}
_LOOSE_RE = [(k, re.compile(rf"^(?:{v})$", re.I)) for k, v in _LOOSE.items()]
_SHORT_OK = {"resume", "pause", "skip", "next", "louder", "quieter", "mute", "unmute", "undo", "battery", "brighter", "dimmer", "paste"}


_AT = rf"(?:at|by) (?:\d{{1,2}}(?:[:.]\d\d)?|{when.NUM}(?: (?:ten|fifteen|twenty|thirty|forty five|forty|fifty))?)(?: ?(?:[ap]\.?m\.?|o'?clock))?(?: in the (?:morning|afternoon|evening))?"
_ON = r"(?:today|tonight|tomorrow(?: (?:morning|afternoon|evening|night))?|(?:on |next )?(?:mon|tues|wednes|thurs|fri|satur|sun)day)"
_REMIND = re.compile(rf"^remind me to (.+?),? ((?:{_ON} )?{_AT}(?: {_ON})?)$", re.I)


_CLOCK = rf"(?:half past {when.NUM}|quarter (?:past|to) {when.NUM}|(?:\d{{1,2}}(?:[:. ]\d\d)?|{when.NUM}(?: (?:ten|fifteen|twenty|thirty|forty five|forty|fifty))?)(?: ?(?:[ap]\.?m\.?|o'?clock))?)"
_WHEN = rf"(?:{_ON}(?: {_AT})?|{_AT}(?: {_ON})?|in (?:half an hour|(?:{when.NUM}) (?:minutes?|mins?|hours?|days?|weeks?)(?: and a half)?))"
# "remind me at 5 to call mum", "remind me to stretch in an hour", "set a reminder for 6 pm to feed the cat"
_REMINDS = (re.compile(rf"^remind me ({_WHEN}) (?:to|about) (.+)$", re.I), re.compile(rf"^(?:set|make|add|create) (?:a |me a )?reminder (?:for )?({_WHEN}|{_CLOCK}) (?:to|about) (.+)$", re.I))
_REMINDS_LAST = re.compile(rf"^(?:remind me (?:to|about)|(?:set|make|add|create) (?:a |me a )?reminder (?:to|about|for)) (.+?),? ({_WHEN})$", re.I)
_ALARM = re.compile(rf"^(?:(?:set|put on) (?:an?|my|the) alarm|alarm|wake me(?: up)?|get me up|i (?:need|have) to (?:be|get|wake) up|(?:be|get|wake) up)(?: (?:for|at))?"
                    rf"( tomorrow)?(?: (?:for|at))? ({_CLOCK})( tomorrow)?( (?:in the )?morning)?(?: on (?:weekdays|weekends)| every day)?$", re.I)
# What can be said for "open", when what follows is surely a program.
_OPENS = re.compile(r"^(?:(?:fire|load|boot|start) up|run|switch (?:back )?to|go (?:back )?to|get|i need|bring|where(?:'s| is))\s+(?:up\s+)?(?:the |my )?(.+?)(?:\s+(?:open|up|running|back up))?$", re.I)
_CLOSES = re.compile(r"^(?:close out(?: of)?|(?:quit|exit) out of|get rid of|get out of|end|stop)\s+(?:the |my )?(.+)$", re.I)
_NOT_MUSIC = re.compile(r"\b(?:along|dead|with|against|game|games|chess|cards|video|videos|trailer|movie|film|episode|clip|show|it|that|this|again|back|the next|the last|sound|voicemail|recording|on (?!spotify$)\w+)\b", re.I)
# The hub's own pages, by every name people give them.
PAGES = {"overview": "overview", "tasks": "tasks", "gestures": "gestures", "gesture": "gestures", "holo desk": "camera", "globe": "globe", "agent team": "command", "agents": "command",
         "skills": "skills", "planner": "planner", "logs": "logs", "sketchlab": "sketch", "sketch lab": "sketch", "results": "content", "memory": "memory", "plugins": "plugins",
         "audio": "audio", "settings": "settings", "controls": "controls", "phone": "remote", "system": "telemetry", "files": "files", "screen": "screen"}
_ONLY_OURS = {"holo desk", "agent team", "skills", "planner", "sketchlab", "sketch lab", "gestures", "plugins"}


def _page(s: str) -> str:
    """The hub page meant by "open the gestures panel", "show me your skills" or "open the planner"; "" when none is."""
    m = re.match(r"^(?:open|show|show me|go to|pull up|bring up|take me to)(?: me)?(?: up)?\s+(the |your |jarvis(?:'s)? )?(.+?)( (?:panel|page|tab|section))?$", s, re.I)
    if not m or m[2].lower() not in PAGES:
        return ""
    ours = (m[1] or "").strip().lower()
    return PAGES[m[2].lower()] if m[3] or ours.startswith(("your", "jarvis")) or m[2].lower() in _ONLY_OURS else ""


def _known(name: str) -> bool:
    from core.commands import words
    n = name.lower()
    return any(n in (c.lower(), c.lower().split()[0]) for c in words.contacts() if c.strip())


def _free(s: str, low: str) -> Match | None:
    """The clear shapes with something of the user's own in them: a song, a message, a time, a gesture."""
    # gestures and voices
    if m := re.match(r"^(?:when(?:ever)? i (?:do|make|give(?: you)?|show(?: you)?|draw|hold up)|if i (?:do|make|give(?: you)?|show(?: you)?|draw|hold up)) (?:a |an |the |my )?(.+)$", s, re.I):
        from core import my_gestures
        parts = re.split(r"\s*,\s*|\s+", m[1])
        for n in range(min(4, len(parts) - 1), 0, -1):       # the longest name that is a gesture, then the command
            sign = re.sub(r"\s+(?:sign|gesture)$", "", " ".join(parts[:n]), flags=re.I)
            if my_gestures.known_as(sign):
                rest = parts[n:]
                while rest and rest[0].lower() in ("sign", "gesture", "then", "please", "at", "the", "camera", "you", "should"):
                    rest = rest[1:]
                return Match("add_gesture", {"gesture": sign, "command": " ".join(rest)}) if rest else None
    if m := re.match(r"^when(?:ever)? i (wave|swipe up|swipe down|draw \w+|draw a \w+)(?: at you)? (.+)$", s, re.I):
        from core import my_gestures
        if my_gestures.known_as(m[1].lower().removeprefix("draw ")) and match(m[2]):
            return Match("add_gesture", {"gesture": m[1], "command": m[2]})
    if m := re.match(r"^(?:make|set|use|have) (?:a |the |my )?(.+?) (?:sign|gesture) (?:to )?(.+)$", s, re.I):
        from core import my_gestures
        if my_gestures.known_as(m[1]):
            return Match("add_gesture", {"gesture": m[1], "command": m[2]})
    if m := re.match(r"^(?:(?:change|switch|set|turn) (?:your |the )?voice (?:back )?to|(?:talk|speak|sound) like|(?:use|switch (?:back )?to|change to|put on) (?:the )?)\s*(jarvis|edith|edeth|ultron)(?:'s)?( voice)?$", low):
        if m[2] or not low.startswith("put on") or m[1] == "ultron":
            return Match("change_voice", {"voice": {"edeth": "edith"}.get(m[1], m[1])})
    # reminders and alarms
    title = due = ""
    if m := next((g for p in _REMINDS if (g := p.match(s))), None):
        due, title = m[1], m[m.re.groups]
    elif m := _REMINDS_LAST.match(s):
        title, due = m[1], m[2]
    if title and not re.search(r"\b(?:when|if|every|until|unless|and|then|that|this|it)\b", title, re.I) and not when.STARTS.search(title):
        return Match("remind", {"title": title, "due": " ".join(due.split())})
    if (m := _ALARM.match(low)) and (t := when.clock(re.sub(r"\btomorrow\b", " ", low))):
        tomorrow = "tomorrow" in low
        # The clock rings the next time it is that late. Said before 7 in the morning, "tomorrow at 7" is a day later than that.
        if not tomorrow or t <= (now().hour, now().minute):
            rep = "weekdays" if "weekdays" in low else "weekends" if "weekends" in low else "daily" if "every day" in low else ""
            return Match("alarm_set", {"time": f"{t[0]:02d}:{t[1]:02d}", **({"repeat": rep} if rep else {})})
    # messages: only to somebody who is known, and he reads it back before it goes
    if m := re.match(r"^(?:send (?:a |an )?(?:text|message) to|text|message|tell) ([\w']+(?: [\w']+)?) (?:that |saying (?:that )?|: ?)(.+)$", s, re.I):
        if _known(m[1]):
            return Match("text_send", {"to": m[1], "message": m[2]})
    if m := re.match(r"^(?:text|message) ([\w']+) (?!that\b|saying\b)(.+)$", s, re.I):
        if _known(m[1]) and not re.match(r"(?:about|and|back|to|the|a)\b", m[2], re.I):
            return Match("text_send", {"to": m[1], "message": m[2]})
    # calendar and weather
    if re.match(r"^(?:what(?:'s| is) (?:my schedule|happening|on)|anything (?:on|on my calendar)|(?:what(?:'s| is)|show me|read me) my (?:schedule|calendar|agenda)|what (?:have i got|do i have)(?: on)?|do i have anything(?: on)?|am i (?:free|busy))"
                r"(?: (?:for |on )?(?:today|tonight|tomorrow|this week))(?: on my calendar)?$", low):
        return Match("calendar_list")
    if m := re.match(r"^(?:how(?:'s| is) the weather|(?:the )?(?:weather|forecast)|what(?:'s| is) (?:it like outside|the (?:weather|temperature|forecast)(?: like)?(?: outside)?)|how (?:hot|cold|warm) is it(?: outside)?|is it (?:hot|cold|warm|raining|sunny)(?: outside)?"
                     r"|(?:will it|is it going to|is it gonna) (?:rain|snow|be (?:hot|cold|sunny))|do i need (?:a|an|my) (?:jacket|coat|umbrella))(?: in ([a-z ]+?))?(?: (?:for )?(?:right now|now|today|tonight|tomorrow|this week|this weekend|(?:on )?\w+day))?$", low):
        return Match("weather", {"city": m[1]} if m[1] else {})
    if m := re.match(r"^(?:directions to|how do i get to|take me to|navigate to|how (?:long|far)(?: is it| does it take)?(?: to get)? to) (?:the )?(.+)$", low):
        if m[1] not in PAGES and not re.search(r"\b(?:level|rid|bed|sleep|work out)\b", m[1]):
            return Match("directions", {"destination": m[1]})
    if m := re.match(r"^(?:show|open)(?: me)?(?: the)?(?: live)? (?:cameras? (?:in|from) ([a-z ]+)|([a-z ]+?) (?:live |traffic |street )+cameras?)$", low):
        return Match("cameras", {"place": (m[1] or m[2]).strip()})
    # searching
    from core.fast import links
    if m := re.match(r"^(?:search|look|find)\s+(?:me\s+)?(?:up\s+|for\s+)?(.+?)\s+(?:on|in)\s+(\w+)$", s, re.I) or None:
        if m[2].lower() in links.SITES:
            return Match("search_site", {"site": m[2].lower(), "query": m[1]})
    if (m := re.match(r"^(\w+) search (?:for )?(.+)$", s, re.I)) and m[1].lower() in links.SITES:
        return Match("search_site", {"site": m[1].lower(), "query": m[2]})
    if m := re.match(r"^search up (?:for )?(.+)$", s, re.I):
        return Match("search_site", {"site": "google", "query": m[1]})
    if m := re.match(r"^(?:put on|play) (?:a |an |the |some )?(.+?)(?: videos?)? on youtube$", s, re.I):
        return Match("youtube_play", {"query": m[1]})
    # music by name
    if m := (re.match(r"^(?:play|listen to)(?: me)?(?: some)? (.+?)(?: on spotify)?$", s, re.I) or re.match(r"^put on some (.+?)(?: on spotify)?$", s, re.I)
             or re.match(r"^put some (.+) on(?: spotify)?$", s, re.I)):
        from core.fast import apps
        what = re.sub(r"^my (?=.+playlist)", "", m[1], flags=re.I)
        if len(what.split()) <= 9 and not _NOT_MUSIC.search(what) and not re.fullmatch(r"(?:the |my |some )?(?:music|songs?|something.*|anything|stuff)", what, re.I) and not apps.find(what, 95):
            return Match("music_play_named", {"query": what})
    if m := re.match(r"^(?:type|write)(?: out| in)?\s+(.+)$", s, re.I):
        # "write" is more often a wish for a text of some kind; only a greeting or something in quotes is typed as it is.
        if low.startswith("write") and not re.match(r"[\"“']|(?:hello|hi|hey|yes|no|ok|okay|thanks|thank you)\b", m[1], re.I):
            return None
        if not re.match(r"(?:of|a|an|the|up|it|this|that|my|in|\w+er)\b", m[1], re.I):
            return Match("type_text", {"value": m[1]})
    # a window by name, to one side
    if m := re.match(r"^(?:put|move|snap)\s+(?:the |my )?(.+?)(?: window)?\s+(?:to|on|onto|over to)\s+(?:the )?(left|right)(?: side| half)?$", low):
        from core.fast import apps
        if hit := apps.find(m[1], 95):
            return Match("place_app", {"name": hit[0], "side": m[2]})
    return None


def now():
    from datetime import datetime
    return datetime.now()


def _open(what: str, close: bool, going: bool = False) -> Match | None:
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
    for t in notes.titles() if not going else ():             # "go to the gym" is no wish to read the Gym note
        if t.lower().strip() == w:
            return Match("note_open", {"title": t})
    return None


def _surely(what: str, close: bool) -> Match | None:
    """The same for words that can mean much else ("get", "run", "i need"): only a program by its own name."""
    from core.fast import apps, links
    w = re.sub(r"\s+(?:app|application|window)$", "", what.strip().lower())
    if hit := apps.find(w, 95):
        return Match("close_app" if close else "open_app", {"name": hit[0]})
    if not close and w in links.HOMES:
        return Match("open_site", {"site": w})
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
    for skill, pat in _LOOSE_RE:
        if pat.match(low):
            return Match(skill, loose=True)
    if page := _page(s):
        return Match("hub_open", {"section": page})
    if m := re.match(rf"^(?:open|launch|start|bring up|pull up|show me|go to|go on|take me to|افتح)\s+(?:up\s+)?(.+)$", s, re.I):
        if got := _open(m[1], False, bool(re.match(r"(?:go|take)\b", s, re.I))):
            return got
    if m := re.match(r"^(?:close|quit|exit|kill|shut)\s+(?:down\s+)?(.+)$", s, re.I):
        if got := _open(m[1], True):
            return got
    if m := re.match(rf"^(?:(?:set|turn|put|drop|raise|lower|make|change|bring|increase|decrease|reduce|take) )?(?:the |my )?(?:volume|sound)(?: up| down)?(?: to| at)? ({when.NUM}(?: (?:one|two|three|four|five|six|seven|eight|nine))?)\s*(?:%|percent)?$", low):
        value = _num(m[1])
        if value is None and " " in m[1]:                     # "twenty five"
            tens, ones = m[1].split(" ", 1)
            value = (_num(tens) or 0) + (_num(ones) or 0)
        if value is not None and 0 <= value <= 100:
            return Match("volume_set", {"value": value})
    if m := re.match(r"^(?:(?:set|turn|put|crank) )?(?:the |my )?(?:volume|sound)(?: up| down)?(?: to| at)?(?: the)? (max(?:imum)?|full|half|halfway|min(?:imum)?)$|^(full|half|max(?:imum)?) volume$", low):
        return Match("volume_set", {"value": {"f": 100, "h": 50}.get((m[1] or m[2])[0], 100 if (m[1] or m[2]).startswith("max") else 0)})
    if "timer" in low or low.startswith(("time ", "count down ")) or low.endswith("on the clock"):
        secs = when.seconds(low)
        if secs and re.match(r"^(?:set|start|make|give me|put on|timer|time|count down|an?|\w+ timer|(?:\d+|[a-z]+)(?: and a half)?[ -](?:minute|hour|second|min) timer)\b", low):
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
    if got := _free(s, low):
        return got
    if (m := _OPENS.match(s)) and (got := _surely(m[1], False)):
        return got
    if (m := _CLOSES.match(s)) and (got := _surely(m[1], True)):
        return got
    from core.fast import links
    if low in links.HOMES:
        return Match("open_site", {"site": low})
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
    if m is None or m.loose:
        return False
    s = tidy(text).lower()
    return m.skill in ("open_app", "open_site", "volume_up", "volume_down", "mute", "music_pause", "music_next",
                       "brightness_up", "brightness_down") and len(s.split()) >= (1 if s in _SHORT_OK else 2)
