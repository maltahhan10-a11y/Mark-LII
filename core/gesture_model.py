"""A landmark pose classifier trained on your own reference frames.

`core.gestures` reads a hand geometrically: gap ratios, arch contrasts, palm
aspect, all fitted once against somebody else's camera. That works until the
hand turns. Side-on, a fist's thumb and index land close enough to pass the
pinch ceiling; a hand curled under a chin drifts through most of a signature
without meaning anything by it.

This module is the second opinion. It takes the same 21 landmarks MediaPipe
already produces, turns them into a pose signature that does not care where
the hand is, how big it is, or which hand it is, and matches that against
every reference frame you have recorded -- commands *and* the idle poses that
must never fire anything (see `core.gesture_poses`).

Three design choices are load bearing:

* **Landmarks, not pixels.** MediaPipe has already done the hard vision work
  and its landmarker is trained on far more hands than we will ever record.
  Classifying its output means a few hundred frames per pose is enough, where
  training on images would need tens of thousands.
* **Canonical space.** Every sample is mirrored to a right hand, centred on
  the wrist, rotated so the middle knuckle points up, and scaled by the palm.
  Two people making the same pose at different distances, angles and hand
  sizes land in the same place. The gross orientation is not thrown away --
  it comes back as four explicit features, because a hand hanging sideways at
  your side genuinely is different from one held up at the camera.
* **Rejection, not nearest-guess.** A nearest-neighbour classifier will always
  name a class, however wrong. Each class carries a radius fitted from its own
  training spread; a sample past it is reported as unknown, and an unknown
  hand drives nothing.

Pure numpy on purpose -- no sklearn, no torch. Matching one hand against
twenty thousand reference frames is about two million multiply-adds, which is
nothing next to the tracker itself.
"""
from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "config" / "gestures"
DATASET_FILE = DATA_DIR / "dataset.jsonl"
MODEL_FILE = DATA_DIR / "model.npz"
REFERENCE_DIR = DATA_DIR / "reference"

# MediaPipe's y is normalised against frame height and x against width, so a
# square-pixel measurement needs y multiplied by the frame aspect. 16:9 is the
# capture shape `core.gestures` asks the camera for.
DEFAULT_ASPECT = 9.0 / 16.0

# Landmark indices, named so the feature code reads like anatomy.
WRIST = 0
THUMB_TIP = 4
TIPS = (4, 8, 12, 16, 20)
MCPS = (2, 5, 9, 13, 17)
PIPS = (3, 6, 10, 14, 18)
MIDDLE_MCP = 9
INDEX_MCP = 5
PINKY_MCP = 17

FEATURE_VERSION = 2


# ── feature extraction ──────────────────────────────────────────────────────

def to_array(landmarks) -> np.ndarray:
    """Accept MediaPipe landmark objects or plain nested lists -> (21, 3)."""
    if isinstance(landmarks, np.ndarray):
        pts = landmarks.astype(np.float64, copy=True)
    elif landmarks and hasattr(landmarks[0], "x"):
        pts = np.array(
            [[lm.x, lm.y, getattr(lm, "z", 0.0) or 0.0] for lm in landmarks],
            dtype=np.float64,
        )
    else:
        pts = np.array(landmarks, dtype=np.float64)
    if pts.shape[0] != 21:
        raise ValueError(f"expected 21 landmarks, got {pts.shape[0]}")
    if pts.shape[1] == 2:  # z is optional; absent means flat
        pts = np.hstack([pts, np.zeros((21, 1))])
    return pts[:, :3]


def canonical(pts: np.ndarray, handedness: str = "Right",
              aspect: float = DEFAULT_ASPECT) -> tuple[np.ndarray, float, float]:
    """Mirror, centre, rotate and scale a hand into pose space.

    Returns the canonical points, the palm span in width units (how big the
    hand was) and the in-plane rotation that was removed (how it was held).
    Both of those are handed back rather than discarded: size stands in for
    distance from the camera, and rotation is most of what separates a
    deliberate signal from a hand resting somewhere.
    """
    pts = pts.copy()
    pts[:, 1] *= aspect                      # into isotropic width units
    if str(handedness).lower().startswith("l"):
        pts[:, 0] = -pts[:, 0]               # every hand becomes a right hand

    pts -= pts[WRIST]
    axis = pts[MIDDLE_MCP, :2]
    span = float(np.hypot(*axis))
    if span < 1e-6:
        span = 1e-6

    # Rotate so the wrist -> middle-knuckle axis points up. Image y grows
    # downward, so "up" is -y and the target angle is -pi/2.
    theta = math.atan2(axis[1], axis[0])
    turn = -math.pi / 2 - theta
    cos_t, sin_t = math.cos(turn), math.sin(turn)
    rot = np.array([[cos_t, -sin_t], [sin_t, cos_t]])
    out = pts.copy()
    out[:, :2] = pts[:, :2] @ rot.T
    out /= span
    return out, span, theta


def _seg(pts: np.ndarray, a: int, b: int) -> float:
    return float(np.linalg.norm(pts[a, :2] - pts[b, :2]))


def pose_features(landmarks, handedness: str = "Right",
                  aspect: float = DEFAULT_ASPECT) -> np.ndarray:
    """The signature a pose is matched on.

    Three blocks, concatenated:

    1. every canonical landmark (the shape itself),
    2. the ratios the geometric engine also uses -- pinch gap, finger
       extension, thumb abduction -- stated explicitly so the classifier does
       not have to rediscover them from raw coordinates,
    3. how the hand was held: in-plane rotation, palm size, and the depth
       spread that says whether the palm faces the camera or its edge does.
    """
    pts = to_array(landmarks)
    canon, span, theta = canonical(pts, handedness, aspect)

    # 1. shape. The wrist is the origin by construction, so it carries no
    #    information and is dropped. z is kept at half weight: MediaPipe's
    #    depth is relative and noisy, useful for palm orientation, not for
    #    fine shape.
    shape = np.concatenate([canon[1:, :2].ravel(), 0.5 * canon[:, 2]])

    # 2. the ratios, all in palm-span units so they survive distance changes.
    scaled = pts.copy()
    scaled[:, 1] *= aspect
    ratios: list[float] = []
    ratios += [_seg(scaled, THUMB_TIP, t) / span for t in (8, 12, 16, 20)]
    ratios += [_seg(scaled, t, m) / span for t, m in zip(TIPS, MCPS)]
    ratios += [
        _seg(scaled, t, WRIST) / max(_seg(scaled, m, WRIST), 1e-6)
        for t, m in zip(TIPS, MCPS)
    ]
    # Curl: tip-to-PIP over PIP-to-MCP. A straight finger is ~1, a folded one
    # collapses toward 0, and unlike the wrist-distance ratio above it holds
    # up when the finger points at the camera.
    ratios += [
        _seg(scaled, t, p) / max(_seg(scaled, p, m), 1e-6)
        for t, p, m in zip(TIPS, PIPS, MCPS)
    ]
    palm_w = _seg(scaled, INDEX_MCP, PINKY_MCP)
    ratios += [
        span / max(palm_w, 1e-6),                                  # palm aspect
        _seg(scaled, THUMB_TIP, PINKY_MCP) / max(_seg(scaled, 3, PINKY_MCP), 1e-6),
        _seg(scaled, THUMB_TIP, 13) / span,                        # thumb across palm
    ]

    # 3. how it was held. cos/sin keeps the +/-pi seam from reading as a
    #    jump; span_n is a rough distance proxy; the z spread separates a palm
    #    from its edge.
    z = pts[:, 2]
    held = [
        math.cos(theta), math.sin(theta),
        min(span * 6.0, 3.0),
        float(np.std(z) / max(span, 1e-6)),
        float((z[MIDDLE_MCP] - z[WRIST]) / max(span, 1e-6)),
    ]

    feat = np.concatenate([shape, np.array(ratios), np.array(held)])
    return np.nan_to_num(feat, nan=0.0, posinf=0.0, neginf=0.0)


FEATURE_DIM = pose_features(np.zeros((21, 3)) + np.linspace(0, 1, 21)[:, None]).size


# ── augmentation ────────────────────────────────────────────────────────────

def augment(pts: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """One plausible variant of a recorded hand.

    Recording is the expensive part -- a person has to sit there holding a
    pose -- so every captured frame is stretched into several. The four
    perturbations here are the ones a real hand actually produces between
    frames: it turns in the plane, it turns *about* the vertical axis (which
    is what foreshortens a pose and causes most of the misreads), it sits
    nearer or further, and the tracker jitters.
    """
    out = pts.copy()
    centre = out[WRIST].copy()
    out -= centre

    # yaw about the vertical axis, using MediaPipe's z -- this is the one that
    # teaches a pose what it looks like turned away from the camera.
    yaw = math.radians(rng.uniform(-18, 18))
    cy, sy = math.cos(yaw), math.sin(yaw)
    x, z = out[:, 0].copy(), out[:, 2].copy()
    out[:, 0] = cy * x + sy * z
    out[:, 2] = -sy * x + cy * z

    # in-plane rotation
    roll = math.radians(rng.uniform(-20, 20))
    cr, sr = math.cos(roll), math.sin(roll)
    x, y = out[:, 0].copy(), out[:, 1].copy()
    out[:, 0] = cr * x - sr * y
    out[:, 1] = sr * x + cr * y

    out *= rng.uniform(0.85, 1.18)                       # distance
    out += rng.normal(0.0, 0.004, out.shape)             # tracker jitter
    return out + centre


# ── dataset ─────────────────────────────────────────────────────────────────

@dataclass
class Sample:
    label: str
    hand: str
    aspect: float
    lms: list[list[float]]
    source: str = "capture"

    def to_json(self) -> str:
        return json.dumps({
            "label": self.label,
            "hand": self.hand,
            "aspect": round(self.aspect, 6),
            "source": self.source,
            "lms": [[round(v, 5) for v in p] for p in self.lms],
        })

    def features(self) -> np.ndarray:
        return pose_features(np.array(self.lms), self.hand, self.aspect)


def load_dataset(path: Path | None = None) -> list[Sample]:
    path = path or DATASET_FILE
    if not path.exists():
        return []
    out: list[Sample] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
            out.append(Sample(
                label=row["label"], hand=row.get("hand", "Right"),
                aspect=float(row.get("aspect", DEFAULT_ASPECT)),
                lms=row["lms"], source=row.get("source", "capture"),
            ))
        except Exception:
            continue  # a half-written line from an interrupted capture
    return out


def append_samples(samples: list[Sample], path: Path | None = None) -> int:
    path = path or DATASET_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for s in samples:
            fh.write(s.to_json() + "\n")
    return len(samples)


def replace_samples(labels, samples: list[Sample],
                    path: Path | None = None) -> tuple[int, int]:
    """Swap out every frame of `labels` for `samples`.

    Re-learning a pose means the old take was the problem, so it goes; the
    rest of the dataset is untouched. Returns (dropped, written).
    """
    path = path or DATASET_FILE
    drop = set(labels)
    keep = [s for s in load_dataset(path) if s.label not in drop]
    dropped = 0
    if path.exists():
        dropped = sum(1 for _ in path.read_text(encoding="utf-8").splitlines()
                      if _.strip()) - len(keep)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(s.to_json() + "\n" for s in keep), encoding="utf-8")
    return max(dropped, 0), append_samples(samples, path)


def counts(samples: list[Sample]) -> dict[str, int]:
    out: dict[str, int] = {}
    for s in samples:
        out[s.label] = out.get(s.label, 0) + 1
    return out


# ── the classifier ──────────────────────────────────────────────────────────

@dataclass
class PoseRead:
    """One frame's verdict."""

    label: str | None      # None = no class was close enough
    confidence: float      # share of the neighbour vote the winner took
    distance: float        # how far the nearest reference frame was
    raw_label: str         # the winner before the rejection radius applied

    @property
    def known(self) -> bool:
        return self.label is not None


class PoseClassifier:
    """Distance-weighted k-nearest-neighbours with a per-class reject radius."""

    def __init__(self, X: np.ndarray, y: np.ndarray, labels: list[str],
                 mean: np.ndarray, std: np.ndarray, radii: np.ndarray,
                 k: int = 9, meta: dict | None = None, mlp=None):
        self.X = np.ascontiguousarray(X, dtype=np.float32)
        self.y = np.asarray(y, dtype=np.int32)
        self.labels = list(labels)
        self.mean = np.asarray(mean, dtype=np.float32)
        self.std = np.asarray(std, dtype=np.float32)
        self.radii = np.asarray(radii, dtype=np.float32)
        self.k = int(min(k, len(self.y)))
        self.meta = meta or {}
        self._sq = (self.X ** 2).sum(axis=1)
        self.mlp = mlp                      # core.gesture_mlp.Ensemble, or None for kNN only

    # -- inference

    def classify(self, landmarks, handedness: str = "Right",
                 aspect: float = DEFAULT_ASPECT) -> PoseRead:
        feat = pose_features(landmarks, handedness, aspect)
        return self.classify_features(feat)

    def classify_features(self, feat: np.ndarray) -> PoseRead:
        if self.mlp is not None:
            return self._classify_mlp(feat)
        return self._classify_knn(feat)

    def _classify_mlp(self, feat: np.ndarray) -> PoseRead:
        """Network decides; the kNN only vetoes a command from a hand unlike anything recorded."""
        from core import gesture_mlp
        p = self.mlp.probs(feat)
        j = int(np.argmax(p))
        raw = self.labels[j]
        conf = float(p[j])
        label = raw if conf >= gesture_mlp.THRESHOLD else None
        distance = 0.0
        if label is not None and not label.startswith("not_"):
            near = self._classify_knn(feat).distance
            distance = near
            if near > float(self.radii[j]) * gesture_mlp.NOVELTY_SLACK:
                label = None
        return PoseRead(label, conf, distance, raw)

    def _classify_knn(self, feat: np.ndarray) -> PoseRead:
        f = ((np.asarray(feat, dtype=np.float32) - self.mean) / self.std)
        # |a-b|^2 expanded, so the whole reference set is one matrix-vector
        # product rather than a subtraction of the full matrix.
        d2 = self._sq - 2.0 * (self.X @ f) + float(f @ f)
        np.maximum(d2, 0.0, out=d2)

        k = self.k
        idx = np.argpartition(d2, k - 1)[:k] if k < d2.size else np.arange(d2.size)
        dist = np.sqrt(d2[idx])
        weights = 1.0 / (dist + 1e-3)

        votes = np.zeros(len(self.labels), dtype=np.float64)
        np.add.at(votes, self.y[idx], weights)
        best = int(np.argmax(votes))
        total = float(votes.sum()) or 1.0
        confidence = float(votes[best] / total)
        nearest = float(dist.min())

        raw = self.labels[best]
        # The radius is what lets the model say "nothing I have seen". A pose
        # it was never shown -- a hand holding scissors, a wave from across
        # the room -- lands far from every class and must not be forced into
        # the nearest one.
        label = raw if nearest <= self.radii[best] else None
        return PoseRead(label, confidence, nearest, raw)

    # -- persistence

    def save(self, path: Path | None = None) -> Path:
        path = path or MODEL_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        extra = self.mlp.to_arrays() if self.mlp is not None else {}
        np.savez_compressed(
            path, X=self.X, y=self.y, mean=self.mean, std=self.std,
            radii=self.radii, labels=np.array(self.labels, dtype=object),
            meta=np.array(json.dumps({**self.meta, "k": self.k,
                                      "feature_version": FEATURE_VERSION,
                                      "mlp_members": len(self.mlp.nets) if self.mlp else 0})),
            **extra,
        )
        return path

    @classmethod
    def load(cls, path: Path | None = None) -> "PoseClassifier | None":
        path = path or MODEL_FILE
        if not path.exists():
            return None
        try:
            blob = np.load(path, allow_pickle=True)
            meta = json.loads(str(blob["meta"]))
            if meta.get("feature_version") != FEATURE_VERSION:
                print(
                    f"[Gestures] Pose model at {path.name} was built with "
                    f"feature layout v{meta.get('feature_version')}, this build "
                    f"speaks v{FEATURE_VERSION}. Retrain with: "
                    "python tools/gesture_trainer.py train"
                )
                return None
            from core.gesture_mlp import Ensemble
            return cls(
                X=blob["X"], y=blob["y"], labels=[str(v) for v in blob["labels"]],
                mean=blob["mean"], std=blob["std"], radii=blob["radii"],
                k=int(meta.get("k", 9)), meta=meta, mlp=Ensemble.from_arrays(blob),
            )
        except Exception as exc:
            print(f"[Gestures] Could not load pose model: {exc}")
            return None


# The reference set is scanned in full for every hand, every frame, on the
# camera thread -- and that thread shares an interpreter with the audio
# callback. Measured on an M5 Air: 27k vectors costs 0.24 ms per hand, 109k
# costs 1.05 ms, 218k costs 3.17 ms and scans 77 MB. The archive on disk may
# grow without limit; what gets loaded into the classifier must not.
VECTOR_BUDGET = 45_000     # reference vectors the classifier is allowed
PER_LABEL_CAP = 700        # newest real frames kept per label at train time


def budget(samples: list[Sample], augment_factor: int) -> tuple[list[Sample], int]:
    """Trim to the newest frames per label and pick an augmentation factor.

    Two things happen as a pose is re-learned month after month. The archive
    grows, which is the point -- more angles, more lighting, more of how the
    hand actually behaves. And synthetic variants stop earning their place:
    augmentation exists to stand in for real variety, so the more real frames
    a class has, the fewer copies of each it needs. Scaling the factor down
    as the data grows therefore keeps the classifier fast *and* makes it
    better, because a real frame beats a jittered one every time.
    """
    by_label: dict[str, list[Sample]] = {}
    for s in samples:                       # load_dataset preserves file order,
        by_label.setdefault(s.label, []).append(s)   # so this is oldest-first

    kept: list[Sample] = []
    for label, rows in by_label.items():
        kept.extend(rows[-PER_LABEL_CAP:])  # newest wins: your hands, now

    if not kept:
        return kept, augment_factor
    # Largest factor that fits the budget, never above what was asked for.
    fits = max(0, int(VECTOR_BUDGET / len(kept)) - 1)
    return kept, max(0, min(augment_factor, fits))


def train(samples: list[Sample], k: int = 9, augment_factor: int = 6,
          reject_percentile: float = 98.0, reject_slack: float = 1.5,
          seed: int = 7, apply_budget: bool = True, mlp: bool = True) -> PoseClassifier:
    """Fit the reference set. Augmentation happens here, not at capture time.

    Keeping the raw landmarks in the dataset and deriving features at train
    time means the feature layout can change, or the augmentation can be
    retuned, without anyone having to sit in front of a camera again.
    """
    if not samples:
        raise ValueError("no samples -- capture some first")

    if apply_budget:
        samples, augment_factor = budget(samples, augment_factor)

    rng = np.random.default_rng(seed)
    labels = sorted({s.label for s in samples})
    index = {name: i for i, name in enumerate(labels)}

    feats: list[np.ndarray] = []
    ys: list[int] = []
    # Which captured frame each reference vector came from. Needed for the
    # radius below: a frame's own augmented copies are near-duplicates of it,
    # and measuring against them would fit a radius far tighter than any
    # genuinely new frame could meet.
    family: list[int] = []
    for fam, s in enumerate(samples):
        pts = np.array(s.lms, dtype=np.float64)
        feats.append(pose_features(pts, s.hand, s.aspect))
        ys.append(index[s.label])
        family.append(fam)
        for _ in range(max(augment_factor, 0)):
            feats.append(pose_features(augment(pts, rng), s.hand, s.aspect))
            ys.append(index[s.label])
            family.append(fam)

    X = np.array(feats, dtype=np.float32)
    y = np.array(ys, dtype=np.int32)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std < 1e-4] = 1.0
    X = (X - mean) / std

    # Per-class radius: how far a *new* frame of this pose can be expected to
    # land from the reference set. Measured by taking each captured frame and
    # asking how far it sits from the nearest reference vector that did not
    # come from it -- which is exactly the question asked at run time, when
    # the hand in front of the camera has never been seen before.
    #
    # A class recorded across many angles and distances earns a wide radius
    # honestly; one recorded as a single held pose gets a tight one, and
    # rightly stops recognising itself the moment it is held differently.
    fam = np.array(family)
    originals = np.array([i * (augment_factor + 1) for i in range(len(samples))])
    radii = np.zeros(len(labels), dtype=np.float32)
    for i in range(len(labels)):
        rows_mask = y == i
        rows = X[rows_mask]
        rows_fam = fam[rows_mask]
        probes = originals[np.array([index[s.label] for s in samples]) == i]
        if len(rows) < 2 or len(probes) == 0:
            radii[i] = 1e9
            continue
        if len(probes) > 400:            # plenty for a percentile
            probes = rng.choice(probes, size=400, replace=False)
        nn = []
        for pi in probes:
            d2 = ((rows - X[pi]) ** 2).sum(axis=1)
            d2[rows_fam == fam[pi]] = np.inf     # skip its own family
            nn.append(math.sqrt(float(d2.min())))
        radii[i] = float(np.percentile(nn, reject_percentile) * reject_slack)

    meta = {
        "labels": labels,
        "counts": counts(samples),
        "augment_factor": augment_factor,
        "reject_percentile": reject_percentile,
        "reject_slack": reject_slack,
        "dim": int(X.shape[1]),
    }
    ens = None
    if mlp and len(labels) >= 2:
        from core import gesture_mlp
        ens = gesture_mlp.train(samples, labels, pose_features, augment)
        meta["mlp"] = {"members": len(ens.nets), "hidden": gesture_mlp.HIDDEN,
                       "threshold": gesture_mlp.THRESHOLD}
    return PoseClassifier(X, y, labels, mean, std, radii, k=k, meta=meta, mlp=ens)


def evaluate(samples: list[Sample], model: PoseClassifier) -> dict:
    """Score the model on the *unaugmented* captures.

    The augmented copies are in the reference set, so a captured frame is
    never its own nearest neighbour here -- but its six variants are, which
    flatters the score. Treat this as a confusion map, not an accuracy claim:
    the pairs it names (fist read as pinch, chin read as fist) are what the
    next capture round should target.
    """
    if not samples:
        return {"n": 0, "accuracy": 0.0, "confusion": {}, "per_class": {}}

    confusion: dict[str, dict[str, int]] = {}
    per_class: dict[str, list[int]] = {}
    correct = 0
    for s in samples:
        read = model.classify_features(s.features())
        got = read.label or "unknown"
        confusion.setdefault(s.label, {})
        confusion[s.label][got] = confusion[s.label].get(got, 0) + 1
        hit = int(got == s.label)
        correct += hit
        bucket = per_class.setdefault(s.label, [0, 0])
        bucket[0] += hit
        bucket[1] += 1

    return {
        "n": len(samples),
        "accuracy": correct / len(samples),
        "confusion": confusion,
        "per_class": {k: (v[0], v[1]) for k, v in per_class.items()},
    }


# ── temporal smoothing ──────────────────────────────────────────────────────

class PoseVoter:
    """Turns per-frame reads into a stable label.

    A single frame is never enough. The tracker drops landmarks, a hand passes
    through shapes on its way elsewhere, and one stray frame calling a resting
    hand a pinch is exactly the failure this whole layer exists to stop. A
    label has to win a majority of a short window before it is believed, and
    the previous label stands until it does.
    """

    def __init__(self, window: int = 5, need: int = 3, min_confidence: float = 0.55):
        self.window = window
        self.need = need
        self.min_confidence = min_confidence
        self._reads: deque[str] = deque(maxlen=window)
        self.label: str | None = None
        self.confidence: float = 0.0

    def push(self, read: PoseRead) -> str | None:
        name = read.label if (read.known and read.confidence >= self.min_confidence) \
            else "__unknown__"
        self._reads.append(name)

        tally: dict[str, int] = {}
        for r in self._reads:
            tally[r] = tally.get(r, 0) + 1
        winner, votes = max(tally.items(), key=lambda kv: kv[1])
        if votes >= self.need:
            self.label = None if winner == "__unknown__" else winner
            self.confidence = read.confidence
        return self.label

    def reset(self) -> None:
        self._reads.clear()
        self.label = None
        self.confidence = 0.0
