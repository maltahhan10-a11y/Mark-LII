"""The speaker path for Jarvis's voice.

Gemini Live streams 16-bit PCM at 24 kHz, and it does not stream it in real
time: a four-second answer arrives in well under a second, in bursts, with
gaps between them while the model thinks. Playing that well is a buffering
problem, and the old path got it wrong in three ways that every user heard:

* Audio sat in a bounded queue that *evicted the oldest chunk* when full. That
  policy is right for a microphone -- a stale mic frame is worthless -- and
  wrong for speech, where the evicted frame is a syllable. Long answers lost
  words in the middle.
* Each 100 ms batch was pushed to the sound card through `asyncio.to_thread`
  from the same event loop that was decoding transcripts, driving the HUD and
  talking to the dashboard. Whenever that loop was late, the card ran dry and
  the voice stuttered.
* "Speaking" was declared over when the queue emptied, not when the speaker
  did. The microphone reopened while the last few hundred milliseconds were
  still playing, the model heard its own tail, and its turn detector cut the
  answer short.

This module owns the speaker on PortAudio's own thread. The event loop only
ever appends bytes to a buffer under a lock; the audio callback pulls from it
at exactly the rate the hardware wants and fills any shortfall with silence
instead of clicks. Playback of a fresh turn waits for a short pre-buffer so
the first burst's jitter is absorbed rather than heard, and the turn's tail
is released the moment the model says it is finished. `idle` is true only once
the buffer is empty *and* the card's own latency has drained, which is what
the microphone gate actually needs to know.

Two things happen to the samples on the way out, both because of what the
user heard at the start of every answer -- a burst of static:

* **The card is never sent digital silence.** Between answers it gets an
  inaudible dither (a couple of LSBs, around -85 dBFS). Built-in Mac speakers,
  USB DACs and Bluetooth speakers all watch for a run of all-zero samples and
  drop their amplifier into standby; the first real sample then wakes it with
  a pop or a crackle that lands exactly on the first word. A signal that is
  never quite silent keeps the amplifier up.
* **The voice gets headroom and edges.** Gemini's audio arrives hot -- peaks
  sit on full scale -- and CoreAudio resamples it from 24 kHz to whatever the
  device runs at; a resampler overshoots on a flat-topped peak and the driver
  clips the overshoot, which is heard as crackle on loud syllables. The output
  is scaled back a little and soft-limited so nothing downstream ever clips,
  and each answer's first few milliseconds ramp in (and an interrupted one
  ramps out) so there is never a step from silence to voice.

A third thing turned out to matter more than either: on this machine, asking
PortAudio for its own "high latency" preset gives Bluetooth headphones a
~170 ms buffer but built-in speakers only ~25-30 ms (measured with
sd.query_devices -- a direct-attached device is allowed to run that tight
because nothing else is usually fighting it for the CPU). Every real ms of
that budget is spent the moment the Python callback is a beat late --
mediapipe's gesture thread, the guardian's camera scans and plain GIL
contention are all more than capable of costing 25 ms -- and a missed
deadline is a gap in the waveform, which is what static actually is. The fix
is to stop trusting the device's own "high" preset and ask for a fixed floor
instead (`min_latency_ms`, ~180 ms): generous enough that a stalled callback
almost never catches up with an empty buffer, and short enough that nobody
doing a voice assistant notices the difference. Bluetooth output already sat
above that floor and is unaffected; built-in speakers gain roughly 6x their
old margin. The keep-alive dither from the previous fix is now also scoped to
genuine between-answer silence only -- it was being played during ordinary
mid-turn underruns too, which turned an inaudible gap into an audible fizz
exactly when the buffer was already too tight to keep up.
"""
from __future__ import annotations

import threading
import time

import numpy as np
import sounddevice as sd


class SpeechOutput:
    """A jitter-buffered output stream for streamed PCM speech."""

    def __init__(
        self,
        samplerate: int = 24_000,
        channels: int = 1,
        device=None,
        prebuffer_ms: int = 160,
        prime_timeout_ms: int = 300,
        regap_ms: int = 400,
        level_fn=None,
        headroom: float = 0.85,
        keepalive: bool = True,
        edge_ms: float = 6.0,
        min_latency_ms: float = 180.0,
        tap=None,
        detail: bool = False,
    ):
        """`samplerate` is what write() is given. With `detail` the card is run at twice that and the voice
        gets its top octave back; a card that will not go that fast plays it as it came."""
        self.fed = samplerate                               # the rate of write(), of `tap` and of `playing`
        if detail and channels == 1 and self._goes(device, 2 * samplerate):
            samplerate *= 2
        self.samplerate = samplerate
        self.channels = channels
        self._frame_bytes = 2 * channels                    # int16
        self._bytes_per_ms = samplerate * self._frame_bytes / 1000.0

        self._tap = tap                    # gets every byte the card gets (echo reference)
        self._buf = bytearray()
        self._lock = threading.Lock()
        # Voice style (speed / robotic) is applied on the way in, before the
        # buffer: bypassed entirely at the defaults. Its own lock, because an
        # interrupt can reset it from another thread mid-chunk.
        self._fx = None
        self._who = ""             # whose voice it is shaping, when not the chosen one
        self._fx_lock = threading.Lock()
        if channels == 1:
            try:
                from core.voice_style import VoiceFX
                self._fx = VoiceFX(self.fed, out=samplerate)
            except Exception as exc:
                print(f"[Speaker] voice style unavailable: {exc}")
        # Pre-buffering. A turn's first burst is the one most likely to arrive
        # ragged, so playback holds until this much has accumulated -- or until
        # data has been waiting `prime_timeout_ms`, which is how a short tail
        # fragment with nothing after it still gets played.
        self._prebuffer = int(prebuffer_ms * self._bytes_per_ms)
        self._prime_timeout = int(prime_timeout_ms * self._bytes_per_ms)
        # Once playing, a dry buffer is filled with silence and playback keeps
        # its place; only a gap this long is treated as the end of a turn, so
        # the next burst pre-buffers again rather than starting mid-jitter.
        self._regap = int(regap_ms * self._bytes_per_ms)

        self._primed = False
        self._waiting = 0          # bytes-worth of time data has sat unprimed
        self._starved = 0          # bytes-worth of silence emitted since dry
        self._turn = 0             # goes up with every interrupt
        self._last = 0.0           # the sample before this block, for _heard
        self._last_emit = 0.0      # monotonic time real audio last left
        self.hiccups = 0           # mid-turn dry spells that refilled
        self.level = 0.0           # 0..1 loudness of what is playing now
        self.playing = None        # the block just sent to the speaker, for core/voice_bands.py
        self._level_fn = level_fn

        # Output conditioning (see the module docstring).
        self._headroom = float(max(0.1, min(headroom, 1.0)))
        self._keepalive = bool(keepalive)
        self._edge = max(1, int(edge_ms * samplerate / 1000.0))
        self._fade_in = False      # ramp the next real chunk in from silence
        self._ending = False       # an interrupt's ramped tail is all that is left
        self._rng = np.random.default_rng(0xA0D10)

        # PortAudio's own "high latency" preset is not trustworthy here: on
        # this machine it hands a direct-attached device (built-in speakers)
        # a ~25 ms buffer against ~170 ms for Bluetooth output, and 25 ms is
        # nothing next to a Python callback sharing the GIL with mediapipe.
        # Asking for a numeric floor instead gets a real buffer out of every
        # backend; Bluetooth, already above the floor, is untouched.
        latency = max(min_latency_ms / 1000.0, self._device_high_latency(device))
        self._stream = sd.RawOutputStream(
            samplerate=samplerate,
            channels=channels,
            dtype="int16",
            device=device,
            latency=latency,
            callback=self._callback,
        )
        self._stream.start()
        self.latency_s = float(getattr(self._stream, "latency", 0.1) or 0.1)

    @staticmethod
    def _goes(device, rate: int) -> bool:
        """Can this card be opened at `rate`, and is there something to play at it?"""
        try:
            from core import voice_detail
            sd.check_output_settings(device=device, channels=1, dtype="int16", samplerate=rate)
            return voice_detail.net() is not None
        except Exception:
            return False

    def _heard(self, pcm: bytes) -> bytes:
        """What the card got, at the rate the listeners expect."""
        if self.samplerate == self.fed:
            return pcm
        x = np.frombuffer(pcm, np.int16).astype(np.float32)
        x = np.concatenate([[self._last], x, x[-1:]])
        self._last = x[-2]
        return ((x[:-2] + 2 * x[1:-1] + x[2:])[::2] / 4).astype(np.int16).tobytes()

    @staticmethod
    def _device_high_latency(device) -> float:
        """The device's own idea of a safe buffer, if it has one to offer.

        Only ever raises the floor above -- a device that asks for more than
        180 ms (nothing observed on this machine does) still gets it.
        """
        try:
            info = sd.query_devices(device, "output")
            return float(info.get("default_high_output_latency") or 0.0)
        except Exception:
            return 0.0

    # ── event-loop side ──────────────────────────────────────────────────────

    def write(self, data: bytes) -> None:
        """Queue PCM for playback. Never blocks, never drops."""
        if not data:
            return
        turn = self._turn
        if self._fx is not None:
            who = getattr(data, "who", "")               # a line by one of the others (core/crew.py)
            with self._fx_lock:
                try:
                    before = b""
                    if who != self._who:
                        before, self._who = self._fx.flush(), who
                        self._fx.wear(who)
                    data = before + self._fx.process(data)
                except Exception as exc:
                    print(f"[Speaker] voice style failed, passing audio through: {exc}")
                    self._fx.reset()
            if not data:
                return
        with self._lock:
            if turn == self._turn:           # an interrupt while this was being shaped: it is not wanted now
                self._buf.extend(data)

    def prime(self) -> None:
        """Release whatever is buffered now, without waiting for the pre-buffer.

        Called when the model reports its turn complete: the tail of an answer
        is often shorter than the pre-buffer and must not wait for it.
        """
        if self._fx is not None:
            with self._fx_lock:
                try:
                    tail = self._fx.flush()
                except Exception:
                    tail = b""
            if tail:
                with self._lock:
                    self._buf.extend(tail)
        with self._lock:
            if self._buf:
                if not self._primed:
                    self._fade_in = True
                self._primed = True
                self._waiting = 0

    def clear(self) -> None:
        """Drop everything not yet played. This is the interrupt.

        A few milliseconds of what was about to play are kept and ramped to
        silence, so cutting a voice off mid-vowel does not pop.
        """
        if self._fx is not None:
            with self._fx_lock:
                self._fx.reset()
        with self._lock:
            self._turn += 1
            tail = bytes(self._buf[: self._edge * self._frame_bytes])
            self._buf.clear()
            if tail and self._primed and not self._starved:
                self._buf.extend(self._ramp(tail, down=True))
                self._ending = True                  # this tail ends the turn
            else:
                self._primed = False
            self._waiting = 0
            self._starved = 0
            self._fade_in = False
        self.level = 0.0

    @property
    def pending_ms(self) -> float:
        with self._lock:
            return len(self._buf) / self._bytes_per_ms

    @property
    def idle(self) -> bool:
        """Nothing buffered, and the card has had time to play what it had.

        This -- not an empty queue -- is when the microphone may reopen.
        """
        with self._lock:
            if self._buf:
                return False
        return (time.monotonic() - self._last_emit) > self.latency_s + 0.08

    def close(self) -> None:
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:
            pass

    # ── PortAudio side ───────────────────────────────────────────────────────

    def _ramp(self, pcm: bytes, down: bool) -> bytes:
        """Linear fade over the first (or last) `_edge` samples of `pcm`."""
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        n = min(self._edge * self.channels, x.size)
        if n <= 0:
            return pcm
        env = np.linspace(0.0, 1.0, n, dtype=np.float32)
        if down:
            x[-n:] *= env[::-1]
        else:
            x[:n] *= env
        return x.astype(np.int16).tobytes()

    def _condition(self, chunk: bytes, fade_in: bool, fade_out: bool) -> bytes:
        """Headroom, soft limit, and the edges. ~500 samples; microseconds."""
        x = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) * (
            self._headroom / 32768.0
        )
        # Soft knee above 0.9: nothing can reach full scale, and the peaks
        # Gemini already flattened stop being a hard edge for the resampler.
        hot = np.abs(x) > 0.9
        if hot.any():
            x[hot] = np.sign(x[hot]) * (0.9 + 0.1 * np.tanh((np.abs(x[hot]) - 0.9) / 0.1))
        n = min(self._edge * self.channels, x.size)
        if fade_in and n:
            x[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
        if fade_out and n:
            x[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
        return (x * 32767.0).astype(np.int16).tobytes()

    def _quiet(self, nbytes: int, idle: bool) -> bytes:
        """What the card gets instead of real audio.

        `idle` is genuine silence between answers -- nothing buffered, not
        merely running a little behind -- and only there does the dither
        belong: waking a sleepy amplifier is worth a few LSBs of noise once
        every few seconds. Filled during an ordinary mid-turn underrun
        instead, that same noise is what static actually is: it would ride
        under the tail of every word the moment the buffer runs the least
        bit tight, which is exactly the failure this whole path exists to
        avoid. A transient gap gets true silence and waits for real audio.
        """
        if not (self._keepalive and idle):
            return bytes(nbytes)
        n = nbytes // 2
        return self._rng.integers(-2, 3, size=n, dtype=np.int16).tobytes()

    def _callback(self, outdata, frames, time_info, status) -> None:
        need = frames * self._frame_bytes
        chunk = b""
        fade_in = fade_out = False
        with self._lock:
            have = len(self._buf)
            if not self._primed and have:
                self._waiting += need
                if have >= self._prebuffer or self._waiting >= self._prime_timeout:
                    self._primed = True
                    self._waiting = 0
                    self._starved = 0
                    self._fade_in = True
            if self._primed and have:
                if self._starved:
                    # We ran dry mid-turn and data came back before the gap
                    # was long enough to count as the end. That is the
                    # stutter the user used to hear; now it is a number.
                    self.hiccups += 1
                    self._starved = 0
                    self._fade_in = True
                take = min(need, have)
                take -= take % self._frame_bytes     # never split a sample
                chunk = bytes(self._buf[:take])
                del self._buf[:take]
                fade_in, self._fade_in = self._fade_in, False
                if self._ending and not self._buf:
                    # The interrupt's ramped tail has gone out; the next
                    # answer starts fresh, pre-buffer and all.
                    self._ending = False
                    self._primed = False
                elif take < need:
                    # Running dry: end this chunk on a ramp so the silence
                    # that follows is not a step.
                    self._starved += need - take
                    fade_out = True
            elif self._primed:
                self._starved += need
                if self._starved >= self._regap:
                    self._primed = False
                    self._starved = 0

        # Bytes we have go first; any shortfall is (near-)silence, never a
        # repeat of the last buffer, never garbage.
        if chunk:
            chunk = self._condition(chunk, fade_in, fade_out)
            outdata[: len(chunk)] = chunk
            self._last_emit = time.monotonic()
            self.playing = chunk if self.samplerate == self.fed else np.frombuffer(chunk, np.int16)[::2].tobytes()
            if self._level_fn is not None:
                try:
                    self.level = float(
                        self._level_fn(np.frombuffer(chunk, dtype=np.int16))
                    )
                except Exception:
                    self.level = 0.0
        if len(chunk) < need:
            # idle: nothing at all is buffered and playback is not primed --
            # the quiet stretch between answers. Anything else (a chunk that
            # came up short, or a primed buffer that is merely starved for a
            # moment) is mid-turn and gets true silence, never dither.
            idle = not chunk and not self._primed
            outdata[len(chunk):] = self._quiet(need - len(chunk), idle)
            if not chunk:
                self.level, self.playing = 0.0, None
        if self._tap is not None:
            try:
                self._tap(self._heard(bytes(outdata)))
            except Exception:
                self._tap = None           # a broken listener must never cost the voice
