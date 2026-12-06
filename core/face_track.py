"""Faces for the Holo Desk: detect ~4x a second, recognise each tracked face
~every 1.5 s against JARVIS's enrolled people (actions/face_id), on a thread of
its own. Anyone not enrolled stays unidentified -- never guessed."""
from __future__ import annotations

import threading
import time


# ── the worker ────────────────────────────────────────────────
class FaceWorker:
    """Detect faces ~4 Hz, recognise each track ~every 1.5 s, from the latest frame.

    Its own YuNet + SFace instances (OpenCV objects are not thread-safe, and
    the face_id tool may be using its own at the same moment)."""

    def __init__(self, on_faces):
        self.on_faces = on_faces
        self._frame = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._tracks: list[dict] = []
        self.error = ""
        self._thread: threading.Thread | None = None

    def feed(self, frame) -> None:
        with self._lock:
            self._frame = frame

    def start(self) -> None:
        self._stop.clear()                      # a worker still winding down just carries on
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="holo-faces")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _engine(self):
        import cv2
        from actions import face_id as fid
        det, rec = fid.MODEL_DIR / "yunet.onnx", fid.MODEL_DIR / "sface.onnx"
        if not det.exists():
            raise RuntimeError("face ID isn't set up yet -- say 'scan faces' once")
        d = cv2.FaceDetectorYN.create(str(det), "", (320, 320), fid.DETECT_CONFIDENCE, 0.3, 5000)
        r = cv2.FaceRecognizerSF.create(str(rec), "") if rec.exists() else None
        return cv2, d, r

    def _run(self) -> None:
        try:
            cv2, det, rec = self._engine()
        except Exception as exc:
            self.error = str(exc)
            self.on_faces([])
            return
        from actions import face_id as fid
        import numpy as np
        known_t, known = 0.0, {}
        while not self._stop.is_set():
            time.sleep(0.25)
            with self._lock:
                frame, self._frame = self._frame, None
            if frame is None:
                continue
            if time.time() - known_t > 30:                 # enrolled people, re-read now and then
                known = {n: [np.array(s, dtype=np.float32).reshape(1, -1) for s in v] for n, v in fid._load_faces().items()}
                known_t = time.time()
            h, w = frame.shape[:2]
            try:
                det.setInputSize((w, h))
                _n, faces = det.detect(frame)
            except Exception:
                continue
            boxes = [] if faces is None else [f for f in faces]
            now = time.time()
            tracks = []
            for f in boxes:
                x, y, bw, bh = (float(v) for v in f[:4])
                box = (x / w, y / h, bw / w, bh / h)
                prev = max(self._tracks, key=lambda t: _iou(t["box"], box), default=None)
                t = dict(prev) if prev and _iou(prev["box"], box) > 0.25 else {"name": None, "score": 0.0, "seen": 0.0}
                t["box"] = box
                if rec is not None and known and now - t.get("seen", 0) > 1.5:
                    try:
                        emb = rec.feature(rec.alignCrop(frame, f))
                        best, score = None, 0.0
                        for name, samples in known.items():
                            for s in samples:
                                sc = float(rec.match(emb, s, cv2.FaceRecognizerSF_FR_COSINE))
                                if sc > score:
                                    best, score = name, sc
                        t["name"] = best if score >= fid.MATCH_THRESHOLD else None
                        t["score"], t["seen"] = score, now
                        if t["name"] and not t.get("detail"):
                            t["detail"] = _profile_line(t["name"])
                    except Exception:
                        pass
                tracks.append(t)
            self._tracks = tracks
            self.on_faces([dict(t) for t in tracks])


def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix, iy = max(0.0, min(ax + aw, bx + bw) - max(ax, bx)), max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / max(1e-9, aw * ah + bw * bh - inter)


def _profile_line(name: str) -> str:
    try:
        from actions import people
        spoken, _f, _r = people.summary(name)
        return " ".join(str(spoken).split())[:70]
    except Exception:
        return ""
