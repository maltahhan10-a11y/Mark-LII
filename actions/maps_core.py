"""Maps without Apple Maps: places, routes, nearby search -- free, keyless.

    geocode   Nominatim (OpenStreetMap), Photon as the fallback; one request a
              second to Nominatim, as its rules ask, and every answer cached.
    route     OSRM on routing.openstreetmap.de -- real road / cycle / foot
              routing with turn-by-turn steps and the route's shape. Planes are
              estimated (great circle, cruise speed, airport time).
    nearby    Photon, biased to where you are, filtered by OSM category
              ("coffee" -> amenity=cafe), then sorted by true distance.
    places    Your saved destinations (home, work, school...) in
              config/places.json -- real geocoded places with coordinates.
    location  The Mac's own fix (Qt Positioning / CoreLocation, fed in by the
              globe view) when fresh; then your saved Home; then IP lookup.

Everything is plain dicts, bounded by timeouts, and never raises into the
voice path: failures come back as {"error": "..."}.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent.parent
PLACES_FILE = BASE_DIR / "config" / "places.json"
UA = "MarkLII-JARVIS/1.0 (personal assistant; contact via GitHub)"
LAST: dict = {}                                            # "route": (when, the last route planned)
OSRM = "https://routing.openstreetmap.de/routed-{profile}/route/v1/driving/{a};{b}"
MODES = {"car": "car", "drive": "car", "driving": "car", "bike": "bike", "bicycle": "bike", "cycling": "bike",
         "walk": "foot", "walking": "foot", "foot": "foot", "plane": "plane", "fly": "plane", "flight": "plane"}
_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()
_last_nominatim = 0.0
_fix: dict | None = None                       # {"lat", "lon", "acc", "t"} from the Mac's location services

# "coffee" -> the OSM tags that mean it. Photon filters on key:value.
CATEGORIES = {
    "coffee": ["amenity:cafe"], "cafe": ["amenity:cafe"], "café": ["amenity:cafe"],
    "restaurant": ["amenity:restaurant"], "food": ["amenity:restaurant", "amenity:fast_food"],
    "fast food": ["amenity:fast_food"], "burger": ["amenity:fast_food"], "pizza": ["amenity:restaurant", "amenity:fast_food"],
    "gas": ["amenity:fuel"], "fuel": ["amenity:fuel"], "petrol": ["amenity:fuel"], "gas station": ["amenity:fuel"],
    "pharmacy": ["amenity:pharmacy"], "hospital": ["amenity:hospital"], "clinic": ["amenity:clinic"],
    "atm": ["amenity:atm"], "bank": ["amenity:bank"], "parking": ["amenity:parking"],
    "supermarket": ["shop:supermarket"], "grocery": ["shop:supermarket"], "groceries": ["shop:supermarket"],
    "mall": ["shop:mall"], "bakery": ["shop:bakery"], "gym": ["leisure:fitness_centre"],
    "park": ["leisure:park"], "hotel": ["tourism:hotel"], "library": ["amenity:library"],
    "mosque": ["amenity:place_of_worship"], "school": ["amenity:school"], "cinema": ["amenity:cinema"],
    "bus stop": ["highway:bus_stop"], "metro": ["railway:station"], "train station": ["railway:station"],
}


# ── http ──────────────────────────────────────────────────────────────────────
def _get(url: str, timeout: float = 8.0, ttl: float = 3600.0):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    req = Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    with _lock:
        _cache[url] = (time.time(), data)
        if len(_cache) > 400:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                _cache.pop(k, None)
    return data


def _nominatim(params: dict, timeout: float = 8.0):
    global _last_nominatim
    url = "https://nominatim.openstreetmap.org/search?" + urlencode(dict(params, format="jsonv2", addressdetails=1))
    if url not in _cache:
        with _lock:                                   # 1 request/second, per their usage policy
            wait = 1.05 - (time.time() - _last_nominatim)
            if wait > 0:
                time.sleep(wait)
            _last_nominatim = time.time()
    return _get(url, timeout=timeout, ttl=24 * 3600)


# ── geometry & formatting ────────────────────────────────────────────────────
def km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def fmt_duration(s: float) -> str:
    m = int(round(s / 60))
    if m < 1:
        return "under a minute"
    h, m = divmod(m, 60)
    if h >= 24:
        d, h = divmod(h, 24)
        return f"{d} d {h} h"
    return f"{h} h {m} min" if h else f"{m} min"


def fmt_distance(m: float) -> str:
    return f"{m:.0f} m" if m < 950 else (f"{m / 1000:.1f} km" if m < 20_000 else f"{m / 1000:.0f} km")


# ── location ──────────────────────────────────────────────────────────────────
def set_fix(lat: float, lon: float, acc: float = 0.0) -> None:
    global _fix
    _fix = {"lat": float(lat), "lon": float(lon), "acc": float(acc), "t": time.time()}


def location() -> dict:
    """{lat, lon, label, source}: a fresh device fix, else saved Home, else IP."""
    if _fix and time.time() - _fix["t"] < 15 * 60:
        return {"lat": _fix["lat"], "lon": _fix["lon"], "label": "Your location", "source": "device"}
    try:                                           # the Mac's last known fix, kept across launches
        from core.geo import load_last_fix
        last = load_last_fix()
        if last and time.time() - last["t"] < 30 * 86400:
            return {"lat": last["lat"], "lon": last["lon"], "label": "Your location", "source": "last"}
    except Exception:
        pass
    home = places().get("home")
    if home:
        return {"lat": home["lat"], "lon": home["lon"], "label": "Home", "source": "home"}
    try:
        from actions.world_data import home as ip_home
        h = ip_home()
        return {"lat": h["lat"], "lon": h["lon"], "label": h.get("city") or "Your area", "source": "ip"}
    except Exception:
        return {"lat": 0.0, "lon": 0.0, "label": "Unknown", "source": "none"}


# ── places ────────────────────────────────────────────────────────────────────
def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")[:32]


def places() -> dict:
    try:
        d = json.loads(PLACES_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_places(d: dict) -> None:
    PLACES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PLACES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(PLACES_FILE)


def save_place(name: str, where: str) -> dict:
    """Save `where` (an address, a place name, or 'here') as `name`."""
    k = _key(name)
    if not k:
        return {"error": "What should I call this place?"}
    if str(where).strip().lower() in ("here", "my location", "current location", "this place"):
        loc = location()
        hit = {"name": name.strip().title(), "lat": loc["lat"], "lon": loc["lon"], "address": "Saved from your location"}
    else:
        hits = geocode(where)
        if not hits:
            return {"error": f"I couldn't find “{where}” on the map."}
        hit = dict(hits[0])
    d = places()
    d[k] = {"name": name.strip().title() or k.title(), "lat": hit["lat"], "lon": hit["lon"],
            "address": hit.get("address") or hit.get("name", ""), "saved": time.strftime("%Y-%m-%d")}
    _save_places(d)
    return dict(d[k], key=k)


def delete_place(name: str) -> bool:
    d = places()
    k = _key(name)
    if k in d:
        d.pop(k)
        _save_places(d)
        return True
    return False


# ── geocoding ─────────────────────────────────────────────────────────────────
def _label(addr: dict, fallback: str) -> str:
    parts = [addr.get(k) for k in ("road", "suburb", "city", "town", "village", "state", "country") if addr.get(k)]
    return ", ".join(dict.fromkeys(parts)) or fallback


def geocode(q: str, near: dict | None = None, limit: int = 5) -> list[dict]:
    """A saved place by name, else the best matches for `q` (closest first when `near`)."""
    q = (q or "").strip()
    if not q:
        return []
    saved = places()
    k = _key(q.replace("my ", ""))
    if k in saved:
        p = saved[k]
        return [{"name": p["name"], "lat": p["lat"], "lon": p["lon"], "address": p.get("address", ""), "saved": True}]
    near = near or location()
    out: list[dict] = []
    try:
        rows = _nominatim({"q": q, "limit": limit})
        for r in rows:
            out.append({"name": r.get("name") or r.get("display_name", q).split(",")[0], "lat": float(r["lat"]),
                        "lon": float(r["lon"]), "address": _label(r.get("address") or {}, r.get("display_name", "")),
                        "kind": r.get("type", "")})
    except Exception:
        pass
    if not out:
        try:
            d = _get("https://photon.komoot.io/api/?" + urlencode({"q": q, "limit": limit, "lat": near["lat"], "lon": near["lon"]}))
            for f in d.get("features", []):
                lon, lat = f["geometry"]["coordinates"]
                pr = f.get("properties", {})
                out.append({"name": pr.get("name") or q, "lat": lat, "lon": lon,
                            "address": ", ".join(x for x in (pr.get("street"), pr.get("city"), pr.get("country")) if x),
                            "kind": pr.get("osm_value", "")})
        except Exception:
            pass
    if near and near.get("source") != "none":
        # Two places called "Starbucks": the one near you is the one meant --
        # unless the far one is a much better text match (Nominatim ranks those first).
        for i, o in enumerate(out):
            o["km"] = round(km(near["lat"], near["lon"], o["lat"], o["lon"]), 2)
            o["_rank"] = i
        if any(o["km"] < 80 for o in out):
            out.sort(key=lambda o: (o["km"] > 80, o["_rank"]))
        for o in out:
            o.pop("_rank", None)
    return out


def suggest(q: str, near: dict | None = None, limit: int = 7) -> list[dict]:
    """Type-ahead, like a maps search box: saved places that match first, then
    Photon (built for autocomplete, biased to where you are) -- no 1/s limit."""
    q = (q or "").strip()
    if len(q) < 2:
        return []
    near = near or location()
    low = q.lower()
    out = [{"name": p["name"], "lat": p["lat"], "lon": p["lon"], "address": p.get("address", ""), "saved": True}
           for k, p in places().items() if k.startswith(_key(low)) or low in p["name"].lower()]
    try:
        d = _get("https://photon.komoot.io/api/?" + urlencode(
            {"q": q, "limit": limit + 3, "lat": near["lat"], "lon": near["lon"], "lang": "en"}), timeout=4, ttl=3600)
        seen = set()
        for f in d.get("features", []):
            lon, lat = f["geometry"]["coordinates"]
            pr = f.get("properties", {})
            name = pr.get("name") or " ".join(x for x in (pr.get("housenumber"), pr.get("street")) if x)
            if not name:
                continue
            addr = ", ".join(dict.fromkeys(x for x in (
                " ".join(y for y in (pr.get("housenumber"), pr.get("street")) if y) if pr.get("name") else "",
                pr.get("district") or pr.get("locality"), pr.get("city"), pr.get("state"), pr.get("country")) if x))
            sig = (name.lower(), round(lat, 3), round(lon, 3))
            if sig in seen:
                continue
            seen.add(sig)
            out.append({"name": name, "lat": lat, "lon": lon, "address": addr,
                        "kind": (pr.get("osm_value") or "").replace("_", " "),
                        "km": round(km(near["lat"], near["lon"], lat, lon), 1)})
    except Exception:
        pass
    # Near things first (in Photon's order), far ones after -- "Kingdom Centre"
    # should be the one across town, not the one in Texas.
    out.sort(key=lambda o: (not o.get("saved"), (o.get("km") or 0) > 150))
    return out[:limit]


# ── nearby ────────────────────────────────────────────────────────────────────
def nearby(what: str, near: dict | None = None, radius_km: float = 5.0, limit: int = 10) -> dict:
    near = near or location()
    w = (what or "").strip().lower()
    tags = CATEGORIES.get(w) or CATEGORIES.get(w.rstrip("s")) or next(
        (v for k, v in CATEGORIES.items() if k in w), None)
    # Two phrasings in parallel ("coffee" and the tag's own word, "cafe"),
    # merged: Photon ranks by text first, so one wording alone misses places.
    words = [what] + [t.split(":")[1].replace("_", " ") for t in (tags or [])[:1] if t.split(":")[1] not in w]

    def ask(q):
        params = [("q", q), ("limit", "40"), ("lat", str(near["lat"])), ("lon", str(near["lon"])), ("zoom", "14")]
        params += [("osm_tag", t) for t in tags or []]
        try:
            return _get("https://photon.komoot.io/api/?" + urlencode(params), ttl=1800).get("features", [])
        except Exception:
            return None
    with ThreadPoolExecutor(max_workers=2) as ex:
        got = list(ex.map(ask, words))
    if all(g is None for g in got):
        return {"error": "Place search is unreachable right now."}
    d = {"features": [f for g in got if g for f in g]}
    seen, out = set(), []
    for f in d.get("features", []):
        lon, lat = f["geometry"]["coordinates"]
        pr = f.get("properties", {})
        name = pr.get("name")
        if not name:
            continue
        dist = km(near["lat"], near["lon"], lat, lon)
        sig = (name.lower(), round(lat, 3), round(lon, 3))
        if dist > radius_km or sig in seen:
            continue
        seen.add(sig)
        out.append({"name": name, "lat": lat, "lon": lon, "km": round(dist, 2),
                    "kind": (pr.get("osm_value") or "").replace("_", " "),
                    "address": ", ".join(x for x in (pr.get("street") and f"{pr.get('housenumber', '')} {pr['street']}".strip(),
                                                     pr.get("district") or pr.get("city")) if x)})
    if len(out) < 3:
        # Brand-named places ("ENOC" is a fuel station) don't match words. Nominatim
        # inside a box around you understands category words ("fuel", "cafe").
        dlat = radius_km / 111.0
        dlon = radius_km / (111.0 * max(0.2, math.cos(math.radians(near["lat"]))))
        box = f"{near['lon'] - dlon},{near['lat'] + dlat},{near['lon'] + dlon},{near['lat'] - dlat}"
        for q in dict.fromkeys([t.split(":")[1].replace("_", " ") for t in (tags or [])] + [what]):
            try:
                rows = _nominatim({"q": q, "viewbox": box, "bounded": 1, "limit": 20})
            except Exception:
                continue
            for r in rows:
                lat, lon = float(r["lat"]), float(r["lon"])
                name = r.get("name") or (r.get("display_name") or "").split(",")[0]
                sig = (name.lower(), round(lat, 3), round(lon, 3))
                if not name or sig in seen:
                    continue
                seen.add(sig)
                out.append({"name": name, "lat": lat, "lon": lon, "km": round(km(near["lat"], near["lon"], lat, lon), 2),
                            "kind": str(r.get("type", "")).replace("_", " "),
                            "address": _label(r.get("address") or {}, "")})
            if len(out) >= 3:
                break
    out.sort(key=lambda o: o["km"])
    return {"query": what, "center": near, "results": out[:limit], "radius_km": radius_km}


# ── routing ───────────────────────────────────────────────────────────────────
def _step_text(s: dict) -> str:
    m = s.get("maneuver", {})
    typ, mod, name = m.get("type", ""), m.get("modifier", ""), s.get("name") or ""
    onto = f" onto {name}" if name else ""
    if typ == "depart":
        return f"Head {m.get('bearing_after') is not None and _compass(m['bearing_after']) or 'out'}{' on ' + name if name else ''}"
    if typ == "arrive":
        return "Arrive at your destination" + (f" ({ {'left': 'on the left', 'right': 'on the right'}.get(mod, 'ahead') })" if mod else "")
    if typ in ("roundabout", "rotary", "exit roundabout", "exit rotary"):
        n = m.get("exit")
        return f"At the roundabout, take the {_ordinal(n)} exit{onto}" if n else f"Go through the roundabout{onto}"
    if typ in ("on ramp", "off ramp"):
        return f"Take the {'ramp' if typ == 'on ramp' else 'exit'}{' ' + mod if mod else ''}{onto}"
    if typ == "fork":
        return f"Keep {mod or 'ahead'} at the fork{onto}"
    if typ == "merge":
        return f"Merge{(' ' + mod) if mod else ''}{onto}"
    if typ == "end of road":
        return f"At the end of the road, turn {mod}{onto}"
    if mod in ("straight", "") or typ in ("new name", "continue"):
        return f"Continue{onto or ' straight'}"
    if mod.startswith("slight"):
        return f"Bear {mod.split()[-1]}{onto}"
    if mod == "uturn":
        return f"Make a U-turn{onto}"
    return f"Turn {mod}{onto}"


def _compass(b: float) -> str:
    return ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")[int((b + 22.5) % 360 // 45)]


def _ordinal(n) -> str:
    n = int(n or 0)
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")


def _osrm(a: dict, b: dict, profile: str) -> dict:
    url = OSRM.format(profile=profile, a=f"{a['lon']:.6f},{a['lat']:.6f}", b=f"{b['lon']:.6f},{b['lat']:.6f}")
    url += "?" + urlencode({"overview": "full", "geometries": "geojson", "steps": "true"})
    d = _get(url, timeout=10, ttl=600)
    if d.get("code") != "Ok" or not d.get("routes"):
        raise ValueError(d.get("message") or "no route")
    r = d["routes"][0]
    steps = [{"text": _step_text(s), "m": s.get("distance", 0), "s": s.get("duration", 0),
              "at": [s["maneuver"]["location"][1], s["maneuver"]["location"][0]]}
             for leg in r.get("legs", []) for s in leg.get("steps", [])]
    steps = [s for s in steps if s["m"] > 0 or "Arrive" in s["text"]]
    return {"distance_m": r["distance"], "duration_s": r["duration"],
            "line": [[c[1], c[0]] for c in r["geometry"]["coordinates"]], "steps": steps}


def _plane(a: dict, b: dict) -> dict:
    d = km(a["lat"], a["lon"], b["lat"], b["lon"])
    flight = d / 820 * 3600 + 35 * 60                     # cruise + taxi, climb and descent
    door = flight + 2.5 * 3600                            # plus getting to, through and out of airports
    n = 64                                                # great-circle arc for the map
    p1, l1, p2, l2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    ang = 2 * math.asin(math.sqrt(math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin((l2 - l1) / 2) ** 2)) or 1e-9
    line = []
    for i in range(n + 1):
        f = i / n
        A, B = math.sin((1 - f) * ang) / math.sin(ang), math.sin(f * ang) / math.sin(ang)
        x = A * math.cos(p1) * math.cos(l1) + B * math.cos(p2) * math.cos(l2)
        y = A * math.cos(p1) * math.sin(l1) + B * math.cos(p2) * math.sin(l2)
        z = A * math.sin(p1) + B * math.sin(p2)
        line.append([math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))])
    return {"distance_m": d * 1000, "duration_s": flight, "door_s": door, "line": line, "estimate": True,
            "steps": [{"text": f"Fly about {fmt_distance(d * 1000)} — {fmt_duration(flight)} in the air", "m": d * 1000,
                       "s": flight, "at": [a["lat"], a["lon"]]},
                      {"text": f"Door to door, allow about {fmt_duration(door)} with airport time", "m": 0, "s": 0,
                       "at": [b["lat"], b["lon"]]}]}


def route(destination: str | dict, mode: str = "car", origin: str | dict | None = None, all_modes: bool = False) -> dict:
    """Route from `origin` (default: where you are) to `destination`.

    all_modes: also time the other ways of getting there (car / bike / walk /
    plane), fetched in parallel, so the panel shows every ETA at once.
    """
    a = origin if isinstance(origin, dict) else (location() if not origin else (geocode(origin) or [None])[0])
    if not a:
        return {"error": f"I couldn't find “{origin}”."}
    b = destination if isinstance(destination, dict) else (geocode(destination, near=a) or [None])[0]
    if not b:
        return {"error": f"I couldn't find “{destination}” on the map."}
    mode = MODES.get(str(mode or "car").lower(), "car")
    straight = km(a["lat"], a["lon"], b["lat"], b["lon"])
    wanted = ["car", "bike", "foot", "plane"] if all_modes else [mode]
    if straight > 1500:
        wanted = [m for m in wanted if m in ("car", "plane")] or ["plane"]
    if straight < 120:
        wanted = [m for m in wanted if m != "plane"] or ["car"]

    def one(m):
        try:
            return m, (_plane(a, b) if m == "plane" else _osrm(a, b, m))
        except Exception as exc:
            return m, {"error": str(exc)[:80]}
    with ThreadPoolExecutor(max_workers=4) as ex:
        res = dict(ex.map(one, wanted))
    # The mode asked for; failing that, the ground first (car, bike, foot) -- a
    # plane is never the silent fallback for a trip that can be driven.
    order = [mode] + [m for m in ("car", "bike", "foot", "plane") if m != mode]
    chosen = next((m for m in order if m in res and "error" not in res[m]), None)
    if chosen is None:
        return {"error": "No route found between those places.", "from": a, "to": b}
    r = res[chosen]
    eta = {m: {"duration_s": v.get("door_s", v["duration_s"]), "distance_m": v["distance_m"]}
           for m, v in res.items() if "error" not in v}
    out = {"from": {k: a.get(k) for k in ("name", "label", "lat", "lon", "address")},
           "to": {k: b.get(k) for k in ("name", "lat", "lon", "address")},
           "mode": chosen, "distance_m": r["distance_m"], "duration_s": r["duration_s"],
           "door_s": r.get("door_s"), "estimate": r.get("estimate", False),
           "line": r["line"], "steps": r["steps"][:60], "eta": eta}
    LAST["route"] = (time.time(), out)                      # the car's map picks it up
    return out


def describe_route(r: dict) -> str:
    if "error" in r:
        return r["error"]
    how = {"car": "by car", "bike": "by bike", "foot": "on foot", "plane": "by plane"}[r["mode"]]
    dest = r["to"].get("name") or "there"
    if r["mode"] == "plane":
        return (f"{dest} is {fmt_distance(r['distance_m'])} away -- about {fmt_duration(r['duration_s'])} of flying, "
                f"roughly {fmt_duration(r['door_s'])} door to door. It's on the map.")
    others = ", ".join(f"{ {'car': 'driving', 'bike': 'cycling', 'foot': 'walking', 'plane': 'flying'}[m]} "
                       f"{fmt_duration(v['duration_s'])}" for m, v in r.get("eta", {}).items() if m != r["mode"])
    first = r["steps"][0]["text"] if r.get("steps") else ""
    return (f"{dest}: {fmt_duration(r['duration_s'])} {how}, {fmt_distance(r['distance_m'])}"
            + (f" (or {others})" if others else "") + f". First: {first}. The full route and directions are on the map.")


# ── Ask JARVIS: a plain-language place request -> real places, with reasons ──
def _llm_json(prompt: str) -> dict:
    from core import models
    r = models.call("fast", prompt, config_overrides={"response_mime_type": "application/json",
                                                       "thinking_config": {"thinking_budget": 0}})
    txt = getattr(r, "text", "") or ""
    m = re.search(r"\{.*\}", txt, re.S)
    return json.loads(m.group(0) if m else txt)


def ask_places(request: str, near: dict | None = None, call=None) -> dict:
    """"Somewhere I can take my family for dinner" -> a short answer and 3-5 picks.

    Two cheap model calls around real searches: one turns the request into
    concrete searches, one chooses among what was ACTUALLY found -- it can only
    point at candidates by index, so it cannot invent a place.
    """
    near = near or location()
    ask = call or _llm_json
    request = (request or "").strip()
    if not request:
        return {"error": "What are you looking for?"}
    try:
        plan = ask(
            "Turn this request for places into map searches. JSON only: "
            '{"searches": ["..."], "radius_km": 5, "intent": "..."}. 1-3 searches, each 1-3 plain words a map '
            "would understand (e.g. 'restaurant', 'family restaurant', 'park', 'cafe', 'mall', 'pizza'). "
            "radius 2-15 km (walking/quick -> small, a trip -> larger). intent = what matters to them, a few words.\n"
            f"Request: {request}")
        searches = [str(s)[:40] for s in (plan.get("searches") or []) if str(s).strip()][:3] or [request]
        radius = float(plan.get("radius_km") or 6)
        intent = str(plan.get("intent") or "")[:80]
    except Exception:
        searches, radius, intent = [request], 6.0, ""
    radius = max(1.5, min(20.0, radius))
    with ThreadPoolExecutor(max_workers=3) as ex:
        found = list(ex.map(lambda q: nearby(q, near=near, radius_km=radius, limit=12), searches))
    seen, cands = set(), []
    for res in found:
        for r in res.get("results", []):
            sig = (r["name"].lower(), round(r["lat"], 3), round(r["lon"], 3))
            if sig not in seen:
                seen.add(sig)
                cands.append(r)
    cands.sort(key=lambda r: r["km"])
    cands = cands[:24]
    if not cands:
        return {"query": request, "center": near, "results": [], "answer":
                f"I couldn't find anything matching that within {radius:.0f} km.", "searches": searches}
    listing = "\n".join(f"{i}. {c['name']} ({c.get('kind') or 'place'}, {c['km']:.1f} km{', ' + c['address'] if c.get('address') else ''})"
                        for i, c in enumerate(cands))
    try:
        pick = ask(
            "You are JARVIS helping the user choose a place. From ONLY these candidates, choose the best 3-5 for "
            "the request. JSON only: {\"answer\": \"one or two friendly sentences\", \"picks\": [{\"i\": 0, \"why\": "
            "\"under 12 words\"}]}. Prefer closer places when they fit equally well. Never mention places not listed.\n"
            f"Request: {request}\nWhat matters: {intent}\nCandidates:\n{listing}")
        picks = [p for p in (pick.get("picks") or []) if isinstance(p, dict) and str(p.get("i", "")).isdigit()]
        out = []
        for p in picks[:5]:
            i = int(p["i"])
            if 0 <= i < len(cands) and cands[i] not in out:
                out.append(dict(cands[i], why=str(p.get("why") or "")[:90]))
        answer = str(pick.get("answer") or "")[:300]
    except Exception:
        out, answer = [], ""
    if not out:                                         # the model failed: the nearest real matches, plainly
        out = [dict(c, why="") for c in cands[:5]]
        answer = answer or f"Here are the closest matches for “{request}”."
    return {"query": request, "center": near, "results": out, "answer": answer, "searches": searches,
            "radius_km": radius, "ask": True}
