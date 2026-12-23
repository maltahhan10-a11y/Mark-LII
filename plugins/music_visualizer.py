"""Music visualiser: the orb, the hub and the border glow move to whatever
your Mac is playing -- a real 16-band spectrum on the reactor's EQ ring, the
core and shield breathing with the level, a wave on every big beat.

Audio: a loopback device if you have one (BlackHole, Loopback, Soundflower),
otherwise the Mac's own system audio through ScreenCaptureKit (the small
plugins/native/scaudio helper, built with swiftc on first use; it needs the
Screen Recording permission JARVIS already uses to see your screen).
JARVIS's own voice is left out, so the orb doesn't dance to itself.
"""
import sys
import os
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

PLUGIN = {
    "name": "music_visualizer",
    "description": "The orb, hub and border glow pulse to music playing on the Mac (real spectrum, beat waves).",
}
PAGES = {"orb": "music_viz.js", "hub": "music_viz.js"}

RATE, HOP, WIN, BANDS = 16000, 512, 1024, 16
HERE = Path(__file__).resolve().parent / "native"
SRC, BIN = HERE / "scaudio.swift", HERE / "build" / "scaudio"
LOOPBACK = ("blackhole", "loopback", "soundflower")

# The newest analysis, for anyone else who wants it (the Holo Desk music display).
LATEST = {"bands": [0.0] * BANDS, "level": 0.0, "playing": False, "t": 0.0}


class Analyzer:
    """PCM hops in -> 16 log bands 0..1, a level and beats, self-normalising."""

    def __init__(self):
        self.buf = np.zeros(WIN, dtype=np.float32)
        self.win = np.hanning(WIN).astype(np.float32)
        freqs = np.fft.rfftfreq(WIN, 1 / RATE)
        edges = np.geomspace(55, 7600, BANDS + 1)
        self.idx = [np.where((freqs >= a) & (freqs < b))[0] for a, b in zip(edges[:-1], edges[1:])]
        self.idx = [ix if len(ix) else np.array([np.searchsorted(freqs, a)]) for ix, a in zip(self.idx, edges[:-1])]
        self.peak = np.full(BANDS, 1e-3, dtype=np.float32)
        self.smooth = np.zeros(BANDS, dtype=np.float32)
        self.lvl_peak, self.bass_avg, self.last_beat, self.loud_since = 1e-3, 0.0, 0.0, None

    def feed(self, hop: np.ndarray, now: float) -> dict:
        self.buf = np.concatenate([self.buf[len(hop):], hop])[-WIN:]
        mag = np.abs(np.fft.rfft(self.buf * self.win))
        raw = np.array([mag[ix].mean() for ix in self.idx], dtype=np.float32)
        raw = np.log1p(raw * 4.0)
        self.peak = np.maximum(raw, self.peak * 0.995)                 # slow automatic gain, per band
        bands = np.clip(raw / np.maximum(self.peak, 0.35), 0, 1)
        self.smooth += (bands - self.smooth) * np.where(bands > self.smooth, 0.6, 0.18)   # fast attack, slow fall
        rms = float(np.sqrt(np.mean(hop ** 2)))
        self.lvl_peak = max(rms, self.lvl_peak * 0.998, 0.02)
        level = min(1.0, rms / self.lvl_peak)
        # playing: steadily above the noise floor for half a second
        if rms > 0.004:
            self.loud_since = self.loud_since or now
        else:
            self.loud_since = None
        playing = self.loud_since is not None and now - self.loud_since > 0.5
        bass = float(self.smooth[:3].mean())
        beat = playing and bass > self.bass_avg * 1.35 + 0.12 and now - self.last_beat > 0.32
        if beat:
            self.last_beat = now
        self.bass_avg += (bass - self.bass_avg) * 0.08
        return {"bands": [round(float(b), 3) for b in self.smooth], "level": round(level if playing else 0.0, 3),
                "playing": playing, "beat": beat}


def _loopback_device():
    try:
        import sounddevice as sd
        for i, d in enumerate(sd.query_devices()):
            if d.get("max_input_channels", 0) > 0 and any(k in d["name"].lower() for k in LOOPBACK):
                return i
    except Exception:
        pass
    return None


def _ensure_helper() -> Path | None:
    if BIN.exists() and BIN.stat().st_mtime >= SRC.stat().st_mtime:
        return BIN
    BIN.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["swiftc", "-O", str(SRC), "-o", str(BIN)], capture_output=True, text=True, timeout=240)
    if r.returncode != 0:
        print(f"[music_visualizer] helper build failed: {r.stderr[-400:]}")
        return None
    return BIN


def _hops_from_helper(stop: threading.Event):
    exe = _ensure_helper()
    if exe is None:
        return
    p = subprocess.Popen([str(exe), "--exclude-pid", str(os.getpid())], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        need = HOP * 4
        while not stop.is_set():
            chunk = p.stdout.read(need)
            if not chunk or len(chunk) < need:
                err = (p.stderr.read() or b"").decode(errors="ignore")[-300:] if p.poll() is not None else ""
                if err:
                    print(f"[music_visualizer] system audio unavailable: {err.strip()}")
                return
            yield np.frombuffer(chunk, dtype=np.float32)
    finally:
        try:
            p.stdin.close()
            p.terminate()
        except Exception:
            pass


def _hops_from_windows(stop: threading.Event):
    """What the speakers play, through WASAPI loopback. No virtual cable needed."""
    import pyaudiowpatch as pa
    p = pa.PyAudio()
    try:
        dev = p.get_default_wasapi_loopback()
        rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])
        size = max(1, round(HOP * rate / RATE))
        s = p.open(format=pa.paFloat32, channels=ch, rate=rate, input=True, input_device_index=dev["index"],
                   frames_per_buffer=size)
        try:
            quiet = np.zeros(HOP, np.float32)
            while not stop.is_set():
                # Loopback delivers nothing at all while nothing plays.
                if s.get_read_available() < size:
                    if stop.wait(HOP / RATE):
                        break
                    if s.get_read_available() < size:
                        yield quiet
                        continue
                x = np.frombuffer(s.read(size, exception_on_overflow=False), np.float32).reshape(-1, ch).mean(axis=1)
                yield x if size == HOP else np.interp(np.linspace(0, size - 1, HOP), np.arange(size), x).astype(np.float32)
        finally:
            s.close()
    except (OSError, LookupError) as exc:
        print(f"[music_visualizer] system audio unavailable: {exc}")
    finally:
        p.terminate()


def _hops_from_device(dev: int, stop: threading.Event):
    import queue
    import sounddevice as sd
    q: queue.Queue = queue.Queue(maxsize=32)
    with sd.InputStream(device=dev, channels=1, samplerate=RATE, blocksize=HOP, dtype="float32",
                        callback=lambda d, *_: q.full() or q.put_nowait(d[:, 0].copy())):
        while not stop.is_set():
            try:
                yield q.get(timeout=1.0)
            except queue.Empty:
                continue


def _push(ctx, out: dict) -> None:
    win = ctx.win
    lvl = out["level"]
    if win is not None:
        win.orb.music_level = lvl                       # the orb's own tick sends it on
        ctx.gui(lambda: win.glow.set_music(lvl))
    ctx.call("all", "bands", out["bands"] if out["playing"] else None, lvl, bool(out.get("beat")))


def _run(ctx, stop: threading.Event) -> None:
    dev = _loopback_device()
    hops = (_hops_from_device(dev, stop) if dev is not None else _hops_from_windows(stop) if sys.platform == "win32"
            else _hops_from_helper(stop))
    an, last_push, was = Analyzer(), 0.0, False
    for hop in hops:
        now = time.monotonic()
        out = an.feed(hop, now)
        LATEST.update(out, t=now)
        if out["playing"] or was:
            if now - last_push > 0.066 or out.get("beat") or not out["playing"]:   # ~15 Hz to the pages
                _push(ctx, out)
                last_push = now
        was = out["playing"]
    LATEST.update(playing=False, level=0.0)


def start(ctx):
    ctx.state["stop"] = stop = threading.Event()
    threading.Thread(target=_run, args=(ctx, stop), daemon=True, name="music-viz").start()


def stop(ctx):
    ev = ctx.state.get("stop")
    if ev:
        ev.set()
    _push(ctx, {"bands": None, "level": 0.0, "playing": False})
