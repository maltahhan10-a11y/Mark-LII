"""Weather FX: the real weather where you are becomes the hub's ambience --
rain streaks, lightning, snow, fog banks, dust haze, sun shafts by day.

No voice tool: it just runs while enabled. Weather from Open-Meteo (keyless),
every 10 minutes, for JARVIS's own idea of where you are (actions/maps_core).
"""
import json
import threading
from urllib.request import Request, urlopen

PLUGIN = {
    "name": "weather_fx",
    "description": "Live weather effects in the hub: rain, lightning, snow, fog, dust and sun shafts from the real weather outside.",
}
PAGES = {"hub": "weather_fx.js"}
EVERY_S = 600


def kind_for(code: int, dust: float = 0.0) -> str:
    """WMO weather code (+ dust in µg/m³) -> the effect."""
    if code in (95, 96, 99):
        return "thunder"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if 51 <= code <= 67 or 80 <= code <= 82:
        return "rain"
    if code in (45, 48):
        return "fog"
    if dust >= 150:
        return "dust"
    if code in (2, 3):
        return "clouds"
    return "clear"


_WORDS = {"thunder": "STORM", "snow": "SNOW", "rain": "RAIN", "fog": "FOG", "dust": "DUST", "clouds": "CLOUDY", "clear": "CLEAR"}


def describe(cur: dict, dust: float, where: str = "") -> dict:
    code = int(cur.get("weather_code") or 0)
    kind = kind_for(code, dust)
    rain = float(cur.get("precipitation") or 0)
    if kind in ("rain", "thunder", "snow"):
        intensity = min(1.0, 0.25 + rain / 6.0 + (0.3 if code in (65, 67, 82, 75, 86, 99) else 0))
    elif kind == "dust":
        intensity = min(1.0, dust / 600.0)
    else:
        intensity = min(1.0, float(cur.get("cloud_cover") or 0) / 100.0) if kind == "clouds" else 0.6
    wind = float(cur.get("wind_speed_10m") or 0)
    deg = float(cur.get("wind_direction_10m") or 270)
    # wind FROM the west pushes things right; scaled so 40 km/h is a hard slant
    drift = max(-1.0, min(1.0, (wind / 40.0) * (1 if 180 <= deg <= 360 else -1)))
    temp = cur.get("temperature_2m")
    label = " · ".join(x for x in (f"{_WORDS[kind]} {round(temp)}°" if temp is not None else _WORDS[kind], where.upper()) if x)
    return {"kind": kind, "intensity": round(intensity, 2), "wind": round(drift, 2), "day": bool(cur.get("is_day", 1)), "label": label}


def _get(url: str) -> dict:
    with urlopen(Request(url, headers={"User-Agent": "JARVIS/1.0"}), timeout=10) as r:
        return json.loads(r.read().decode())


def fetch() -> dict:
    from actions import maps_core as mc
    loc = mc.location()
    lat, lon = round(loc["lat"], 3), round(loc["lon"], 3)
    cur = _get("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&current=weather_code,is_day,"
               "precipitation,cloud_cover,wind_speed_10m,wind_direction_10m,temperature_2m" % (lat, lon)).get("current", {})
    try:
        dust = float((_get("https://air-quality-api.open-meteo.com/v1/air-quality?latitude=%s&longitude=%s&current=dust"
                           % (lat, lon)).get("current") or {}).get("dust") or 0)
    except Exception:
        dust = 0.0
    where = loc.get("label") if loc.get("label") not in (None, "Your location", "You") else ""
    return describe(cur, dust, where or "")


def _say(ctx, label: str) -> None:
    """GUI thread: the weather in words, beside the date in the hub's header."""
    if hasattr(ctx.win, "set_weather"):
        ctx.win.set_weather(label)


def _loop(ctx, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            ctx.state["now"] = fetch()
            ctx.call("hub", "set", ctx.state["now"])
            ctx.gui(lambda: _say(ctx, "" if stop.is_set() else ctx.state["now"]["label"]))
        except Exception as exc:
            print(f"[weather_fx] {exc}")
        stop.wait(EVERY_S)


def start(ctx):
    ctx.state["stop"] = stop = threading.Event()
    threading.Thread(target=_loop, args=(ctx, stop), daemon=True, name="weather-fx").start()


def stop(ctx):
    ev = ctx.state.get("stop")
    if ev:
        ev.set()
    _say(ctx, "")


def on_page(ctx, page):
    if ctx.state.get("now"):
        ctx.call(page, "set", ctx.state["now"])

