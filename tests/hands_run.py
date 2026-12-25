"""Gestures from photographs of real hands, through the real tracker.

    python tests/hands_run.py

A stand-in camera shows photographs moving the way a hand does. Everything
behind it is what Jarvis runs: capture thread, MediaPipe, pose reading, gesture
rules. The photographs are MediaPipe's own test pictures, fetched when needed.
"""
import json
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

from core import gestures as g

W, H = 1280, 720
PHOTOS = {"palms": "left_hands.jpg", "fist": "fist.jpg", "two": "victory.jpg", "thumb": "thumb_up.jpg", "point": "pointing_up.jpg"}


def photo(name: str):
    path = Path(tempfile.gettempdir()) / f"jarvis_test_{PHOTOS[name]}"
    if not path.exists():
        urllib.request.urlretrieve(f"https://storage.googleapis.com/mediapipe-assets/{PHOTOS[name]}", path)
    return cv2.imread(str(path))


def cut(img, light):
    """A hand and how solid it is, from a photo on a pale background."""
    if light:
        solid = (img.min(2) < 235).astype(np.float32)
    else:                                            # on a wall: skin has much more red than blue
        solid = ((img[..., 2].astype(int) - img[..., 0]) > 32).astype(np.float32)
        solid = cv2.morphologyEx(solid, cv2.MORPH_CLOSE, np.ones((9, 9)))
        solid = cv2.morphologyEx(solid, cv2.MORPH_OPEN, np.ones((5, 5)))
    return img, cv2.GaussianBlur(solid, (0, 0), 1)


PALMS = photo("palms")
LEFT = cut(PALMS[:, :350], True)                      # fingers up, thumb on its right
RIGHT = (LEFT[0][:, ::-1], LEFT[1][:, ::-1])
FIST, TWO = cut(photo("fist"), False), cut(photo("two"), False)
THUMB, POINT = cut(photo("thumb"), False), cut(photo("point"), False)


MEET = (900, 390)                                       # where the two fingertips are brought together


def pinching(hand):
    """The open hand with its index finger and thumb bent until they touch:
    there is no such photograph to be had. Rough to look at, but the tracker
    finds a hand in it with the thumb on the index finger."""
    k = 648 / hand[0].shape[0]                          # drawn at one size, so the joints are where they were measured
    img, solid = (cv2.resize(x, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC) for x in hand)
    ox, oy = W / 2 - img.shape[1] / 2, H / 2 - img.shape[0] / 2
    at = {n: np.array([x - ox, y - oy]) for n, (x, y) in
          {"thumb0": (782, 545), "thumb1": (894, 384), "index0": (711, 410), "index1": (788, 125)}.items()}
    size = (img.shape[1] + 120, img.shape[0])
    img, solid = (cv2.copyMakeBorder(x, 0, 0, 0, 120, cv2.BORDER_CONSTANT) for x in (img, solid))
    out, whole = img.astype(np.float32), solid.copy()
    bits = []
    meet = np.array(MEET, float) - (ox, oy)
    for a, b, width in ((at["thumb0"], at["thumb1"], 74), (at["index0"], at["index1"], 78)):
        way = (b - a) / np.linalg.norm(b - a)
        mask = np.zeros(solid.shape, np.float32)
        cv2.line(mask, tuple(int(v) for v in a), tuple(int(v) for v in b + way * 26), 1.0, width)
        angle = np.degrees(np.arctan2(*(meet - a)) - np.arctan2(*(b - a)))
        turn = cv2.getRotationMatrix2D((float(a[0]), float(a[1])), angle, float(np.linalg.norm(meet - a) / np.linalg.norm(b - a)))
        cut = cv2.dilate(mask, np.ones((3, 3)))
        bits.append((mask * solid, turn))
        whole *= 1 - cut
    for mask, turn in bits:
        m = cv2.warpAffine(mask, turn, size)
        out = out * (1 - m[..., None]) + cv2.warpAffine(img, turn, size) * m[..., None]
        whole = np.maximum(whole, m)
    return out.astype(np.uint8), whole


PINCH = pinching(LEFT)
PINCH_R = (PINCH[0][:, ::-1], PINCH[1][:, ::-1])
ROOM = cv2.GaussianBlur(np.random.default_rng(3).integers(60, 150, (H, W, 3), dtype=np.uint8), (0, 0), 60)

grain = np.random.default_rng(1).normal(0, 9, (H, W, 3)).astype(np.float32)
room = [lambda im: im]                                 # what the light does to the picture


def scene(*hands):
    """(picture, x, y, height, degrees): x and y as the user sees them, 0 to 1."""
    out = ROOM.astype(np.float32).copy()
    for (img, solid), x, y, height, turn in hands:
        k = height * H / img.shape[0]
        m = cv2.getRotationMatrix2D((img.shape[1] / 2, img.shape[0] / 2), -turn, k)
        m[0, 2] += x * W - img.shape[1] / 2
        m[1, 2] += y * H - img.shape[0] / 2
        a = cv2.warpAffine(solid, m, (W, H))[..., None]
        out = out * (1 - a) + cv2.warpAffine(img, m, (W, H)).astype(np.float32) * a
    return out.astype(np.uint8)[:, ::-1]                # the engine mirrors it back


class Camera:
    """Plays `play(seconds)`, `fps` pictures a second."""
    fps = 30

    def __init__(self):
        self.play, self.t0, self.next = lambda t: scene(), time.monotonic(), time.monotonic()

    def show(self, play, seconds):
        self.play, self.t0 = play, time.monotonic()
        time.sleep(seconds)

    def grab(self):
        self.next = max(self.next + 1 / self.fps, time.monotonic() - 0.05)
        time.sleep(max(0.0, self.next - time.monotonic()))
        return True

    def retrieve(self):
        return True, room[0](self.play(time.monotonic() - self.t0))

    def read(self):
        return self.grab() and self.retrieve()

    def release(self):
        pass


def ease(t, a, b, start, length):
    k = min(1.0, max(0.0, (t - start) / length))
    return a + (b - a) * k


def main() -> int:
    log, cam, bad = [], Camera(), []

    def note(*what):
        log.append((time.monotonic() - cam.t0, *what))
    eng = g.GestureEngine(on_gesture=lambda n, m: note(n, m.get("direction", "")), on_drag=lambda dx, dy: note("drag", round(dx, 3), round(dy, 3)),
                          on_dial=lambda kind, d: note(kind, d), on_hold=lambda n, on: note("fist", on),
                          on_resize=lambda r: note("resize", round(r, 3)), on_grip=lambda how, on: note("grip", how, on),
                          on_hand=lambda at: note("hand", at), on_twist=lambda a: note("twist", round(a, 3)),
                          on_mine=lambda mine: note("mine", mine.command))
    from core.my_gestures import Gesture, Store, Watcher
    own = Store(Path(tempfile.mkdtemp()) / "mine.json")
    for known in ("thumbs_up", "circle_right", "swipe_up", "wave"):
        own.put(Gesture(known, known, known=known))
    eng.mine = Watcher(run=lambda mine: note("mine", mine.command), things=own)
    eng._pose_model = None                               # the rules everyone starts with, not one person's training
    eng._open_camera = lambda _cv2: cam
    eng.enabled = True
    if not eng.start():
        print("HANDS FAILED:", eng.last_error)
        return 1
    end = time.time() + 60
    while not eng._grab_thread and time.time() < end:
        time.sleep(0.1)
        if eng.last_error:
            print("HANDS FAILED:", eng.last_error)
            return 1
    time.sleep(1)

    def act(name, play, seconds, want, never=()):
        cam.show(lambda t: scene(), 1.2)                 # an empty room in between
        time.sleep(1.2)
        log.clear()
        cam.show(play, seconds)
        cam.show(lambda t: scene(), 0.9)
        did = [e for e in log if e[1] != "hand"]
        hit = next((e for e in did if want(e)), None) if want else None
        seen = any(e[1] == "hand" and e[2] for e in log)
        odd = [e[1:] for e in did if e[1] in never]
        ok = (hit is not None if want else not did) and not odd
        print(f"HANDS {'ok  ' if ok else 'FAIL'} {name}: " + (f"after {hit[0]:.2f} s" if hit else "nothing fired") + ("" if seen else ", hand never seen")
              + (f"  all: {json.dumps([e[1:] for e in did][:12])}" if not ok else ""), flush=True)
        if not ok:
            bad.append(name)

    act("a palm held still does nothing", lambda t: scene((LEFT, .5, .5, .55, 0)), 2.0, None)
    def moves(where):
        act(where + "a palm swept right", lambda t: scene((LEFT, ease(t, .2, .8, .5, .45), .5, .5, 0)), 1.6,
            lambda e: e[1:] == ("dismiss", "right"), ("halt", "summon", "wake"))
        act(where + "a palm swept left", lambda t: scene((LEFT, ease(t, .8, .2, .5, .45), .5, .5, 0)), 1.6,
            lambda e: e[1:] == ("dismiss", "left"), ("halt", "summon", "wake"))
        act(where + "a palm pushed at the camera", lambda t: scene((LEFT, .5, .5, ease(t, .42, .95, .5, .35), 0)), 1.5,
            lambda e: e[1] == "halt", ("dismiss", "summon", "wake"))
        act(where + "two palms clapped", lambda t: scene((RIGHT, ease(t, .28, .475, .5, .35), .5, .5, 0), (LEFT, ease(t, .72, .525, .5, .35), .5, .5, 0)), 1.6,
            lambda e: e[1] == "summon", ("halt", "wake"))
    moves("")
    act("a fist held", lambda t: scene((FIST, .5, .5, .7, 0)), 1.5, lambda e: e[1:] == ("fist", True), ("halt", "summon", "wake", "dismiss"))
    act("two fingers slid up", lambda t: scene((TWO, .5, ease(t, .68, .4, .6, .8), .6, 0)), 2.0,
        lambda e: e[1:] == ("brightness", 1), ("halt", "summon", "wake", "dismiss", "fist"))
    act("two fingers slid down", lambda t: scene((TWO, .5, ease(t, .4, .68, .6, .8), .6, 0)), 2.0,
        lambda e: e[1:] == ("brightness", -1), ("halt", "summon", "wake", "dismiss", "fist"))

    def total(kind, at=2):
        return sum(e[at] for e in log if e[1] == kind)

    def need(ok, what):
        print(f"HANDS {'ok  ' if ok else 'FAIL'}   {what}", flush=True)
        if not ok:
            bad.append(what)
    quiet = ("halt", "summon", "wake", "dismiss", "fist", "grip", "volume", "brightness")
    act("own: a thumb up, held", lambda t: scene((THUMB, .5, .5, .7, 0)), 1.8, lambda e: e[1:] == ("mine", "thumbs_up"), quiet)
    act("own: a finger held still does nothing", lambda t: scene((POINT, .5, .5, .7, 0)), 1.6, None)
    act("own: a circle drawn with a finger", lambda t: scene(
        (POINT, .5 + .11 * np.sin(ease(t, 0, 2 * np.pi, .6, 1.0)), .5 - .11 * np.cos(ease(t, 0, 2 * np.pi, .6, 1.0)) * W / H, .6, 0)), 2.4,
        lambda e: e[1:] == ("mine", "circle_right"), quiet)
    act("own: a palm swept up", lambda t: scene((LEFT, .5, ease(t, .75, .3, .7, .3), .5, 0)), 1.8, lambda e: e[1:] == ("mine", "swipe_up"),
        ("halt", "summon", "dismiss", "wake"))
    act("own: a hand waved", lambda t: scene((LEFT, .5 + .1 * np.sin(max(0, t - .5) * 9), .5, .5, 0)), 2.6, lambda e: e[1:] == ("mine", "wave"),
        ("halt", "summon", "dismiss", "wake"))
    act("a quick pinch", lambda t: scene((PINCH if .6 < t < .85 else LEFT, .5, .5, .6, 0)), 1.5, lambda e: e[1] == "wake", ("grip", "halt", "dismiss"))
    act("pinch, move, stop, open", lambda t: scene((PINCH if .4 < t < 2.2 else LEFT, ease(t, .35, .65, 1.0, .7), .5, .6, 0)), 2.8,
        lambda e: e[1:] == ("grip", "one", True), ("wake", "halt", "dismiss", "resize"))
    moved, ends = total("drag"), [e[0] for e in log if e[1:] == ("grip", "one", False)]
    need(.2 < moved < .36, f"the orb was dragged with it ({moved:.2f} of .30)")
    need(len(ends) == 1 and ends[0] < 2.6, f"and let go once ({ends})")
    act("two pinches pulled apart", lambda t: scene((PINCH_R, ease(t, .36, .18, 1.0, .8), .5, .5, 0), (PINCH, ease(t, .64, .82, 1.0, .8), .5, .5, 0)), 2.2,
        lambda e: e[1:] == ("grip", "two", True), ("wake", "halt", "dismiss", "summon", "drag"))
    grown = float(np.prod([e[2] for e in log if e[1] == "resize"] or [1]))
    need(1.45 < grown < 2.0, f"the orb grew with them ({grown:.2f} of 1.71 times)")      # the fingertips lie outside the palms
    act("two pinches turned like a wheel", lambda t: scene(
        (PINCH_R, .5 - .22 * np.cos(ease(t, 0, .7, 1, .9)), .5 - .22 * np.sin(ease(t, 0, .7, 1, .9)) * W / H, .45, 0),
        (PINCH, .5 + .22 * np.cos(ease(t, 0, .7, 1, .9)), .5 + .22 * np.sin(ease(t, 0, .7, 1, .9)) * W / H, .45, 0)), 2.3,
        lambda e: e[1] == "twist", ("wake", "halt", "dismiss", "summon", "drag"))
    turned = total("twist")
    need(.45 < turned < .9, f"the reactor turned with them ({turned:.2f} of .70)")
    room[0] = lambda im: np.clip(im * .3 + grain, 0, 255).astype(np.uint8)
    cam.fps = 15                                         # what many webcams fall to when it is dim
    moves("in a dim room, ")
    act("in a dim room, a fist held", lambda t: scene((FIST, .5, .5, .7, 0)), 1.5, lambda e: e[1:] == ("fist", True))
    act("in a dim room, pinch and drag", lambda t: scene((PINCH if .4 < t < 2.2 else LEFT, ease(t, .35, .65, 1.0, .7), .5, .6, 0)), 2.8,
        lambda e: e[1:] == ("grip", "one", True), ("wake", "halt", "dismiss"))
    act("in a dim room, nobody there", lambda t: scene(), 2.0, None)
    eng.stop()
    print("HANDS", "FAILED: " + "; ".join(bad) if bad else "PASSED", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
