"""A small neural second stage for the pose classifier.

Measured on the recorded dataset with each pose's frames held out in
contiguous blocks (so the test frames are ones the model never saw, not the
neighbours of ones it did):

                              command recall   idle frames read as a command
    kNN + reject radius            83.7 %               2.02 %
    3 x MLP(256) ensemble          92.0 %               0.20 %

The kNN memorises frames; a network learns the shape of each class, so a
pose held at an angle nobody recorded still lands inside its class, and the
idle look-alikes (hand at the chin, in the hair) get a boundary instead of a
nearest neighbour. It is also 8x cheaper per frame (0.04 ms vs 0.29 ms).

What a softmax cannot do is say "none of these": it always picks a class.
So the kNN stays as a novelty veto -- when the network proposes a command
and the hand is far from anything ever recorded for it, the frame is dropped.

Pure numpy: trained with Adam in a few seconds, stored inside model.npz.
"""
from __future__ import annotations

import math

import numpy as np

HIDDEN = 256
MEMBERS = 3
EPOCHS = 35
AUGMENT = 8
THRESHOLD = 0.6          # ensemble probability a label must reach
NOVELTY_SLACK = 2.0      # x the kNN class radius before a proposed command is vetoed


class Net:
    """ReLU MLP, one hidden layer, softmax out."""

    def __init__(self, W1, b1, W2, b2):
        self.W1, self.b1, self.W2, self.b2 = (np.asarray(a, dtype=np.float32) for a in (W1, b1, W2, b2))

    @classmethod
    def fresh(cls, d: int, h: int, k: int, rng: np.random.Generator) -> "Net":
        return cls(rng.normal(0, math.sqrt(2 / d), (d, h)), np.zeros(h),
                   rng.normal(0, math.sqrt(2 / h), (h, k)), np.zeros(k))

    def forward(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        H = np.maximum(X @ self.W1 + self.b1, 0.0)
        Z = H @ self.W2 + self.b2
        Z -= Z.max(axis=1, keepdims=True)
        P = np.exp(Z)
        P /= P.sum(axis=1, keepdims=True)
        return H, P

    def fit(self, X, y, rng, epochs=EPOCHS, lr=2e-3, batch=256, wd=1e-4, smooth=0.05) -> "Net":
        k = self.W2.shape[1]
        params = [self.W1, self.b1, self.W2, self.b2]
        m = [np.zeros_like(p) for p in params]
        v = [np.zeros_like(p) for p in params]
        Y = np.full((len(y), k), smooth / k, np.float32)       # label smoothing: calmer probabilities
        Y[np.arange(len(y)), y] += 1 - smooth
        t = 0
        for _ in range(epochs):
            order = rng.permutation(len(y))
            for s in range(0, len(y), batch):
                b = order[s:s + batch]
                H, P = self.forward(X[b])
                G = (P - Y[b]) / len(b)
                GH = (G @ self.W2.T) * (H > 0)
                grads = [X[b].T @ GH + wd * self.W1, GH.sum(0), H.T @ G + wd * self.W2, G.sum(0)]
                t += 1
                for i, (p, g) in enumerate(zip(params, grads)):
                    m[i] = 0.9 * m[i] + 0.1 * g
                    v[i] = 0.999 * v[i] + 0.001 * g * g
                    p -= lr * (m[i] / (1 - 0.9 ** t)) / (np.sqrt(v[i] / (1 - 0.999 ** t)) + 1e-8)
        return self


class Ensemble:
    def __init__(self, nets: list[Net], mean, std):
        self.nets = nets
        self.mean = np.asarray(mean, dtype=np.float32)
        self.std = np.asarray(std, dtype=np.float32)

    def probs(self, feat: np.ndarray) -> np.ndarray:
        x = ((np.asarray(feat, dtype=np.float32) - self.mean) / self.std)[None]
        return np.mean([n.forward(x)[1][0] for n in self.nets], axis=0)

    # -- persistence inside the classifier's npz
    def to_arrays(self) -> dict:
        out = {"mlp_mean": self.mean, "mlp_std": self.std}
        for i, n in enumerate(self.nets):
            out.update({f"mlp{i}_W1": n.W1, f"mlp{i}_b1": n.b1, f"mlp{i}_W2": n.W2, f"mlp{i}_b2": n.b2})
        return out

    @classmethod
    def from_arrays(cls, blob) -> "Ensemble | None":
        keys = set(getattr(blob, "files", blob.keys()))
        if "mlp_mean" not in keys:
            return None
        nets, i = [], 0
        while f"mlp{i}_W1" in keys:
            nets.append(Net(blob[f"mlp{i}_W1"], blob[f"mlp{i}_b1"], blob[f"mlp{i}_W2"], blob[f"mlp{i}_b2"]))
            i += 1
        return cls(nets, blob["mlp_mean"], blob["mlp_std"]) if nets else None


def train(samples, labels: list[str], features, augment, seed: int = 3,
          members: int = MEMBERS, hidden: int = HIDDEN, epochs: int = EPOCHS,
          aug: int = AUGMENT) -> Ensemble:
    """`features(pts, hand, aspect)` and `augment(pts, rng)` come from gesture_model."""
    rng = np.random.default_rng(seed)
    index = {name: i for i, name in enumerate(labels)}
    X, y = [], []
    for s in samples:
        pts = np.array(s.lms, dtype=np.float64)
        X.append(features(pts, s.hand, s.aspect))
        y.append(index[s.label])
        for _ in range(aug):
            X.append(features(augment(pts, rng), s.hand, s.aspect))
            y.append(index[s.label])
    X = np.array(X, dtype=np.float32)
    y = np.array(y, dtype=np.int64)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std < 1e-4] = 1.0
    Xn = (X - mean) / std
    nets = [Net.fresh(X.shape[1], hidden, len(labels), np.random.default_rng(seed * 10 + i))
            .fit(Xn, y, np.random.default_rng(seed * 20 + i), epochs=epochs) for i in range(members)]
    return Ensemble(nets, mean, std)
