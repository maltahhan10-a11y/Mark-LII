"""The phone side: lock/unlock endpoints are authenticated, the voice feed
only goes to phones that asked for it, and a remote URL appears only when
there is somewhere remote to reach."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dashboard.server import DashboardServer  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def _server():
    import time
    server = DashboardServer()
    server._tokens.add("tok")
    server._token_exp["tok"] = time.time() + 3600     # access tokens expire now; this one is fresh
    return server, TestClient(server.app)


def test_lock_and_unlock_need_a_login():
    server, client = _server()
    assert client.post("/api/lock").status_code == 401
    assert client.post("/api/unlock").status_code == 401
    assert client.get("/api/guardian").status_code == 401


def test_lock_and_unlock_call_the_guardian():
    server, client = _server()
    calls = []
    server.set_guardian(lock=lambda: calls.append("lock") or "Locked.",
                        unlock=lambda: calls.append("unlock") or "Unlocked.",
                        status=lambda: "Locked. Owner not yet seen.")
    h = {"Authorization": "Bearer tok"}
    assert client.post("/api/lock", headers=h).json()["result"] == "Locked."
    assert client.post("/api/unlock", headers=h).json()["result"] == "Unlocked."
    assert client.get("/api/guardian", headers=h).json()["status"].startswith("Locked")
    assert calls == ["lock", "unlock"]


def test_without_a_guardian_the_endpoints_say_so():
    server, client = _server()
    r = client.post("/api/unlock", headers={"Authorization": "Bearer tok"})
    assert r.status_code == 503


def test_a_listening_phone_is_counted_while_connected():
    server, client = _server()
    assert server.listening_phones == 0
    with client.websocket_connect("/ws/phone-speaker?token=tok"):
        assert server.listening_phones == 1
    assert server.listening_phones == 0


def test_push_audio_reaches_every_listener_and_drops_dead_ones():
    import asyncio

    server, _ = _server()

    class _Ws:
        def __init__(self, ok=True):
            self.ok, self.got = ok, []

        async def send_bytes(self, b):
            if not self.ok:
                raise RuntimeError("gone")
            self.got.append(b)

    good, dead = _Ws(), _Ws(ok=False)
    server._speaker_clients = {good, dead}
    asyncio.run(server.push_audio(b"\x01\x02"))
    assert good.got == [b"\x01\x02"]
    assert server._speaker_clients == {good}
    # Nothing listening: nothing happens, and it is cheap.
    server._speaker_clients = set()
    asyncio.run(server.push_audio(b"\x01\x02"))


def test_the_voice_feed_needs_a_token():
    server, client = _server()
    import pytest
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/phone-speaker?token=nope"):
            pass


def test_remote_url_only_when_tailscale_is_present(monkeypatch):
    server, _ = _server()
    server._remote_ip = ""
    assert server.get_remote_url() == ""
    server._remote_ip = "100.64.0.9"
    assert server.get_remote_url().endswith("100.64.0.9:8000")
