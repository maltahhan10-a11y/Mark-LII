"""The weather as a sentence, from Open-Meteo: free, no key, about a third of a second."""
from __future__ import annotations

import json
from datetime import date
from urllib.request import Request, urlopen

WORDS = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy", 51: "drizzling", 53: "drizzling",
         55: "drizzling", 61: "raining lightly", 63: "raining", 65: "raining hard", 71: "snowing lightly", 73: "snowing",
         75: "snowing hard", 80: "showery", 81: "showery", 82: "pouring", 95: "thundery", 96: "thundery", 99: "thundery"}
HERE = ("", "here", "my location", "my city", "home", "current location")


def _get(url: str) -> dict:
    with urlopen(Request(url, headers={"User-Agent": "JARVIS/1.0"}), timeout=8) as r:
        return json.loads(r.read().decode())


def report(city: str = "", day: str = "", get=_get, today: date | None = None) -> str:
    from actions import maps_core as mc
    if str(city or "").strip().lower() in HERE:
        loc = mc.location()
        where = loc.get("label") if loc.get("label") not in (None, "You", "Your location") else "here"
    else:
        found = mc.geocode(city)
        if not found:
            return f"I can't find a place called {city}."
        loc, where = found[0], str(city).strip().title()
    from core.fast import when
    today = today or date.today()
    ahead = ((when.day(day, today) or today) - today).days if day else 0
    ahead = max(0, min(6, ahead))
    d = get("https://api.open-meteo.com/v1/forecast?latitude=%.3f&longitude=%.3f&current=temperature_2m,apparent_temperature,weather_code"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max&timezone=auto" % (loc["lat"], loc["lon"]))
    days = d["daily"]
    hi, lo = round(days["temperature_2m_max"][ahead]), round(days["temperature_2m_min"][ahead])
    rain = days["precipitation_probability_max"][ahead] or 0
    wet = f", {rain} percent chance of rain" if rain >= 20 else ""
    place = "" if where == "here" else f" in {where}"
    if ahead:
        name = "Tomorrow" if ahead == 1 else date.fromisoformat(days["time"][ahead]).strftime("%A")
        return f"{name}{place}: {WORDS.get(days['weather_code'][ahead], 'mixed')}, {lo} to {hi} degrees{wet}."
    now = d["current"]
    return (f"{round(now['temperature_2m'])} degrees and {WORDS.get(now['weather_code'], 'mixed')}{place}, "
            f"high of {hi}, low of {lo}{wet}.")
