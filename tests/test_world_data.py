"""Live world data: parsing, spoken answers and failure handling -- no network."""
import pytest

from actions import world_data as wd

_STATES = {"time": 1790366910, "states": [
    # icao, callsign, country, t_pos, t_last, lon, lat, baro_alt, ground, speed, heading, vrate, _, geo_alt
    ["abc123", "SVA1020 ", "Saudi Arabia", 1790366908, 1790366908, 46.80, 24.80, 10000, False, 230.0, 90.0, 0.0, None, 10100],
    ["def456", "UAE1   ", "UAE", 1790366908, 1790366908, 47.90, 25.90, None, True, 0.0, 0.0, 0.0, None, None],
    ["nopos", "X", "Nowhere", 0, 0, None, None, None, False, 0, 0, 0, None, None],
]}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    wd._cache.clear()
    wd._last_error.clear()
    monkeypatch.setattr(wd, "home", lambda: {"lat": 24.7, "lon": 46.7, "city": "Riyadh", "country": "SA"})
    calls = []

    def fake_get(url, params=None, timeout=12.0):
        calls.append(url)
        if "opensky" in url:
            return _STATES
        if "adsbdb" in url:
            return {"response": {"flightroute": {"airline": {"name": "Saudia"},
                    "origin": {"municipality": "Jeddah", "iata_code": "JED", "latitude": 21.7, "longitude": 39.2},
                    "destination": {"municipality": "Riyadh", "iata_code": "RUH", "latitude": 24.96, "longitude": 46.7}}}}
        if "earthquake" in url:
            return {"features": [
                {"properties": {"mag": 5.1, "place": "near Crete", "time": 1790366000000}, "geometry": {"coordinates": [25.0, 35.0, 10]}},
                {"properties": {"mag": 3.0, "place": "small one", "time": 1790366000000}, "geometry": {"coordinates": [40.0, 30.0, 5]}}]}
        raise AssertionError(url)
    monkeypatch.setattr(wd, "_get", fake_get)
    return calls


def test_flights_parse_skip_unpositioned_and_sort_nearest_first():
    fl = wd.flights(24.7, 46.7)
    assert [f["icao"] for f in fl] == ["abc123", "def456"]
    assert fl[0]["callsign"] == "SVA1020" and fl[0]["alt"] == 10100 and fl[0]["dist"] < fl[1]["dist"]


def test_flights_are_cached(offline):
    wd.flights(24.7, 46.7)
    wd.flights(24.7, 46.7)
    assert sum("opensky" in u for u in offline) == 1


def test_overhead_names_the_route_and_ignores_grounded_aircraft():
    out = wd.overhead(200)
    assert "SVA1020, Jeddah to Riyadh" in out and "UAE1" not in out
    assert "feet" in out and "knots" in out


def test_track_finds_the_flight_and_its_leg():
    out = wd.track("sva1020")
    assert "Saudia from Jeddah to Riyadh" in out and "km" in out


def test_flight_network_failure_is_explained(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("rate limited -- try again in a few minutes")
    monkeypatch.setattr(wd, "_get", boom)
    assert "rate limited" in wd.overhead()


def test_quake_report_filters_by_magnitude():
    out = wd.quake_report("day", 4.0)
    assert out.startswith("1 earthquakes of 4+") and "near Crete" in out and "small one" not in out


def test_geometry_helpers():
    assert round(wd.km_between(0, 0, 0, 1)) == 111
    assert wd.compass(wd.bearing(0, 0, 1, 0)) == "north"
    assert wd.compass(95) == "east"
