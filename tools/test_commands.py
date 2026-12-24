"""Your 31 commands, recorded once and replayed after every change.

    python -m tools.test_commands record     read 31 lines aloud, one at a time, where you normally sit
    python -m tools.test_commands run        replay them: words heard, skill chosen, time taken
    python -m tools.test_commands run --fake the same with a made-up voice, when there are no recordings yet
    python -m tools.test_commands memory     what every JARVIS process uses, and the memory pressure
    python -m tools.test_commands wake       how the wake phrases were judged lately

`run` compares with the last run and says what got slower or worse (exit code 1).
Nothing is opened, sent or changed: the tools are replaced by one that says "Done".
Recordings stay in config/test_commands, which is not in git. Temperatures need
an administrator: run `sudo asitop` beside it.
"""
from __future__ import annotations

import json
import re
import statistics
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
from rapidfuzz.distance import Levenshtein

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "config" / "test_commands"
RATE = 16_000
# (what to say, the skill it should reach)
LINES = [
    ("Jarvis, open Notes", "open_app"), ("Close Safari, Jarvis", "close_app"), ("Jarvis, open my gym note", "note_open"),
    ("Jarvis, add milk and eggs to my groceries note", "note_add"), ("Jarvis, make a new note called ideas", "note_new"),
    ("Jarvis, play some music", "music_play"), ("Jarvis, next song", "music_next"), ("Jarvis, turn it down", "volume_down"),
    ("Jarvis, set the volume to forty", "volume_set"), ("Jarvis, dim the screen", "brightness_down"),
    ("Jarvis, set a timer for ten minutes", "timer_set"), ("Jarvis, wake me up at six thirty", "alarm_set"),
    ("Jarvis, how long is left", "timer_list"), ("Jarvis, remind me to call the dentist tomorrow at four", "remind"),
    ("Jarvis, what's on my calendar tomorrow", "calendar_list"), ("Jarvis, any new emails", "mail_unread"),
    ("Jarvis, what's the weather today", "weather"), ("Jarvis, search flights from Riyadh to Dubai next Thursday, back Sunday, two people", "flights"),
    ("Jarvis, search YouTube for relaxing rain", "search_site"), ("Jarvis, search Amazon for a USB C hub", "search_site"),
    ("Jarvis, how long does it take to drive to Dammam", "directions"), ("Jarvis, show me the traffic cameras in London", "cameras"),
    ("Jarvis, what's on my screen", "look_screen"), ("Jarvis, how's my battery", "system_status"),
    ("Jarvis, text Ahmad that I'm on my way", "text_send"), ("Jarvis, what's the capital of Australia", "question"),
    ("Jarvis, who won the football last night", "web_answer"), ("Jarvis, take a screenshot", "screenshot"),
    ("Jarvis, undo that", "undo"), ("Jarvis, lock my Mac" if sys.platform == "darwin" else "Jarvis, lock my PC", "lock_mac"),
    ("Jarvis, open Notes and Calculator, then close Mail and Maps", "several")]


def _plain(s: str) -> list[str]:
    s = s.lower().replace("’", "'")
    for a, b in (("forty", "40"), ("ten", "10"), ("six thirty", "6:30"), ("four", "4"), ("two", "2"), ("usb-c", "usb c"), ("6.30", "6:30")):
        s = re.sub(rf"\b{re.escape(a)}\b", b, s)
    return re.findall(r"[\w:']+", s)


def wrong_words(said: str, heard: str) -> float:
    a, b = _plain(said), _plain(heard)
    return Levenshtein.distance(a, b) / max(1, len(a))


def kind_of_miss(said: str, heard: str) -> str:
    """What sort of mistake: it decides what to fix."""
    a, b = _plain(said), _plain(heard)
    if a == b:
        return ""
    if not b or len(set(a) & set(b)) < len(a) * .4:
        return "whole line"
    if a[0] not in b[:2]:
        return "first word"
    return "last word" if a[-1] not in b[-2:] else "a word or name"


def record() -> None:
    import sounddevice as sd
    FOLDER.mkdir(parents=True, exist_ok=True)
    print("Sit where you normally sit. Leave the TV or music on for some of them.\nEnter starts a line, Enter again ends it. "
          "r repeats the last one, q stops.\n")
    i = 0
    while i < len(LINES):
        a = input(f"{i + 1:2}/{len(LINES)}  “{LINES[i][0]}”  [Enter] ").strip().lower()
        if a == "q":
            break
        if a == "r" and i:
            i -= 1
            continue
        parts: list[np.ndarray] = []
        with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", callback=lambda x, *_: parts.append(x[:, 0].copy())):
            input("       speak now ... [Enter] ")
        x = np.concatenate(parts) if parts else np.zeros(1, np.int16)
        top = int(np.abs(x.astype(int)).max())
        if top > 32000:
            print("       too loud: it clipped. Lower the input volume in your sound settings and say it again.")
            continue
        if top < 900:
            print("       I could hardly hear that. Again?")
            continue
        _write(FOLDER / f"{i + 1:02}.wav", x)
        i += 1
    print(f"{len(list(FOLDER.glob('[0-9]*.wav')))} of {len(LINES)} saved in {FOLDER}")


def _write(f: Path, x: np.ndarray) -> None:
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(x.tobytes())


def _read(f: Path) -> np.ndarray:
    with wave.open(str(f)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def _say(text: str, i: int, f: Path) -> None:
    """A made-up speaker reads the line: the Mac's own voices, or Jarvis's local voice elsewhere."""
    if sys.platform == "darwin":
        voice = ("Daniel", "Samantha", "Karen", "Rishi")[i % 4]
        subprocess.run(["say", "-v", voice, "-o", str(f), f"--data-format=LEI16@{RATE}", text], check=True)
        return
    from core import native
    got = b"".join(b for _head, b in native.part("voice").stream("say", text=text))
    x = np.frombuffer(got, np.int16).astype(np.float32)
    at = np.arange(0, len(x), 24000 / RATE)
    _write(f, np.interp(at, np.arange(len(x)), x).astype(np.int16))


def clips(fake: bool) -> list[tuple[str, str, np.ndarray]]:
    folder = FOLDER / "fake" if fake else FOLDER
    if fake:
        folder.mkdir(parents=True, exist_ok=True)
        for i, (text, _s) in enumerate(LINES):
            f = folder / f"{i + 1:02}.wav"
            if not f.exists():
                _say(text, i, f)
    return [(t, s, _read(folder / f"{i + 1:02}.wav")) for i, (t, s) in enumerate(LINES) if (folder / f"{i + 1:02}.wav").exists()]


def run(fake: bool) -> int:
    from core import native, net
    from core.commands import answer, context, direct, log, picker, router, words
    from core.voice import ears
    got = clips(fake)
    if not got:
        print("No recordings yet: python -m tools.test_commands record (or run --fake)")
        return 2
    net.ensure()
    log.FILE = FOLDER / "replay.jsonl"
    native.part("ears").start(200)
    native.part("ears").ask("words", words=words.vocabulary(), weight=float(next((a[9:] for a in sys.argv if a.startswith("--weight=")), 1)))
    try:                                             # as it is once JARVIS has been up a minute: loading is not what is measured
        direct.match("open notes")
        picker.backend().warm()
        answer.warm()
    except Exception as exc:
        print(f"The command model is not ready: {exc}")
    heard: list[ears.Heard] = []
    ready = threading.Event()
    e = ears.Ears(lambda h: (heard.append(h), ready.set()))
    e.start()
    time.sleep(1.5)
    rows = []
    for text, want, audio in got:
        done = {}
        r = router.Router(lambda tool, args: (done.setdefault("acted", time.monotonic()), "Done.")[1])
        context._last.clear()
        e.drop()
        time.sleep(.1)
        ready.clear()
        heard.clear()
        quiet = np.zeros(int(RATE * 1.8), np.int16)
        x = np.concatenate([quiet[:RATE // 2], audio, quiet])
        parts = []
        for i in range(0, len(x) - 512, 512):        # at the speed it was spoken
            e.feed(x[i:i + 512].tobytes())
            time.sleep(512 / RATE)
            if ready.is_set():                       # "Jarvis," on its own, then the rest
                ready.clear()
                parts += heard
                heard.clear()
                if router.strip_name(parts[-1].text):
                    break
        said = words.fix(" ".join(h.text for h in parts))
        t0 = parts[-1].ended if parts else time.monotonic()
        out = r.handle(said) if said else router.Outcome(ok=False)
        if out.asked and out.by == "ask":            # read back first, as it should be
            skill = r._waiting and want
        else:
            skill = out.skill
        first = None
        if out.say is not None and not isinstance(out.say, str):
            try:
                for _s in out.say:
                    first = first or time.monotonic()
            except native.Unavailable as exc:
                print(f"       {exc}")
        end = done.get("acted") or first or time.monotonic()
        rows.append({"said": text, "heard": said, "miss": kind_of_miss(text, said), "errors": round(wrong_words(text, said), 3), "skill": skill or "",
                     "want": want, "right": skill == want, "by": out.by, "heard_ms": round((parts[-1].ready - t0) * 1000) if parts else None,
                     "done_ms": round((end - t0) * 1000)})
        x = rows[-1]
        print(f"{'ok ' if x['right'] and not x['miss'] else '-- '}{x['done_ms']:5} ms  {x['skill']:16} {said}" + (f"   ({x['miss']})" if x["miss"] else ""))
    e.stop()
    now = summary(rows)
    store = FOLDER / ("runs_fake.jsonl" if fake else "runs.jsonl")
    before = [json.loads(line) for line in store.read_text().splitlines()][-1] if store.exists() else None
    with open(store, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M"), **now, "rows": rows}) + "\n")
    print("\n" + "\n".join(f"{k}: {v}" for k, v in now.items()))
    worse = compare(before, {**now, "rows": rows}) if before else []
    print("\nWorse than last time:\n  " + "\n  ".join(worse) if worse else "\nNothing got worse." if before else "\nFirst run: kept to compare with.")
    return 1 if worse else 0


def summary(rows: list[dict]) -> dict:
    n = len(rows)
    direct = sorted(r["done_ms"] for r in rows if r["by"] == "direct" and r["want"] not in ("question", "web_answer"))
    rest = sorted(r["done_ms"] for r in rows if r["done_ms"] not in direct)
    return {"heard exactly": f"{sum(not r['miss'] for r in rows)}/{n}", "word errors": f"{100 * statistics.mean(r['errors'] for r in rows):.1f}%",
            "right skill": f"{sum(r['right'] for r in rows)}/{n}", "direct commands ms": round(statistics.median(direct)) if direct else None,
            "slowest direct ms": direct[-1] if direct else None, "others ms": round(statistics.median(rest)) if rest else None}


def compare(old: dict, new: dict) -> list[str]:
    was = {r["said"]: r for r in old["rows"]}
    out = []
    for r in new["rows"]:
        w = was.get(r["said"])
        if w is None:
            continue
        if w["right"] and not r["right"]:
            out.append(f"{r['said']}: went to {r['skill'] or 'nothing'}")
        if r["errors"] > w["errors"] + .01:
            out.append(f"{r['said']}: heard as “{r['heard']}”")
        if r["done_ms"] > w["done_ms"] * 1.5 + 150:
            out.append(f"{r['said']}: {w['done_ms']} to {r['done_ms']} ms")
    return out


def memory() -> None:
    """Footprint (what Activity Monitor shows) of every JARVIS process."""
    import psutil

    from core import memory_watch
    total = 0.0
    for p in psutil.process_iter(["pid", "cmdline", "name"]):
        line = " ".join(p.info["cmdline"] or [])
        if not ("jarvis-native" in line or (str(ROOT) in line and "main.py" in line) or ("QtWebEngineProcess" in line and str(ROOT) in line)):
            continue
        r = subprocess.run(["footprint", str(p.info["pid"])], capture_output=True, text=True).stdout
        m = re.search(r"phys_footprint: (\d+(?:\.\d+)?) (KB|MB|GB)", r)
        ane = re.search(r"neural_peak: (\d+) MB", r)
        mb = float(m[1]) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[m[2]] if m else p.memory_info().rss / 1048576
        mb += float(ane[1]) if ane else 0
        total += mb
        print(f"{mb:7.0f} MB  {p.info['pid']:6}  {line.split('/')[-1][:60]}")
    print(f"{total:7.0f} MB  in all. Memory pressure: {memory_watch.NAMES[memory_watch.pressure()]}")


def wake() -> None:
    from core.commands import log
    got = [r for r in log.rows() if r.get("by") == "wake"]
    for r in got[-40:]:
        print(("woke  " if r["ok"] else "slept ") + r["heard"])
    print(f"{sum(r['ok'] for r in got)} wakes in {len(got)} phrases heard while asleep")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "run":
        sys.exit(run("--fake" in sys.argv))
    elif what in ("record", "memory", "wake"):
        globals()[what]()
    else:
        print(__doc__)
