"""The Windows ears, voice, brain, OCR, Escape key and awake switch, without Windows and without a model."""
import time
from types import SimpleNamespace as NS

import numpy as np
import pytest

from core import escape_stop, ocr
from core.win import awake, parts


def test_a_long_sentence_starts_with_its_first_clause():
    a = "The weather in Doha is clear today, and it will stay that way until the evening."
    assert parts.clauses(a) == ["The weather in Doha is clear today,", "and it will stay that way until the evening."]
    assert parts.clauses("Yes, done.") == ["Yes, done."]


def test_the_schema_keeps_a_field_called_title_and_loses_apples_keys():
    s = {"type": "object", "title": "note_new", "properties": {"body": {"type": "string"}, "title": {"type": "string"}, "skill": {"enum": ["note_new"]}},
         "order": ["skill", "title"], "required": ["skill"]}
    got = parts._plain({"anyOf": [s]})["anyOf"][0]
    assert list(got["properties"]) == ["skill", "title", "body"] and "order" not in got and "title" not in got


def test_the_strong_card_is_picked():
    listed = "Available devices:\n  Vulkan0: Intel(R) UHD Graphics 770 (32570 MiB, 31000 MiB free)\n  Vulkan1: NVIDIA GeForce RTX 3060 (12053 MiB, 11200 MiB free)\n"
    assert parts.Brain.pick_card(listed) == ["-dev", "Vulkan1"]
    assert parts.Brain.pick_card("  (none)") == []


def test_a_download_that_is_not_the_file_is_thrown_away(tmp_path):
    import functools
    import http.server
    import threading
    (tmp_path / "srv").mkdir()
    (tmp_path / "srv" / "x.bin").write_bytes(b"not it" * 100)
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path / "srv"))
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{s.server_address[1]}/x.bin"
    with pytest.raises(OSError):
        parts._download(url, "0" * 64, tmp_path / "x.bin", lambda a, t: None)
    assert not (tmp_path / "x.bin").exists() and not list(tmp_path.glob("*.partial"))
    parts._download(url, "", tmp_path / "x.bin", lambda a, t: None)
    assert (tmp_path / "x.bin").stat().st_size == 600
    s.shutdown()


def test_the_voice_stops_when_nobody_listens_any_more():
    made = []

    class Tts:
        def generate(self, text, sid, speed, callback):
            for _ in range(50):
                made.append(1)
                if callback(np.zeros(240, np.float32), 0) == 0:
                    return
                time.sleep(.005)
    v = parts.Voice("voice")
    v._it = Tts()
    s = v.stream("say", text="Hello there.", voice="bm_george")
    head, pcm = next(s)
    assert len(pcm) == 480
    s.close()
    time.sleep(.1)
    assert len(made) < 20


def test_escape_twice_stops_but_our_own_escape_does_not(monkeypatch):
    from core.win import input as winput
    down, hits = [False], []
    stop = escape_stop._watch_windows(lambda: hits.append(1), .6, look=lambda: down[0], every=.002)

    def press(ours=False):
        if ours:
            winput.pressed_at[0x1B] = time.monotonic()
        down[0] = True
        time.sleep(.02)
        down[0] = False
        time.sleep(.02)
    try:
        press(ours=True); press(ours=True)
        assert not hits
        time.sleep(.2)
        press(); press()
        assert hits == [1]
    finally:
        stop()
        winput.pressed_at.clear()


def test_windows_text_lines_become_ours():
    def word(x, y, w, h):
        return NS(bounding_rect=NS(x=x, y=y, width=w, height=h))
    r = NS(lines=[NS(text="second row", words=[word(10, 60, 40, 10)]), NS(text="first row", words=[word(10, 10, 20, 10), word(40, 10, 30, 12)])])
    lines = ocr.reading_order(ocr._windows_lines(r, 100, 100))
    assert [l.text for l in lines] == ["first row", "second row"] and lines[0].w == pytest.approx(.6)


def test_the_lid_setting_is_put_back(tmp_path, monkeypatch):
    monkeypatch.setattr(awake, "_NOTE", tmp_path / "lid.json")
    monkeypatch.setattr(awake, "FOLDER", tmp_path)
    monkeypatch.setattr(awake, "laptop", lambda: True)
    ran = []

    def run(*cmd):
        ran.append(cmd)
        return 0, "GUID...\n  Index: 0x00000001\n  Index: 0x00000002\n" if "/query" in cmd else ""
    a = awake.Awake(run=run)
    assert a._switch(True) and a.on and (tmp_path / "lid.json").exists()
    a._switch(False)
    assert not a.on and not (tmp_path / "lid.json").exists()
    assert [c[-1] for c in ran if c[1].startswith("/set") and "index" in c[1]] == ["0", "0", "1", "2"]


def test_a_long_answer_starts_at_its_first_comma(monkeypatch):
    from core import native
    from core.commands import answer
    full = "Tomorrow is clear and warm, with a high of 31 degrees in the city. Your first meeting is at nine."

    class Part:
        def stream(self, *a, **k):
            for i in range(0, len(full) + 4, 4):
                yield {"text": full[:i + 4]}, b""
    monkeypatch.setattr(native, "part", lambda job: Part())
    assert list(answer.stream("x")) == ["Tomorrow is clear and warm,", "with a high of 31 degrees in the city.", "Your first meeting is at nine."]


def test_the_model_is_not_let_go_while_it_answers_or_while_memory_is_only_a_little_tight(monkeypatch):
    import sys
    from core import memory_watch as mw, native
    done = []

    class P:
        running, busy = True, True
        def trim(self): done.append("trim")
        def stop(self): done.append("stop")
    p = P()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(native._parts, "brain", p)
    monkeypatch.setattr(mw.WATCH, "level", 4)
    assert not mw.free_brain() and done == []
    p.busy = False
    monkeypatch.setattr(mw.WATCH, "level", 2)
    assert not mw.free_brain() and done == ["trim"]
    monkeypatch.setattr(mw.WATCH, "level", 4)
    assert mw.free_brain() and done == ["trim", "stop"]


def test_two_threads_never_open_the_camera_at_once(monkeypatch):
    import threading
    from core import camera
    inside, most = [], []

    def slow(*_a):
        inside.append(1); most.append(len(inside)); time.sleep(.02); inside.pop()
    monkeypatch.setattr(camera, "_open", slow)
    ts = [threading.Thread(target=camera.open_camera) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert max(most) == 1


def _own(monkeypatch, lengths):
    """The designed voice with a model that makes sentences of the given lengths, in seconds."""
    import numpy as np
    from types import SimpleNamespace as NS
    said = []

    class Fake:
        def generate(self, text, how):
            said.append((text, how))
            return NS(samples=np.zeros(int(lengths.pop(0) * parts.RATE), np.float32) + .1)
    v = parts.Voice("voice")
    monkeypatch.setattr(parts, "ready", lambda _j: True)
    monkeypatch.setattr(parts.Voice, "_open_own", lambda self: Fake())
    monkeypatch.setattr(parts.Voice, "_as", staticmethod(lambda who, text="", go=0: (who, go)))
    return v, said


def test_the_designed_voice_says_it_again_when_the_model_runs_on(monkeypatch):
    v, said = _own(monkeypatch, [40.0, 1.5, 1.0])
    out = b"".join(b for _h, b in v.stream("say", text="I have finished the scan. Nothing looks unusual.", voice="edith"))
    assert [t for t, _h in said] == ["I have finished the scan.", "I have finished the scan.", "Nothing looks unusual."]
    assert [h for _t, h in said] == [("edith", 0), ("edith", 1), ("edith", 0)]
    assert len(out) == int(2.5 * parts.RATE) * 2                       # the forty seconds were never played


def test_sentences_and_signs_for_the_designed_voice():
    assert parts.sentences("Good night, sir. Dr. Smith called at 9. No. I will wake you.") == \
        ["Good night, sir.", "Dr. Smith called at 9. No.", "I will wake you."]
    assert parts.in_words("It is 71 °C with 8.4 GB in use, 18° outside.") == "It is 71 degrees Celsius with 8.4 gigabytes in use, 18 degrees outside."
    assert parts.clauses("The house is locked for the night, sir. Your first meeting is at nine.") == \
        ["The house is locked for the night, sir. Your first meeting is at nine."]


def test_the_designed_voice_is_used_only_when_it_is_here(monkeypatch):
    from core import voices
    monkeypatch.setattr(voices.sys, "platform", "win32")
    monkeypatch.setattr(voices, "_now", voices.EDITH)
    monkeypatch.setattr(parts, "have", lambda n: False)
    assert voices.local() == (voices.EDITH.kokoro, voices.EDITH.rate)
    monkeypatch.setattr(parts, "have", lambda n: n == "own")
    assert voices.local() == ("edith", 1.0)
    monkeypatch.setattr(voices.sys, "platform", "darwin")
    assert voices.local()[0] == voices.EDITH.kokoro


def test_every_voice_brings_its_reference_and_its_short_replies():
    from core import voices
    from core.voice import phrases
    for p in voices.ALL.values():
        assert 8 * 48_000 < (voices.SAMPLES / f"{p.id}-ref.pcm").stat().st_size < 25 * 48_000
        for t in phrases.COMMON:
            assert len(phrases.kept(t, p.id, 1.0) or b"") > 10_000, (p.id, t)
    assert phrases.kept("On it.", "jarvis") != phrases.kept("On it.", "ultron")
