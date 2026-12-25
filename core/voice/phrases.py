"""Words said often, made once; and the small sounds that replace them.

"On it", "Done" and the like are synthesised the first time Kokoro runs and kept
as plain audio, so they start at once and cost nothing. Most actions end in a
sound instead of a word.
"""
from __future__ import annotations

import functools
import hashlib
from pathlib import Path

import numpy as np

from core import native

RATE = 24_000
FOLDER = Path(__file__).resolve().parents[2] / "config" / "cache" / "phrases"
MADE = Path(__file__).resolve().parents[2] / "assets" / "voices" / "phrases"
COMMON = ("On it.", "Done.", "Yes?", "One moment.", "Left it.", "Stopped.", "I'm offline, so I'll do what I can from here.",
          "I didn't follow that. Say it another way?", "Looking it up.", "Are you sure?")


def _file(text: str, voice: str, speed: float) -> Path:
    return FOLDER / f"{hashlib.sha1(f'{voice}|{speed:g}|{text}'.encode()).hexdigest()[:16]}.pcm"


def kept(text: str, voice: str, speed: float = 1.0) -> bytes | None:
    f = MADE / _file(text, voice, 1.0).name                       # the designed voices bring theirs along
    f = f if f.exists() else _file(text, voice, speed)
    return f.read_bytes() if f.exists() else None


def make(voice: str, speed: float = 1.0, texts=COMMON) -> int:
    """Fill the store. Returns how many were new."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    new = 0
    for t in texts:
        if kept(t, voice, speed) is None:
            pcm = b"".join(b for _h, b in native.part("voice").stream("say", text=t, voice=voice, speed=speed))
            if pcm:
                _file(t, voice, speed).write_bytes(pcm)
                new += 1
    return new


def _tone(notes: list[tuple[float, float, float]], level: float) -> bytes:
    """Soft bell tones: (frequency, start, length) in Hz and seconds."""
    end = max(s + d for _f, s, d in notes)
    out = np.zeros(int(RATE * end) + 1, np.float32)
    for f, s, d in notes:
        t = np.arange(int(RATE * d)) / RATE
        env = np.minimum(t / 0.006, 1) * np.exp(-t * 5.5 / d) * np.minimum((d - t) / 0.01, 1)
        i = int(RATE * s)
        out[i:i + len(t)] += (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t)) * env
    return (np.clip(out * level, -1, 1) * 32767).astype(np.int16).tobytes()


@functools.lru_cache(None)
def sound(name: str) -> bytes:
    return {"done": lambda: _tone([(880, 0, .16), (1318.5, .07, .22)], .16),
            "fail": lambda: _tone([(392, 0, .18), (293.7, .11, .28)], .18),
            "listen": lambda: _tone([(1046.5, 0, .14)], .12),
            "thinking": lambda: _tone([(523.3, 0, .10), (659.3, .16, .10)], .05)}.get(name, lambda: b"")()
