#!/usr/bin/env python3
"""Teach MARK LII whose voice to answer to, from the terminal.

    python tools/voice_enroll.py                # record ~15 s of your speech
    python tools/voice_enroll.py --name Mo --seconds 20
    python tools/voice_enroll.py --test         # watch the gate decide, live
    python tools/voice_enroll.py --forget

The same thing can be done by voice inside a session ("learn my voice"), but
the first time is easier here: you can see the numbers, and nothing else is
listening. Sit where you normally sit, use the microphone you normally use,
and talk the way you normally talk to it -- the print is a picture of your
voice *through that microphone in that room*, and it works best when that is
what it later hears.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core import voice_gate as vg  # noqa: E402


def _mic_index() -> int | None:
    try:
        cfg = json.loads((BASE_DIR / "config" / "api_keys.json").read_text(encoding="utf-8"))
        name = (cfg.get("input_device") or "").strip()
        if not name:
            return None
        from core import audio_devices
        return audio_devices.resolve(name, "input")
    except Exception:
        return None


def _open_mic(gate: vg.VoiceGate):
    import sounddevice as sd

    def cb(indata, frames, time_info, status):
        gate.feed(indata.tobytes())

    stream = sd.InputStream(
        samplerate=vg.SAMPLE_RATE, channels=1, dtype="int16", blocksize=1024,
        device=_mic_index(), callback=cb,
    )
    stream.start()
    return stream


def cmd_enroll(args) -> int:
    if not vg.ensure_models():
        print("Could not fetch the voice models; check the connection and retry.")
        return 1
    gate = vg.VoiceGate(on_output=lambda b: None, log=lambda m: print(f"  {m}"))
    if not gate.ready:
        print(f"Voice models could not be loaded: {gate.why_inactive()}")
        return 1

    print(f"\nRecording {args.seconds:.0f}s of speech for '{args.name}'.")
    print("After the beep, talk the way you talk to Jarvis -- ask it things, give it")
    print("instructions, ramble. Pauses are fine; only speech is counted.\n")
    stream = _open_mic(gate)
    try:
        result = gate.enroll(name=args.name, speech_seconds=args.seconds, beep=True)
    finally:
        stream.stop()
        stream.close()
        gate.close()

    if not result.get("ok"):
        print(f"\nNot enrolled: {result.get('error')}")
        return 1
    print(f"\nEnrolled '{result['name']}' from {result['seconds']}s of speech "
          f"({result['chunks']} chunks).")
    print(f"  self-similarity {result['self_similarity']:.2f}   "
          f"gate opens at {result['open_threshold']:.2f}")
    if result["self_similarity"] < 0.65:
        print("  That self-similarity is low -- the recording was probably noisy or")
        print("  had someone else in it. Worth doing again somewhere quieter.")
    print(f"  saved to {Path(result['path']).relative_to(BASE_DIR)}")
    print("\nCheck it:  python tools/voice_enroll.py --test")
    return 0


def cmd_test(args) -> int:
    gate = vg.VoiceGate(on_output=lambda b: None, log=lambda m: print(f"  {m}"))
    if not gate.active:
        print(f"The gate is not active: {gate.why_inactive()}")
        return 1
    print(f"{gate.status()}\n")
    print("Talk, then have someone else talk, then talk over them. Ctrl-C to stop.\n")
    stream = _open_mic(gate)
    last = None
    try:
        while True:
            time.sleep(0.1)
            row = (gate.state, round(gate.last_similarity, 2))
            if row != last:
                last = row
                mark = {"open": "PASSING ", "reject": "blocked ", "pending": "deciding",
                        "closed": "quiet   "}[gate.state]
                print(f"  {mark}  match {gate.last_similarity:.2f}   "
                      f"(opens ≥ {gate.print.open_threshold:.2f}, closes < "
                      f"{gate.print.close_threshold:.2f})")
    except KeyboardInterrupt:
        pass
    finally:
        stream.stop()
        stream.close()
        gate.close()
    s = gate.stats
    print(f"\n{s['opened']} times opened, {s['rejected']} rejected; "
          f"{s['passed_s']:.1f}s passed, {s['muted_s']:.1f}s muted.")
    return 0


def cmd_forget(args) -> int:
    try:
        vg.PRINT_FILE.unlink()
        print("Voice print deleted; the microphone is unfiltered again.")
    except FileNotFoundError:
        print("No voice print to delete.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default="you")
    ap.add_argument("--seconds", type=float, default=vg.ENROLL_SPEECH_S)
    ap.add_argument("--test", action="store_true", help="watch the gate decide, live")
    ap.add_argument("--forget", action="store_true", help="delete the voice print")
    args = ap.parse_args(argv)
    if args.forget:
        return cmd_forget(args)
    if args.test:
        return cmd_test(args)
    return cmd_enroll(args)


if __name__ == "__main__":
    raise SystemExit(main())
