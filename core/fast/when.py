"""Dates and times the way people say them: "next Thursday", "10 January", "this weekend".

Small and exact rather than clever: it returns None when it is not sure, and the
caller asks or hands the sentence to a model.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
_DAY = r"(mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45,
         "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "a hundred": 100, "hundred": 100}
NUM = r"(\d+(?:\.\d+)?|" + "|".join(sorted(WORDS, key=len, reverse=True)) + ")"
# Where a date starts: used to cut "Dubai next Thursday" into a place and a date.
STARTS = re.compile(rf"\b(today|tonight|tomorrow|this weekend|next weekend|(?:next|this|on|coming)\s+{_DAY}|{_DAY}\b"
                    rf"|next week|next month|in {NUM} (?:days?|weeks?)|(?:on\s+)?(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}"
                    rf"|(?:on\s+)?{_MONTH}\s+(?:the\s+)?\d{{1,2}}|\d{{4}}-\d\d-\d\d)", re.I)


def number(s: str) -> float | None:
    s = str(s or "").strip().lower()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    return float(WORDS[s]) if s in WORDS else None


def _index(name: str, table) -> int:
    return next(i for i, full in enumerate(table) if full.startswith(name[:3].lower()))


def day(text: str, today: date | None = None, after: date | None = None) -> date | None:
    """The day meant. `after`: the earliest it can be (a return flight comes after the first)."""
    today = today or date.today()
    floor = after or today
    s = " ".join(str(text or "").lower().split())
    if m := re.search(r"\b(\d{4})-(\d\d)-(\d\d)\b", s):
        try:
            return date(*map(int, m.groups()))
        except ValueError:
            return None
    if re.search(r"\b(today|tonight)\b", s):
        return today
    if "day after tomorrow" in s:
        return today + timedelta(days=2)
    if "tomorrow" in s:
        return today + timedelta(days=1)
    if m := re.search(rf"\bin {NUM} (day|week)s?\b", s):
        return today + timedelta(days=int(number(m[1])) * (7 if m[2] == "week" else 1))
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}\b(?:\s+(\d{{4}}))?", s)
    n = None if m else re.search(rf"\b{_MONTH}\s+(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", s)
    if m or n:
        d, mon, yr = (m[1], m[2], m[3]) if m else (n[2], n[1], n[3])
        year, month = int(yr or floor.year), _index(mon, MONTHS) + 1
        try:
            got = date(year, month, int(d))
            return got if yr or got >= floor else date(year + 1, month, int(d))
        except ValueError:
            return None
    if m := re.search(r"\b(this|next)?\s*weekend\b", s):
        # The weekend is Friday and Saturday here; "next" is the one after.
        ahead = (4 - today.weekday()) % 7
        return today + timedelta(days=ahead + (7 if m[1] == "next" else 0))
    if m := re.search(rf"\b(next|this|on|coming)?\s*{_DAY}\b", s):
        ahead = (_index(m[2], DAYS) - floor.weekday()) % 7 or 7
        # "Next Thursday" said on a Tuesday means next week's; said on a Friday, the coming one.
        if m[1] == "next" and after is None and ahead < 7 and floor.weekday() < _index(m[2], DAYS):
            ahead += 7
        return floor + timedelta(days=ahead)
    if "next week" in s:
        return today + timedelta(days=7)
    if "next month" in s:
        return date(today.year + today.month // 12, today.month % 12 + 1, min(today.day, 28))
    return None


def clock(text: str, now: datetime | None = None) -> tuple[int, int] | None:
    """(hour, minute) from "7:30 pm", "seven", "half past 6", "noon"."""
    s = re.sub(r"\b(\d{1,2})\.([0-5]\d)\b", r"\1:\2", str(text or "").lower())     # "6.30", as some ears write it
    s = " ".join(s.replace(".", "").split())
    if "noon" in s or "midday" in s:
        return 12, 0
    if "midnight" in s:
        return 0, 0
    part = "pm" if re.search(r"\b(pm|evening|tonight|afternoon|night)\b", s) else "am" if re.search(r"\b(am|morning)\b", s) else ""
    if m := re.search(rf"\bhalf past {NUM}", s):
        h, mi = int(number(m[1])), 30
    elif m := re.search(rf"\bquarter (past|to) {NUM}", s):
        h, mi = (int(number(m[2])), 15) if m[1] == "past" else (int(number(m[2])) - 1, 45)
    elif m := re.search(r"\b(\d{1,2})[: ]([0-5]\d)\b(?!\s*(?:minutes?|percent))", s):
        h, mi = int(m[1]), int(m[2])
    elif m := re.search(rf"\b{NUM} (ten|fifteen|twenty|thirty|forty five|forty|fifty)\b(?!\s*(?:minutes?|percent))", s):
        h, mi = int(number(m[1])), int(number(m[2]))
    elif m := re.search(rf"\b(?:at|for|to)?\s*{NUM}\s*(?:o'?clock|am|pm)?\b", s):
        h, mi = int(number(m[1])), 0
    else:
        return None
    if h > 23 or mi > 59:
        return None
    if part == "pm" and h < 12:
        h += 12
    elif part == "am" and h == 12:
        h = 0
    elif not part and 0 < h < 12 and now is not None and (h, mi) <= (now.hour, now.minute):
        h += 12                                     # "remind me at 6", said at 2 pm
    return h, mi


def seconds(text: str) -> int | None:
    """Length of "10 minutes", "an hour and a half", "1 hour 20 minutes"."""
    s = " ".join(str(text or "").lower().replace("-", " ").split())
    total = 0.0
    for words, length in ((r"\bhalf an hour\b", 1800), (r"\b(a )?quarter of an hour\b", 900)):
        s, n = re.subn(words, " ", s)               # taken out, or "an hour" would match inside them
        total += n * length
    for m in re.finditer(rf"\b{NUM}\s*(hours?|hrs?|minutes?|mins?|seconds?|secs?)\b(\s+and a half)?", s):
        unit = 3600 if m[2][0] == "h" else 60 if m[2][0] == "m" else 1
        total += (number(m[1]) + (0.5 if m[3] else 0)) * unit
    return int(total) or None
