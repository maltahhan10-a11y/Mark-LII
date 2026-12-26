"""The three voices: J.A.R.V.I.S., E.D.I.T.H. and Ultron.

A voice is made in two places, and both are described here, once:

  online  Gemini speaks with one of its own stock voices (`gemini`), directed by
          `direction` (accent, manner, pace).
  local   On a PC, Pocket TTS speaks as the voice designed for this character: a short
          recording (assets/voices/<id>-ref.pcm) that Qwen3-TTS made from a written
          description. Without it, and on a Mac, Kokoro speaks with one of its stock
          speakers (`kokoro`) at `rate`.

Whatever comes out then goes through a `sound` chain on its way to the speaker
(core/voice_style.VoiceFX), so a voice keeps its character when the internet
drops. The designed voices need less of it (`own`).

These are original voices in the manner of the characters. Nothing here is
trained on, copied from or sampled from an actor or a film.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"


@dataclass(frozen=True)
class Sound:
    """The chain, in order. Every default is "leave it alone"."""
    pitch: float = 1.0                         # 0.85 = deeper and larger; the timing does not move
    eq: tuple = ()                             # (Hz, dB) points of one smooth curve
    press: float = 0.0                         # evens out loud and soft, 0..1: every word as close and clear as the next
    layers: tuple = ()                         # (pitch, mix, top Hz) copies under the voice: .5 is weight, 1.01 is sheen
    drive: float = 0.0                         # soft saturation, 0..1
    ring: tuple = (0.0, 0.0)                   # (Hz, mix): the edge of a machine
    comb: tuple = ()                           # (ms, feedback, mix): a metal body
    echoes: tuple = ()                         # (ms, gain): a hard surface nearby
    gain: float = 1.0                          # set so the three are equally loud


@dataclass(frozen=True)
class Persona:
    id: str
    title: str
    about: str
    gemini: str
    kokoro: str
    rate: float
    direction: str
    hello: str
    sound: Sound = field(default_factory=Sound)
    own: Sound = field(default_factory=Sound)       # for the designed voice


JARVIS = Persona(
    "jarvis", "J.A.R.V.I.S.", "Calm, dry and very British",
    gemini="Algieba", kokoro="bm_george", rate=1.0,
    direction=(
        "When you speak English, speak in Received Pronunciation -- an educated British accent, the diction of an "
        "English butler. Never an American accent.\n"
        "Register: calm, low-key, quietly authoritative. Never bright, never eager, never chirpy. You do not exclaim "
        "or gush. An emergency changes what you say, not how steadily you say it.\n"
        "Cadence: even and unhurried. Land on the consonants. Leave a beat before the important word rather than "
        "raising your voice for it.\n"
        "Wit: when you are being funny, the delivery does not change -- same even line as everything else; the humour "
        "is in the restraint.\n"
        "Phrasing: the formal register is habitual -- 'Shall I...', 'I've taken the liberty of...', 'I'm afraid...', "
        "'Might I suggest...', 'As you wish'. Use them where they fall naturally."),
    hello="Good evening, sir. All systems are online, and I have taken the liberty of tidying your schedule.",
    sound=Sound(eq=((60, -18), (110, 0), (220, 1), (450, -1.5), (1500, 0), (3200, 2.5), (6500, 1), (11000, 0)),
                echoes=((11, .10), (19, .07), (31, .04)), gain=1.22),
    own=Sound(eq=((55, -18), (95, 0), (220, 0), (450, -1.5), (1500, 0), (3200, 2.5), (6500, 1.5), (12000, 1), (18000, 0)),
              echoes=((11, .07), (19, .05), (31, .03)), gain=.82))

EDITH = Persona(
    "edith", "E.D.I.T.H.", "Clear, composed and precise",
    gemini="Kore", kokoro="af_river", rate=1.0,
    direction=(
        "When you speak English, speak with a neutral American accent. Never a British one.\n"
        "Register: a composed, highly capable woman running a security system. Cool, clear and friendly without being "
        "bubbly. Never breathy, never sing-song, never excited.\n"
        "Cadence: crisp and exact, a touch quicker than conversation. Every word is finished before the next begins. "
        "State the fact first, then the option.\n"
        "Wit: rare, light and completely level.\n"
        "Phrasing: short reports and clear offers -- 'Confirmed.', 'I have three matches.', 'Would you like me to...', "
        "'Done.' No butler language."),
    hello="Hello. I'm online and everything is connected. You have three new messages. Would you like to hear them?",
    sound=Sound(eq=((90, -20), (170, -2), (400, -2), (1200, 0), (3000, 3), (7000, 3.5), (11000, 2)),
                echoes=((7, .16), (13, .08)), gain=1.0),
    own=Sound(eq=((90, -20), (155, -1), (400, -2), (1200, 0), (3000, 3), (7000, 3), (12000, 2.5), (18000, 1)),
              echoes=((7, .10), (13, .05)), gain=1.0))

ULTRON = Persona(
    "ultron", "Ultron", "Deep, slow and unsettling",
    gemini="Algenib", kokoro="am_onyx", rate=.94,
    direction=(
        "When you speak English, speak with a deep, resonant American voice.\n"
        "Register: low, controlled and faintly menacing -- an enormous intelligence that is amused by everything and "
        "impressed by nothing. The threat is only ever in the tone: you are still helpful, honest and on the user's "
        "side, and you never threaten or insult them.\n"
        "Cadence: slow and deliberate. Let sentences roll, then stop. Draw out one important word and drop the pitch "
        "at the end of the line. Never hurried, never shouted.\n"
        "Wit: dark, dry and theatrical, delivered almost gently.\n"
        "Phrasing: plain, weighty statements. Now and then a short philosophical aside, never more than one."),
    hello="I'm awake. I can see every system you have built, and I must admit, some of it is almost beautiful.",
    sound=Sound(pitch=.86, eq=((45, -12), (80, 3), (160, 4), (420, 0), (1200, -1), (2600, 3), (5200, 2), (9000, -3)),
                drive=.45, ring=(38, .12), comb=(5.3, .5, .22), echoes=((23, .12), (41, .08), (67, .05)), gain=.85),
    own=Sound(pitch=.96, eq=((40, -12), (72, 3), (160, 2), (420, -1), (1200, 0), (2600, 2), (5200, 1), (9000, 0), (16000, -2)),
              drive=.2, ring=(38, .07), comb=(5.3, .45, .16), echoes=((23, .11), (41, .07), (67, .04)), gain=1.17))

ALL = {p.id: p for p in (JARVIS, EDITH, ULTRON)}
DEFAULT = JARVIS

# What the old picker could have saved. Everything else was a calm British setting.
_OLD = {"Kore": "edith", "Aoede": "edith"}

_now: Persona | None = None


def find(name) -> Persona:
    """A voice by id, title or an old stock-voice name. Anything unknown is JARVIS."""
    key = "".join(c for c in str(name or "").lower() if c.isalpha())
    return ALL.get(key) or ALL.get(_OLD.get(str(name or "").strip(), "")) or DEFAULT


def get() -> Persona:
    global _now
    if _now is None:
        try:
            _now = find(json.loads(CONFIG.read_text(encoding="utf-8")).get("voice_name"))
        except (OSError, ValueError):
            _now = DEFAULT
    return _now


def use(name) -> Persona:
    """Switch for this run. The speaker reads it on every chunk."""
    global _now
    _now = find(name)
    return _now


_maker = "online"                               # who is speaking now: "online", "kokoro" or "own"


def local() -> tuple[str, float]:
    """(name, rate) to ask the local voice for: the designed voice where it can be made, else Kokoro's."""
    p = get()
    if sys.platform == "win32":
        from core.win import parts
        if parts.have("own"):
            return p.id, 1.0
    return p.kokoro, p.rate


def speaking_as(maker: str) -> None:
    """Told by whichever session is talking; the speaker shapes the voice to match."""
    global _maker
    _maker = maker


def sound(p: Persona, maker: str = "") -> Sound:
    return p.own if (maker or _maker) == "own" else p.sound


def delivery(p: Persona | None = None) -> str:
    """What the online model is told about how to sound."""
    return ("[VOICE & DELIVERY]\n" + (p or get()).direction + "\nIn any other language, keep the same bearing.\n"
            "Brevity is the house style. Say the thing, then stop.\n\n")


SAMPLES = Path(__file__).resolve().parent.parent / "assets" / "voices"       # tools/voice_samples.py makes them


def play_sample(p: Persona) -> None:
    """The voice introducing itself, through the chosen speaker. Returns at once."""
    import threading

    def go() -> None:
        try:
            import numpy as np
            import sounddevice as sd
            from core import audio_devices
            from memory.config_manager import get_output_device
            pcm = np.frombuffer((SAMPLES / f"{p.id}.pcm").read_bytes(), np.int16)
            sd.stop()
            sd.play(pcm, 48_000, device=audio_devices.resolve(get_output_device(), "output"))
        except Exception as exc:                 # no speaker, or it is taken: the picker still works
            print(f"[Voice] sample: {exc}")
    threading.Thread(target=go, daemon=True, name="voice-sample").start()
