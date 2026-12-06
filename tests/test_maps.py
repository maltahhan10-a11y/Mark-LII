"""JARVIS's own maps: routing, nearby search, saved places -- with the network
replaced by canned answers (OSRM / Photon / Nominatim shapes)."""
import json
import os
import sys
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from actions import maps_core as mc

HERE = {"name": "Start", "label": "Your location", "lat": 25.2048, "lon": 55.2708, "source": "device"}
MALL = {"name": "The Dubai Mall", "lat": 25.1972, "lon": 55.2796, "address": "Downtown Dubai"}


def osrm(distance, duration):
    return {"code": "Ok", "routes": [{"distance": distance, "duration": duration,
            "geometry": {"coordinates": [[55.2708, 25.2048], [55.2750, 25.2000], [55.2796, 25.1972]]},
            "legs": [{"steps": [
                {"distance": 700, "duration": 60, "name": "Financial Centre Rd",
                 "maneuver": {"type": "depart", "bearing_after": 135, "location": [55.2708, 25.2048]}},
                {"distance": 300, "duration": 30, "name": "Doha St",
                 "maneuver": {"type": "turn", "modifier": "left", "location": [55.2750, 25.2000]}},
                {"distance": 0, "duration": 0, "name": "",
                 "maneuver": {"type": "arrive", "modifier": "right", "location": [55.2796, 25.1972]}}]}]}]}


@pytest.fixture
def net(monkeypatch, tmp_path):
    monkeypatch.setattr(mc, "PLACES_FILE", tmp_path / "places.json")
    monkeypatch.setattr(mc, "_fix", None)
    mc._cache.clear()
    calls = []

    def fake_get(url, timeout=8.0, ttl=3600.0):
        calls.append(url)
        if "routed-car" in url:
            return osrm(1400, 180)
        if "routed-bike" in url:
            return osrm(1500, 420)
        if "routed-foot" in url:
            return osrm(1350, 1800)
        if "photon" in url and "q=coffee" not in url and "q=cafe" not in url:
            return {"features": []}
        if "photon" in url:
            return {"features": [
                {"geometry": {"coordinates": [55.2712, 25.2050]}, "properties": {"name": "Cafe B", "osm_value": "cafe", "street": "SZR"}},
                {"geometry": {"coordinates": [55.2712, 25.2050]}, "properties": {"name": "Cafe B", "osm_value": "cafe"}},   # duplicate
                {"geometry": {"coordinates": [55.30, 25.25]}, "properties": {"name": "Far Coffee", "osm_value": "cafe"}},
                {"geometry": {"coordinates": [56.5, 26.0]}, "properties": {"name": "Other City Cafe", "osm_value": "cafe"}},  # >5 km
                {"geometry": {"coordinates": [55.2709, 25.2049]}, "properties": {"osm_value": "cafe"}}]}                       # no name
        raise AssertionError(url)

    def fake_nominatim(params, timeout=8.0):
        calls.append(("nominatim", params.get("q")))
        if params.get("q", "").lower().startswith("dubai mall"):
            return [{"name": "The Dubai Mall", "lat": "25.1972", "lon": "55.2796", "type": "mall",
                     "address": {"road": "Financial Centre Rd", "city": "Dubai", "country": "UAE"}}]
        if params.get("q") == "London":
            return [{"name": "London", "lat": "51.5072", "lon": "-0.1276", "address": {"city": "London"}}]
        return []
    import actions.world_data as wd
    monkeypatch.setattr(wd, "home", lambda: {"lat": 25.2, "lon": 55.27, "city": "Dubai", "country": "AE"})   # no IP lookup
    monkeypatch.setattr(mc, "_get", fake_get)
    monkeypatch.setattr(mc, "_nominatim", fake_nominatim)
    return calls


def test_turn_instructions_read_like_directions():
    assert mc._step_text({"name": "Doha St", "maneuver": {"type": "turn", "modifier": "left"}}) == "Turn left onto Doha St"
    assert mc._step_text({"name": "", "maneuver": {"type": "roundabout", "exit": 2}}).startswith("At the roundabout, take the 2nd exit")
    assert mc._step_text({"name": "A1", "maneuver": {"type": "depart", "bearing_after": 0}}) == "Head north on A1"
    assert "Arrive" in mc._step_text({"maneuver": {"type": "arrive", "modifier": "left"}})


def test_route_times_every_mode_in_one_go(net):
    r = mc.route("Dubai Mall", "bike", origin=HERE, all_modes=True)
    assert r["mode"] == "bike" and r["duration_s"] == 420 and r["to"]["name"] == "The Dubai Mall"
    assert set(r["eta"]) == {"car", "bike", "foot"}                  # under 120 km: no plane
    assert r["line"][0] == [25.2048, 55.2708]                        # [lat, lon] for the map
    assert [s["text"] for s in r["steps"]][:2] == ["Head south-east on Financial Centre Rd", "Turn left onto Doha St"]
    said = mc.describe_route(r)
    assert said.startswith("The Dubai Mall: 7 min by bike, 1.5 km") and "driving 3 min" in said


def test_planes_for_long_trips(net):
    r = mc.route("London", "plane", origin=HERE)
    assert r["mode"] == "plane" and r["estimate"] and 5000 < r["distance_m"] / 1000 < 6000
    assert r["door_s"] > r["duration_s"] and len(r["line"]) > 30
    assert "door to door" in mc.describe_route(r)


def test_nearby_is_close_sorted_and_deduplicated(net):
    res = mc.nearby("coffee", near=HERE, radius_km=8)
    names = [x["name"] for x in res["results"]]
    assert names[0] == "Cafe B" and names.count("Cafe B") == 1
    assert "Other City Cafe" not in names and all(n for n in names)
    assert [x["km"] for x in res["results"]] == sorted(x["km"] for x in res["results"])
    assert any("osm_tag=amenity%3Acafe" in u for u in net if isinstance(u, str))     # "coffee" means cafes


def test_saved_places_are_real_and_route_by_name(net):
    p = mc.save_place("Work", "Dubai Mall")
    assert p["name"] == "Work" and p["lat"] == pytest.approx(25.1972)
    assert json.loads(mc.PLACES_FILE.read_text())["work"]["address"].startswith("Financial Centre Rd")
    assert mc.geocode("work")[0]["saved"]                            # a saved name resolves without the network
    assert mc.geocode("my work")[0]["name"] == "Work"
    assert "error" in mc.save_place("Gym", "nowhere-at-all")
    mc.set_fix(25.0, 55.0)
    assert mc.save_place("Gym", "here")["lat"] == 25.0
    assert mc.delete_place("gym") and "gym" not in mc.places()


def test_location_prefers_a_device_fix_then_home(net):
    mc.save_place("Home", "Dubai Mall")
    assert mc.location()["source"] == "home"
    mc.set_fix(25.3, 55.4)
    assert mc.location() == {"lat": 25.3, "lon": 55.4, "label": "Your location", "source": "device"}


def test_the_tool_uses_the_inapp_map_and_never_apple_maps_unasked(net, monkeypatch):
    from actions import maps as tool
    import hub_globe
    shown, opened = [], []
    monkeypatch.setattr(hub_globe, "request", lambda cmd, **kw: shown.append((cmd, kw)))
    monkeypatch.setattr(tool.subprocess, "Popen", lambda args, **kw: opened.append(args))
    mc.set_fix(HERE["lat"], HERE["lon"])
    player = types.SimpleNamespace(show_hub=lambda s: shown.append(("hub", s)))
    out = tool.maps({"action": "route", "destination": "Dubai Mall", "mode": "car"}, player)
    assert "3 min by car" in out and shown[0][0] == "map" and shown[0][1]["data"]["kind"] == "route"
    assert ("hub", "globe") in shown and opened == []
    out = tool.maps({"action": "nearby", "query": "coffee"}, player)
    assert "Cafe B" in out and shown[-2][1]["data"]["kind"] == "nearby"
    assert opened == []
    tool.maps({"action": "apple_maps", "destination": "Dubai Mall"}, player)       # only when asked
    assert opened and opened[0][0] == "open" and "maps.apple.com" in opened[0][1]


def test_page_requests_arrive_through_the_title(monkeypatch):
    from PyQt6.QtWidgets import QApplication
    global _APP
    _APP = QApplication.instance() or QApplication([])
    import hub_globe
    v = hub_globe.GlobeView()
    got = []
    v._map_request = got.append
    from urllib.parse import quote
    v._on_title("req:map:" + quote(json.dumps({"op": "route", "id": 3, "to": "Home: the flat"})) + ":7")
    assert got == [{"op": "route", "id": 3, "to": "Home: the flat"}]   # colons inside survive
    v._on_title("Global Ops")
    assert len(got) == 1


_APP = None


def test_map_mode_and_fullscreen_signals_reach_the_hub():
    from PyQt6.QtWidgets import QApplication
    global _APP
    _APP = QApplication.instance() or QApplication([])
    import hub_globe
    v = hub_globe.GlobeView()
    modes, fs = [], []
    v.mode_changed.connect(modes.append)
    v.fullscreen_requested.connect(lambda: fs.append(1))
    v._on_title("req:mode:2d:4")
    v._on_title("req:fullscreen:5")
    v._on_title("req:mode:3d:6")
    assert modes == ["2d", "3d"] and fs == [1]


def test_suggestions_put_saved_and_nearby_places_first(net, monkeypatch):
    mc.save_place("Work", "Dubai Mall")

    def fake_get(url, timeout=8.0, ttl=3600.0):
        return {"features": [
            {"geometry": {"coordinates": [-98.49, 29.42]}, "properties": {"name": "Kingdom Center", "city": "San Antonio"}},
            {"geometry": {"coordinates": [55.28, 25.20]}, "properties": {"name": "Kingdom Centre", "city": "Dubai", "osm_value": "mall"}}]}
    monkeypatch.setattr(mc, "_get", fake_get)
    hits = mc.suggest("wor", near=HERE)
    assert hits[0]["saved"] and hits[0]["name"] == "Work"
    hits = mc.suggest("kingdom", near=HERE)
    assert [h["name"] for h in hits] == ["Kingdom Centre", "Kingdom Center"]          # the one in town first


def test_a_drivable_trip_never_silently_becomes_a_flight(net, monkeypatch):
    real = mc._osrm
    monkeypatch.setattr(mc, "_osrm", lambda a, b, p: (_ for _ in ()).throw(ValueError("down")) if p == "car" else real(a, b, p))
    r = mc.route("Dubai Mall", "car", origin=HERE, all_modes=True)
    assert r["mode"] == "bike"                                       # next ground mode, not the plane


def test_last_fix_is_remembered(tmp_path, monkeypatch):
    from core import geo
    monkeypatch.setattr(geo, "LAST_FIX", tmp_path / "fix.json")
    monkeypatch.setattr(mc, "_fix", None)
    monkeypatch.setattr(mc, "PLACES_FILE", tmp_path / "p.json")
    geo.save_last_fix(24.69, 46.72, 12.0)
    loc = mc.location()
    assert (loc["lat"], loc["lon"], loc["source"]) == (24.69, 46.72, "last")


def test_ask_jarvis_only_recommends_places_it_actually_found(net):
    asked = []

    def model(prompt):
        asked.append(prompt)
        if len(asked) == 1:
            return {"searches": ["coffee"], "radius_km": 4, "intent": "quiet"}
        return {"answer": "Cafe B is your best bet.", "picks": [{"i": 0, "why": "closest and calm"}, {"i": 99, "why": "made up"}]}
    r = mc.ask_places("a quiet cafe to study", near=HERE, call=model)
    assert r["ask"] and r["answer"] == "Cafe B is your best bet."
    assert [x["name"] for x in r["results"]] == ["Cafe B"] and r["results"][0]["why"] == "closest and calm"   # index 99 ignored
    assert "Cafe B" in asked[1]                                       # the model chooses from the real list


def test_ask_jarvis_falls_back_to_nearest_matches_when_the_model_fails(net):
    def broken(prompt):
        raise RuntimeError("offline")
    r = mc.ask_places("coffee", near=HERE, call=broken)
    assert r["results"] and r["results"][0]["name"] == "Cafe B" and r["answer"]
    assert "error" in mc.ask_places("   ", near=HERE, call=broken)


def test_recommend_shows_picks_on_the_map(net, monkeypatch):
    from actions import maps as tool
    import hub_globe
    shown = []
    monkeypatch.setattr(hub_globe, "request", lambda cmd, **kw: shown.append(kw["data"]))
    monkeypatch.setattr(mc, "ask_places", lambda q, near=None: {"query": q, "center": HERE, "answer": "Try these.", "ask": True,
                                                                "results": [dict(MALL, km=1.2, kind="mall", why="lots of choice")]})
    out = tool.maps({"action": "recommend", "query": "family dinner"}, None)
    assert out.startswith("Try these.") and "The Dubai Mall" in out and "lots of choice" in out
    assert shown[0]["kind"] == "nearby" and shown[0]["nearby"]["ask"]
