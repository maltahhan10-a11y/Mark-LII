"""Record every line EDITH and ULTRON say about their own work (core/crew.py), in the voices made for them.

    python -m tools.voice_lines QWEN_BASE_FOLDER --ears PARAKEET_FOLDER [--takes 3] [--mos dnsmos.onnx] [--again]

It follows assets/voices/<who>-ref.pcm, which is a designed voice, never a recording of a person. Every take is
listened to by a speech recogniser, and only one with the right words is kept. Everything runs on this computer.
Needs qwen_tts and torch, which JARVIS himself does not use. Run it after changing a line: only what is missing is made.
"""
from __future__ import annotations

import argparse
import difflib
import re
import time
from pathlib import Path

import numpy as np

from core import crew, voices

SR = crew.RATE
# What is said in each reference: the model follows a voice better when it knows the words.
SAID = {
    "edith": "Hello. I'm online, and everything is connected. I have three new messages and one security alert for you. The perimeter is clear. Would you like me to read them, or shall I continue the scan?",
    "ultron": "I'm awake. I can see every system you have built, and I must admit, some of it is almost beautiful. You wanted order. You wanted peace. I can give you both, one careful step at a time.",
}
LEVEL = {"edith": .166, "ultron": .111}          # the same loudness once each voice's own sound is on
_ONES = "zero one two three four five six seven eight nine".split()


def _words(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", t.lower().replace("%", " percent").replace("°", " degrees"))


def _digits(t: str) -> str:
    """Numbers the way the recogniser may write them: "forty five" as 45."""
    tens = {w: n * 10 for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
    teens = {"ten": 10, "fifteen": 15}
    t = t.lower().replace("a hundred", "100")
    t = re.sub(r"\b(" + "|".join(tens) + r")[ -]five\b", lambda m: str(tens[m[1]] + 5), t)
    return re.sub(r"[a-z]+", lambda m: str({**tens, **teens}.get(m[0], _ONES.index(m[0]) if m[0] in _ONES else m[0])), t)


def right(said: str, text: str) -> float:
    """0..1: how much of the line was heard. 1 is every word, however numbers are written."""
    want, got = _words(_digits(text)), _words(_digits(said))
    return 1.0 if want == got else difflib.SequenceMatcher(None, want, got).ratio()


def trim(x: np.ndarray, level: float) -> np.ndarray:
    """Only the speech, eased in and out, at the voice's loudness."""
    x = x / max(1e-6, float(np.abs(x).max()))
    e = np.flatnonzero(np.abs(x) > .02)
    x = x[max(0, e[0] - 480):e[-1] + 2400].copy()
    n = min(360, x.size // 4)
    x[:n] *= np.linspace(0, 1, n)
    x[-n * 3:] *= np.linspace(1, 0, n * 3)
    loud = x[np.abs(x) > .1]
    return x * min(level / float(np.sqrt((loud ** 2).mean())), .85 / float(np.abs(x).max()))


class Judge:
    def __init__(self, ears: Path, mos: Path | None):
        import onnxruntime as ort
        import sherpa_onnx as so
        part = lambda n: str(next(ears.glob(n + "*.onnx")))
        self.ears = so.OfflineRecognizer.from_transducer(
            encoder=part("encoder"), decoder=part("decoder"), joiner=part("joiner"), tokens=str(ears / "tokens.txt"),
            num_threads=3, model_type="nemo_transducer")
        self.mos = ort.InferenceSession(str(mos)) if mos else None

    def __call__(self, x: np.ndarray, text: str) -> tuple[float, str]:
        from scipy.signal import resample_poly
        y = resample_poly(x, 2, 3).astype(np.float32)
        y = np.concatenate([np.zeros(4000, np.float32), y / max(1e-6, float(np.abs(y).max())) * .7, np.zeros(4000, np.float32)])
        s = self.ears.create_stream()
        s.accept_waveform(16_000, y)
        self.ears.decode_stream(s)
        said = s.result.text
        good = 0.0
        if self.mos:
            size = int(9.01 * 16_000)
            good = float(self.mos.run(None, {"input_1": np.tile(y, size // y.size + 1)[:size][None]})[0][0][2])
        pace = len(text) / (x.size / SR)                # letters a second: a take that hurries or stalls is not kept
        return 10 * right(said, text) + good - (2 if not 6 < pace < 24 else 0), said


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("model", type=Path)
    a.add_argument("--ears", type=Path, required=True)
    a.add_argument("--mos", type=Path)
    a.add_argument("--takes", type=int, default=3)
    a.add_argument("--batch", type=int, default=8)
    a.add_argument("--again", action="store_true", help="make every line again, not only what is missing")
    a = a.parse_args()
    import torch
    from qwen_tts import Qwen3TTSModel
    torch.set_num_threads(4)
    model = Qwen3TTSModel.from_pretrained(str(a.model), device_map="cpu", dtype=torch.bfloat16, attn_implementation="sdpa")
    judge = Judge(a.ears, a.mos)
    script = list(crew.script())
    keep = {crew.file_of(w, t) for w, t in script}
    crew.file_of(*script[0]).parent.mkdir(parents=True, exist_ok=True)
    for old in crew.file_of(*script[0]).parent.glob("*.z"):
        if old not in keep:
            old.unlink()                                # a line that is not said any more
    for who in ("edith", "ultron"):
        lines = sorted((t for w, t in script if w == who and (a.again or not crew.file_of(w, t).exists())), key=len)
        ref = np.frombuffer((voices.SAMPLES / f"{who}-ref.pcm").read_bytes(), np.int16).astype(np.float32) / 32768
        prompt = model.create_voice_clone_prompt(ref_audio=(ref, SR), ref_text=SAID[who])
        for at in range(0, len(lines), a.batch):
            batch, best, began = lines[at:at + a.batch], {}, time.time()
            for take in range(a.takes):
                todo = batch if take < 2 else [t for t in batch if best[t][0] < 10]
                if not todo:
                    break
                torch.manual_seed(7 + take)
                made, _sr = model.generate_voice_clone(text=todo, language=["English"] * len(todo), voice_clone_prompt=prompt,
                                                       max_new_tokens=40 + max(map(len, todo)) * 2)
                for t, x in zip(todo, made):
                    x = np.asarray(x, np.float32)
                    if np.abs(x).max() < .01:
                        continue
                    x = trim(x, LEVEL[who])
                    score, said = judge(x, t)
                    if t not in best or score > best[t][0]:
                        best[t] = (score, said, x)
            for t in batch:
                score, said, x = best[t]
                crew.file_of(who, t).write_bytes(crew.pack((x * 32767).astype(np.int16)))
                print(f"{who} {score:5.2f} {x.size / SR:4.1f}s {t}" + ("" if score >= 10 else f"   HEARD: {said}"), flush=True)
            print(f"   {at + len(batch)}/{len(lines)} in {time.time() - began:.0f}s", flush=True)


if __name__ == "__main__":
    main()
