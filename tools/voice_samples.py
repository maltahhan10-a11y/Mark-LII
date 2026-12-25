"""Make the short introduction each voice plays in Settings (assets/voices), with the local voice model.

    python -m tools.voice_samples MODEL_FOLDER [--wav FOLDER] [--text "..."]

MODEL_FOLDER is the unpacked Pocket TTS (parts.OWN), or kokoro-multi-lang-v1_0. The model runs here and
nothing is sent anywhere. Run it again after changing core/voices.py.
"""
from __future__ import annotations

import argparse
import wave
from pathlib import Path

from core import voice_style, voices
from core.win import parts


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("model", type=Path)
    a.add_argument("--wav", type=Path)
    a.add_argument("--text", default="")
    a = a.parse_args()
    parts._home, parts.ready = lambda _name: a.model, lambda _job: True
    part = parts.Voice("voice")
    own = (a.model / "lm_main.int8.onnx").exists()
    voices.SAMPLES.mkdir(parents=True, exist_ok=True)
    for p in voices.ALL.values():
        raw = b"".join(b for _h, b in part.stream("say", text=a.text or p.hello, voice=p.id if own else p.kokoro, speed=1.0 if own else p.rate))
        pcm = voice_style.apply(raw, p, 1.0, out=48_000, maker="own" if own else "kokoro")
        if a.wav:
            a.wav.mkdir(parents=True, exist_ok=True)
            with wave.open(str(a.wav / f"{p.id}.wav"), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(48_000)
                w.writeframes(pcm)
        else:
            (voices.SAMPLES / f"{p.id}.pcm").write_bytes(pcm)
        print(f"{p.title}: {len(pcm) / 96_000:.1f} s")


if __name__ == "__main__":
    main()
