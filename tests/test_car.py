"""The CarPlay app's side of the Mac: every car endpoint needs a paired token,
Siri's "Ask JARVIS" gets the spoken answer back as text, routes are slimmed for
the car, and the last route JARVIS planned is offered to the car's map.
No network: routing and place search are canned."""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from dashboard import car
from dashboard import phone as ph


@pytest.fixture
def server(tmp_path, monkeypatch):
    from dashboard import server as srv
    monkeypatch.setattr(srv, "make_icons", lambda: None)
    monkeypatch.setattr(srv, "_tailscale_ip", lambda: "")
    s = srv.DashboardServer()
    s.devices = ph.DeviceRegistry(tmp_path / "devices.json")
    from fastapi.testclient import TestClient
    tok = s.issue_token("K" * 8)
    return s, TestClient(s.app), {"authorization": f"Bearer {tok}"}


def test_every_car_endpoint_needs_a_token(server):
    _s, c, _h = server
    for method, path in (("get", "/api/car/state"), ("post", "/api/car/ask"), ("post", "/api/car/route"),
                         ("get", "/api/car/route/last"), ("get", "/api/car/places?q=cafe")):
        r = getattr(c, method)(path, headers={"authorization": "Bearer nope"})
        assert r.status_code == 401, path


def test_state_follows_the_broadcasts_and_takes_the_cars_position(server, monkeypatch):
    s, c, h = server
    from actions import maps_core as mc
    fixes = []
    monkeypatch.setattr(mc, "set_fix", lambda lat, lon, acc=0.0: fixes.append((lat, lon)))
    monkeypatch.setitem(mc.LAST, "route", (123.0, {"line": [], "steps": []}))
    s.car.observe({"type": "status", "state": "listening"})
    s.car.observe({"type": "log", "speaker": "user", "text": "how far is the beach"})
    s.car.observe({"type": "log", "speaker": "jarvis", "text": "Twenty minutes."})
    d = c.get("/api/car/state?lat=24.7&lon=46.7", headers=h).json()
    assert d["state"] == "listening" and d["said"][-1] == {"who": "jarvis", "text": "Twenty minutes."}
    assert d["route_id"] == 123.0 and d["skin"] == "mark1" and fixes == [(24.7, 46.7)]
    c.get("/api/car/state?lat=999&lon=0", headers=h)                    # nonsense positions are ignored
    assert fixes == [(24.7, 46.7)]


def test_ask_returns_what_jarvis_says_back(server):
    s, c, h = server
    s.car.answer = lambda: car.CarLink.answer(s.car, timeout=3, settle=0.25)

    def wake():                                         # JARVIS "answers" in two parts, then goes quiet
        loop = asyncio.get_running_loop()
        for i, text in enumerate(("One moment.", "It's 24 degrees and clear.")):
            loop.call_later(0.05 + i * 0.1, lambda t=text: asyncio.ensure_future(
                s.broadcast({"type": "log", "speaker": "jarvis", "text": t})))
    s.set_wake_callback(wake)
    t0 = time.monotonic()
    d = c.post("/api/car/ask", json={"text": "what's the weather"}, headers=h).json()
    assert d == {"ok": True, "reply": "One moment. It's 24 degrees and clear."}
    assert time.monotonic() - t0 < 2
    sent = s._command_queue.get_nowait()
    assert sent.startswith(car.DRIVING) and sent.endswith("what's the weather")
    assert c.post("/api/car/ask", json={"text": " "}, headers=h).status_code == 400


def test_ask_says_so_when_jarvis_is_silent():
    async def go():
        link = car.CarLink()
        return await link.answer(timeout=0.1, settle=0.1), link._ears
    reply, ears = asyncio.run(go())
    assert reply is None and ears == []


def test_route_is_slimmed_and_never_apple_maps(server, monkeypatch):
    _s, c, h = server
    from actions import maps_core as mc
    seen = {}

    def fake_route(dest, mode="car", origin=None, all_modes=False):
        seen.update(dest=dest, origin=origin)
        return {"to": {"name": "Beach"}, "mode": "car", "distance_m": 9000, "duration_s": 900, "eta": {},
                "line": [[24 + i / 1e4, 46.0] for i in range(2000)],
                "steps": [{"text": f"step {i}", "m": 10, "s": 1, "at": [24, 46]} for i in range(90)]}
    monkeypatch.setattr(mc, "route", fake_route)
    d = c.post("/api/car/route", json={"to": "Beach", "lat": 24.7, "lon": 46.7}, headers=h).json()
    r = d["route"]
    assert d["ok"] and len(r["line"]) == 500 and r["line"][-1] == [24 + 1999 / 1e4, 46.0] and len(r["steps"]) == 60
    assert seen["dest"] == "Beach" and seen["origin"]["lat"] == 24.7 and "apple" not in str(d).lower()
    c.post("/api/car/route", json={"to": "Pier 7", "to_lat": 25.0, "to_lon": 55.0}, headers=h)
    assert seen["dest"]["name"] == "Pier 7" and seen["dest"]["lat"] == 25.0 and seen["origin"] is None


def test_last_route_and_places(server, monkeypatch):
    _s, c, h = server
    from actions import maps_core as mc
    monkeypatch.setattr(mc, "LAST", {})
    assert c.get("/api/car/route/last", headers=h).json() == {"ok": False}
    mc.LAST["route"] = (5.0, {"to": {"name": "Gym"}, "line": [[1, 2]], "steps": []})
    assert c.get("/api/car/route/last", headers=h).json()["route"]["to"] == {"name": "Gym"}
    monkeypatch.setattr(mc, "suggest", lambda q, near=None, limit=7: [{"name": "Cafe", "lat": 1, "lon": 2, "km": 3}])
    assert c.get("/api/car/places?q=caf", headers=h).json()["places"][0]["name"] == "Cafe"


def test_mission_reads_the_agent_team(monkeypatch):
    import types
    at = types.SimpleNamespace(M={"title": "Trip plan", "phase": "working", "agents": [
        {"name": "Atlas", "role": "researcher", "status": "working", "step": "searching", "out": ["x"]}]})
    monkeypatch.setitem(sys.modules, "plugins.agent_team", at)
    m = car.mission()
    assert m["title"] == "Trip plan" and m["agents"] == [{"name": "Atlas", "role": "researcher", "status": "working",
                                                           "step": "searching"}]


def test_the_car_page_only_loads_files_the_app_build_copies():
    import re
    ios = Path(__file__).resolve().parent.parent / "ios" / "JarvisDrive"
    html = (ios / "JarvisDrive" / "car" / "car.html").read_text()
    wanted = {Path(x).name for x in re.findall(r'(?:src|href)="vendor/([^"]+)"', html)}
    wanted |= {Path(x).name for x in re.findall(r'url\(vendor/([^)]+)\)', html)}
    script = (ios / "project.yml").read_text()
    copied = {Path(x).name for x in re.findall(r'"\$SRC/([^"]+)"', script)}
    assert wanted and wanted <= copied, wanted - copied
    for rel in re.findall(r'"\$SRC/([^"]+)"', script):            # and every copied file exists in JARVIS
        assert (ios.parent.parent / rel).exists(), rel
