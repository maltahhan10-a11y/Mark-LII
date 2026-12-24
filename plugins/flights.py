"""Flight searches that open already filled in. See core/fast/flights.py."""
from datetime import date

PLUGIN = {
    "name": "flights",
    "description": ("Search flights: opens Google Flights (or Skyscanner, Kayak, or a site learned with quick_link learn) with the "
                    "route, dates and passengers already filled in. Use for any flight search instead of browser_control. Pass "
                    "the user's own sentence in `request`, or the separate fields. prices=true also reads the three cheapest. "
                    "It never books or pays."),
    "parameters": {"type": "OBJECT", "properties": {
        "request": {"type": "STRING", "description": "What the user said, in English"},
        "origin": {"type": "STRING", "description": "City or airport code; empty = their home airport"},
        "destination": {"type": "STRING", "description": "City or airport code"},
        "depart": {"type": "STRING", "description": "YYYY-MM-DD"},
        "back": {"type": "STRING", "description": "YYYY-MM-DD, empty for one way"},
        "adults": {"type": "INTEGER", "description": "default 1"},
        "site": {"type": "STRING", "description": "google (default) | skyscanner | kayak | a learned site"},
        "prices": {"type": "BOOLEAN", "description": "also say the three cheapest fares"}}},
}


def trip_from(p: dict, today: date | None = None):
    from core.fast import flights as F, when
    t = F.parse(p.get("request") or "", today) or F.Trip()
    if p.get("origin"):
        t.origin = F.airport(p["origin"]) or t.origin
    if p.get("destination"):
        t.destination = F.airport(p["destination"]) or t.destination
    t.origin = t.origin or F.home_airport()
    t.depart = when.day(p.get("depart") or "", today) or t.depart
    if p.get("back") and t.depart:
        t.back = when.day(p["back"], today, after=t.depart) or t.back
    if p.get("adults"):
        t.adults = max(1, min(9, int(p["adults"])))
    t.site = str(p.get("site") or t.site).lower()
    if not t.depart:                                  # the common-sense rule: no date means this weekend
        t.depart = when.day("this weekend", today)
        t.back = t.back or when.day("sunday", today, after=t.depart)
    return t


def run(parameters: dict, player=None) -> str:
    from core.fast import apps, flights as F
    t = trip_from(parameters)
    if t.origin and t.origin == t.destination:
        return "Those are the same airport. Where do you want to fly?"
    if ask := t.missing():
        return f"[ASK] {ask}"
    apps.open_url(F.link(t))
    said = f"Flights {t.spoken()}."
    if parameters.get("prices"):
        try:
            rows = F.cheapest(t)
            said += " Cheapest: " + "; ".join(rows) + "." if rows else " I couldn't read the prices."
        except Exception as exc:
            print(f"[Flights] prices: {exc}")
            said += " I couldn't read the prices, but they are on screen."
    return said
