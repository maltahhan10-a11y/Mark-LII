"""The phone app: who can get in, and what JARVIS can send to it.

The pairing flow runs against the real FastAPI app in memory (TestClient):
a key alone never grants access, the Mac must approve, tokens expire,
devices persist as hashes and can be revoked, wrong keys get rate-limited.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from actions import phone_link as pl
from dashboard import phone as ph


# ── what JARVIS sends to the phone ─────────────────────────────────────────
def test_directions_and_map_links():
    a = pl.build({"action": "directions", "destination": "Dubai Mall", "mode": "walking"})
    assert a["kind"] == "maps" and a["url"].startswith("https://maps.apple.com/?")
    assert "daddr=Dubai+Mall" in a["url"] and "dirflg=w" in a["url"] and "Walk" in a["label"]
    assert "q=coffee+near+me" in pl.build({"action": "map", "query": "coffee near me"})["url"]
    assert "error" in pl.build({"action": "directions"})


def test_call_text_shortcut_open_note(monkeypatch):
    monkeypatch.setattr(pl, "_number_for", lambda who: ("Mom", "+971500000000") if who else None)
    assert pl.build({"action": "call", "who": "mom"})["url"] == "tel:+971500000000"
    t = pl.build({"action": "text", "who": "mom", "message": "On my way!"})
    assert t["url"] == "sms:+971500000000&body=On%20my%20way%21"
    s = pl.build({"action": "shortcut", "name": "Good Morning", "input": "7:30"})
    assert s["url"].startswith("shortcuts://run-shortcut?name=Good%20Morning")
    assert "error" in pl.build({"action": "open", "url": "javascript:alert(1)"})      # https only
    assert pl.build({"action": "note", "text": "Gate 4B"})["kind"] == "note"


def test_numbers_pass_straight_through():
    assert pl._number_for("+1 (415) 555-0100") == ("+1 (415) 555-0100", "+14155550100")


def test_describe_tells_the_model_when_no_phone_is_open():
    a = pl.build({"action": "map", "query": "pizza"})
    assert "No phone is connected" in pl.describe(a, 0)
    assert "one tap" in pl.describe(a, 1)


# ── storage and limits ─────────────────────────────────────────────────────
def test_devices_are_hashed_persisted_and_revocable(tmp_path):
    f = tmp_path / "devices.json"
    reg = ph.DeviceRegistry(f)
    tok, did = reg.add("ABC123", "iPhone", "Mozilla/5.0 (iPhone)")
    assert tok not in f.read_text()                       # only the hash is on disk
    reg2 = ph.DeviceRegistry(f)                           # survives a restart
    assert reg2.lookup(tok)["id"] == did and reg2.lookup("nope") is None
    assert "key" not in reg2.list()[0]                    # the listing never leaks the session key
    assert reg2.revoke(did) == 1 and reg2.lookup(tok) is None


def test_rate_limiter():
    rl = ph.RateLimiter(limit=3, window=60)
    for _ in range(3):
        assert not rl.blocked("1.2.3.4"); rl.fail("1.2.3.4")
    assert rl.blocked("1.2.3.4") and not rl.blocked("5.6.7.8")


# ── the server flow ────────────────────────────────────────────────────────
@pytest.fixture
def server(tmp_path, monkeypatch):
    from dashboard import server as srv
    monkeypatch.setattr(srv, "make_icons", lambda: None)
    monkeypatch.setattr(srv, "_tailscale_ip", lambda: "")
    s = srv.DashboardServer()
    s.devices = ph.DeviceRegistry(tmp_path / "devices.json")
    from fastapi.testclient import TestClient
    return s, TestClient(s.app)


def test_a_key_alone_never_lets_a_phone_in(server):
    s, c = server
    key = s.new_key()
    r = c.post("/api/pair", json={"key": key})
    assert r.status_code == 503                           # no Mac UI to approve with: refused
    key = s.new_key()
    asked = []
    s.set_approve_callback(lambda pid, name, addr: asked.append(pid))
    r = c.post("/api/pair", json={"key": key}, headers={"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)"})
    pid = r.json()["pending"]
    assert asked == [pid]
    assert c.get(f"/api/pair-status?id={pid}").json() == {"state": "pending"}
    assert c.post("/api/pair", json={"key": key}).status_code == 401      # one use only

    assert "paired" in s.approve(pid)                    # the owner said yes at the Mac
    g = c.get(f"/api/pair-status?id={pid}").json()
    assert g["state"] == "approved" and g["token"] and g["device_token"]
    assert "token" not in c.get(f"/api/pair-status?id={pid}").json()     # handed over once

    auth = {"Authorization": f"Bearer {g['token']}"}
    assert c.get("/api/glance", headers=auth).status_code == 200
    assert c.get("/api/glance").status_code == 401
    assert c.get("/api/devices", headers=auth).json()["devices"][0]["name"] == "iPhone"

    s._token_exp[g["token"]] = time.time() - 1          # tokens expire...
    assert c.get("/api/glance", headers=auth).status_code == 401
    r = c.post("/api/device-login", json={"device_token": g["device_token"]})
    assert r.status_code == 200 and r.json()["token"]   # ...and the paired phone renews silently

    did = s.devices.list()[0]["id"]
    s.devices.revoke(did)
    assert c.post("/api/device-login", json={"device_token": g["device_token"]}).status_code == 401


def test_wrong_keys_are_rate_limited(server):
    s, c = server
    for _ in range(5):
        assert c.post("/api/pair", json={"key": "ZZZZZZ"}).status_code == 401
    assert c.post("/api/pair", json={"key": s.new_key()}).status_code == 429


def test_qr_link_opens_a_pairing_and_redirects(server):
    s, c = server
    s.set_approve_callback(lambda *a: None)
    r = c.get(f"/auto-login?key={s.new_key()}", follow_redirects=False)
    assert r.status_code in (302, 307) and "/?pair=" in r.headers["location"]
    r = c.get("/auto-login?key=BAD", follow_redirects=False)
    assert "expired" in r.headers["location"]


def test_the_app_and_only_the_reactor_files_are_served(server):
    s, c = server
    assert "orb3d/reactor.js" in c.get("/").text
    assert c.get("/orb3d/reactor.js").status_code == 200
    assert c.get("/orb3d/server.py").status_code == 404
    assert c.get("/manifest.webmanifest").json()["display"] == "standalone"


def test_a_phone_action_reaches_connected_phones(server):
    s, c = server
    s.set_approve_callback(lambda *a: None)
    pid = c.post("/api/pair", json={"key": s.new_key()}).json()["pending"]
    s.approve(pid)
    tok = c.get(f"/api/pair-status?id={pid}").json()["token"]
    with c.websocket_connect(f"/ws?token={tok}") as ws:
        import asyncio
        a = pl.build({"action": "map", "query": "pizza"})
        n = asyncio.run(s.phone_action(a["kind"], a["url"], a["label"], a["text"]))
        assert n == 1
        for _ in range(20):
            m = ws.receive_json()
            if m.get("type") == "phone_action":
                break
        assert m["url"] == a["url"] and m["kind"] == "maps"
