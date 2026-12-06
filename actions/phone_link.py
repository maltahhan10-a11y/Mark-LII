"""The `phone` tool: things for the iPhone itself to do.

JARVIS runs on the Mac -- notes, reminders and calendar already sync to the
phone through iCloud. What the Mac cannot do is act ON the phone: open Apple
Maps there with directions, place a call from it, start a text, run one of the
user's Shortcuts. This builds those as links the phone app (dashboard/static/
phone.html) shows as one-tap cards -- iOS only opens another app from a tap,
so a card is the honest way to do it, and it also means nothing happens on
the phone that the user did not press.

    directions  destination [+ mode driving|walking|transit] -> Apple Maps route
    map         query -> Apple Maps search ("coffee near me")
    call        who (name or number) -> tel:
    facetime    who -> facetime:
    text        who + message -> Messages, pre-filled (the user presses send)
    shortcut    name [+ input] -> runs one of their Shortcuts (alarms, Focus,
                HomeKit, anything iOS-native they have built)
    open        url (https only)
    note        text -> a card on the phone (a list, a code to copy, a reminder)
"""
from __future__ import annotations

import re
from urllib.parse import quote, urlencode

_MODES = {"driving": "d", "drive": "d", "car": "d", "walking": "w", "walk": "w", "transit": "r",
          "train": "r", "bus": "r", "public transport": "r"}


def _number_for(who: str) -> tuple[str, str] | None:
    """(display, number) from the saved contacts, then the Mac's Contacts app."""
    who = (who or "").strip()
    if not who:
        return None
    if re.fullmatch(r"\+?[\d\s\-()]{6,}", who):
        return who, re.sub(r"[^\d+]", "", who)
    try:
        from actions.phone_call import resolve_contact
        hit = resolve_contact(who)
        if hit:
            return hit[0], re.sub(r"[^\d+]", "", hit[1])
    except Exception:
        pass
    try:
        from actions.imessage import _lookup_macos_contacts
        num = _lookup_macos_contacts(who)
        if num and "@" not in num:
            return who, re.sub(r"[^\d+]", "", num)
    except Exception:
        pass
    return None


def build(p: dict) -> dict:
    """Arguments -> {"kind", "url", "label", "text"} or {"error": "..."}. Pure."""
    action = str(p.get("action") or "").strip().lower()
    if action == "directions":
        dest = str(p.get("destination") or p.get("query") or "").strip()
        if not dest:
            return {"error": "Where to?"}
        flag = _MODES.get(str(p.get("mode") or "driving").lower(), "d")
        q = {"daddr": dest, "dirflg": flag}
        if p.get("origin"):
            q["saddr"] = str(p["origin"])
        verb = {"d": "Drive", "w": "Walk", "r": "Transit"}[flag]
        return {"kind": "maps", "url": "https://maps.apple.com/?" + urlencode(q),
                "label": f"{verb} to {dest} in Apple Maps", "text": dest}
    if action == "map":
        q = str(p.get("query") or p.get("destination") or "").strip()
        if not q:
            return {"error": "What should I look for on the map?"}
        return {"kind": "maps", "url": "https://maps.apple.com/?" + urlencode({"q": q}),
                "label": f"Find “{q}” in Apple Maps", "text": q}
    if action in ("call", "facetime", "text"):
        hit = _number_for(str(p.get("who") or ""))
        if not hit:
            return {"error": f"I don't have a number for {p.get('who') or 'them'}. Tell me the number, or save the contact."}
        name, num = hit
        if action == "call":
            return {"kind": "call", "url": f"tel:{num}", "label": f"Call {name}", "text": num}
        if action == "facetime":
            return {"kind": "call", "url": f"facetime:{num}", "label": f"FaceTime {name}", "text": num}
        body = str(p.get("message") or "").strip()
        url = f"sms:{num}" + (f"&body={quote(body)}" if body else "")
        return {"kind": "text", "url": url, "label": f"Text {name}", "text": body}
    if action == "shortcut":
        name = str(p.get("name") or "").strip()
        if not name:
            return {"error": "Which Shortcut?"}
        q = {"name": name}
        if p.get("input"):
            q.update({"input": "text", "text": str(p["input"])})
        return {"kind": "shortcut", "url": "shortcuts://run-shortcut?" + urlencode(q, quote_via=quote),
                "label": f"Run “{name}”", "text": str(p.get("input") or "")}
    if action == "open":
        url = str(p.get("url") or "").strip()
        if not re.match(r"https://", url):
            return {"error": "I only send https links to the phone."}
        return {"kind": "link", "url": url, "label": str(p.get("label") or "Open link")[:60], "text": url}
    if action == "note":
        text = str(p.get("text") or "").strip()
        if not text:
            return {"error": "What should the note say?"}
        return {"kind": "note", "url": "", "label": str(p.get("label") or "From JARVIS")[:60], "text": text[:2000]}
    return {"error": f"Unknown phone action '{action}'."}


def describe(a: dict, phones: int) -> str:
    """The line handed back to the model."""
    if "error" in a:
        return a["error"]
    if phones == 0:
        return ("No phone is connected right now, so nothing was sent. Tell the user to open JARVIS on their "
                "phone (the home-screen app), then ask again.")
    if a["kind"] == "text":
        return f"Sent to the phone: a message to {a['label'][5:]} is ready -- they tap the card, then send."
    if a["kind"] == "note":
        return "The note is on the phone."
    return f"Sent to the phone: '{a['label']}' -- one tap on the card opens it."
