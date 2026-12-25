"""Train core/hand_shapes.py's network. Takes about a minute on a laptop, and runs only on numpy.

    python -m tools.train_hand_shapes hand_landmarks_data.csv keypoint.csv

hand_landmarks_data.csv: 25,675 hands from HaGRID (Kapitanov et al.; a variant of
CC BY-SA 4.0), as MediaPipe landmarks with 18 labels, from
github.com/sokaryy/hand-gesture-classification-hagrid. Not kept in this repository.
keypoint.csv: 4,787 hands from another camera, at every angle, from
github.com/kinivi/hand-gesture-recognition-mediapipe (Apache-2.0).
A part of each is kept out of the training and used to measure it.
"""
from __future__ import annotations

import argparse
import csv

import numpy as np

from core import hand_shapes as hs
from core.gesture_mlp import Net

LABEL = {"one": "point", "mute": "point", "peace": "two", "peace_inverted": "two", "two_up": "two", "two_up_inverted": "two",
         "three": "three", "three2": "gun", "four": "four", "palm": "palm", "stop": "palm", "stop_inverted": "palm",
         "fist": "fist", "ok": "ok", "call": "call", "rock": "rock", "like": "thumbs_up", "dislike": "thumbs_down"}


def turned(p, rng, most=45):
    t = np.radians(rng.uniform(-most, most))
    q = (p - p[0]) @ np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]])
    q = q * [rng.uniform(.6, 1.15) * rng.choice([-1, 1]), 1]              # turned away a little; either hand
    return (q + rng.normal(0, .015 * hs.size(p), q.shape)).astype(np.float32)


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("data")
    a.add_argument("more")
    a = a.parse_args()
    rng = np.random.default_rng(7)
    rows = list(csv.reader(open(a.data)))[1:]
    P = np.array([[float(v) for v in r[:-1]] for r in rows], np.float32).reshape(-1, 21, 3)[..., :2]
    y = np.array([LABEL[r[-1]] for r in rows])
    order = rng.permutation(len(P))
    test, learn = order[:4000], order[4000:]
    # The second set was filmed in runs, so its test part is the end of each run and not a random pick of neighbours.
    more = [r for r in csv.reader(open(a.more)) if r]
    P2 = np.array([r[1:] for r in more], np.float32).reshape(-1, 21, 2)
    y2 = np.array([("palm", "fist", "point", "ok")[int(r[0])] for r in more])
    late = np.concatenate([np.flatnonzero(y2 == n)[-(y2 == n).sum() // 4:] for n in ("palm", "fist", "point", "ok")])
    early = np.setdiff1d(np.arange(len(P2)), late)
    learn = np.concatenate([learn, len(P) + np.repeat(early, 2)])
    P, y = np.concatenate([P, P2]), np.concatenate([y, y2])
    names = [*sorted(set(y)), "none"]
    X, Y = [], []
    for i in learn:
        for _ in range(6):
            X.append(hs.features(turned(P[i], rng)))
            Y.append(names.index(y[i]))

    def between(pool):
        """A hand on its way from one shape to another, which is what most stray hands look like."""
        while True:
            i, j = rng.choice(pool, 2)
            if y[i] != y[j]:
                break
        p, q = (hs.outline(turned(P[k], rng)) for k in (i, j))
        if rng.random() < .5:                                              # finger by finger, not all at once
            t = np.repeat(rng.uniform(0, 1, 6), [1, 4, 4, 4, 4, 4])[:, None]
            t[1:] = np.where((t[1:] > .3) & (t[1:] < .7), t[1:], .5)
        else:
            t = rng.uniform(.38, .62)
        return (p * (1 - t) + q * t).astype(np.float32)
    for _ in range(20_000):
        X.append(hs.features(between(learn)))
        Y.append(len(names) - 1)
    X, Y = np.array(X), np.array(Y)
    mean, std = X.mean(0), np.maximum(X.std(0), 1e-3)
    net = Net.fresh(X.shape[1], 128, len(names), rng).fit((X - mean) / std, Y, rng, epochs=20)
    # One typical upright right hand of each shape, for the drawings in the Gestures panel.
    pure = {"point": "one", "two": "peace", "palm": "palm", "gun": "three2", "thumbs_up": "like", "thumbs_down": "dislike"}
    raw = np.array([r[-1] for r in rows])
    typical = []
    for n in names[:-1]:
        o = np.array([hs.outline(P[i]) for i in np.flatnonzero(raw == pure.get(n, n))[:500]])
        o[o[:, 5, 0] < o[:, 17, 0]] *= [-1, 1]
        typical.append(np.median(o, 0))
    hs.MODEL.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(hs.MODEL, W1=net.W1, b1=net.b1, W2=net.W2, b2=net.b2, mean=mean, std=std, labels=np.array(names),
                        typical=np.array(typical, np.float32))
    hs._net.cache_clear()

    got = [hs.read(P[i])[0] for i in test]
    print(f"held-out hands: {np.mean([g == y[i] for g, i in zip(got, test)]):.1%} right, "
          f"{np.mean([not g for g in got]):.1%} not sure, {np.mean([bool(g) and g != y[i] for g, i in zip(got, test)]):.1%} wrong")
    for n in names[:-1]:
        idx = [k for k, i in enumerate(test) if y[i] == n]
        bad = [got[k] for k in idx if got[k] and got[k] != n]
        print(f"  {n:12} {np.mean([got[k] == n for k in idx]):6.1%}  wrong {len(bad) / len(idx):5.1%}  {max(set(bad), key=bad.count) if bad else ''}")
    print(f"half-made shapes named anyway: {np.mean([bool(hs.read(between(test))[0]) for _ in range(2000)]):.1%}")
    for n in ("palm", "fist", "point", "ok"):
        g = [hs.read(P2[i])[0] for i in late if y2[i] == n]
        print(f"second camera, {n:6} {len(g):4} hands: {np.mean([x == n for x in g]):6.1%} right, "
              f"{np.mean([bool(x) and x != n for x in g]):5.1%} wrong")


if __name__ == "__main__":
    main()
