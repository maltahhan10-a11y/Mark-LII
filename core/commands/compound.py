"""One message, several requests: "open Safari, Notes and Mail, then close Finder and Preview" is five.

On 17 December "close managebac, notes, pages, preview, and finder" closed one app and dropped four, because a
sentence went in whole and one skill came out. Here the sentence is cut into the requests it holds, in order,
with no model and in well under a millisecond. Each piece then goes the normal way.

Cutting is the risky part, so it errs on the side of leaving things together:

  * a list keeps its verb          close notes, pages and preview     -> three times "close ..."
  * words that are content stay    text Sarah I'm late and tired      -> one message
                                   remind me to buy milk and eggs     -> one reminder
    unless what follows can only be an order to JARVIS:
                                   text Sarah I'm late and open Maps  -> two
  * "it" that means a result stays with what finds it, for the planner to do as one job:
                                   find the cheapest hub and put it in my shopping note -> one
  * a condition ("if it rains ...") holds for the whole sentence       -> one
"""
from __future__ import annotations

import re

from core.commands import direct
from core.commands.addressed import strip_name

MOST = 12
_LEAD = r"(?:(?:please|just|now|also|then|and|quickly|can you|could you|would you|will you|i want you to|i'd like you to|go ahead and|go and)\s+)*"
# How an order or a question begins.
_VERB = re.compile(rf"^{_LEAD}(?:open|launch|start|run|close|quit|exit|kill|hide|show|bring up|pull up|go (?:to|back)|switch|turn|set|put|make|create|take|play|pause|resume|"
                   r"unpause|stop|skip|mute|unmute|lock|unlock|search|look (?:up|for|at)|google|find|check|read|tell|text|message|send|email|call|facetime|remind|add|write|type|"
                   r"delete|remove|move|rename|copy|paste|scroll|click|press|save|undo|remember|schedule|book|cancel|wake|dim|brighten|increase|decrease|lower|raise|mini[ms]i[sz]e|"
                   r"maximi[sz]e|restart|reboot|shut|sleep|download|convert|summari[sz]e|translate|explain|draw|generate|give|get|track|fly|navigate|enable|disable|connect|"
                   r"disconnect|empty|organi[sz]e|tidy|clean|compare|plan|research|fill|note|refresh|reload|zoom|"
                   r"what(?:'s|s)?|who(?:'s|s)?|when(?:'s)?|where(?:'s)?|why|how(?:'s)?|is|are|do|does|did|any|which|volume|brightness|"
                   r"افتح|اغلق|أغلق|سكر|شغل|شغّل|اطفئ|أطفئ|ذكرني|ذكّرني|ارسل|أرسل|ابحث|اكتب|اضبط|كم|ما|متى|اقفل|وقف|أوقف)\b", re.I)
_TURKISH = re.compile(r"\b(?:aç|kapat|başlat|durdur|çal|ayarla|gönder|hatırlat|ara|göster|kıs|yükselt)\s*$", re.I)      # the verb comes last
# What can be said to nobody but JARVIS, even in the middle of somebody's message or note.
_SURE = re.compile(rf"^{_LEAD}(?:remind me\b|set (?:an? |the |my )?(?:\w+ )?(?:timer|alarm|volume|brightness)\b|(?:start|cancel|stop) (?:an? |the |my )(?:\w+ )?(?:timer|alarm|pomodoro|focus)\b|"
                   r"(?:take|grab) a screenshot|(?:turn|switch) (?:the |my |on |off |up |down )|(?:un)?mute (?:the|my)?|lock (?:the|my) (?:mac|pc|laptop|screen|computer)|what(?:'s| is) (?:the (?:weather|time|news)|my |on my )|"
                   r"how(?:'s| is) my battery|check my |read my |add .+ (?:note|list|calendar)\b|put .+ (?:note|list|calendar)\b|make a (?:new )?note|take a note|play .+ on (?:youtube|spotify)|"
                   r"search \w+ for |(?:text|message|tell|email) \w+ (?:that|saying)\b|(?:open|close|quit) (?:the|my) )", re.I)
# Everything after these is somebody's words, a title, or what to look for.
_CONTENT = re.compile(rf"^{_LEAD}(?:text|message|tell|send|email|reply|write|type|say|remind|remember|add|note|put|take a note|make (?:me )?(?:a |an )|create|search|google|look (?:up|for)|find|"
                      r"schedule|translate|explain|research|compare|plan|draw|generate|play|book|call|ask|summari[sz]e|what|who|why|when|where|how|which|ارسل|أرسل|اكتب|ذكرني|ذكّرني|ابحث)\b", re.I)
# Verbs that carry over a list of things.
_LIST = re.compile(rf"^({_LEAD}(?:open(?: up)?|launch|start|bring up|pull up|close|quit|exit|kill|shut down|hide|turn on|turn off|switch on|switch off|delete|remove|check|افتح|اغلق|أغلق|سكر))\s+(.+)$", re.I)
_TELL_ME = re.compile(rf"^({_LEAD}(?:what(?:'s| is)|how(?:'s| is)|show me|tell me|give me|read me|get me|check))\s+((?:the|my)\b.+)$", re.I)
_SEEKS = re.compile(rf"^{_LEAD}(?:find|search|look|google|research|summari[sz]e|write|create|make|draw|generate|download|translate|read|check|compare|plan|get|take|what|who|how|which|copy|convert)\b", re.I)
_REFERS = re.compile(r"\b(?:it|them|that one|those|these|the (?:results?|answers?|summary|list|files?|links?|price|cheapest|best(?: one)?|first one|picture|image|report|document|screenshot))\b", re.I)
_WHOLE = re.compile(r"^\W*(?:if|when(?:ever)?\s+(?:i|it|the|my|you|we|he|she|they|there)\b|every|each time|unless|until|as soon as|once (?:i|it|the))\b", re.I)
# Where one request may end and the next begin. A full stop counts only before a space, so "youtube.com" is safe.
_CUT = re.compile(r"(\s*(?:\n+\s*(?:[-*•·]|\d{1,2}[.)])?\s*|;\s*|[.!?]\s+(?=\S))(?:(?:and then|and also|and|then|also|plus)\s+)?"
                  r"|\s*(?:,\s*)?\b(?:and then|and also|and after that|and finally|after that|afterwards|as well as|finally|and|then|also|plus)\b\s+"
                  r"|\s*(?:,\s*)?\s(?:ثم|ve sonra|sonra|ve)\s+|\s+و(?=(?:افتح|اغلق|أغلق|شغل|اطفئ|أطفئ|ذكرني|ارسل|أرسل|ابحث|اكتب)\b)|\s+[&+]\s+|\s*،\s*|\s*,\s+)", re.I)
_THEN = re.compile(r"\b(?:then|also|after|finally|plus)\b|[\n;.!?]|ثم|sonra", re.I)


_ASKABLE = re.compile(r"^(?:(?:the|my)\s+)?(?:weather|time|date|news|headlines|battery|calendar|schedule|reminders?|to-?do list|mail|e-?mails?|messages?|notes?|memory|cpu|storage|"
                      r"volume|timers?|alarms?|next (?:meeting|event))\b(?:\s+\w+){0,3}$", re.I)


def _is_app(name: str, sure: float = 95) -> bool:
    from core.fast import apps
    try:
        return apps.find(name, sure) is not None
    except Exception:
        return False


def _searchable(site: str) -> bool:
    from core.fast import links
    s = site.lower().removesuffix(".com")
    return s in links.SITES or s in links.sites()


def _thing(verb: str, what: str) -> bool:
    """Could this be one more of what the verb was given? A name, not a sentence."""
    n = len(what.split())
    if n == 0 or n > 5 or re.search(r"\b(?:is|are|was|will|to|for|because|that|who|which|i|i'm|you)\b", what, re.I):
        return False
    if re.search(r"open|launch|start|bring|pull|close|quit|exit|kill|shut|hide|افتح|اغلق|أغلق|سكر", verb, re.I):
        return n <= 3 or direct.match(f"{verb} {what}") is not None
    return True


def _order(s: str) -> bool:
    return bool(_VERB.match(s) or _TURKISH.search(s))


def _people(part: str) -> list[str]:
    """ "text Sarah and Omar that I'm late" is a message each, when both are people he knows."""
    m = re.match(rf"^({_LEAD}(?:text|message|tell|email))\s+(.+?)\s+(that|saying|:)\s+(.+)$", part, re.I)
    if not m:
        return [part]
    names = [n for n in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*", m[2]) if n]
    if len(names) < 2:
        return [part]
    from core.commands import words
    known = {w for c in words.contacts() for w in (c.lower(), c.lower().split()[0])}
    return [f"{m[1]} {n} {m[3]} {m[4]}" for n in names] if all(n.lower() in known for n in names) else [part]


# These act on what is in front or playing, never on what was found: "it" in them is the window or the song.
_IN_FRONT = {"full_screen", "maximize", "minimize", "close_window", "snap_left", "snap_right", "music_pause", "music_next", "mute", "volume_up", "volume_down"}


def _reordered(said: str) -> list[str] | None:
    """ "Before you lock my PC take a screenshot", "open Discord but mute the sound first": two orders, told out of order.
    Only when both halves are plain commands with nothing left over."""
    if m := re.match(r"^(.+?),? but (?:first )?(.+?)(?: first)?$", said, re.I):
        if re.search(r"\bbut first\b|\bfirst$", said, re.I) and direct.match(m[1]) and direct.match(m[2]):
            return [m[2], m[1]]
    m = re.match(r"^(before|after|once|when)(?: you(?:'ve| have)?)? (.+)$", said, re.I)
    if not m:
        return None
    w = m[2].split()
    for n in range(1, len(w)):
        a, b = " ".join(w[:n]).strip(" ,"), re.sub(r"^then ", "", " ".join(w[n:]))
        if _order(a) and _order(b) and direct.match(a) and direct.match(b):
            return [b, a] if m[1].lower() == "before" else [a, b]
    return None


def split(text: str) -> list[str]:
    """The requests in `text`, in order. One request gives a list of one."""
    said = re.sub(r"^\s*(?:[-*•·]|\d{1,2}[.)])\s+", "", str(text or "").strip())
    said = "\n".join(strip_name(line) or line for line in said.splitlines()) if "\n" in said else strip_name(said)
    if turned := _reordered(said):
        return turned
    if not said or _WHOLE.match(said):
        return [said] if said else []
    bits = _CUT.split(said)
    if len(bits) < 3:
        return [said]
    out, verb = [bits[0].strip()], ""
    for cut, bit in zip(bits[1::2], bits[2::2]):
        bit = bit.strip(" ,")
        if not bit:
            continue
        now, strong = out[-1], bool(_THEN.search(cut))
        listed = _LIST.match(now) or _TELL_ME.match(now)
        if listed:
            verb = listed[1]
        if not now:
            out[-1] = bit
        elif listed and "and" in cut.lower() and any(_is_app(f"{listed[2]} {w} {bit}", 100) for w in ("and", "&")):
            out[-1] = now + cut + bit                           # an app that has "and" in its name
        elif m := re.match(r"^to\s+(.+)$", bit, re.I) if re.match(rf"^{_LEAD}remind me to\b", now, re.I) else None:
            out.append(f"remind me to {m[1]}")
        elif (m := re.match(r"^(?:another|one more)(?: one| timer| alarm)?\s+((?:for|at|called|in)\b.+)$", bit, re.I)) and (h := re.match(r"^(.*?\b(?:timer|alarm|note|reminder))\b", now, re.I)):
            out.append(f"{h[1]} {m[1]}")
        elif (m := re.match(rf"^{_LEAD}(?:open|go to|show me)\s+(?:up\s+)?([\w.]+)$", now, re.I)) and (q := re.match(r"^(?:search|look)(?: up)?\s+(?:for\s+)?(?!\w+ for )(.+)$", bit, re.I)) and _searchable(m[1]):
            out[-1] = f"search {m[1]} for {q[1]}"               # "go to YouTube and search for lofi" is one search
        elif _TELL_ME.match(now) and _ASKABLE.match(bit):
            out.append(f"{verb} {bit}" if re.match(r"(?:the|my)\b", bit, re.I) else f"{verb} {listed[2].split()[0]} {bit}")
        elif _LIST.match(now) and not _SURE.match(bit) and (_is_app(bit) or (not _order(bit) and _thing(verb, bit))):
            out.append(f"{verb} {bit}")
        elif (p := re.match(rf"^({_LEAD}(?:put|move|snap))\s+.+\s+(?:on|to)\s+(?:the )?(?:left|right)", now, re.I)) and not _order(bit) and direct.match(f"{p[1]} {bit}"):
            out.append(f"{p[1]} {bit}")                         # "put Chrome on the left and Discord on the right"
        elif not _order(bit):
            out[-1] = now + cut + bit
        elif _CONTENT.match(now) and not (direct.match(bit) or _SURE.match(bit) or (strong and not re.match(rf"^{_LEAD}(?:is|are|do|does|did|any|what|who|when|where|why|how)\b", bit, re.I))):
            out[-1] = now + cut + bit                           # still the message, the note or the question
        elif _SEEKS.match(now) and _REFERS.search(bit) and not ((d := direct.match(bit)) and d.skill in _IN_FRONT) and not re.match(r"^(?:turn|pause|stop|mute|skip)\b", bit, re.I):
            out[-1] = now + cut + bit                           # it needs what the first half finds
        else:
            out.append(bit)
    parts = [p for x in out for p in _people(re.sub(r"\s+", " ", x).strip(" ,;"))]
    return parts if 1 < len(parts) <= MOST else parts if parts and len(parts) == 1 else [said]
