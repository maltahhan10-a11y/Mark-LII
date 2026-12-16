"""The start-up screen: it says what is true, and it never holds JARVIS up."""
import json
import sys
import threading
import time

import pytest

from core import background, boot, camera_access, net


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(boot, "_proc", None)
    monkeypatch.setattr(boot, "_state", {})
    monkeypatch.setattr(boot, "_landed", [])
    monkeypatch.setattr(boot, "_finished", threading.Event())
    done = threading.Event(); done.set()
    monkeypatch.setattr(boot, "_done", done)
    monkeypatch.delenv("JARVIS_NO_BOOT", raising=False)
    return boot


def test_headline_claims_only_what_happened():
    up = dict.fromkeys(boot.STEPS, "ok")
    assert boot.headline(up) == "All systems online"
    assert boot.headline({**up, "tracking": "off"}) == "All systems online"      # switched off is not a fault
    assert boot.headline({**up, "plugins": "fail"}) == "JARVIS online"
    assert boot.headline({**up, "voice": "fail"}) == "Voice offline"
    late = dict(up); del late["tracking"]
    assert boot.headline(late) == "JARVIS online"
    del late["voice"]
    assert boot.headline(late) == "Voice still connecting"


def test_switches_are_respected():
    cfg = {"gemini_api_key": "k"}
    assert boot.wanted(cfg) and boot.wanted(cfg, {"startup": True})
    assert not boot.wanted({})                                                  # first run: setup comes first
    assert not boot.wanted(cfg, {"startup": False})
    assert not boot.wanted({**cfg, "plugins_enabled": {"boot_cinematic": False}})


def test_everything_is_harmless_without_a_screen(fresh):
    ran = []
    fresh.step("plugins", "ok", "3 loaded")
    fresh.on_landed(lambda: ran.append(1))
    assert ran == [1] and fresh.wait_done(0) and not fresh.launched()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS start-up screen")
def test_steps_reach_the_helper_and_the_finale_lands_once(fresh, tmp_path, monkeypatch):
    monkeypatch.setattr(fresh, "wanted", lambda *_a: True)
    out, helper = tmp_path / "got.txt", tmp_path / "helper.py"
    helper.write_text("import sys, json\n"
                      "f = open(sys.argv[1], 'w')\n"
                      "for line in sys.stdin:\n"
                      "    f.write(line); f.flush()\n"
                      "    if 'finale' in json.loads(line):\n"
                      "        print('landed', flush=True); break\n")
    assert fresh.launch([sys.executable, str(helper), str(out)]) and fresh.running()
    landed = []
    fresh.on_landed(lambda: landed.append(1))
    for s in boot.STEPS:
        fresh.step(s, "ok")
    fresh.step("voice", "fail")                                                 # too late to change the story
    assert fresh.wait_done(10)
    got = [json.loads(x) for x in out.read_text().splitlines()]
    assert [g.get("step") for g in got[:5]] == list(boot.STEPS)
    assert got[5] == {"finale": "All systems online"} and landed == [1]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS start-up screen")
def test_a_helper_that_dies_releases_everyone(fresh, monkeypatch):
    monkeypatch.setattr(fresh, "wanted", lambda *_a: True)
    assert fresh.launch([sys.executable, "-c", "raise SystemExit(1)"])
    landed = []
    fresh.on_landed(lambda: landed.append(1))
    assert fresh.wait_done(10)
    time.sleep(0.1)
    assert landed == [1]
    fresh.step("plugins")                                                       # a closed pipe is not an error


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS start-up screen")
def test_words_stay_on_screen_wherever_the_orb_is():
    from core.boot_screen import layout
    for w, h in ((1470, 956), (2560, 1440), (1280, 800)):
        for pos in (None, [0, 0], [w, h], [w - 190, 400], [-500, 9000], ["x", 1]):
            at = layout(w, h, pos, 1.1)
            x, y = at["list"]
            assert 0 <= x <= w - 330 and 0 <= y <= h - 190, (w, h, pos, at)
            assert 0 < at["title_y"] <= h - 60 and 0 <= at["c"][0] <= w and 0 <= at["c"][1] <= h


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS start-up screen")
def test_a_finished_frame_renders(tmp_path):
    import subprocess
    png = tmp_path / "still.png"
    r = subprocess.run([sys.executable, str(boot.SCREEN), '{"accent": "#ffb454"}', "--still", str(png)],
                       capture_output=True, timeout=60)
    assert r.returncode == 0 and png.stat().st_size > 20_000, r.stderr.decode()[-400:]


def test_quiet_work_waits_for_memory(fresh, monkeypatch):
    room, ran, said = [1.0, 1.0, 1.0, 9.0], threading.Event(), []
    monkeypatch.setattr(background, "free_gb", lambda: room.pop(0) if len(room) > 1 else room[0])
    background.when_quiet(ran.set, name="t", need_gb=4.0, retry_s=0.01, log=said.append)
    assert ran.wait(3) and len(said) == 1


def test_ipv4_goes_first_only_when_ipv6_is_dead(monkeypatch):
    import socket
    rows = [(socket.AF_INET6, 1, 6, "", ("::1", 1)), (socket.AF_INET, 1, 6, "", ("1.2.3.4", 1))]
    fake = lambda *a, **k: list(rows)                                           # noqa: E731
    monkeypatch.setattr(net, "STATE", {"ipv6_ok": None, "patched": False, "at": 0.0})
    monkeypatch.setattr(net, "_DONE", threading.Event())
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    ok = [True, False]
    monkeypatch.setattr(net, "ipv6_works", lambda *_a: ok.pop(0))
    assert net.ensure()["patched"] is False and socket.getaddrinfo is fake
    net.ensure()                                                                # still fresh: no second probe
    assert ok == [False]
    net.ensure(max_age=0)                                                       # a new network, with dead IPv6
    assert socket.getaddrinfo("h", 1)[0][0] == socket.AF_INET and len(socket.getaddrinfo("h", 1)) == 2


def test_camera_status_never_raises():
    assert camera_access.status() in ("undecided", "restricted", "denied", "authorized", "unknown")


def test_typed_command_with_no_session_is_answered_not_swallowed(monkeypatch):
    import main
    said = []
    j = main.JarvisLive.__new__(main.JarvisLive)
    j._loop, j.session, j._guard = object(), None, main.TurnGuard()
    j.ui = type("U", (), {"write_log": lambda self, m: said.append(m)})()
    monkeypatch.setattr(j, "_try_local", lambda text: False)
    j._on_text_command("what's the weather")
    assert said and "Not connected" in said[0]
    said.clear()
    monkeypatch.setattr(j, "_try_local", lambda text: True)                     # the local model took it
    j._on_text_command("volume up")
    assert not said


def test_the_start_up_rings_are_drawn_where_the_orb_will_be():
    """The start-up screen and the hub place the orb with one function (core/look), and the orb is
    sized before it is placed, so a saved spot is where it lands rather than drifting each launch."""
    from core import look
    area = (0, 25, 1470, 860)
    for pos, s in ((None, 1.0), (None, 1.11), ([400, 300], 1.11), ([-50, 9000], 2.0), ([1400, 10], .7)):
        x, y = look.orb_origin(pos, look.scale(s), area)
        cx, cy, r = look.orb_centre(pos, s, area)
        assert (cx, cy) == (x + 84 * look.scale(s), y + 84 * look.scale(s)) and r == 68 * look.scale(s)
        w, h = 168 * look.scale(s), 214 * look.scale(s)
        assert area[0] <= x <= area[2] - w + 1 and area[1] <= y <= area[1] + area[3] - h + 1
    assert look.orb_origin([400, 300], 1.11, area) == (400, 300)                   # a saved spot is kept as it is
    assert look.accent({}) == "#6cb2eb" and look.accent({"ui_color": "#00d4ff"}) == "#6cb2eb"
    assert look.accent({"ui_color": "#00d4ff", "ui_theme": "classic"}) == "#00d4ff" and look.accent({"ui_color": "#e4717a"}) == "#e4717a"


def test_the_orb_lands_where_it_was_saved_at_any_size(monkeypatch):
    import ui
    from core import boot
    from overlay import FloatingOrb
    said = []
    monkeypatch.setattr(boot, "orb_at", lambda *a: said.append(a))
    monkeypatch.setattr(FloatingOrb, "_init_3d", lambda self: setattr(self, "_orb3d", None))
    for s in (1.0, 1.11, 1.6):
        monkeypatch.setattr(ui, "_read_full_config", lambda s=s: {"orb_pos": [300, 200], "orb_scale": s})
        orb = FloatingOrb()
        win = type("W", (), {"orb": orb})()
        moved = []
        orb.position_changed.connect(lambda x, y: moved.append((x, y)))
        ui.MainWindow._restore_orb_position(win)
        assert (orb.x(), orb.y()) == (300, 200) and not moved, "placing it is not the user moving it"
        assert said[-1][:2] == (300 + 84 * orb.scale(), 200 + 84 * orb.scale())
        orb.deleteLater()
