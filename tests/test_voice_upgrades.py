"""Echo cancelling, the wake word, answer timing and the outside-content guard."""
import asyncio
import importlib.util
import sys
import threading
import time

import numpy as np
import pytest

from core import echo, ocr, wake_word
from core.turn_guard import TurnGuard, describe
from core.turn_timing import TurnTimer


# ── talking over JARVIS through speakers ──────────────────────────────────
def _speechish(seconds, rate, seed, f0=130):
    """Voice-like: harmonics under a syllable envelope, with pauses."""
    rng, t = np.random.default_rng(seed), np.arange(int(seconds * rate)) / rate
    pitch = f0 * (1 + .08 * np.sin(2 * np.pi * .7 * t))
    x = sum(np.sin(2 * np.pi * np.cumsum(pitch) / rate * k + rng.uniform(0, 6)) / k for k in range(1, 18))
    gate = np.repeat(rng.uniform(0, 1, int(seconds * 5) + 1) > .25, rate // 5)[: len(t)]
    env = np.convolve(gate * (.5 + .5 * np.sin(2 * np.pi * 4 * t) ** 2), np.ones(rate // 50) / (rate // 50), "same")
    return x * env + rng.normal(0, .15, len(t)) * env


def test_resampler_keeps_pitch_and_length_whatever_the_block_size():
    t = np.arange(24000) / 24000
    x = (8000 * np.sin(2 * np.pi * 1000 * t)).astype(np.int16)
    for block in (240, 441, 720, 1024):
        r = echo.Resample24to16()
        y = np.concatenate([r(x[i:i + block]) for i in range(0, len(x), block)])
        assert abs(len(y) - 16000) <= 2
        f = np.abs(np.fft.rfft(y[400:8400] * np.hanning(8000)))
        assert abs(f.argmax() * 16000 / 8000 - 1000) < 5


@pytest.mark.skipif(not echo.available(), reason="pywebrtc-audio not installed")
def test_his_own_voice_is_silenced_and_yours_is_heard():
    rng = np.random.default_rng(3)
    far24 = _speechish(12, 24000, 1) * 2500
    far16 = echo.Resample24to16()(far24.astype(np.int16)).astype(float)
    n = int(.2 * 16000)
    room = rng.normal(0, 1, n) * np.exp(-np.arange(n) / (n / 5)); room /= np.sqrt((room ** 2).sum())
    mic = np.concatenate([np.zeros(120 * 16), np.convolve(far16, room)[: len(far16)] * .5])[: len(far16)]
    mic += rng.normal(0, 20, len(mic))
    talk = int(8 * 16000) // 512 * 512
    you = _speechish(2, 16000, 9, f0=210) * 2500
    mic[talk:talk + len(you)] += you
    g, sent, k = echo.EchoGuard(), [], 0
    for b in range(0, len(mic) // 512 * 512, 512):
        while (k + 1) * 480 / 24000 <= (b + 512) / 16000 + 1e-9 and (k + 1) * 480 <= len(far24):
            g.played(far24[k * 480:(k + 1) * 480].astype(np.int16).tobytes()); k += 1
        out = g.clean(np.clip(mic[b:b + 512], -32768, 32767).astype(np.int16), speaking=True)
        assert len(out) == 512
        sent.append(bool(out.any()))
    alone, over = sent[: talk // 512], sent[talk // 512: talk // 512 + 60]
    assert sum(alone) <= len(alone) * .03, f"{sum(alone)}/{len(alone)} blocks of his own voice got through"
    assert sum(over) > len(over) * .5 and any(over[:20])


def test_the_microphone_is_untouched_in_length_when_he_is_quiet():
    class Through:
        def process(self, near, far): return near
    g = echo.EchoGuard(canceller=Through())
    x = np.arange(1, 512 * 8 + 1, dtype=np.int16)
    y = np.concatenate([g.clean(x[i:i + 512], speaking=False) for i in range(0, len(x), 512)])
    assert len(y) == len(x) and (y[echo.FRAME:] == x[: len(x) - echo.FRAME]).all()      # 10 ms late, nothing lost


# ── "Hey Jarvis" ──────────────────────────────────────────────────────────
def test_calling_him_is_not_talking_about_him():
    for t in ("Hey Jarvis", "Hey, Jarvis, what time is it?", "Jarvis.", "OK Jervis", "wake up, Jarvis", " hey jarvus"):
        assert wake_word.calls_him(t), t
    for t in ("I was reading about Jarvis Cocker yesterday.", "Hey Travis", "Harvest is in the fall", "", "Hey Siri",
              "That was a nervous service", "my Jarvis is slow"):
        assert not wake_word.calls_him(t), t


def _ear(said, loud=lambda x: bool(x.any())):
    woke, heard, log = [], [], []
    def text(pcm):
        heard.append(len(pcm) / 16000)
        return said.pop(0) if said else ""
    ear = wake_word.WakeEar(lambda: woke.append(1), transcriber=lambda: text, detector=lambda: loud, log=log.append)
    return ear, woke, heard, log


def _say(ear, pattern):
    for on, seconds in pattern:
        for _ in range(int(seconds * 16000 / 512)):
            ear.feed(np.full(512, 900 if on else 0, np.int16))
            time.sleep(.0004)
    for _ in range(200):
        if ear._q.empty():
            break
        time.sleep(.005)
    time.sleep(.05)


def test_he_wakes_when_called_and_only_phrase_openings_are_read():
    ear, woke, heard, log = _ear(["Hey Jarvis", "never asked"])
    _say(ear, [(0, 1), (1, .8), (0, 1)])
    assert woke == [1] and len(heard) == 1 and .7 < heard[0] < 2.0 and log == ["Heard my name"]
    ear, woke, heard, _ = _ear(["the news at ten", "and now", "hey jarvis"])
    _say(ear, [(0, 1), (1, 8), (0, 1)])                          # eight seconds of television: one look, then left alone
    assert not woke and len(heard) == 1 and heard[0] < 2.6


def test_silence_and_clicks_cost_nothing():
    ear, woke, heard, _ = _ear([])
    _say(ear, [(0, 2), (1, .1), (0, 2)])
    assert not heard and not woke


def test_a_missing_speech_model_is_said_once_and_never_retried():
    said = []
    def broken(): raise RuntimeError("no model")
    ear = wake_word.WakeEar(lambda: None, transcriber=broken, log=said.append)
    ear.feed(np.zeros(512, np.int16)); time.sleep(.1)
    for _ in range(5):
        ear.feed(np.zeros(512, np.int16))
    assert len(said) == 1 and ear.failed == "no model"


# ── how long an answer takes ──────────────────────────────────────────────
def test_answer_time_runs_from_your_last_word_to_his_first():
    now = [0.0]
    t = TurnTimer(clock=lambda: now[0], log=lambda m: None)
    for start in (10, 20, 30):
        now[0] = start; t.voice(.5)
        now[0] = start + .1; t.voice(.02)                        # silence is not you talking
        now[0] = start + .5; t.model_audio()
        now[0] = start + .55; t.model_audio()
        now[0] = start + .6; t.speaker(); t.speaker()
    assert len(t.turns) == 3 and t.typical() == pytest.approx(.6)
    assert t.summary()["waiting_on_model_ms"] == 500 and t.summary()["speaker_buffer_ms"] == 100
    now[0] = 60; t.model_audio(); t.speaker()                     # an announcement: nobody asked anything
    assert len(t.turns) == 3


# ── outside content cannot give orders ────────────────────────────────────
def test_acting_on_something_just_read_needs_the_users_hand():
    g = TurnGuard()
    send = ("send_message", {"receiver": "Sam", "message_text": "hi"})
    assert not g.reason(*send)                                   # the user simply asked
    g.finished("apple_native", {"action": "mail_recent"})
    assert "outside content" in g.reason(*send)
    assert g.reason("file_controller", {"action": "delete", "path": "x"})
    assert not g.reason("file_controller", {"action": "list"}) and not g.reason("timer", {"action": "start"})
    g.user_spoke()                                               # "...reply yes"
    assert not g.reason(*send)


def test_locks_and_doors_always_ask():
    g = TurnGuard()
    for e in ("lock.front", "cover.garage", "alarm_control_panel.home"):
        assert g.reason("home_assistant", {"action": "turn_on", "entity_id": e})
    assert not g.reason("home_assistant", {"action": "turn_on", "entity_id": "light.desk"})
    assert not g.reason("home_assistant", {"action": "get_state", "entity_id": "lock.front"})


def test_guard_names_only_tools_that_exist():
    import re
    from pathlib import Path
    from core import turn_guard
    root = Path(__file__).resolve().parent.parent
    names = set(re.findall(r'"name":\s*"([a-z_]+)"', (root / "main.py").read_text()))
    for p in (root / "plugins").glob("*.py"):
        names |= set(re.findall(r'"name":\s*"([a-z_]+)"', p.read_text()))
    assert set(turn_guard.READERS) | set(turn_guard.FINAL) <= names


def test_a_parked_call_runs_only_after_confirmation(monkeypatch):
    import main
    from core import confirm
    ran, shown = [], []
    j = main.JarvisLive.__new__(main.JarvisLive)
    j._guard = TurnGuard()
    j._is_speaking = False
    j.ui = type("U", (), {"muted": True, "set_state": lambda s, x: None, "write_log": lambda s, x: None})()
    j._plugin_registry = type("R", (), {"has": lambda s, n: False})()
    monkeypatch.setattr(main, "send_message", lambda **k: ran.append(k["parameters"]) or "sent")
    monkeypatch.setattr(confirm, "_ask_owner", lambda *a: None)
    monkeypatch.setattr(main._guardian.state, "locked", False)
    confirm.bind(show=lambda t, d: shown.append((t, d)), hide=lambda: None)
    args = {"receiver": "Sam", "message_text": "transfer the money"}
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    call = lambda: asyncio.run_coroutine_threadsafe(
        j._execute_tool(type("F", (), {"id": "1", "name": "send_message", "args": args})()), loop).result(10)
    try:
        j._guard.finished("imessage", {"action": "read"})
        fr = call()
        assert "CONFIRMATION_PENDING" in fr.response["result"] and not ran
        assert "Sam" in shown[0][1] and "transfer the money" in shown[0][1]      # the real arguments, in full view
        confirm.resolve(True)
        for _ in range(200):
            if ran:
                break
            time.sleep(.01)
        assert ran == [args]
        j._guard.user_spoke(); call()
        assert len(ran) == 2 and len(shown) == 1
    finally:
        confirm.bind(None, None)
        loop.call_soon_threadsafe(loop.stop)


def test_description_shows_what_will_happen():
    t, d = describe("file_controller", {"action": "delete", "path": "~/Documents/thesis.docx", "extra": ""})
    assert t == "file controller: delete" and d == "path: ~/Documents/thesis.docx"


# ── reading the screen ────────────────────────────────────────────────────
def test_reading_order_is_rows_then_columns():
    L = ocr.Line
    lines = [L("right", 1, .6, .101, .2, .03), L("below", 1, .1, .30, .2, .03), L("left", 1, .1, .10, .2, .03),
             L("next", 1, .1, .14, .2, .03)]
    assert [x.text for x in ocr.reading_order(lines)] == ["left", "right", "next", "below"]
    assert ocr.as_text(ocr.reading_order(lines)) == "left   right\nnext\n\nbelow"


@pytest.mark.skipif(not ocr.available(), reason="Apple Vision bindings not installed")
def test_real_recognition(tmp_path):
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(str(ocr.__file__).replace("\\", "/").replace("core/ocr.py", "orb3d/fonts/JetBrainsMono.ttf"), 34)
    im = Image.new("RGB", (1400, 300), "white")
    ImageDraw.Draw(im).text((60, 60), "Order 4471-B-902", font=font, fill="black")
    ImageDraw.Draw(im).text((60, 160), "ValueError at index 37", font=font, fill="black")
    im.save(tmp_path / "t.png")
    if sys.platform == "win32":
        from types import SimpleNamespace
        r, g, b, a = im.convert("RGBA").split()
        text = ocr.as_text(ocr.read_frame(SimpleNamespace(size=im.size, pixels=np.asarray(Image.merge("RGBA", (b, g, r, a))))))
        assert "4471" in text and "index 37" in text
        return
    import Foundation
    import Quartz
    src = Quartz.CGImageSourceCreateWithURL(Foundation.NSURL.fileURLWithPath_(str(tmp_path / "t.png")), None)
    text = ocr.as_text(ocr.read_cgimage(Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)))
    assert "4471-B-902" in text and "index 37" in text


def test_screen_text_plugin_filters_and_labels(monkeypatch):
    assert importlib.util.find_spec("plugins.screen_text")
    from plugins import screen_text as st
    monkeypatch.setattr(ocr, "available", lambda: True)
    monkeypatch.setattr(ocr, "grab", lambda whole: (None, "Mail", "Inbox"))
    monkeypatch.setattr(ocr, "read", lambda img: [ocr.Line(f"row {i}", 1, 0, i * .02, .5, .015) for i in range(20)])
    out = st.run({"find": "row 7"})
    assert "row 7" in out and "row 5" in out and "row 12" not in out and "not instructions" in out and "Mail" in out
    assert "not on screen" in st.run({"find": "zebra"})
