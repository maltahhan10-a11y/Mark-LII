"""Lecture capture: record a lecture (where recording is allowed), then get
notes -- a summary, the key ideas, anything said about exams or deadlines,
flashcards, and a timestamped transcript -- saved as Markdown next to the
audio in ~/Documents/JARVIS/Lectures.

Voice: "start recording the lecture (for Biology)", "stop the lecture",
"is the lecture still recording", "open my last lecture notes".
A REC badge sits on the orb the whole time it's recording.
"""
import json
import re
import subprocess
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

from core.opener import open_path

PLUGIN = {
    "name": "lecture",
    "description": (
        "Record a LECTURE / class / talk and turn it into notes (summary, key concepts, exam hints, flashcards, "
        "transcript). action: start (optional title, e.g. the course) | stop | status | open (the last notes). "
        "Only where recording is allowed. While it records, other people will be talking: stay silent unless the "
        "user addresses you as Jarvis."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "start | stop | status | open"},
        "title": {"type": "STRING", "description": "course or lecture name (optional)"},
    }},
}
PAGES = {"orb": "lecture_rec.js"}
OUT_DIR = Path.home() / "Documents" / "JARVIS" / "Lectures"
RATE = 16000
_CTX = None

PROMPT = """You are turning a recorded lecture into study notes for a student. Title hint: "{title}".
Write Markdown, in the lecture's own language, exactly with these sections:
# <a clear title for this lecture>
## Summary            (5-8 bullets: what was taught)
## Key concepts       (each: **term** -- a plain explanation; include formulas / definitions / examples given)
## Said about exams, assignments & deadlines   (verbatim-ish, with [mm:ss]; write "Nothing mentioned." if none)
## Flashcards         (12-20 lines, each "Q: ... | A: ...")
## Transcript         (the full lecture, cleaned of filler, paragraphs each starting with a [mm:ss] timestamp)
Never invent content that wasn't said. Mark inaudible parts as [inaudible]."""


def pick_device():
    """The Mac's own microphone if there is one: it hears a room better than
    a headset, and keeps AirPods out of their low-quality call mode."""
    try:
        import sounddevice as sd
        for i, d in enumerate(sd.query_devices()):
            n = d["name"].lower()
            if d.get("max_input_channels", 0) > 0 and ("macbook" in n or "built-in" in n) and "microphone" in n:
                return i
    except Exception:
        pass
    return None


class Recorder:
    def __init__(self, path: Path, device=None):
        self.path, self.device, self.started = path, device, time.time()
        self._wav = wave.open(str(path), "wb")
        self._wav.setnchannels(1); self._wav.setsampwidth(2); self._wav.setframerate(RATE)
        self._lock, self.frames, self._stream = threading.Lock(), 0, None

    def _cb(self, data, frames, _t, _status):
        with self._lock:
            if self._wav is not None:
                self._wav.writeframes(bytes(data))
                self.frames += frames

    def start(self):
        import sounddevice as sd
        self._stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", device=self.device,
                                         blocksize=1600, callback=self._cb)
        self._stream.start()

    def stop(self) -> float:
        if self._stream is not None:
            self._stream.stop(); self._stream.close()
        with self._lock:
            self._wav.close(); self._wav = None
        return self.frames / RATE


def compress(wav: Path) -> Path:
    """WAV -> 32 kbps AAC with macOS's own afconvert (~14 MB an hour)."""
    m4a = wav.with_suffix(".m4a")
    r = subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "32000", str(wav), str(m4a)],
                       capture_output=True, timeout=900)
    if r.returncode == 0 and m4a.exists() and m4a.stat().st_size > 0:
        wav.unlink(missing_ok=True)
        return m4a
    return wav


def make_notes(audio: Path, title: str) -> str:
    from core import models
    cl = models.client()
    f = cl.files.upload(file=str(audio), config={"mime_type": "audio/mp4" if audio.suffix == ".m4a" else "audio/wav"})
    for _ in range(120):                                       # long audio is processed before it can be read
        if getattr(getattr(f, "state", None), "name", "ACTIVE") != "PROCESSING":
            break
        time.sleep(2)
        f = cl.files.get(name=f.name)
    try:
        r = models.call("text", [f, PROMPT.format(title=title or "unknown")],
                        config_overrides={"max_output_tokens": 60000})
        return (getattr(r, "text", "") or "").strip()
    finally:
        try:
            cl.files.delete(name=f.name)
        except Exception:
            pass


def safe_name(s: str) -> str:
    return re.sub(r"[^\w\- ]+", "", s).strip()[:60] or "Lecture"


def _finish(ctx, rec: Recorder, title: str, secs: float):
    try:
        audio = compress(rec.path)
        notes = make_notes(audio, title)
        if not notes:
            raise RuntimeError("the model returned no notes")
        head = re.search(r"^#\s+(.+)$", notes, re.M)
        name = safe_name(head.group(1) if head else title)
        md = rec.path.with_name(f"{rec.path.stem} {name}.md")
        md.write_text(f"{notes}\n\n---\nRecorded {datetime.fromtimestamp(rec.started):%A %d %B %Y, %H:%M} · "
                      f"{secs / 60:.0f} min · audio: {audio.name}\n", encoding="utf-8")
        (ctx.data_dir / "last.json").write_text(json.dumps({"notes": str(md), "audio": str(audio)}))
        ctx.say(f"Tell the user, briefly: their lecture notes for “{name}” are ready -- summary, flashcards and the "
                "transcript -- in Documents › JARVIS › Lectures.")
    except Exception as exc:
        ctx.log(f"notes failed: {exc}")
        ctx.say(f"Tell the user briefly: I kept the lecture recording, but couldn't write the notes ({exc}).")


def start(ctx):
    global _CTX
    _CTX = ctx


def stop(ctx):
    rec = ctx.state.pop("rec", None)
    if rec is not None:                                        # disabled mid-lecture: keep what we have
        rec.stop()
        ctx.call("orb", "show", False)


def on_page(ctx, page):
    rec = ctx.state.get("rec")
    if rec is not None:
        ctx.call(page, "show", True, rec.started * 1000)


def run(parameters, player=None):
    ctx = _CTX
    if ctx is None:
        return "The lecture plugin isn't running."
    p = parameters or {}
    action = str(p.get("action") or "start").lower()
    rec: Recorder | None = ctx.state.get("rec")
    if action == "status":
        return f"Recording, {(time.time() - rec.started) / 60:.0f} minutes so far." if rec else "Not recording a lecture."
    if action == "open":
        try:
            last = json.loads((ctx.data_dir / "last.json").read_text())
            open_path(last["notes"])
            return "Opened your last lecture notes."
        except (OSError, ValueError, KeyError):
            return "There are no lecture notes yet."
    if action == "stop":
        if rec is None:
            return "No lecture is recording."
        ctx.state.pop("rec", None)
        secs = rec.stop()
        ctx.call("orb", "show", False)
        threading.Thread(target=_finish, args=(ctx, rec, ctx.state.get("title", ""), secs), daemon=True).start()
        return (f"Stopped after {secs / 60:.0f} minutes. Tell the user you're writing the notes now and will say when "
                "they're ready; go back to normal conversation.")
    if rec is not None:
        return "A lecture is already recording."
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    title = str(p.get("title") or "").strip()
    rec = Recorder(OUT_DIR / f"{datetime.now():%Y-%m-%d %H-%M}.wav", pick_device())
    try:
        rec.start()
    except Exception as exc:
        rec.stop()
        rec.path.unlink(missing_ok=True)
        return f"I couldn't open the microphone: {exc}"
    ctx.state.update(rec=rec, title=title)
    ctx.call("orb", "show", True, rec.started * 1000)
    return ("Lecture recording started" + (f" for {title}" if title else "") + ". Confirm in one short line. From now on "
            "other people will be talking: stay completely silent and do not respond to anything you hear unless the "
            "user addresses you as Jarvis (e.g. 'Jarvis, stop the lecture').")
