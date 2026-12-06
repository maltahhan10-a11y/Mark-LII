#!/usr/bin/env python3
"""Teach MARK LII your gestures, from the terminal.

    python tools/gesture_enroll.py                     # all five, ~7 minutes
    python tools/gesture_enroll.py --gestures pinch    # redo one
    python tools/gesture_enroll.py --seconds 20 --no-distractors
    python tools/gesture_enroll.py --status
    python tools/gesture_enroll.py --forget [--gestures fist]

The same thing can be done by voice inside a session ("learn my gestures"),
but the first time is easier here: you can read the prompts as well as hear
them, and nothing else is reacting to your hands. Sit where you normally sit
with the camera where it normally is -- the reference set is a picture of
*your* hands *through that camera*, and it works best when that is what it
later sees.

How it goes: for each gesture you hear the instruction, a high beep, then
about fifteen seconds of recording with spoken cues ("turn your wrist",
"closer", "other hand"), then a low beep. Straight after each gesture come
its own don't-fire movements -- the pinch is followed by a hand on the chin,
fingers through hair, a hand crossing the screen, holding a pen; the fist by
a resting hand, knuckles under the chin, gripping a mug -- each recorded the
same way. Nothing needs a keypress. Ctrl-C stops early and keeps what was
recorded.

For a keyboard-driven session with a preview window and the full label
sheet (including the global idle poses), see tools/gesture_trainer.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core import gesture_enroll as ge  # noqa: E402
from core.gesture_poses import BY_LABEL, COMMAND_LABELS  # noqa: E402


def _camera_index(explicit: int | None) -> int:
    if explicit is not None:
        return explicit
    try:
        return int(json.loads(
            (BASE_DIR / "config" / "api_keys.json").read_text(encoding="utf-8")
        ).get("camera_index", 0))
    except Exception:
        return 0


def _gestures(arg: str | None) -> list[str]:
    if not arg:
        return list(COMMAND_LABELS)
    wanted = [g.strip() for g in arg.split(",") if g.strip()]
    unknown = [g for g in wanted if g not in COMMAND_LABELS]
    if unknown:
        print(f"Unknown gesture(s): {', '.join(unknown)}")
        print(f"Known: {', '.join(COMMAND_LABELS)}")
        raise SystemExit(2)
    return wanted


def cmd_enroll(args) -> int:
    wanted = _gestures(args.gestures)
    steps = ge.plan(wanted, args.seconds, not args.no_distractors)
    mins = round(sum(s.seconds + 6 for s in steps) / 60)

    print(f"\nLearning {len(wanted)} gesture(s) in {len(steps)} clips of "
          f"{args.seconds:.0f}s -- about {mins} minutes.\n")
    for i, s in enumerate(steps, 1):
        mark = "  " if s.kind == "command" else "     not: "
        print(f"  {i:2d}. {mark}{s.pose.title}")
    print("\nKeep one hand in view. A high beep starts each clip, a low one ends "
          "it. Ctrl-C stops early and keeps what was recorded.\n")

    source = ge.CameraSource(_camera_index(args.camera))
    if not source.open():
        print(f"{source.error}. Grant Camera permission in System Settings > "
              "Privacy & Security, and close anything else using the webcam "
              "(MARK LII itself included).")
        return 1

    enroller = ge.GestureEnroller(
        source, log=lambda m: print(f"  {m}"), beeps=not args.silent,
        replace=args.replace,
    )

    def on_step(i, n, step):
        print(f"\n── [{i}/{n}] {step.pose.title}  [{step.label}]")

    try:
        result = enroller.run(wanted, seconds=args.seconds,
                              distractors=not args.no_distractors,
                              train_after=not args.no_train, on_step=on_step)
    except KeyboardInterrupt:
        enroller.cancel()
        print("\nStopped.")
        result = {"ok": False, "error": "cancelled"}
    finally:
        source.close()

    if not result.get("ok"):
        print(f"\nNot learned: {result.get('error')}")
        return 1

    print(f"\nRecorded {result['frames']} frames"
          + (f" ({result['replaced']} older frames replaced)" if result["replaced"]
             else " — added to what was already known")
          + ":")
    for clip in result["clips"]:
        flag = "  <-- thin, redo" if clip.frames < ge.MIN_TRAIN_FRAMES else ""
        retry = " (retried)" if clip.retried else ""
        print(f"  {clip.label:28s} {clip.frames:4d} frames{retry}{flag}")

    if result.get("trained"):
        print(f"\nTrained {result['vectors']} reference vectors across "
              f"{result['classes']} poses in {result['seconds']}s -> {result['path']}")
        if result["weak"]:
            print("Still shaky (redo both sides of the pair):")
            for a, b in result["weak"]:
                print(f"  {a} reads as {b or 'unknown'}")
        if result["left_out"]:
            print(f"Left out for having too few frames: {', '.join(result['left_out'])}")
        print("\nMARK LII picks the model up on its next start (or say "
              "'retrain my gestures' in a running session).")
        print("Watch it decide:  python tools/gesture_trainer.py live")
    elif result.get("error"):
        print(f"\nNot trained: {result['error']}")
    return 0


def cmd_status(args) -> int:
    s = ge.status()
    print(ge.describe_status())
    if s["frames"]:
        print()
        for c in COMMAND_LABELS:
            ok = c in s["learned"]
            guards = s["guarded"].get(c, [])
            print(f"  {'learned' if ok else 'missing':8s} {BY_LABEL[c].title:20s} "
                  f"{len(guards)}/{len(ge.distractors_for(c))} don't-fire poses")
    return 0


def cmd_forget(args) -> int:
    wanted = _gestures(args.gestures) if args.gestures else None
    result = ge.forget(wanted)
    what = ", ".join(wanted) if wanted else "everything"
    print(f"Forgot {what}: {result['dropped']} frames dropped, model removed.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gestures", help="comma-separated subset of: "
                    + ", ".join(COMMAND_LABELS))
    ap.add_argument("--seconds", type=float, default=ge.CLIP_SECONDS,
                    help="seconds per clip (default 15)")
    ap.add_argument("--camera", type=int)
    ap.add_argument("--no-distractors", action="store_true",
                    help="record only the gestures, not their don't-fire poses")
    ap.add_argument("--no-train", action="store_true", help="record only")
    ap.add_argument("--replace", action="store_true",
                    help="discard this gesture's existing frames instead of adding "
                         "to them — for a take that went badly")
    ap.add_argument("--silent", action="store_true", help="no beeps")
    ap.add_argument("--status", action="store_true", help="what has been learned")
    ap.add_argument("--forget", action="store_true",
                    help="delete recorded gestures (all, or --gestures)")
    args = ap.parse_args(argv)
    if args.status:
        return cmd_status(args)
    if args.forget:
        return cmd_forget(args)
    return cmd_enroll(args)


if __name__ == "__main__":
    raise SystemExit(main())
