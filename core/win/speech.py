"""The Windows voice, spoken without network: the counterpart of macOS `say`.

One SAPI voice lives on one thread. Making the object is the slow part
(~100 ms), so it is made once and later sentences start at once.
"""
from __future__ import annotations

import queue
import threading

_jobs: queue.Queue = queue.Queue()
_started = threading.Lock()
_running = False
_busy = threading.Event()
_ASYNC, _PURGE = 1, 2


def _loop() -> None:
    from core.win import com
    voice = com.create("SAPI.SpVoice")
    while True:
        text, rate, done = _jobs.get()
        try:
            voice.Rate = rate
            voice.Speak(text, _ASYNC | _PURGE)
            _busy.set()
            while not voice.WaitUntilDone(50):
                if not _jobs.empty():
                    break                            # something newer to say, or a stop
        except Exception as exc:
            print(f"[Speech] {exc}")
        finally:
            _busy.clear()
            done.set()


def say(text: str, words_per_minute: int = 185, blocking: bool = False, timeout: float = 120.0) -> bool:
    global _running
    with _started:
        if not _running:
            _running = True
            threading.Thread(target=_loop, daemon=True, name="sapi").start()
    done = threading.Event()
    _busy.set()
    _jobs.put((text, max(-10, min(10, round((words_per_minute - 185) / 18))), done))
    return done.wait(timeout) if blocking else True


def stop() -> None:
    if _running and _busy.is_set():
        say("")


def speaking() -> bool:
    return _busy.is_set()


def to_wav(text: str, path) -> bool:
    """24 kHz, 16-bit, mono, like the Mac version."""
    from core.win import com
    stream = com.create("SAPI.SpFileStream")
    stream.Format.Type = 26                          # SAFT24kHz16BitMono
    stream.Open(str(path), 3)
    try:
        voice = com.create("SAPI.SpVoice")
        voice.AudioOutputStream = stream
        voice.Speak(text)
    finally:
        stream.Close()
    return True
