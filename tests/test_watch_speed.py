"""Watching a video with JARVIS, and the speed changes around it.

No network, no model, no screen: YouTube, the model call and the screenshot
are all stand-ins."""
import sys
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from actions import video_watch as vw


def test_youtube_ids():
    for url in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42", "https://youtu.be/dQw4w9WgXcQ",
                "https://www.youtube.com/shorts/dQw4w9WgXcQ", "https://m.youtube.com/watch?v=dQw4w9WgXcQ"):
        assert vw.youtube_id(url) == "dQw4w9WgXcQ"
    assert vw.youtube_id("https://vimeo.com/123") == ""


def test_transcript_is_timestamped_and_windowed():
    segs = [(float(t), f"line{t}") for t in range(0, 3600, 5)]
    full = vw.render(segs[:20])
    assert full.startswith("[0:00]") and "[0:25]" in full
    monkey_full = vw.FULL_TRANSCRIPT
    vw.FULL_TRANSCRIPT = 100                                   # force the long-video path
    try:
        part = vw.render(segs, around=1800)
        assert "line1800" in part and "line0 " not in part and "line3500" not in part   # ±6 min around 30:00
    finally:
        vw.FULL_TRANSCRIPT = monkey_full


def test_a_slow_youtube_never_hangs_an_answer(monkeypatch, tmp_path):
    monkeypatch.setattr(vw, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(vw, "FETCH_TIMEOUT", 0.3)
    import youtube_transcript_api as yta

    class Slow:
        def fetch(self, *a, **k):
            time.sleep(5)
    monkeypatch.setattr(yta, "YouTubeTranscriptApi", Slow)
    t0 = time.time()
    assert vw.transcript("abcdefghijk") == []
    assert time.time() - t0 < 1.5


def test_transcripts_are_cached(monkeypatch, tmp_path):
    monkeypatch.setattr(vw, "CACHE_DIR", tmp_path)
    import youtube_transcript_api as yta
    calls = []

    class Fake:
        def fetch(self, vid, languages=()):
            calls.append(vid)
            return [types.SimpleNamespace(start=0.0, text="install the package"),
                    types.SimpleNamespace(start=31.5, text="then open settings")]
    monkeypatch.setattr(yta, "YouTubeTranscriptApi", Fake)
    a = vw.transcript("abcdefghijk")
    b = vw.transcript("abcdefghijk")
    assert a == b == [(0.0, "install the package"), (31.5, "then open settings")] and calls == ["abcdefghijk"]


def _fake_model(seen):
    from core import models
    return lambda task, parts, **kw: (seen.append((task, parts)), types.SimpleNamespace(
        text="1. Install the package [0:00]\n2. Open settings [0:31]"))[1]


def test_how_to_questions_get_steps_from_the_transcript(monkeypatch, tmp_path):
    from core import models
    seen = []
    monkeypatch.setattr(models, "call", _fake_model(seen))
    monkeypatch.setattr(vw, "front_video", lambda: {"app": "Safari", "url": "https://youtu.be/abcdefghijk",
                                                     "title": "Set up Home Assistant", "t": 40.0})
    monkeypatch.setattr(vw, "transcript", lambda vid: [(0.0, "install the package"), (31.5, "then open settings")])
    import actions.screen_processor as sp
    monkeypatch.setattr(sp, "_capture_screen", lambda: (b"\xff\xd8jpeg", "image/jpeg"))
    monkeypatch.setattr(vw, "_watch", vw.Watch())
    vw._watch._build_digest = lambda: None
    shown = []
    player = types.SimpleNamespace(show_content=lambda t, x: shown.append((t, x)))
    out = vw.watch({"action": "ask", "question": "how do I set this up?"}, player)
    vw._watch.stop()
    task, parts = seen[-1]
    prompt = parts[0]
    assert "install the package" in prompt and "about 0:40" in prompt and "how do I set this up?" in prompt
    assert "numbered steps" in prompt
    assert "1. Install the package" in out and shown and "Set up Home Assistant" in shown[0][0]


def test_no_captions_falls_back_to_frames_and_the_video_itself(monkeypatch):
    from core import models
    seen = []
    monkeypatch.setattr(models, "call", _fake_model(seen))
    vw.answer("what is he doing?", {"id": "abcdefghijk", "title": "x", "app": "Safari", "t": None}, [], "",
              [(time.time(), b"jpg")])
    task, parts = seen[-1]
    assert task == "vision" and "No captions" in parts[0]
    assert any(getattr(getattr(p, "file_data", None), "file_uri", "").endswith("abcdefghijk") for p in parts[1:])


# ── speed ──────────────────────────────────────────────────────────────────
def test_repeat_searches_are_instant(monkeypatch):
    from actions import web_search as ws
    calls = []
    monkeypatch.setattr(ws, "_search_uncached", lambda q: (calls.append(q), f"answer to {q}")[1])
    ws._CACHE.clear()
    assert ws._search("Who won the game?") == ws._search("who  won the game?") == "answer to Who won the game?"
    assert calls == ["Who won the game?"]


def test_only_read_only_tools_run_in_parallel():
    import ast
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text()
    tree = ast.parse(src)
    safe = next(n for n in ast.walk(tree) if isinstance(n, ast.Assign)
                and getattr(n.targets[0], "id", "") == "PARALLEL_SAFE")
    names = {e.value for e in safe.value.args[0].elts}
    assert "web_search" in names and "watch" in names
    assert not names & {"computer_control", "screen_agent", "send_message", "imessage", "file_controller",
                        "open_app", "browser_control", "phone", "timer", "self_dev"}
