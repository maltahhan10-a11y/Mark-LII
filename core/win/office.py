"""Calendar and mail on a PC. Same functions as actions/apple_native.py.

Calendar: classic Outlook when it is installed (over COM, so every account in
it works), otherwise Jarvis's own calendar in config/calendar.json together
with any `calendar_ics_urls` in the config (the private iCal address Google,
iCloud and Outlook.com each offer), which are read, never written.

Mail: classic Outlook, otherwise IMAP with an app password (core/mailbox.py).
The new Outlook app has no way in for other programs.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

STORE = Path(__file__).resolve().parent.parent.parent / "config" / "calendar.json"
_lock = threading.RLock()
_CALENDAR, _INBOX = 9, 6
_have_outlook: bool | None = None


def _cfg() -> dict:
    from core import models
    return models.config()


def has_outlook() -> bool:
    global _have_outlook
    if _have_outlook is None:
        try:
            import winreg
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Outlook.Application\CLSID"))
            _have_outlook = True
        except (ImportError, OSError):
            _have_outlook = False
    return _have_outlook


def _outlook():
    from core.win import com
    return com.create("Outlook.Application")


def _parse(text: str) -> datetime | None:
    from actions.apple_reminders import _parse as parse
    return parse(text)


def _aware_to_local(d) -> datetime:
    if isinstance(d, datetime):
        return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    return datetime(d.year, d.month, d.day)


def _as_shown(d) -> datetime:
    """Outlook hands out local times wrongly labelled UTC: drop the label."""
    return datetime(d.year, d.month, d.day, d.hour, d.minute)


def _event_line(e: dict) -> str:
    out = f"{e['title']} | {e['start']:%Y-%m-%d %H:%M} - {e['end']:%Y-%m-%d %H:%M} | {e['calendar']}"
    return out + (f" | {e['location']}" if e.get("location") else "")


# ── where events come from ──────────────────────────────────────────────────

def _from_outlook(start: datetime, end: datetime) -> list[dict]:
    items = _outlook().GetNamespace("MAPI").GetDefaultFolder(_CALENDAR).Items
    items.Sort("[Start]")
    items.IncludeRecurrences = True
    # Jet dates follow the PC's own short-date format.
    f = _outlook_date
    out = []
    ev = items.Find(f"[Start] <= '{f(end)}' AND [End] >= '{f(start)}'")
    while ev is not None and len(out) < 200:
        out.append({"title": str(ev.Subject or ""), "start": _as_shown(ev.Start),
                    "end": _as_shown(ev.End), "calendar": "Outlook",
                    "location": str(ev.Location or "")})
        ev = items.FindNext()
    return out


def _outlook_date(d: datetime) -> str:
    import ctypes
    from ctypes import wintypes

    class _ST(ctypes.Structure):
        _fields_ = [(n, wintypes.WORD) for n in ("y", "mo", "dow", "d", "h", "mi", "s", "ms")]
    st = _ST(d.year, d.month, 0, d.day, d.hour, d.minute, 0, 0)
    day, clock = ctypes.create_unicode_buffer(80), ctypes.create_unicode_buffer(80)
    ctypes.windll.kernel32.GetDateFormatW(0x0400, 1, ctypes.byref(st), None, day, 80)
    ctypes.windll.kernel32.GetTimeFormatW(0x0400, 2, ctypes.byref(st), None, clock, 80)
    return f"{day.value} {clock.value}"


def _own() -> list[dict]:
    try:
        raw = json.loads(STORE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return [{**e, "start": datetime.fromisoformat(e["start"]), "end": datetime.fromisoformat(e["end"])} for e in raw]


_feeds: dict[str, tuple[float, bytes]] = {}


def _from_feeds(start: datetime, end: datetime) -> list[dict]:
    urls = _cfg().get("calendar_ics_urls") or []
    urls = [urls] if isinstance(urls, str) else urls
    out = []
    for url in urls:
        try:
            import icalendar
            import recurring_ical_events
            import requests
            at, body = _feeds.get(url, (0.0, b""))
            if not body or time.monotonic() - at > 600:
                r = requests.get(url.replace("webcal://", "https://"), timeout=15)
                r.raise_for_status()
                body = r.content
                _feeds[url] = (time.monotonic(), body)
            cal = icalendar.Calendar.from_ical(body)
            name = str(cal.get("X-WR-CALNAME") or "Calendar")
            for ev in recurring_ical_events.of(cal).between(start, end):
                s = ev["DTSTART"].dt
                e = ev["DTEND"].dt if "DTEND" in ev else s
                out.append({"title": str(ev.get("SUMMARY", "")), "start": _aware_to_local(s),
                            "end": _aware_to_local(e), "calendar": name, "location": str(ev.get("LOCATION", ""))})
        except Exception as exc:
            # The address is private to its owner, so it is not printed.
            print(f"[Calendar] a subscribed calendar could not be read ({type(exc).__name__})")
    return out


def events_between(start: datetime, end: datetime) -> list[dict]:
    found = [e for e in _own() if e["start"] <= end and e["end"] >= start] + _from_feeds(start, end)
    if has_outlook():
        try:
            found += _from_outlook(start, end)
        except Exception as exc:
            print(f"[Calendar] Outlook did not answer: {exc}")
    return sorted(found, key=lambda e: e["start"])


# ── calendar ────────────────────────────────────────────────────────────────

def calendar_get_events(days_ahead: int = 7) -> str:
    days = max(1, min(365, int(days_ahead)))
    today = datetime.combine(date.today(), datetime.min.time())
    found = events_between(today, today + timedelta(days=days))
    return "\n".join(map(_event_line, found[:50])) or f"No events found in the next {days} day(s)."


def calendar_create_event(title: str, start_date: str, end_date: str, calendar_name: str | None = None,
                          location: str | None = None, notes: str | None = None) -> str:
    if not title:
        return "Please provide an event title."
    start = _parse(start_date)
    end = _parse(end_date) if end_date else (start + timedelta(hours=1) if start else None)
    if start is None or end is None:
        return "Please provide both start_date and end_date (format: YYYY-MM-DD HH:MM)."
    if end <= start:
        return "The end has to be after the start."
    if has_outlook():
        try:
            it = _outlook().CreateItem(1)
            it.Subject, it.Location, it.Body = title, location or "", notes or ""
            it.Start, it.End = start, end
            it.Save()
            return f'Event "{title}" created in Outlook.'
        except Exception as exc:
            print(f"[Calendar] Outlook did not take the event: {exc}")
    with _lock:
        rows = [{**e, "start": e["start"].isoformat(), "end": e["end"].isoformat()} for e in _own()]
        rows.append({"id": uuid.uuid4().hex[:10], "title": title, "start": start.isoformat(),
                     "end": end.isoformat(), "calendar": calendar_name or "Jarvis",
                     "location": location or "", "notes": notes or ""})
        STORE.parent.mkdir(parents=True, exist_ok=True)
        part = STORE.with_suffix(".part")
        part.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
        part.replace(STORE)
    return f'Event "{title}" created in the Jarvis calendar.'


def calendar_search(query: str) -> str:
    if not query:
        return "Please provide a search query."
    now, q = datetime.now(), query.lower()
    hits = [e for e in events_between(now - timedelta(days=365), now + timedelta(days=365)) if q in e["title"].lower()]
    hits.sort(key=lambda e: abs(e["start"] - now))
    return "\n".join(f"{e['title']} | {e['start']:%Y-%m-%d %H:%M} | {e['calendar']}" for e in hits[:20]) \
        or f'No events matching "{query}" found.'


# ── mail ────────────────────────────────────────────────────────────────────

NO_MAIL = ("No mail account is connected. Either install classic Outlook, or put mail_address and an app password "
           "as mail_password in config/api_keys.json (Gmail, iCloud, Yahoo and most others offer app passwords).")


def _mail(on_outlook, on_imap) -> str:
    """Outlook if it is there, else IMAP, else how to set one up."""
    from core import mailbox
    try:
        if has_outlook() and not mailbox.configured():
            return on_outlook(_outlook())
        if mailbox.configured():
            return on_imap(mailbox)
    except Exception as exc:
        return f"Mail did not answer: {exc}"
    return NO_MAIL


def _inbox(ol):
    items = ol.GetNamespace("MAPI").GetDefaultFolder(_INBOX).Items
    items.Sort("[ReceivedTime]", True)
    return items


def _mail_line(m) -> str:
    return f"{m.Subject} | {m.SenderName} <{m.SenderEmailAddress}> | {m.ReceivedTime:%Y-%m-%d %H:%M}"


def _take(items, count: int, test=lambda m: True, look_at: int = 2000) -> list[str]:
    out, m, n = [], items.GetFirst(), 0
    while m is not None and len(out) < count and n < look_at:
        try:
            if test(m):
                out.append(_mail_line(m))
        except Exception:
            pass                                     # meeting requests and receipts lack some fields
        m, n = items.GetNext(), n + 1
    return out


def mail_get_recent(count: int = 10) -> str:
    n = max(1, min(50, int(count)))
    return _mail(lambda ol: "\n".join(_take(_inbox(ol), n)) or "No messages found in inbox.",
                 lambda mb: "\n".join(mb.recent(n)) or "No messages found in inbox.")


def mail_unread_count() -> str:
    return _mail(lambda ol: f"Unread messages: {ol.GetNamespace('MAPI').GetDefaultFolder(_INBOX).UnReadItemCount}",
                 lambda mb: f"Unread messages: {mb.unread()}")


def mail_search(query: str) -> str:
    if not query:
        return "Please provide a search query."
    q, none = query.lower(), f'No emails matching "{query}" found.'
    return _mail(lambda ol: "\n".join(_take(_inbox(ol), 20, lambda m: q in f"{m.Subject} {m.SenderName} "
                                                                          f"{m.SenderEmailAddress}".lower())) or none,
                 lambda mb: "\n".join(mb.search(query, 20)) or none)


def _compose(ol, to: str, subject: str, body: str):
    m = ol.CreateItem(0)
    m.To, m.Subject, m.Body = to, subject, body or ""
    return m


def mail_send_draft(to: str, subject: str, body: str) -> str:
    """Creates a DRAFT. Never sends."""
    if not to:
        return "Please provide a recipient email address."
    if not subject:
        return "Please provide a subject."
    done = f"Draft created (NOT sent) — To: {to} | Subject: {subject}"
    return _mail(lambda ol: _compose(ol, to, subject, body).Save() or done,
                 lambda mb: mb.draft(to, subject, body) or done)


def mail_send(to: str, subject: str, body: str) -> str:
    """This one DOES send; only `actions.improvise` calls it, after a yes."""
    if not to or "@" not in to:
        return "I need a valid email address to send to."
    subject = subject or "(no subject)"
    done = f"Email sent to {to} — {subject}"
    return _mail(lambda ol: _compose(ol, to, subject, body).Send() or done,
                 lambda mb: mb.send(to, subject, body) or done)


def mail_list_mailboxes() -> str:
    def outlook(ol):
        out = []
        stores = ol.GetNamespace("MAPI").Folders
        for i in range(1, stores.Count + 1):
            box = stores.Item(i)
            out += [f"{box.Name}: {box.Folders.Item(j).Name}" for j in range(1, box.Folders.Count + 1)]
        return "\n".join(out[:80]) or "No mailboxes found."
    return _mail(outlook, lambda mb: "\n".join(mb.folders()) or "No mailboxes found.")


def address_of(name: str) -> str | None:
    """An email address for a name from Outlook's address books."""
    if not has_outlook():
        return None
    try:
        who = _outlook().GetNamespace("MAPI").CreateRecipient(name)
        if not who.Resolve():
            return None
        entry = who.AddressEntry
        try:
            address = entry.GetExchangeUser().PrimarySmtpAddress
        except Exception:
            address = entry.Address
        return address if "@" in str(address) else None
    except Exception:
        return None


def last_from(name: str, limit: int = 1200) -> str:
    """The newest mail from someone, to answer it in context. '' when there is none."""
    from core import mailbox
    try:
        if mailbox.configured():
            return mailbox.last_from(name, limit)
        if has_outlook():
            items, n = _inbox(_outlook()), 0
            m = items.GetFirst()
            while m is not None and n < 1000:
                if name.lower() in f"{getattr(m, 'SenderName', '')} {getattr(m, 'SenderEmailAddress', '')}".lower():
                    return f"Subject: {m.Subject}\nFrom: {m.SenderName}\nDate: {m.ReceivedTime}\n\n{str(m.Body)[:limit]}"
                m, n = items.GetNext(), n + 1
    except Exception as exc:
        print(f"[Mail] {exc}")
    return ""
