"""Flight searches as an exact link: route, dates, passengers and cabin already filled in.

"Flights from Riyadh to Dubai next Thursday, back Sunday, two people" becomes
airport codes and dates here, with no model, and Google Flights opens on the
results. Skyscanner and Kayak work the same way, and any other site once its
link has been learned (core/fast/links.py). Nothing here ever books or pays.
"""
from __future__ import annotations

import base64
import functools
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta
from urllib.parse import quote

from rapidfuzz import fuzz, process

from core.timefmt import strf
from core.fast import when

# Cities with several airports, or whose airport has another name.
MAIN = {"london": "LHR", "new york": "JFK", "paris": "CDG", "istanbul": "IST", "dubai": "DXB", "riyadh": "RUH", "jeddah": "JED",
        "dammam": "DMM", "khobar": "DMM", "al khobar": "DMM", "dhahran": "DMM", "medina": "MED", "madinah": "MED", "mecca": "JED",
        "makkah": "JED", "doha": "DOH", "abu dhabi": "AUH", "sharjah": "SHJ", "cairo": "CAI", "amman": "AMM", "beirut": "BEY",
        "kuwait": "KWI", "kuwait city": "KWI", "bahrain": "BAH", "manama": "BAH", "muscat": "MCT", "tokyo": "HND",
        "osaka": "KIX", "seoul": "ICN", "beijing": "PEK", "shanghai": "PVG", "bangkok": "BKK", "kuala lumpur": "KUL",
        "singapore": "SIN", "jakarta": "CGK", "bali": "DPS", "maldives": "MLE", "male": "MLE", "rome": "FCO", "milan": "MXP",
        "madrid": "MAD", "barcelona": "BCN", "berlin": "BER", "munich": "MUC", "frankfurt": "FRA", "vienna": "VIE",
        "zurich": "ZRH", "geneva": "GVA", "amsterdam": "AMS", "brussels": "BRU", "athens": "ATH", "moscow": "SVO",
        "los angeles": "LAX", "san francisco": "SFO", "chicago": "ORD", "washington": "IAD", "boston": "BOS", "miami": "MIA",
        "houston": "IAH", "dallas": "DFW", "toronto": "YYZ", "montreal": "YUL", "sydney": "SYD", "melbourne": "MEL",
        "delhi": "DEL", "new delhi": "DEL", "mumbai": "BOM", "karachi": "KHI", "lahore": "LHE", "islamabad": "ISB",
        "manchester": "MAN", "dublin": "DUB", "lisbon": "LIS", "prague": "PRG", "budapest": "BUD", "warsaw": "WAW",
        "abha": "AHB", "tabuk": "TUU", "neom": "NUM", "alula": "ULH", "al ula": "ULH", "taif": "TIF", "jizan": "GIZ",
        "antalya": "AYT", "trabzon": "TZX", "ankara": "ESB", "baku": "GYD", "tbilisi": "TBS", "casablanca": "CMN",
        "nairobi": "NBO", "cape town": "CPT", "johannesburg": "JNB", "sao paulo": "GRU", "mexico city": "MEX",
        "الرياض": "RUH", "دبي": "DXB", "جدة": "JED", "الدمام": "DMM", "لندن": "LHR", "اسطنبول": "IST", "القاهرة": "CAI"}
CABINS = ("economy", "premium-economy", "business", "first")


@functools.lru_cache(1)
def _cities() -> dict[str, str]:
    """city -> code for everywhere else, only where the city has one airport with airline codes."""
    import airportsdata
    seen: dict[str, list[str]] = {}
    for code, a in airportsdata.load("IATA").items():
        seen.setdefault(a["city"].lower(), []).append(code)
    return {c: v[0] for c, v in seen.items() if c and len(v) == 1}


@functools.lru_cache(1)
def _codes() -> frozenset:
    import airportsdata
    return frozenset(airportsdata.load("IATA"))


def airport(place: str) -> str | None:
    p = re.sub(r"\b(airport|international|city|the)\b", " ", str(place or ""), flags=re.I)
    p = " ".join(re.sub(r"[^\w\s-]", " ", p).split())
    low = p.lower()
    if not low:
        return None
    if low in MAIN:
        return MAIN[low]
    if re.fullmatch(r"[A-Za-z]{3}", p) and p.upper() in _codes() and (p.isupper() or low not in _cities()):
        return p.upper()
    if low in _cities():
        return _cities()[low]
    hit = process.extractOne(low, list(MAIN), scorer=fuzz.ratio, score_cutoff=84)
    return MAIN[hit[0]] if hit else None


@dataclass
class Trip:
    origin: str = ""
    destination: str = ""
    depart: date | None = None
    back: date | None = None
    adults: int = 1
    children: int = 0
    cabin: str = "economy"
    nonstop: bool = False
    site: str = "google"

    def missing(self) -> str:
        """The one thing to ask, or ""."""
        if not self.destination:
            return "Where do you want to fly?"
        if not self.origin:
            return "Where are you flying from?"
        return "" if self.depart else "What day do you want to leave?"

    def spoken(self) -> str:
        s = f"{self.origin} to {self.destination}, {strf(self.depart, '%A %-d %B')}"
        if self.back:
            s += f", back {strf(self.back, '%A %-d %B')}"
        n = self.adults + self.children
        return s + (f", {n} people" if n > 1 else "")


def home_airport() -> str:
    from core import about
    return airport(about.get("home airport") or about.get("home city") or "") or ""


_PEOPLE = re.compile(rf"\b(?:for\s+)?{when.NUM}\s+(adults?|people|persons?|passengers?|tickets?|of us|travell?ers?|children|kids?|child)\b", re.I)


def parse(text: str, today: date | None = None) -> Trip | None:
    """A trip from a sentence, or None when it is not about flights."""
    s = " ".join(str(text or "").split())
    if not re.search(r"\b(flights?|fly(?:ing)?|plane tickets?|رحلات|رحلة)\b", s, re.I):
        return None
    t = Trip()
    for m in _PEOPLE.finditer(s):
        n = int(when.number(m[1]) or 0)
        if m[2].lower().startswith(("child", "kid")):
            t.children = n
        else:
            t.adults = max(1, n)
    s = _PEOPLE.sub(" ", s)
    if re.search(r"\bfor (me and my (wife|husband|friend|brother|sister|mum|mom|dad)|both of us)\b", s, re.I):
        t.adults = 2
    for c, pat in (("premium-economy", r"premium economy"), ("business", r"business( class)?"), ("first", r"first class")):
        if re.search(rf"\b{pat}\b", s, re.I):
            t.cabin = c
            s = re.sub(rf"\b(in )?{pat}\b", " ", s, flags=re.I)
            break
    if re.search(r"\b(non[- ]?stop|direct)\b", s, re.I):
        t.nonstop = True
        s = re.sub(r"\b(non[- ]?stop|direct)\b", " ", s, flags=re.I)
    if m := re.search(r"\b(?:on|using|with|in)\s+(google(?: flights)?|skyscanner|kayak|almosafer|flynas|saudia|flyadeal|wego|booking(?:\.com)?)\b", s, re.I):
        t.site = m[1].lower().split()[0].split(".")[0]
        s = s[:m.start()] + " " + s[m.end():]
    parts = re.split(r"\b(?:and\s+)?(?:back|return(?:ing)?|coming back)\b", s, maxsplit=1, flags=re.I)
    out, ret = parts[0], (parts[1] if len(parts) > 1 else "")
    t.depart = when.day(out, today)
    if ret and t.depart:
        n = re.search(rf"\b(?:after\s+)?{when.NUM}\s+(night|day|week)s?(?: later)?\b", ret, re.I)
        t.back = (t.depart + timedelta(days=int(when.number(n[1])) * (7 if n[2].lower() == "week" else 1)) if n
                  else when.day(ret, today, after=t.depart))
    elif t.depart and (n := re.search(rf"\bfor {when.NUM} (night|day|week)s?\b", out, re.I)):
        t.back = t.depart + timedelta(days=int(when.number(n[1])) * (7 if n[2].lower() == "week" else 1))
    elif t.depart and re.search(r"\bweekend\b", out, re.I) and not re.search(r"\bone[- ]way\b", s, re.I):
        t.back = t.depart + timedelta(days=2)
    stop = r"(?=\s+(?:from|to|on|for|at|in|and|leaving|departing|one[- ]way)\b|[,.?!]|$)"

    def place(word: str) -> str:
        for m in re.finditer(rf"\b{word}\s+(.+?){stop}", out, re.I):
            where = when.STARTS.split(m[1])[0]
            if got := airport(where):
                return got
        return ""
    t.origin = place("from") or ""
    t.destination = place("to") or ""
    if not t.destination and (m := re.search(r"^(?:.*?\b)?([A-Za-z ]+?) flights?\b", out, re.I)):
        t.destination = airport(m[1].split()[-1]) or ""
    t.origin = t.origin or home_airport()
    return t


# Google Flights keeps its search in the address as a small protobuf message. The
# field numbers are fast-flights' (MIT, github.com/AWeirdDev/flights); it is
# written out here because that package's generated code needs a newer protobuf
# than google-generativeai allows.
def _field(n: int, v: int | str | bytes) -> bytes:
    def varint(x: int) -> bytes:
        out = bytearray()
        while True:
            out.append(x & 0x7F | (0x80 if x > 0x7F else 0))
            x >>= 7
            if not x:
                return bytes(out)
    if isinstance(v, int):
        return varint(n << 3) + varint(v)
    raw = v.encode() if isinstance(v, str) else v
    return varint(n << 3 | 2) + varint(len(raw)) + raw


def _leg(day: date, a: str, b: str, nonstop: bool) -> bytes:
    return (_field(2, day.isoformat()) + (_field(5, 0) if nonstop else b"")
            + _field(13, _field(2, a)) + _field(14, _field(2, b)))


def google_link(t: Trip) -> str:
    msg = _field(3, _leg(t.depart, t.origin, t.destination, t.nonstop))
    if t.back:
        msg += _field(3, _leg(t.back, t.destination, t.origin, t.nonstop))
    msg += _field(8, bytes([1] * t.adults + [2] * t.children)) + _field(9, CABINS.index(t.cabin) + 1)
    msg += bytes([19 << 3 & 0x7F | 0x80, 19 >> 4, 1 if t.back else 2])           # field 19: round trip or one way
    return "https://www.google.com/travel/flights/search?tfs=" + quote(base64.b64encode(msg).decode()) + "&hl=en"


def plain_link(t: Trip) -> str:
    """Google's plain-language search, for when the exact format changes."""
    q = f"Flights from {t.origin} to {t.destination} on {t.depart}" + (f" returning {t.back}" if t.back else "")
    return "https://www.google.com/travel/flights?q=" + quote(q)


def link(t: Trip) -> str:
    a, b = t.origin.lower(), t.destination.lower()
    if t.site == "skyscanner":
        days = f"{t.depart:%y%m%d}/" + (f"{t.back:%y%m%d}/" if t.back else "")
        return f"https://www.skyscanner.com/transport/flights/{a}/{b}/{days}?adults={t.adults}"
    if t.site == "kayak":
        days = f"{t.depart}" + (f"/{t.back}" if t.back else "")
        return f"https://www.kayak.com/flights/{t.origin}-{t.destination}/{days}/{t.adults}adults"
    if t.site != "google":
        from core.fast import links
        made = links.fill(t.site, {"from": t.origin, "to": t.destination, "depart": t.depart, "back": t.back,
                                   "adults": t.adults, "children": t.children})
        if made:
            return made
    return google_link(t)


def cheapest(t: Trip, n: int = 3) -> list[str]:
    """The lowest fares as short lines. One request to Google, so only when prices are asked for."""
    os.environ.setdefault("TEMPORARILY_DISABLE_PROTOBUF_VERSION_CHECK", "true")     # see google_link
    from fast_flights import FlightQuery, Passengers, create_query, get_flights
    stops = 0 if t.nonstop else None
    legs = [FlightQuery(date=t.depart.isoformat(), from_airport=t.origin, to_airport=t.destination, max_stops=stops)]
    if t.back:
        legs.append(FlightQuery(date=t.back.isoformat(), from_airport=t.destination, to_airport=t.origin, max_stops=stops))
    got = get_flights(create_query(flights=legs, seat=t.cabin, trip="round-trip" if t.back else "one-way",
                                   passengers=Passengers(adults=t.adults, children=t.children), language="en", currency="SAR"))
    rows = sorted((f for f in got if getattr(f, "price", None)), key=lambda f: f.price)
    return [f"{' and '.join(f.airlines) or 'an airline'}, {f.price} riyals" for f in rows[:n]]
