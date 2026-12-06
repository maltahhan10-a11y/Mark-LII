#!/usr/bin/env python3
"""Build and train MARK LII's hand-pose reference set.

    python tools/gesture_trainer.py capture     # guided recording session
    python tools/gesture_trainer.py ingest DIR  # label folders of images
    python tools/gesture_trainer.py train       # fit the model
    python tools/gesture_trainer.py live        # watch it decide, in real time
    python tools/gesture_trainer.py stats       # what has been recorded
    python tools/gesture_trainer.py clear --label none_chin

The point of the whole thing is the second half of the label sheet. Recording
the commands is easy and takes ten minutes; what stops a fist reading as a
pinch, or a hand parked on a chin waking the assistant, is recording the poses
that must do *nothing* -- resting, thinking, typing, holding a mug, talking
with your hands -- in the same volume. `core.gesture_poses` lists them, the
capture session walks you through them in order, and the trainer refuses to
pretend a class with thirty frames in it is trained.

Every recorded frame keeps its raw landmarks, and (unless you turn it off) a
JPEG of the frame it came from lands in config/gestures/reference/<label>/.
The dataset can be rebuilt from those images at any time with `ingest`, so the
reference set is yours to inspect, prune and re-shoot rather than an opaque
blob.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core.gesture_model import (  # noqa: E402
    DATASET_FILE, DEFAULT_ASPECT, MODEL_FILE, REFERENCE_DIR, PoseClassifier,
    PoseVoter, Sample, append_samples, counts, evaluate, load_dataset, train,
)
from core.gesture_poses import BY_LABEL, LABELS, NEGATIVE_LABELS, POSES  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".heic", ".tif", ".tiff"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}

# The skeleton, for the preview window.
CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20), (0, 17),
)


# ── shared plumbing ─────────────────────────────────────────────────────────

def _landmarker(mode: str):
    """A HandLandmarker in VIDEO or IMAGE mode, model downloaded if needed."""
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision

    from core.gestures import ensure_model

    running = {
        "video": vision.RunningMode.VIDEO,
        "image": vision.RunningMode.IMAGE,
    }[mode]
    options = vision.HandLandmarkerOptions(
        base_options=mp_python.BaseOptions(
            model_asset_path=str(ensure_model()),
            delegate=mp_python.BaseOptions.Delegate.CPU,
        ),
        running_mode=running,
        num_hands=2,
        # Deliberately loose for capture. A half-seen hand at the edge of the
        # frame is exactly what `none_edge` is for, and the engine's own
        # confidence gate is what decides whether to act at run time.
        min_hand_detection_confidence=0.4,
        min_tracking_confidence=0.4,
    )
    return vision.HandLandmarker.create_from_options(options)


def _hand_names(result) -> list[str]:
    """MediaPipe's handedness, one per detected hand, mirrored-camera aware.

    The capture loop flips the frame so the preview reads like a mirror, which
    also flips what MediaPipe calls the hand. The label itself does not matter
    -- the feature code mirrors everything to a canonical right hand -- but it
    has to be *consistent* between capture and run time, and the engine flips
    its frames too, so this is left exactly as reported.
    """
    out = []
    for group in getattr(result, "handedness", None) or []:
        try:
            out.append(group[0].category_name)
        except Exception:
            out.append("Right")
    return out


def _samples_from(result, aspect: float, label: str, source: str) -> list[Sample]:
    names = _hand_names(result)
    rows = []
    for i, lms in enumerate(getattr(result, "hand_landmarks", None) or []):
        rows.append(Sample(
            label=label,
            hand=names[i] if i < len(names) else "Right",
            aspect=aspect,
            lms=[[lm.x, lm.y, getattr(lm, "z", 0.0) or 0.0] for lm in lms],
            source=source,
        ))
    return rows


def _draw(cv2, frame, result, colour=(120, 220, 255)):
    h, w = frame.shape[:2]
    for lms in getattr(result, "hand_landmarks", None) or []:
        pts = [(int(lm.x * w), int(lm.y * h)) for lm in lms]
        for a, b in CONNECTIONS:
            cv2.line(frame, pts[a], pts[b], colour, 2, cv2.LINE_AA)
        for p in pts:
            cv2.circle(frame, p, 3, (255, 255, 255), -1, cv2.LINE_AA)
    return frame


def _banner(cv2, frame, lines, recording=False):
    h, w = frame.shape[:2]
    pad = 10 + 26 * len(lines)
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, pad), (18, 18, 22), -1)
    cv2.addWeighted(overlay, 0.72, frame, 0.28, 0, frame)
    for i, (text, colour) in enumerate(lines):
        cv2.putText(frame, text, (14, 28 + 26 * i), cv2.FONT_HERSHEY_SIMPLEX,
                    0.62, colour, 1, cv2.LINE_AA)
    if recording:
        cv2.circle(frame, (w - 26, 26), 10, (60, 60, 245), -1, cv2.LINE_AA)
    return frame


def _open_camera(cv2, index: int):
    try:
        backend = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
    except AttributeError:
        backend = 0
    cap = cv2.VideoCapture(index, backend)
    if not cap.isOpened():
        cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    return cap


def _camera_index(explicit: int | None) -> int:
    if explicit is not None:
        return explicit
    try:
        import json
        return int(json.loads(
            (BASE_DIR / "config" / "api_keys.json").read_text(encoding="utf-8")
        ).get("camera_index", 0))
    except Exception:
        return 0


# ── capture ─────────────────────────────────────────────────────────────────

def cmd_capture(args) -> int:
    import cv2

    wanted = [s.strip() for s in args.labels.split(",") if s.strip()] \
        if args.labels else list(LABELS)
    unknown = [name for name in wanted if name not in BY_LABEL]
    if unknown:
        print(f"Unknown pose(s): {', '.join(unknown)}")
        print(f"Known: {', '.join(LABELS)}")
        return 2

    have = counts(load_dataset())
    if args.missing_only:
        target = args.samples or 0
        wanted = [
            name for name in wanted
            if have.get(name, 0) < (target or BY_LABEL[name].samples)
        ]
        if not wanted:
            print("Every pose already has its target number of frames.")
            return 0

    index = _camera_index(args.camera)
    cap = _open_camera(cv2, index)
    if cap is None:
        print(f"Camera {index} would not open. Grant Camera permission in "
              "System Settings > Privacy & Security, and close anything else "
              "using the webcam (MARK LII itself included).")
        return 1

    print(f"\nRecording {len(wanted)} pose(s) from camera {index}.")
    print("  SPACE  start / pause recording      n  next pose")
    print("  r      redo this pose from scratch  q  quit and save\n")
    print("Keep the pose while the dot is red. Work through the variations "
          "printed on screen -- angle and distance coverage is what actually "
          "stops the misreads.\n")

    recorded: list[Sample] = []
    written = 0
    try:
        with _landmarker("video") as landmarker:
            for pose in (BY_LABEL[name] for name in wanted):
                target = args.samples or pose.samples
                got = _record_pose(cv2, cap, landmarker, pose, target, args)
                if got is None:          # quit
                    written += append_samples(recorded)
                    recorded = []
                    raise KeyboardInterrupt
                recorded.extend(got)
                if len(recorded) >= 400:  # flush so a crash costs little
                    written += append_samples(recorded)
                    recorded = []
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        written += append_samples(recorded)
        cap.release()
        try:
            cv2.destroyAllWindows()
        except Exception:
            pass    # no display, or a build without highgui

    print(f"\nSaved {written} frames to {DATASET_FILE.relative_to(BASE_DIR)}")
    _print_stats()
    if written:
        print("\nNext:  python tools/gesture_trainer.py train")
    return 0


def _record_pose(cv2, cap, landmarker, pose, target: int, args):
    """Record one class. Returns its samples, or None if the user quit."""
    import mediapipe as mp

    kept: list[Sample] = []
    recording = False
    variation = 0
    saved_frames = 0
    warned_two = False
    ref_dir = REFERENCE_DIR / pose.label
    if args.save_frames:
        ref_dir.mkdir(parents=True, exist_ok=True)

    others = ", ".join(pose.confused_with) or "-"
    print(f"\n── {pose.title} [{pose.label}]  target {target} frames")
    print(f"   {pose.prompt}")
    print(f"   easily confused with: {others}")

    while True:
        ok, frame = cap.read()
        if not ok:
            time.sleep(0.05)
            continue
        frame = cv2.flip(frame, 1)          # mirror, exactly as the engine does
        h, w = frame.shape[:2]
        aspect = h / w if w else DEFAULT_ASPECT

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        try:
            result = landmarker.detect_for_video(
                image, int(time.monotonic() * 1000)
            )
        except Exception:
            continue

        hands = list(getattr(result, "hand_landmarks", None) or [])
        if recording and hands:
            rows = _samples_from(result, aspect, pose.label, "capture")
            # Two hands in frame for a one-handed pose usually means the other
            # hand wandered in, and it is almost certainly not making this
            # pose. Recording it would poison the class.
            if len(rows) > 1 and not pose.two_hands:
                if not warned_two:
                    print("   (two hands in frame -- keep one hand in shot "
                          "for this pose)")
                    warned_two = True
            else:
                kept.extend(rows)
                if args.save_frames and len(kept) % args.frame_every == 0:
                    name = ref_dir / f"{int(time.time() * 1000)}.jpg"
                    cv2.imwrite(str(name), frame, [cv2.IMWRITE_JPEG_QUALITY, 82])
                    saved_frames += 1

        # Walk the variations automatically as the count climbs, so nobody has
        # to remember to change angle a third of the way through.
        if pose.variations and target:
            variation = min(
                int(len(kept) / max(target, 1) * len(pose.variations)),
                len(pose.variations) - 1,
            )

        done = len(kept) >= target
        hint = pose.variations[variation] if pose.variations else pose.prompt
        lines = [
            (f"{pose.title}  [{pose.label}]", (255, 255, 255)),
            (f"{len(kept)}/{target}   {'RECORDING' if recording else 'paused'}"
             f"   hands: {len(hands)}",
             (120, 255, 160) if recording else (170, 170, 180)),
            (f"> {hint}", (120, 220, 255)),
            ("SPACE record   n next   r redo   q quit"
             + ("   -- target reached, press n" if done else ""),
             (200, 200, 120) if done else (150, 150, 160)),
        ]
        _draw(cv2, frame, result)
        _banner(cv2, frame, lines, recording)

        bar_w = int(w * min(len(kept) / max(target, 1), 1.0))
        cv2.rectangle(frame, (0, h - 6), (bar_w, h), (120, 255, 160), -1)

        try:
            cv2.imshow("MARK LII - gesture capture", frame)
            key = cv2.waitKey(1) & 0xFF
        except Exception as exc:
            print(f"   (no preview window available: {exc})")
            return _record_headless(cv2, cap, landmarker, pose, target, args)

        if key in (ord("q"), 27):
            return None
        if key == ord(" "):
            recording = not recording
        elif key == ord("n"):
            break
        elif key == ord("r"):
            kept.clear()
            recording = False
            print("   restarted this pose")

    if args.save_frames and saved_frames:
        print(f"   {len(kept)} frames  ({saved_frames} reference images in "
              f"{ref_dir.relative_to(BASE_DIR)})")
    else:
        print(f"   {len(kept)} frames")
    return kept


def _record_headless(cv2, cap, landmarker, pose, target: int, args):
    """No display: count down out loud, then record straight through."""
    import mediapipe as mp

    print("   No preview window. Get into position -- recording in 3s.")
    time.sleep(3)
    kept: list[Sample] = []
    while len(kept) < target:
        ok, frame = cap.read()
        if not ok:
            continue
        frame = cv2.flip(frame, 1)
        h, w = frame.shape[:2]
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        try:
            result = landmarker.detect_for_video(
                image, int(time.monotonic() * 1000)
            )
        except Exception:
            continue
        kept.extend(_samples_from(result, h / w, pose.label, "capture"))
        if len(kept) % 20 == 0:
            print(f"   {len(kept)}/{target}")
    return kept


# ── ingest ──────────────────────────────────────────────────────────────────

def cmd_ingest(args) -> int:
    import cv2
    import mediapipe as mp
    import numpy as np

    root = Path(args.path).expanduser().resolve()
    if not root.exists():
        print(f"No such path: {root}")
        return 2

    jobs: list[tuple[Path, str]] = []
    if root.is_file():
        if not args.label:
            print("A single file needs --label.")
            return 2
        jobs.append((root, args.label))
    else:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix.lower() not in IMAGE_SUFFIXES | VIDEO_SUFFIXES:
                continue
            # The folder the file sits in names its class, which is what makes
            # "drop a few hundred photos in per pose" a workable workflow.
            label = args.label or path.parent.name
            jobs.append((path, label))

    if not jobs:
        print(f"Nothing to ingest under {root}")
        return 1

    labels = sorted({label for _, label in jobs})
    unknown = [name for name in labels if name not in BY_LABEL]
    if unknown and not args.allow_new:
        print(f"These folders do not match a known pose: {', '.join(unknown)}")
        print(f"Known: {', '.join(LABELS)}")
        print("Rename them, pass --label, or pass --allow-new to add them "
              "anyway (the engine ignores labels it has no rule for).")
        return 2

    print(f"Ingesting {len(jobs)} file(s) across {len(labels)} label(s).")
    kept: list[Sample] = []
    misses = 0
    with _landmarker("image") as landmarker:
        for i, (path, label) in enumerate(jobs, 1):
            frames = []
            if path.suffix.lower() in VIDEO_SUFFIXES:
                cap = cv2.VideoCapture(str(path))
                step = max(args.video_step, 1)
                idx = 0
                while True:
                    ok, frame = cap.read()
                    if not ok:
                        break
                    if idx % step == 0:
                        frames.append(frame)
                    idx += 1
                cap.release()
            else:
                frame = cv2.imread(str(path))
                if frame is not None:
                    frames.append(frame)

            for frame in frames:
                if args.mirror:
                    frame = cv2.flip(frame, 1)
                h, w = frame.shape[:2]
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                image = mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=np.ascontiguousarray(rgb))
                try:
                    result = landmarker.detect(image)
                except Exception:
                    continue
                rows = _samples_from(result, h / w, label, f"ingest:{path.name}")
                if not rows:
                    misses += 1
                kept.extend(rows)

            if i % 25 == 0 or i == len(jobs):
                print(f"  {i}/{len(jobs)} files, {len(kept)} hands")

    if not kept:
        print("No hands were found in any of those files.")
        return 1

    append_samples(kept)
    print(f"\nAdded {len(kept)} samples ({misses} files had no detectable hand).")
    _print_stats()
    return 0


# ── train ───────────────────────────────────────────────────────────────────

def cmd_train(args) -> int:
    samples = load_dataset()
    if not samples:
        print("The dataset is empty. Record some poses first:\n"
              "  python tools/gesture_trainer.py capture")
        return 1

    have = counts(samples)
    thin = {k: v for k, v in have.items() if v < args.min_samples}
    if thin and not args.force:
        print("These poses have too few frames to train on honestly:")
        for name, n in sorted(thin.items(), key=lambda kv: kv[1]):
            print(f"  {name:20s} {n:5d}  (want {args.min_samples}+)")
        print("\nRecord the rest with:\n"
              "  python tools/gesture_trainer.py capture --missing-only")
        print("...or pass --force to train anyway (expect misreads).")
        return 1

    negatives = sum(v for k, v in have.items() if k in NEGATIVE_LABELS)
    positives = sum(v for k, v in have.items() if k not in NEGATIVE_LABELS)
    if negatives < positives and not args.force:
        print(f"Only {negatives} idle frames against {positives} command "
              "frames. A model trained like this has no real notion of "
              "'nothing is happening' and will keep reaching for the nearest "
              "command -- which is the bug you are trying to fix.")
        print("\n  python tools/gesture_trainer.py capture --labels "
              + ",".join(sorted(NEGATIVE_LABELS)))
        print("\n...or --force to train anyway.")
        return 1

    print(f"Training on {len(samples)} frames x {args.augment + 1} "
          f"(augmented) across {len(have)} poses ...")
    started = time.time()
    model = train(samples, k=args.k, augment_factor=args.augment)
    model.save(MODEL_FILE)
    print(f"Fitted {model.X.shape[0]} reference vectors in "
          f"{time.time() - started:.1f}s -> "
          f"{MODEL_FILE.relative_to(BASE_DIR)}")

    report = evaluate(samples, model)
    print(f"\nRecall on the captured frames: {report['accuracy'] * 100:.1f}%")
    print("(each frame scored against the model that contains its own "
          "augmented variants, so read the confusions, not the number)\n")

    for label in sorted(report["per_class"]):
        hit, total = report["per_class"][label]
        row = report["confusion"][label]
        wrong = sorted(((n, k) for k, n in row.items() if k != label),
                       reverse=True)[:3]
        tail = "   ".join(f"{k}:{n}" for n, k in wrong) or "clean"
        flag = "  <-- weak" if hit / max(total, 1) < 0.85 else ""
        print(f"  {label:20s} {hit:5d}/{total:<5d} {hit / max(total, 1) * 100:5.1f}%"
              f"   {tail}{flag}")

    print("\nAnywhere marked weak, record more of both poses in the pair:\n"
          "  python tools/gesture_trainer.py capture --labels A,B\n"
          "Then watch it decide in real time:\n"
          "  python tools/gesture_trainer.py live")
    return 0


# ── live ────────────────────────────────────────────────────────────────────

def cmd_live(args) -> int:
    import cv2
    import mediapipe as mp

    model = PoseClassifier.load(MODEL_FILE)
    if model is None:
        print("No trained model yet:\n  python tools/gesture_trainer.py train")
        return 1

    index = _camera_index(args.camera)
    cap = _open_camera(cv2, index)
    if cap is None:
        print(f"Camera {index} would not open.")
        return 1

    print("Watching. The verdict is what the engine would act on: a pose in "
          "grey drives nothing.\nPress q to stop.")
    voters = [PoseVoter(), PoseVoter()]
    try:
        with _landmarker("video") as landmarker:
            while True:
                ok, frame = cap.read()
                if not ok:
                    continue
                frame = cv2.flip(frame, 1)
                h, w = frame.shape[:2]
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                try:
                    result = landmarker.detect_for_video(
                        image, int(time.monotonic() * 1000)
                    )
                except Exception:
                    continue

                hands = list(getattr(result, "hand_landmarks", None) or [])
                names = _hand_names(result)
                lines = [("pose model - live", (255, 255, 255))]
                for i, lms in enumerate(hands[:2]):
                    read = model.classify(
                        lms, names[i] if i < len(names) else "Right", h / w
                    )
                    stable = voters[i].push(read)
                    acts = bool(stable) and stable not in NEGATIVE_LABELS
                    colour = (120, 255, 160) if acts else (170, 170, 180)
                    lines.append((
                        f"hand {i}: {stable or 'unknown':16s} "
                        f"conf {read.confidence:.2f}  d {read.distance:.2f}"
                        f"  raw {read.raw_label}"
                        + ("   ACTS" if acts else "   ignored"),
                        colour,
                    ))
                for i in range(len(hands), 2):
                    voters[i].reset()
                if not hands:
                    lines.append(("no hands", (170, 170, 180)))

                _draw(cv2, frame, result)
                _banner(cv2, frame, lines)
                cv2.imshow("MARK LII - pose model", frame)
                if (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                    break
    finally:
        cap.release()
        try:
            cv2.destroyAllWindows()
        except Exception:
            pass
    return 0


# ── stats / clear ───────────────────────────────────────────────────────────

def _print_stats() -> None:
    samples = load_dataset()
    have = counts(samples)
    if not have:
        print("\nNothing recorded yet.")
        return
    print(f"\n{len(samples)} frames on disk:")
    for pose in POSES:
        n = have.get(pose.label, 0)
        kind = "idle " if pose.label in NEGATIVE_LABELS else "cmd  "
        bar = "#" * min(int(n / 20), 30)
        short = "  <-- thin" if n < pose.samples * 0.5 else ""
        print(f"  {kind}{pose.label:20s} {n:5d}/{pose.samples:<5d} {bar}{short}")
    extra = set(have) - set(BY_LABEL)
    for name in sorted(extra):
        print(f"  other{name:20s} {have[name]:5d}")
    neg = sum(v for k, v in have.items() if k in NEGATIVE_LABELS)
    pos = sum(v for k, v in have.items() if k not in NEGATIVE_LABELS)
    print(f"\n  commands {pos}   idle {neg}   "
          f"(idle should be at least as many as commands)")


def cmd_stats(args) -> int:
    _print_stats()
    model = PoseClassifier.load(MODEL_FILE)
    if model is None:
        print("\nNo trained model.")
    else:
        print(f"\nModel: {model.X.shape[0]} reference vectors, "
              f"{len(model.labels)} poses, k={model.k}")
    return 0


def cmd_clear(args) -> int:
    samples = load_dataset()
    if not samples:
        print("Nothing to clear.")
        return 0
    if args.label:
        drop = set(s.strip() for s in args.label.split(","))
        keep = [s for s in samples if s.label not in drop]
        removed = len(samples) - len(keep)
        if not removed:
            print("No samples matched.")
            return 0
        DATASET_FILE.write_text(
            "".join(s.to_json() + "\n" for s in keep), encoding="utf-8"
        )
        print(f"Removed {removed} frames for {', '.join(sorted(drop))}. "
              "Reference images were left alone; delete them by hand if you "
              "do not want them re-ingested.")
    else:
        print("Pass --label a,b (or --all to wipe the dataset).")
        if args.all:
            DATASET_FILE.unlink(missing_ok=True)
            print("Dataset deleted.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="guided recording session")
    cap.add_argument("--labels", help="comma-separated poses (default: all)")
    cap.add_argument("--samples", type=int, help="frames per pose")
    cap.add_argument("--camera", type=int)
    cap.add_argument("--missing-only", action="store_true",
                     help="skip poses that already hit their target")
    cap.add_argument("--no-frames", dest="save_frames", action="store_false",
                     help="do not keep reference JPEGs")
    cap.add_argument("--frame-every", type=int, default=6,
                     help="save one reference image per N recorded frames")
    cap.set_defaults(func=cmd_capture, save_frames=True)

    ing = sub.add_parser("ingest", help="read labelled folders of images/video")
    ing.add_argument("path")
    ing.add_argument("--label", help="force one label (default: folder name)")
    ing.add_argument("--allow-new", action="store_true")
    ing.add_argument("--mirror", action="store_true",
                     help="flip frames, for footage not shot mirrored")
    ing.add_argument("--video-step", type=int, default=3,
                     help="keep one frame in N from videos")
    ing.set_defaults(func=cmd_ingest)

    tr = sub.add_parser("train", help="fit the model")
    tr.add_argument("--k", type=int, default=9)
    tr.add_argument("--augment", type=int, default=6,
                    help="synthetic variants per captured frame")
    tr.add_argument("--min-samples", type=int, default=60)
    tr.add_argument("--force", action="store_true")
    tr.set_defaults(func=cmd_train)

    lv = sub.add_parser("live", help="watch the model decide")
    lv.add_argument("--camera", type=int)
    lv.set_defaults(func=cmd_live)

    st = sub.add_parser("stats", help="what has been recorded")
    st.set_defaults(func=cmd_stats)

    cl = sub.add_parser("clear", help="drop samples for a pose")
    cl.add_argument("--label")
    cl.add_argument("--all", action="store_true")
    cl.set_defaults(func=cmd_clear)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
