"""Faces for MARK LII: who is in front of the camera, and who am I.

Detects faces, recognises people who have been introduced by name, and
answers "who am I" from what is saved about them. Everything about faces
stays on this machine.

The one thing that reaches the web is `lookup_me`: a normal web search by
the OWNER's saved name (and school/city if known), and only after the
camera has confirmed the owner is the one asking. It never searches from a
face, and never looks up anyone else -- a stranger in view stays "someone I
don't know". Findings are offered, not saved, until the owner says so.

Models run through OpenCV's own DNN backend (no TensorFlow here):
    YuNet    face detection                       (OpenCV Zoo)
    SFace    128-d face embeddings for matching   (OpenCV Zoo)

The age/gender estimator that used to live here is gone: it guessed from
pixels, it was wrong often enough to be useless, and a stored fact always
beats a guess.
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = BASE_DIR / "config" / "models" / "face"
FACES_PATH = BASE_DIR / "config" / "faces.json"

# The opencv_zoo files are stored in Git LFS: the raw.githubusercontent URL
# serves a ~130-byte pointer file that loads as a corrupt model, so these must
# come from the media host.
MODELS = {
    "yunet.onnx": (
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/"
        "models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        100_000,
    ),
    "sface.onnx": (
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/"
        "models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        1_000_000,
    ),
}

# OpenCV's published SFace threshold: cosine similarity at or above this means
# the same person.
MATCH_THRESHOLD = 0.363
DETECT_CONFIDENCE = 0.80

_engine: dict | None = None


def _check_ready() -> str | None:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError as exc:
        return f"Face scanning needs OpenCV and numpy ({exc})."
    return None


def ensure_models(log=None) -> str | None:
    """Download the model files once. Returns an error string or None."""
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for name, (url, min_size) in MODELS.items():
        path = MODEL_DIR / name
        if path.exists() and path.stat().st_size >= min_size:
            continue
        if log:
            log(f"Downloading the {name.split('.')[0]} model…")
        try:
            tmp = path.with_suffix(".part")
            urllib.request.urlretrieve(url, tmp)  # noqa: S310 - fixed https URLs
            if tmp.stat().st_size < min_size:
                tmp.unlink(missing_ok=True)
                return (f"The {name} download came back too small — the model "
                        "host may have changed.")
            tmp.replace(path)
        except Exception as exc:
            return f"Could not download the face models: {exc}"
    return None


def _load(log=None):
    """Build the detector and recogniser once."""
    global _engine, _used_at
    _used_at = time.monotonic()                      # core/memory_watch.py lets the models go when idle
    if _engine is not None:
        return _engine, None

    err = _check_ready() or ensure_models(log)
    if err:
        return None, err

    import cv2

    try:
        _engine = {
            "cv2": cv2,
            "detector": cv2.FaceDetectorYN.create(
                str(MODEL_DIR / "yunet.onnx"), "", (320, 320),
                DETECT_CONFIDENCE, 0.3, 5000,
            ),
            "recognizer": cv2.FaceRecognizerSF.create(
                str(MODEL_DIR / "sface.onnx"), ""
            ),
        }
    except Exception as exc:
        return None, f"Could not load the face models: {exc}"
    return _engine, None


# ── camera ──────────────────────────────────────────────────────────────────

def _capture(warmup: int = 8):
    """One frame from the webcam, borrowed from the gesture engine."""
    from core.camera import open_camera

    try:
        from core.gestures import camera_lease
    except Exception:
        import contextlib
        camera_lease = contextlib.nullcontext

    try:
        index = int(json.loads(
            (BASE_DIR / "config" / "api_keys.json").read_text(encoding="utf-8")
        ).get("camera_index", 0))
    except Exception:
        index = 0

    with camera_lease():
        cap = open_camera(index)
        if cap is None:
            return None
        for _ in range(warmup):
            cap.read()
        ok, frame = cap.read()
        cap.release()
    return frame if ok else None


# ── analysis ────────────────────────────────────────────────────────────────

def _detect(engine, frame):
    cv2 = engine["cv2"]
    height, width = frame.shape[:2]
    engine["detector"].setInputSize((width, height))
    _count, faces = engine["detector"].detect(frame)
    if faces is None:
        return []
    # Biggest first: the nearest face is the one being asked about.
    return sorted(faces, key=lambda f: float(f[2]) * float(f[3]), reverse=True)


def _borrow_frames(count: int, gap: float) -> list:
    """Frames straight from the gesture engine's grabber, if it is running.

    The engine already holds the camera at 30 fps; reopening it for a scan
    cost ~1 s of exposure warm-up. Its grabber keeps raw (unmirrored)
    frames, which is what the enrolled embeddings were taken from.
    """
    try:
        from core.gestures import get_engine
        eng = get_engine()
    except Exception:
        return []
    if eng is None or not getattr(eng, "running", False) or getattr(eng, "paused", False) \
            or not hasattr(eng, "_next_frame"):
        return []
    frames, seq = [], -1
    deadline = time.monotonic() + 1.5
    while len(frames) < max(count, 1) and time.monotonic() < deadline:
        frame, seq2 = eng._next_frame(seq, timeout=0.5)
        if frame is not None and seq2 != seq:
            frames.append(frame.copy())
            seq = seq2
            if len(frames) < count:
                time.sleep(gap)
    return frames


def _capture_many(count: int = 3, gap: float = 0.12) -> list:
    """A few frames: borrowed from the live gesture feed when there is one,
    otherwise one camera session, so the lease is taken once."""
    frames = _borrow_frames(count, gap)
    if frames:
        return frames
    from core.camera import open_camera

    try:
        from core.gestures import camera_lease
    except Exception:
        import contextlib
        camera_lease = contextlib.nullcontext

    try:
        index = int(json.loads(
            (BASE_DIR / "config" / "api_keys.json").read_text(encoding="utf-8")
        ).get("camera_index", 0))
    except Exception:
        index = 0

    frames = []
    with camera_lease():
        cap = open_camera(index)
        if cap is None:
            return []
        for _ in range(8):
            cap.read()                 # let exposure settle
        for i in range(max(count, 1)):
            ok, frame = cap.read()
            if ok:
                frames.append(frame)
            if i + 1 < count:
                time.sleep(gap)
        cap.release()
    return frames


def _group_faces(engine, frames) -> list:
    """Track the same face across frames by how close the boxes sit."""
    import math

    groups: list[dict] = []
    for frame in frames:
        for face in _detect(engine, frame):
            cx, cy = face[0] + face[2] / 2, face[1] + face[3] / 2
            for group in groups:
                gf = group["face"]
                gx, gy = gf[0] + gf[2] / 2, gf[1] + gf[3] / 2
                if math.hypot(cx - gx, cy - gy) < max(float(face[2]), float(gf[2])) * 0.6:
                    group["samples"].append((frame, face))
                    break
            else:
                groups.append({"face": face, "frame": frame,
                               "samples": [(frame, face)]})
    groups.sort(key=lambda g: float(g["face"][2]) * float(g["face"][3]),
                reverse=True)
    return groups


def _embed(engine, frame, face):
    aligned = engine["recognizer"].alignCrop(frame, face)
    return engine["recognizer"].feature(aligned)


# ── the roll of known faces ─────────────────────────────────────────────────

def _load_faces() -> dict:
    try:
        data = json.loads(FACES_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_faces(people: dict) -> None:
    FACES_PATH.parent.mkdir(parents=True, exist_ok=True)
    FACES_PATH.write_text(json.dumps(people, indent=2), encoding="utf-8")


_known: tuple[object, list[str], object] = (None, [], None)


def _known_faces():
    """(name of each row, unit rows) for everyone enrolled. The file is read
    again only when it changes; it used to be parsed for every face seen."""
    global _known
    import numpy as np
    try:
        st = FACES_PATH.stat()
        stamp = (str(FACES_PATH), st.st_mtime_ns, st.st_size)
    except OSError:
        return [], None
    if _known[0] != stamp:
        names, rows = [], []
        for name, samples in _load_faces().items():
            for sample in samples:
                r = np.asarray(sample, dtype=np.float32).ravel()
                names.append(name)
                rows.append(r / (np.linalg.norm(r) or 1.0))
        _known = (stamp, names, np.stack(rows) if rows else None)
    return _known[1], _known[2]


def _identify(engine, embedding) -> tuple[str | None, float]:
    """Closest enrolled person, and the score. None if nobody is close enough."""
    import numpy as np

    names, table = _known_faces()
    if not names:
        return None, 0.0
    e = np.asarray(embedding, dtype=np.float32).ravel()
    scores = table @ (e / (np.linalg.norm(e) or 1.0))      # cosine against every stored view at once
    best = int(np.argmax(scores))
    best_name, best_score = names[best], float(scores[best])
    if best_score >= MATCH_THRESHOLD:
        return best_name, best_score
    return None, best_score


# ── actions ─────────────────────────────────────────────────────────────────

def _profile(name: str) -> tuple[str, str, list]:
    """(spoken, follow_up, remaining) for a known person. Never raises."""
    try:
        from actions import people
        return people.summary(name)
    except Exception as exc:
        print(f"[Face] Profile lookup failed for {name}: {exc}")
        return name, "", []


def _annotate(engine, frame, rows) -> bytes | None:
    """Boxes and names on the frame, as JPEG bytes. rows: (face, _unused, who)."""
    cv2 = engine["cv2"]
    ACCENT, DIM = (0, 212, 255), (140, 140, 140)       # BGR
    canvas = frame.copy()
    thickness = max(2, canvas.shape[1] // 480)
    font_scale = canvas.shape[1] / 1100.0
    for face, _attrs, who in rows:
        x, y, w, h = (int(v) for v in face[:4])
        col = ACCENT if who else DIM
        cv2.rectangle(canvas, (x, y), (x + w, y + h), col, thickness)
        label = who or "unknown"
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, thickness)
        top = max(y - th - 12, 0)
        cv2.rectangle(canvas, (x, top), (x + tw + 12, y), col, -1)
        cv2.putText(canvas, label, (x + 6, y - 8), cv2.FONT_HERSHEY_SIMPLEX,
                    font_scale, (0, 0, 0), thickness)
    height, width = canvas.shape[:2]
    if width > 960:
        scale = 960.0 / width
        canvas = cv2.resize(canvas, (960, int(height * scale)), interpolation=cv2.INTER_AREA)
    ok, buffer = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
    return buffer.tobytes() if ok else None


def _show(player, image: bytes | None) -> None:
    if player is not None and image:
        try:
            player.show_camera_frame(image)
        except Exception:
            pass


def _look(count: int = 3):
    """(engine, frames, groups) or an error string."""
    engine, err = _load()
    if err:
        return err
    frames = _capture_many(count)
    if not frames:
        return ("I couldn't get a camera frame. Check that camera access is allowed "
                "and nothing else is using it.")
    return engine, frames, _group_faces(engine, frames)


def _follow_ups(rows) -> str:
    """Offer what did not make the spoken summary -- two questions at most."""
    asks: list[str] = []
    extra = 0
    for _face, _attrs, who in rows:
        if not who:
            continue
        _spoken, follow, rest = _profile(who)
        if follow:
            asks.append(follow)
        if len(rest) > 1:
            extra += len(rest) - 1
    if not asks:
        return ""
    out = " " + " ".join(asks[:2])
    if len(asks) > 2:
        out += f" I have details on {len(asks) - 2} more of them too."
    elif extra:
        out += " There's more saved as well, if you want it."
    return out


# ── actions ─────────────────────────────────────────────────────────────────

def scan(player=None) -> str:
    """Everyone in view: enrolled people by name, everyone else unnamed."""
    got = _look(3)
    if isinstance(got, str):
        return got
    engine, frames, groups = got
    if not groups:
        return "I can't see anyone in front of the camera."
    rows, known, strangers = [], [], 0
    for group in groups[:6]:
        who, _score = _identify(engine, _embed(engine, group["frame"], group["face"]))
        rows.append((group["face"], {}, who))
        if who:
            spoken, _f, _r = _profile(who)
            known.append(spoken if spoken and spoken != who else who)
        else:
            strangers += 1
    _show(player, _annotate(engine, frames[0], rows))
    n = len(rows)
    head = "One face" if n == 1 else f"{n} faces"
    parts = list(known)
    if strangers:
        parts.append("someone I don't know" if strangers == 1 else f"{strangers} people I don't know")
    return f"{head}: " + "; ".join(parts) + "." + _follow_ups(rows)


def _nearest(engine, groups):
    group = groups[0]                                 # biggest box = nearest face
    emb = _embed(engine, group["frame"], group["face"])
    who, score = _identify(engine, emb)
    return group, emb, who, score


def _is_owner(engine, emb, who: str | None) -> bool:
    try:
        from core import guardian
        if who and who in guardian.owner_faces():
            return True
        return guardian._owner_score(engine, emb) >= MATCH_THRESHOLD
    except Exception:
        return False


def _owner_label() -> str:
    try:
        from core import guardian
        return guardian.owner_name() or (guardian.owner_faces() or [""])[0]
    except Exception:
        return ""


def whoami(player=None) -> str:
    """'Who am I' / 'what do you know about me' -- from saved data only."""
    got = _look(2)
    if isinstance(got, str):
        return got
    engine, frames, groups = got
    if not groups:
        return "I can't see a face. Look at the camera and ask again."
    group, emb, who, score = _nearest(engine, groups)
    _show(player, _annotate(engine, frames[0], [(group["face"], {}, who)]))
    if _is_owner(engine, emb, who):
        name = _owner_label() or who or "you"
        spoken, _follow, rest = _profile(who or name)
        known = spoken if spoken and spoken not in (who, name) else f"You're {name}"
        more = f" I also have: {', '.join(rest)}." if rest else ""
        return (f"{known}.{more} I can also search the web for anything public about you "
                "by name -- just say so.")
    if who:
        spoken, _follow, rest = _profile(who)
        base = spoken if spoken and spoken != who else f"You're {who}"
        return base + "." + (f" I also have: {', '.join(rest)}." if rest else "")
    return ("I don't recognise you. If you'd like me to, say 'remember this face as' "
            "and your name.")


# ── the owner's own web lookup ──────────────────────────────────────────────

_pending: dict | None = None          # {"name": ..., "facts": {...}} awaiting "save it"
_LOOKUP_FIELDS = ("age", "school", "city", "country", "occupation", "birthday")


def _web_profile(name: str, known: dict[str, str]) -> dict:
    """One grounded web search about `name`; facts only if clearly them."""
    from actions.screen_agent import _json
    from core import models
    hints = ", ".join(f"{k}: {v}" for k, v in known.items() if k in _LOOKUP_FIELDS + ("gender",))
    prompt = (
        f"Search the web for public information about the person named \"{name}\""
        + (f" (known details: {hints})" if hints else "")
        + ". This is the user looking themselves up. Report only facts that clearly refer to "
        "this specific person -- if results could be someone else with the same name, say so "
        "and leave those facts out. Reply with JSON only: {\"found\": true/false, "
        "\"summary\": \"1-3 spoken sentences\", \"facts\": {\"age\": .., \"school\": .., "
        "\"city\": .., \"country\": .., \"occupation\": .., \"other\": ..} (omit unknown "
        "keys), \"sources\": [\"site names\"], \"confidence\": 0-1}")
    resp = models.call("search", prompt, config_overrides={
        "tools": [{"google_search": {}}], "automatic_function_calling": {"disable": True}})
    text = ""
    for cand in (getattr(resp, "candidates", None) or [])[:1]:
        for part in getattr(getattr(cand, "content", None), "parts", None) or []:
            if getattr(part, "text", None):
                text += part.text
    return _json(text or getattr(resp, "text", "") or "")


def lookup_me(player=None) -> str:
    """Web search about the owner, by name -- after the camera confirms it is them."""
    global _pending
    got = _look(2)
    if isinstance(got, str):
        return got
    engine, frames, groups = got
    if not groups:
        return "I need to see you to confirm it's you before I look you up. Look at the camera."
    group, emb, who, _score = _nearest(engine, groups)
    if not _is_owner(engine, emb, who):
        return ("I only run web lookups for the owner, and that isn't who I'm seeing. "
                "I won't search for anyone from their face.")
    name = _owner_label()
    if not name:
        return "I don't have your name saved yet. Tell me your full name first."
    try:
        from actions import people
        known = people.facts_for(name)
    except Exception:
        known = {}
    if player is not None:
        try:
            player.write_log(f"[Face] owner verified -- searching the web for {name}")
        except Exception:
            pass
    try:
        out = _web_profile(name, known)
    except Exception as exc:
        return f"The web search didn't go through: {str(exc).splitlines()[0][:120]}"
    if not out or not out.get("found"):
        return (f"I searched for {name} and found nothing public that's clearly you. "
                "That's usually a good sign.")
    facts = {k: str(v).strip() for k, v in (out.get("facts") or {}).items()
             if v not in (None, "", [], {}) and str(v).strip()}
    new = {k: v for k, v in facts.items() if known.get(k, "").lower() != v.lower()}
    summary = str(out.get("summary") or "").strip()
    conf = float(out.get("confidence") or 0)
    srcs = ", ".join(map(str, (out.get("sources") or [])[:3]))
    msg = summary or f"Here's what I found about {name}."
    if conf and conf < 0.5:
        msg += " I'm not sure all of it is you."
    if srcs:
        msg += f" (From {srcs}.)"
    if new:
        _pending = {"name": name, "facts": new}
        msg += (f" New details: {', '.join(f'{k} {v}' for k, v in new.items())}. "
                "[ASK_USER] Ask whether to save these to their profile; if yes call "
                "face_id(action='save_lookup').")
    else:
        _pending = None
    return msg


def save_lookup() -> str:
    """Save the last lookup's new facts, after the owner said yes."""
    global _pending
    if not _pending:
        return "There's nothing waiting to be saved."
    from memory.memory_manager import update_memory
    first = _pending["name"].split()[0].lower()
    update_memory({"people": {f"{first}_{k}": {"value": v} for k, v in _pending["facts"].items()}})
    n = len(_pending["facts"])
    _pending = None
    return f"Saved {n} detail{'s' if n != 1 else ''} to your profile."


def enroll(name: str, player=None) -> str:
    """Learn a face under a name, so it can be recognised later."""
    if not name or not name.strip():
        return "Whose face am I learning?"
    name = name.strip()
    engine, err = _load()
    if err:
        return err
    frames = _capture_many(4, gap=0.3)
    if not frames:
        return "I couldn't open the camera."
    samples = []
    for frame in frames:
        faces = _detect(engine, frame)
        if faces:
            samples.append(_embed(engine, frame, faces[0]).flatten().tolist())
    if not samples:
        return f"I couldn't get a clear look at a face to save as {name}."
    people = _load_faces()
    people.setdefault(name, [])
    people[name].extend(samples)
    people[name] = people[name][-9:]
    _save_faces(people)
    return (f"Got it — I'll recognise {name} now. "
            f"({len(samples)} view{'s' if len(samples) != 1 else ''} saved.)")


def identify(player=None) -> str:
    """Name whoever is in front of the camera (enrolled people only)."""
    if not _load_faces():
        return ("I don't know anyone's face yet. Introduce someone first — "
                "say something like 'remember this face as Alex'.")
    got = _look(3)
    if isinstance(got, str):
        return got
    engine, frames, groups = got
    if not groups:
        return "I can't see anyone."
    rows, names = [], []
    for group in groups[:6]:
        who, score = _identify(engine, _embed(engine, group["frame"], group["face"]))
        rows.append((group["face"], {}, who))
        names.append(f"{who} ({score:.0%} sure)" if who else "someone I don't know")
    _show(player, _annotate(engine, frames[0], rows))
    return "I can see " + ", ".join(names) + "." + _follow_ups(rows)


def forget(name: str) -> str:
    if not name or not name.strip():
        return "Whose face should I forget?"
    people = _load_faces()
    for key in list(people):
        if key.lower() == name.strip().lower():
            del people[key]
            _save_faces(people)
            return f"Forgotten {key}'s face."
    return f"I don't have a face saved for {name}."


def list_people() -> str:
    people = _load_faces()
    if not people:
        return "I don't know anyone's face yet."
    entries = ", ".join(f"{n} ({len(v)} views)" for n, v in people.items())
    return f"Faces I know: {entries}."


def face_id(parameters: dict, player=None) -> str:
    """Entry point — routes on parameters["action"]."""
    params = parameters or {}
    action = (params.get("action") or "").strip().lower().replace("-", "_").replace(" ", "_")
    name = params.get("name") or params.get("person") or ""
    if player is not None:
        try:
            player.write_log(f"[Face] {action}")
        except Exception:
            pass
    if action in ("scan", "scan_faces", "look", "detect"):
        return scan(player)
    if action in ("whoami", "who_am_i", "about_me", "what_do_you_know_about_me", "me"):
        return whoami(player)
    if action in ("lookup_me", "search_me", "web_me", "look_me_up"):
        return lookup_me(player)
    if action in ("save_lookup", "save_findings"):
        return save_lookup()
    if action in ("enroll", "remember", "learn", "add"):
        return enroll(name, player)
    if action in ("identify", "who", "recognise", "recognize", "who_is_this"):
        return identify(player)
    if action in ("forget", "remove", "delete"):
        return forget(name)
    if action in ("list", "list_people", "known"):
        return list_people()
    if action in ("details", "detail", "about", "more", "tell_me_more", "info"):
        attr = (params.get("attribute") or params.get("about")
                or params.get("topic") or params.get("detail") or "")
        try:
            from actions import people
            if not name:
                return "Who do you want to know about?"
            if not attr:
                spoken, _follow, rest = people.summary(name)
                if not rest:
                    return f"{spoken}. That's everything I have saved."
                return f"{spoken}. I also have: {', '.join(rest)}."
            return people.details(name, attr)
        except Exception as exc:
            return f"I couldn't look that up: {exc}"
    return (f"Unknown face action: '{action}'. Valid actions: scan | whoami | lookup_me | "
            "save_lookup | enroll | identify | forget | list | details.")
