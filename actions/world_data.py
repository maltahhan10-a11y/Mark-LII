"""Live world data: aircraft, earthquakes, the ISS -- for the voice and the globe.

    flights     OpenSky Network state vectors in a box (free, keyless)
    route       adsbdb: callsign -> airline, origin, destination
    quakes      USGS real-time feed
    iss         wheretheiss.at: position now, plus the next orbit's track
    home        where "above me" is: config home_lat/home_lon, else IP geolocation

OpenSky's anonymous tier is ~400 credits a day and a box costs 1-4 credits
by area, so callers ask for small boxes, and everything is cached: the
globe polls only while it is on screen, and asking twice in a row costs
nothing. Every function returns plain dicts and never raises into a caller
that is speaking -- failures come back as an empty result plus a reason.
"""
from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()
_last_error: dict[str, str] = {}


def _cached(key: str, ttl: float, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
    value = fn()
    with _lock:
        _cache[key] = (time.monotonic(), value)
    return value


def _get(url: str, params: dict | None = None, timeout: float = 12.0):
    import requests
    r = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": "MARK-LII/1.0"})
    if r.status_code == 429:
        raise RuntimeError("rate limited -- try again in a few minutes")
    r.raise_for_status()
    return r.json()


def last_error(kind: str) -> str:
    return _last_error.get(kind, "")


# ── where am I ──────────────────────────────────────────────────────────────

def home() -> dict:
    """{lat, lon, city, country}. Config wins; IP geolocation otherwise."""
    try:
        cfg = json.loads((BASE_DIR / "config" / "api_keys.json").read_text(encoding="utf-8"))
        if cfg.get("home_lat") is not None and cfg.get("home_lon") is not None:
            return {"lat": float(cfg["home_lat"]), "lon": float(cfg["home_lon"]),
                    "city": cfg.get("home_city", ""), "country": cfg.get("home_country", "")}
    except Exception:
        pass

    def fetch():
        try:
            d = _get("http://ip-api.com/json/", timeout=6)
            return {"lat": float(d["lat"]), "lon": float(d["lon"]),
                    "city": d.get("city", ""), "country": d.get("country", "")}
        except Exception as exc:
            _last_error["home"] = str(exc)
            return {"lat": 24.7136, "lon": 46.6753, "city": "", "country": ""}
    return _cached("home", 6 * 3600, fetch)


def km_between(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def bearing(lat1, lon1, lat2, lon2) -> float:
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


_COMPASS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]


def compass(deg: float) -> str:
    return _COMPASS[int((deg % 360) / 45 + 0.5) % 8]


# ── aircraft ────────────────────────────────────────────────────────────────

def flights(lat: float, lon: float, half_deg: float = 4.5, ttl: float = 15.0) -> list[dict]:
    """Aircraft in a lat/lon box centred on (lat, lon). Sorted nearest first."""
    lat, lon = round(lat, 1), round(lon, 1)
    box = {"lamin": lat - half_deg, "lamax": lat + half_deg,
           "lomin": lon - half_deg, "lomax": lon + half_deg}

    def fetch():
        try:
            d = _get("https://opensky-network.org/api/states/all", box)
        except Exception as exc:
            _last_error["flights"] = str(exc)
            return None
        _last_error.pop("flights", None)
        out = []
        for s in d.get("states") or []:
            if s[5] is None or s[6] is None:
                continue
            alt = s[13] if s[13] is not None else s[7]
            out.append({
                "icao": s[0], "callsign": (s[1] or "").strip(), "country": s[2],
                "lon": float(s[5]), "lat": float(s[6]),
                "alt": float(alt) if alt is not None else 0.0,
                "ground": bool(s[8]), "speed": float(s[9] or 0.0),
                "heading": float(s[10] or 0.0), "vrate": float(s[11] or 0.0),
                "t": int(s[3] or d.get("time") or time.time()),
            })
        return out

    got = _cached(f"flights:{lat}:{lon}:{half_deg}", ttl, fetch)
    if got is None:
        with _lock:
            _cache.pop(f"flights:{lat}:{lon}:{half_deg}", None)
        return []
    for f in got:
        f["dist"] = round(km_between(lat, lon, f["lat"], f["lon"]), 1)
    return sorted(got, key=lambda f: f["dist"])


def route(callsign: str) -> dict:
    """{airline, origin, destination} for a callsign, or {}."""
    cs = (callsign or "").strip().upper().replace(" ", "")
    if not cs:
        return {}

    def fetch():
        try:
            d = _get(f"https://api.adsbdb.com/v0/callsign/{cs}", timeout=8)
            fr = (d.get("response") or {}).get("flightroute") or {}
        except Exception:
            return {}
        if not fr:
            return {}
        air = fr.get("airline") or {}
        o, dst = fr.get("origin") or {}, fr.get("destination") or {}
        place = lambda a: {"name": a.get("name", ""), "city": a.get("municipality", ""),
                           "iata": a.get("iata_code", ""), "lat": a.get("latitude"), "lon": a.get("longitude")}
        return {"airline": air.get("name", ""), "origin": place(o), "destination": place(dst)}
    return _cached(f"route:{cs}", 6 * 3600, fetch)


# ── earthquakes / ISS ───────────────────────────────────────────────────────

_QUAKE_FEEDS = {"hour": "2.5_hour", "day": "2.5_day", "week": "4.5_week"}


def quakes(period: str = "day", min_mag: float = 2.5) -> list[dict]:
    feed = _QUAKE_FEEDS.get(period, "2.5_day")

    def fetch():
        try:
            d = _get(f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{feed}.geojson")
        except Exception as exc:
            _last_error["quakes"] = str(exc)
            return []
        out = []
        for f in d.get("features") or []:
            p, g = f.get("properties") or {}, (f.get("geometry") or {}).get("coordinates") or [0, 0, 0]
            out.append({"mag": float(p.get("mag") or 0), "place": p.get("place") or "",
                        "time": int((p.get("time") or 0) / 1000), "lon": float(g[0]), "lat": float(g[1]),
                        "depth": float(g[2] or 0), "tsunami": bool(p.get("tsunami"))})
        return sorted(out, key=lambda q: -q["mag"])
    return [q for q in _cached(f"quakes:{feed}", 300, fetch) if q["mag"] >= min_mag]


def iss() -> dict:
    def fetch():
        try:
            d = _get("https://api.wheretheiss.at/v1/satellites/25544", timeout=8)
            return {"lat": float(d["latitude"]), "lon": float(d["longitude"]), "alt": float(d["altitude"]),
                    "speed": float(d["velocity"]), "visibility": d.get("visibility", ""), "t": int(d["timestamp"])}
        except Exception as exc:
            _last_error["iss"] = str(exc)
            return {}
    return _cached("iss", 4.0, fetch)


def iss_track(minutes: int = 92, points: int = 10) -> list[dict]:
    """The ISS ground track for the next orbit (one API call, 10 timestamps)."""
    def fetch():
        now = int(time.time())
        stamps = ",".join(str(now + int(i * minutes * 60 / (points - 1))) for i in range(points))
        try:
            d = _get("https://api.wheretheiss.at/v1/satellites/25544/positions",
                     {"timestamps": stamps, "units": "kilometers"}, timeout=10)
            return [{"lat": float(p["latitude"]), "lon": float(p["longitude"]), "t": int(p["timestamp"])} for p in d]
        except Exception as exc:
            _last_error["iss"] = str(exc)
            return []
    return _cached("iss_track", 600, fetch)


# ── spoken answers ──────────────────────────────────────────────────────────

def _ft(m: float) -> str:
    return f"{m * 3.28084:,.0f} feet"


def _kt(ms: float) -> str:
    return f"{ms * 1.94384:,.0f} knots"


def overhead(radius_km: float = 80.0) -> str:
    h = home()
    near = [f for f in flights(h["lat"], h["lon"], half_deg=1.2, ttl=10) if f["dist"] <= radius_km and not f["ground"]]
    if not near:
        why = last_error("flights")
        return (f"I can't reach the flight network right now ({why})." if why
                else f"No aircraft within {radius_km:.0f} km of you right now.")
    lines = []
    for f in near[:4]:
        cs = f["callsign"] or f["icao"].upper()
        r = route(cs) if f["callsign"] else {}
        leg = ""
        if r.get("origin", {}).get("city") and r.get("destination", {}).get("city"):
            leg = f", {r['origin']['city']} to {r['destination']['city']}"
        where = compass(bearing(h["lat"], h["lon"], f["lat"], f["lon"]))
        lines.append(f"{cs}{leg} -- {f['dist']:.0f} km {where}, at {_ft(f['alt'])}, {_kt(f['speed'])}")
    head = f"{len(near)} aircraft within {radius_km:.0f} km" if len(near) > 1 else "One aircraft nearby"
    return head + ". " + "; ".join(lines) + "."


def track(callsign: str) -> str:
    cs = (callsign or "").strip().upper().replace(" ", "")
    if not cs:
        return "Which flight? Give me the callsign or flight number."
    h = home()
    found = None
    for half in (4.5, 15.0):
        for f in flights(h["lat"], h["lon"], half_deg=half, ttl=20):
            if f["callsign"].upper() == cs:
                found = f
                break
        if found:
            break
    r = route(cs)
    leg = ""
    if r:
        o, d = r["origin"], r["destination"]
        leg = f"{r.get('airline') or cs} from {o.get('city') or o.get('name')} to {d.get('city') or d.get('name')}"
    if not found:
        return (f"{leg}. It isn't in the air near you right now." if leg
                else f"I can't find {cs} in the air near you, and I have no route on file for it.")
    where = compass(bearing(h["lat"], h["lon"], found["lat"], found["lon"]))
    state = "on the ground" if found["ground"] else f"at {_ft(found['alt'])}, {_kt(found['speed'])}"
    return (f"{leg or cs}: {found['dist']:.0f} km {where} of you, {state}, heading {compass(found['heading'])}."
            + " [It's highlighted on the globe.]")


def quake_report(period: str = "day", min_mag: float = 4.0) -> str:
    qs = quakes(period, min_mag)
    if not qs:
        why = last_error("quakes")
        return f"I couldn't get the earthquake feed ({why})." if why else \
            f"No earthquakes of magnitude {min_mag:g} or more in the past {period}."
    h = home()
    top = qs[:3]
    near = min(qs, key=lambda q: km_between(h["lat"], h["lon"], q["lat"], q["lon"]))
    parts = [f"magnitude {q['mag']:.1f} {q['place']}" for q in top]
    nd = km_between(h["lat"], h["lon"], near["lat"], near["lon"])
    return (f"{len(qs)} earthquakes of {min_mag:g}+ in the past {period}. Strongest: " + "; ".join(parts)
            + f". Closest to you: magnitude {near['mag']:.1f}, {nd:,.0f} km away.")


def iss_report() -> str:
    p = iss()
    if not p:
        return "I can't reach the ISS tracker right now."
    h = home()
    d = km_between(h["lat"], h["lon"], p["lat"], p["lon"])
    where = f"{abs(p['lat']):.1f}° {'N' if p['lat'] >= 0 else 'S'}, {abs(p['lon']):.1f}° {'E' if p['lon'] >= 0 else 'W'}"
    return (f"The ISS is over {where}, {p['alt']:.0f} km up at {p['speed']:,.0f} km/h, in {p['visibility'] or 'orbit'} -- "
            f"{d:,.0f} km from you.")


def world(parameters: dict | None = None, player=None) -> str:
    """Voice entry point."""
    p = parameters or {}
    action = (p.get("action") or "overhead").strip().lower().replace(" ", "_")
    try:
        from hub_globe import request as globe_request
    except Exception:
        globe_request = None
    show = lambda cmd, **kw: globe_request(cmd, **kw) if globe_request else None
    if action in ("show", "globe", "map", "open"):
        show("focus", target=p.get("focus") or "home")
        if player is not None:
            try:
                player.show_hub("globe")
            except Exception:
                pass
        return "The globe is up."
    if action in ("radar", "flight_radar"):
        show("radar")
        if player is not None:
            try:
                player.show_hub("globe")
            except Exception:
                pass
        return "Flight radar is up. " + overhead(float(p.get("radius_km") or 120))
    if action in ("overhead", "planes", "flights", "above_me"):
        show("layer", name="flights")
        return overhead(float(p.get("radius_km") or 80))
    if action in ("track", "flight", "find_flight"):
        cs = p.get("callsign") or p.get("flight") or ""
        show("track", callsign=cs)
        return track(cs)
    if action in ("quakes", "earthquakes"):
        show("layer", name="quakes")
        return quake_report(p.get("period") or "day", float(p.get("min_mag") or 4.0))
    if action in ("iss", "space_station"):
        show("focus", target="iss")
        return iss_report()
    return "Unknown world action. Try overhead, track, quakes, iss or show."
