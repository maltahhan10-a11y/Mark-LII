"""Has the user finished, or only paused? Smart Turn v3.2 (Pipecat, BSD-2), run on the CPU.

It listens to how the last eight seconds sound (pitch, pace, trailing off)
rather than how long the silence is, so "remind me to..." with a pause waits,
and "open notes" is answered at once. 23 languages, Arabic and Turkish included.
"""
from __future__ import annotations

import functools
import urllib.request
from pathlib import Path

import numpy as np

RATE, SECONDS = 16_000, 8
MODEL = Path(__file__).resolve().parents[2] / "config" / "models" / "voice" / "smart-turn-v3.2-cpu.onnx"
URL = "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx"
DONE = 0.5


def fetch() -> bool:
    if MODEL.exists() and MODEL.stat().st_size > 1_000_000:
        return True
    try:
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        tmp = MODEL.with_suffix(".partial")
        urllib.request.urlretrieve(URL, tmp)         # noqa: S310 - fixed https address
        tmp.replace(MODEL)
        return True
    except OSError as exc:
        print(f"[Turn] could not fetch the end-of-turn model: {exc}")
        return False


@functools.lru_cache(1)
def _mel_bank(n_mels: int = 80, n_fft: int = 400) -> np.ndarray:
    """Whisper's filter bank: Slaney mel scale, area normalised."""
    def to_mel(f):
        f = np.asarray(f, float)
        return np.where(f < 1000, f * 3 / 200, 15 + np.log(np.maximum(f, 1e-9) / 1000) * 27 / np.log(6.4))

    def to_hz(m):
        return np.where(m < 15, m * 200 / 3, 1000 * np.exp((m - 15) * np.log(6.4) / 27))
    bins = np.linspace(0, RATE / 2, n_fft // 2 + 1)
    edges = to_hz(np.linspace(to_mel(0), to_mel(RATE / 2), n_mels + 2))
    gap = np.diff(edges)
    slopes = edges[:, None] - bins[None]
    down, up = -slopes[:-2] / gap[:-1, None], slopes[2:] / gap[1:, None]
    return (np.maximum(0, np.minimum(down, up)) * (2 / (edges[2:] - edges[:-2]))[:, None]).astype(np.float32)


def features(x: np.ndarray) -> np.ndarray:
    """(80, 800) log-mel of the last eight seconds, zeros in front, as the model was trained on."""
    n = RATE * SECONDS
    x = x[-n:].astype(np.float32)
    x = np.concatenate([np.zeros(n - len(x), np.float32), x])
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    padded = np.pad(x, 200, mode="reflect")
    window = np.hanning(401)[:-1].astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(padded, 400)[::160][:n // 160] * window
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    logs = np.log10(np.maximum(_mel_bank() @ power.T, 1e-10))
    logs = np.maximum(logs, logs.max() - 8.0)
    return ((logs + 4.0) / 4.0).astype(np.float32)


class Turn:
    def __init__(self):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads, o.inter_op_num_threads = 2, 1
        self._s = ort.InferenceSession(str(MODEL), o, providers=["CPUExecutionProvider"])
        self._in = self._s.get_inputs()[0].name

    def finished(self, audio: np.ndarray) -> float:
        """0 to 1: how sure that this is the end of what the user wanted to say. float32, 16 kHz."""
        return float(self._s.run(None, {self._in: features(audio)[None]})[0].reshape(-1)[0])
