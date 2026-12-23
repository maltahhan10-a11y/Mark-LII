"""Workout coach: JARVIS counts your reps through the webcam.

"Count my push-ups", "let's do 20 squats", "start a curl set", "stop the
workout", "how many push-ups did I do this week?".

MediaPipe Pose finds your body (the model downloads once, ~6 MB); each rep is
counted from a joint angle with hysteresis -- elbows for push-ups and curls,
knees for squats, hips for sit-ups, arms-and-legs for jumping jacks -- so a
half rep or a wobble doesn't count. A click-through HUD shows you (mirrored)
with your skeleton and a big counter; JARVIS calls out milestones. Gestures
pause while a set runs (the camera is borrowed) and resume after.
"""
import json
import math
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.request import urlretrieve

PLUGIN = {
    "name": "workout",
    "description": (
        "WORKOUT coach that counts reps on the webcam: action='start' (exercise = pushups | squats | curls | situps | "
        "jumping_jacks; target = reps, optional), 'stop', 'status' (today / this week). Use for 'count my push-ups', "
        "'let's do 20 squats', 'how many reps today'."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "start | stop | status"},
        "exercise": {"type": "STRING", "description": "pushups | squats | curls | situps | jumping_jacks"},
        "target": {"type": "INTEGER", "description": "reps to aim for (optional)"},
    }},
}
MODEL_URL = "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task"
MODEL = Path(__file__).resolve().parent.parent / "config" / "models" / "pose_landmarker_lite.task"
# MediaPipe pose indices
NOSE, LSH, RSH, LEL, REL, LWR, RWR, LHIP, RHIP, LKN, RKN, LAN, RAN = 0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28
BONES = [(LSH, RSH), (LSH, LEL), (LEL, LWR), (RSH, REL), (REL, RWR), (LSH, LHIP), (RSH, RHIP), (LHIP, RHIP),
         (LHIP, LKN), (LKN, LAN), (RHIP, RKN), (RKN, RAN)]
# exercise -> (joint triples to average, angle that means "down", angle that means "up", count on)
RULES = {"pushups": ([(LSH, LEL, LWR), (RSH, REL, RWR)], 95, 155, "up"),
         "curls": ([(LSH, LEL, LWR), (RSH, REL, RWR)], 150, 55, "down"),     # "down" here = arm straight
         "squats": ([(LHIP, LKN, LAN), (RHIP, RKN, RAN)], 100, 160, "up"),
         "situps": ([(LSH, LHIP, LKN), (RSH, RHIP, RKN)], 120, 70, "down")}
ALIASES = {"push ups": "pushups", "push-ups": "pushups", "pushup": "pushups", "squat": "squats", "curl": "curls",
           "bicep curls": "curls", "sit ups": "situps", "sit-ups": "situps", "crunches": "situps",
           "jumping jacks": "jumping_jacks", "star jumps": "jumping_jacks", "jacks": "jumping_jacks"}
S: dict = {"run": None}
_CTX = None


def angle(a, b, c) -> float:
    """The angle at b (degrees) between b->a and b->c."""
    v1, v2 = (a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])
    n = math.hypot(*v1) * math.hypot(*v2)
    if n < 1e-9:
        return 180.0
    return math.degrees(math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / n))))


class Counter:
    """Pose frames in, reps out. `phase` flips only past both thresholds."""

    def __init__(self, exercise: str):
        self.ex, self.reps, self.phase, self.value = exercise, 0, None, 0.0

    def feed(self, lm) -> bool:
        """lm: list of (x, y, visibility). Returns True when a rep completes."""
        vis = lambda i: lm[i][2] > .5
        if self.ex == "jumping_jacks":
            if not all(vis(i) for i in (NOSE, LWR, RWR, LAN, RAN, LHIP, RHIP)):
                return False
            hip_w = abs(lm[LHIP][0] - lm[RHIP][0]) or 1e-3
            open_ = lm[LWR][1] < lm[NOSE][1] and lm[RWR][1] < lm[NOSE][1] and abs(lm[LAN][0] - lm[RAN][0]) > 1.6 * hip_w
            closed = lm[LWR][1] > lm[LSH][1] and lm[RWR][1] > lm[RSH][1] and abs(lm[LAN][0] - lm[RAN][0]) < 1.25 * hip_w
            self.value = 1.0 if open_ else 0.0
            state = "open" if open_ else "closed" if closed else None
            if state and state != self.phase:
                done = state == "closed" and self.phase == "open"
                self.phase = state
                if done:
                    self.reps += 1
                return done
            return False
        triples, down, up, count_on = RULES[self.ex]
        seen = [t for t in triples if all(vis(i) for i in t)]
        if not seen:
            return False
        a = sum(angle(lm[t[0]][:2], lm[t[1]][:2], lm[t[2]][:2]) for t in seen) / len(seen)
        self.value = a
        lo, hi = min(down, up), max(down, up)
        state = "low" if a < lo else "high" if a > hi else None
        names = {"low": "down" if down < up else "up", "high": "up" if down < up else "down"}
        if state is None:
            return False
        state = names[state]
        if state != self.phase:
            done = self.phase is not None and state == count_on
            self.phase = state
            if done:
                self.reps += 1
            return done
        return False


def _ensure_model() -> Path:
    if not MODEL.exists():
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        urlretrieve(MODEL_URL, str(MODEL))
    return MODEL


def _hist(ctx) -> dict:
    try:
        return json.loads((ctx.data_dir / "history.json").read_text())
    except (OSError, ValueError):
        return {}


def _record(ctx, ex: str, reps: int) -> None:
    h = _hist(ctx)
    day = h.setdefault(date.today().isoformat(), {})
    day[ex] = day.get(ex, 0) + reps
    (ctx.data_dir / "history.json").write_text(json.dumps(h, indent=1))


def _session(ctx, ex: str, target: int, stop: threading.Event) -> None:
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision
    from core.gestures import camera_lease
    from actions.screen_processor import _get_camera_index
    from core.camera import open_camera
    run = S["run"]
    try:
        opts = vision.PoseLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(_ensure_model())),
                                            running_mode=vision.RunningMode.VIDEO, num_poses=1)
        with camera_lease(), vision.PoseLandmarker.create_from_options(opts) as det:
            cap = open_camera(_get_camera_index())
            if cap is None:
                raise RuntimeError("the camera could not be opened")
            t0 = time.monotonic()
            while not stop.is_set() and cap.isOpened():
                ok, frame = cap.read()
                if not ok:
                    break
                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(cv2.resize(frame, (640, int(640 * frame.shape[0] / frame.shape[1]))), cv2.COLOR_BGR2RGB)
                res = det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), int((time.monotonic() - t0) * 1000))
                lm = [(p.x, p.y, p.visibility) for p in res.pose_landmarks[0]] if res.pose_landmarks else None
                if lm and run["counter"].feed(lm):
                    n = run["counter"].reps
                    if target and n == target:
                        ctx.say(f"Tell the user: that's {n} -- target hit, great set! One short line.")
                    elif n % 10 == 0:
                        ctx.say(f"Say only: '{n}!' as encouragement.")
                run.update(frame=rgb, lm=lm, at=time.monotonic())
            cap.release()
    except Exception as exc:
        run["error"] = str(exc)
        ctx.say(f"Tell the user briefly the workout counter stopped: {str(exc)[:100]}")
    finally:
        _record(ctx, ex, run["counter"].reps)
        ctx.gui(lambda: _hud(ctx, False))


# ── the HUD ─────────────────────────────────────────────────────────────────
def _hud(ctx, on: bool) -> None:
    from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
    from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
    from PyQt6.QtWidgets import QApplication, QWidget
    from hub_fonts import F
    w = ctx.state.get("hud")
    if not on:
        if w is not None:
            ctx.state.pop("hud").close()
        return
    if w is not None:
        return

    class Hud(QWidget):
        def __init__(self):
            super().__init__(None)
            self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                                | Qt.WindowType.WindowTransparentForInput)
            for at in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating):
                self.setAttribute(at)
            g = QApplication.primaryScreen().availableGeometry()
            self.setGeometry(g.left() + 24, g.top() + 40, 420, 380)
            self._t = QTimer(self, timeout=self.update); self._t.start(66)

        def paintEvent(self, _):
            run = S.get("run") or {}
            try:
                from ui import C
                col = QColor(C.PRI)
            except Exception:
                col = QColor("#00d4ff")
            p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
            path = QPainterPath(); path.addRoundedRect(r, 18, 18)
            p.fillPath(path, QColor(3, 12, 20, 215)); p.setPen(QPen(col, 1)); p.drawPath(path)
            cam = QRectF(r.left() + 12, r.top() + 12, r.width() - 24, (r.width() - 24) * .62)
            fr = run.get("frame")
            if fr is not None:
                h, wd = fr.shape[:2]
                p.drawImage(cam, QImage(fr.data, wd, h, 3 * wd, QImage.Format.Format_RGB888))
                lm = run.get("lm")
                if lm:
                    pt = lambda i: QPointF(cam.left() + lm[i][0] * cam.width(), cam.top() + lm[i][1] * cam.height())
                    p.setPen(QPen(col.lighter(150), 3))
                    for a, b in BONES:
                        if lm[a][2] > .5 and lm[b][2] > .5:
                            p.drawLine(pt(a), pt(b))
            ctr = run.get("counter")
            p.setFont(F(40, display=True)); p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(r.left() + 14, cam.bottom() + 6, 150, 60), Qt.AlignmentFlag.AlignVCenter, str(ctr.reps if ctr else 0))
            p.setFont(F(9, display=True)); p.setPen(col)
            tgt = run.get("target")
            p.drawText(QRectF(r.left() + 140, cam.bottom() + 10, 260, 22), Qt.AlignmentFlag.AlignVCenter,
                       (run.get("ex", "").replace("_", " ").upper()) + (f"  ·  TARGET {tgt}" if tgt else ""))
            el = int(time.monotonic() - run.get("t0", time.monotonic()))
            p.setFont(F(8, mono=True)); p.setPen(QColor(220, 240, 250, 200))
            p.drawText(QRectF(r.left() + 140, cam.bottom() + 34, 260, 20), Qt.AlignmentFlag.AlignVCenter,
                       f"{el // 60}:{el % 60:02d}  ·  {'TRACKING' if run.get('lm') else 'STEP INTO VIEW'}")
            if tgt and ctr:
                bar = QRectF(r.left() + 14, r.bottom() - 16, r.width() - 28, 5)
                p.fillRect(bar, QColor(255, 255, 255, 30)); p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * min(1, ctr.reps / tgt), 5), col.lighter(140))
            p.end()
    ctx.state["hud"] = h = Hud()
    h.show()


def start(ctx):
    global _CTX
    _CTX = ctx


def stop(ctx):
    if S.get("run"):
        S["run"]["stop"].set()


def run(parameters, player=None):
    ctx = _CTX
    if ctx is None:
        return "The workout coach isn't running."
    p = parameters or {}
    action = str(p.get("action") or "start").lower()
    if action == "status":
        h = _hist(ctx)
        today = h.get(date.today().isoformat(), {})
        week: dict = {}
        for k in range(7):
            for ex, n in h.get((date.today() - timedelta(days=k)).isoformat(), {}).items():
                week[ex] = week.get(ex, 0) + n
        fmt = lambda d: ", ".join(f"{n} {ex.replace('_', ' ')}" for ex, n in d.items()) or "nothing yet"
        return f"Today: {fmt(today)}. This week: {fmt(week)}."
    if action == "stop":
        cur = S.get("run")
        if not cur or cur["stop"].is_set():
            return "No set is running."
        cur["stop"].set()
        return f"Set done: {cur['counter'].reps} {cur['ex'].replace('_', ' ')}. Give one line of praise."
    ex = str(p.get("exercise") or "pushups").lower().strip()
    ex = ALIASES.get(ex, ex.replace(" ", "_"))
    if ex not in RULES and ex != "jumping_jacks":
        return "I can count push-ups, squats, curls, sit-ups and jumping jacks."
    if S.get("run") and not S["run"]["stop"].is_set():
        return "A set is already running -- say 'stop the workout' first."
    target = int(p.get("target") or 0)
    S["run"] = {"ex": ex, "target": target, "counter": Counter(ex), "stop": threading.Event(), "t0": time.monotonic(), "frame": None, "lm": None}
    ctx.gui(lambda: _hud(ctx, True))
    threading.Thread(target=_session, args=(ctx, ex, target, S["run"]["stop"]), daemon=True, name="workout").start()
    side = "side-on to the camera" if ex in ("pushups", "situps") else "facing the camera, whole body in view"
    return (f"Counting {ex.replace('_', ' ')}" + (f" to {target}" if target else "") + f". Tell the user to stand {side}; "
            "the counter is on screen. Stay quiet while they work out except the call-outs.")
