"""The hand as a mouse, windows in the hand, and the list of things a gesture can do: all on a made-up desktop."""
import math
import random
from types import SimpleNamespace

import numpy as np
import pytest

from core import desk as D
from core import gesture_actions as GA
from core import gestures as G
from core import hand_mouse as HM
from core import hand_shapes as shapes
from core import my_gestures as mg

W, H = 1920, 1080


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


class Desktop:
    """Stands in for core/win/hand_driver.py and writes down what it was told."""

    def __init__(self, screens=((0, 0, W, H),)):
        self.at, self.log, self.wheels = (900, 500), [], [0, 0]
        self.list = [{"full": s, "work": (s[0], s[1], s[2], s[3] - 40), "main": i == 0} for i, s in enumerate(screens)]
        self.win = {1: [300, 200, 800, 600], 2: [900, 100, 700, 500]}
        self.maxi, self.mini, self.back = set(), set(), []
        self.glass = {}

    def where(self): return self.at
    def pointer(self, x, y): self.at = (x, y)
    def button(self, b, down): self.log.append((b, "down" if down else "up", *self.at))
    def wheel(self, n, sideways=False): self.wheels[0 if sideways else 1] += n
    def hold(self, names, down): self.log.append((names, down))
    def tap(self, *names): self.log.append(names)
    def screens(self): return self.list
    def rect(self, h): return tuple(self.win[h])
    def edges(self, h): return (7, 0, 7, 7)
    def put(self, h, x, y, w=None, t=None, edge=()): self.win[h] = [round(x), round(y), *(self.win[h][2:] if w is None else (round(w), round(t)))]
    def maximised(self, h): return h in self.maxi
    def maximise(self, h): self.maxi.add(h)
    def minimise(self, h): self.mini.add(h)
    def restore(self, h): self.maxi.discard(h)
    def alive(self, h): return h in self.win
    def sizable(self, h): return True
    def remember(self, hs): self.back.append([(h, tuple(self.win[h])) for h in hs])
    def go_back(self): return self.back.pop() if self.back else []
    def front(self): return 1
    def focus(self, h): self.log.append(("focus", h))
    def open_windows(self): return [h for h in self.win if h not in self.mini]
    def opacity(self, h): return self.glass.get(h, 1.0)
    def set_opacity(self, h, v): self.glass[h] = v
    def on_top(self, h): return True
    def tab(self, h): return (100, 10, 200, 30)

    def under(self, x, y):
        return next((h for h, (l, t, w, k) in self.win.items() if l <= x < l + w and t <= y < t + k), None)

    def buttons(self): return [e[:2] for e in self.log if e[0] in ("left", "right", "middle")]


OPEN = dict(near=(.9, 1.0, 1.1, 1.2), arch=(1.8, 1.9, 1.8, 1.7))
PINCH = {0: dict(near=(.12, .7, .9, 1.0), arch=(1.2, 1.8, 1.8, 1.7), pinched=True), 1: dict(near=(.5, .12, .55, .8), arch=(1.5, 1.2, 1.8, 1.7)),
         2: dict(near=(.8, .5, .12, .45), arch=(1.8, 1.7, 1.2, 1.4)), 3: dict(near=(.9, .8, .5, .12), arch=(1.8, 1.8, 1.6, 1.2))}


class Rig:
    """A hand filmed 30 times a second over a desktop that moves 120 times a second."""

    def __init__(self, noise=0.0, **kw):
        self.os, self.clock = Desktop(**kw), Clock()
        self.desk = D.Desk(self.os, clock=self.clock, thread=False)
        self.states = []
        self.m = HM.HandMouse(self.desk, on_state=self.states.append)
        self.x, self.y, self.noise, self.rnd = .5, .3, noise, random.Random(4)
        self.m.set_on(True)

    def frame(self, other=None, **pose):
        views = {}
        if pose is not None and pose.get("gone") is None:
            n = lambda: self.rnd.gauss(0, self.noise) if self.noise else 0
            views[0] = HM.View(self.x + n(), self.y + n(), **{**OPEN, **pose})
        if other is not None:
            views[1] = other
        got = self.m.update(self.clock.t * 1000, views)
        for _ in range(4):
            self.clock.t += 1 / 120
            self.desk.step(1 / 120)
        return got

    def hold(self, ms, other=None, **pose):
        for _ in range(max(1, round(ms / 33.3))):
            self.frame(other, **pose)

    def go(self, dx, dy, ms, other=None, **pose):
        n = max(1, round(ms / 33.3))
        for _ in range(n):
            self.x += dx / n
            self.y += dy / n
            self.frame(other, **pose)


def test_an_open_hand_moves_the_pointer_and_nothing_jumps():
    r = Rig()
    r.hold(200)
    assert r.os.at == (900, 500), "the pointer leapt when the hand came into view"
    r.go(.1, 0, 300)
    r.hold(200)
    assert r.os.at[0] > 1050 and abs(r.os.at[1] - 500) < 3
    at = r.os.at
    r.hold(400, gone=True)
    r.x, r.y = .2, .5                                 # comes back somewhere else
    r.hold(200)
    assert r.os.at == at


def test_slow_is_fine_and_fast_reaches_the_other_side():
    slow, fast = Rig(), Rig()
    for r in (slow, fast):
        r.hold(200)
    slow.go(.03, 0, 1500), slow.hold(200)
    fast.go(.3, 0, 260), fast.hold(200)
    per_slow = (slow.os.at[0] - 900) / .03
    assert per_slow < W * .9, "a creeping hand is not precise"
    assert fast.os.at[0] >= W - 2, "one sweep does not reach the edge"


def test_a_still_hand_holds_the_pointer_still():
    r = Rig(noise=.0008)                              # one pixel of a 1280 camera
    r.hold(600)
    seen = []
    for _ in range(60):
        r.frame()
        seen.append(r.os.at)
    assert np.ptp([s[0] for s in seen]) <= 6 and np.ptp([s[1] for s in seen]) <= 6


def test_a_pinch_clicks_where_it_was_pointed_even_if_the_hand_dips():
    r = Rig()
    r.hold(400)
    at = r.os.at
    for near in (.7, .5):                             # the fingers close, and the hand sinks a little with them
        r.y += .002
        r.frame(near=(near, .9, 1, 1.1), arch=OPEN["arch"])
    r.y += .002
    r.hold(100, **PINCH[0])
    r.hold(150)
    assert r.os.buttons() == [("left", "down"), ("left", "up")]
    assert math.dist(r.os.log[0][2:], at) < 7 and r.os.log[0][2:] == r.os.log[1][2:]


def test_a_click_goes_down_in_the_very_picture_the_pinch_is_seen():
    r = Rig()
    r.hold(300)
    r.frame(**PINCH[0])
    assert r.os.buttons() == [("left", "down")]


def test_two_quick_pinches_land_on_the_same_spot():
    r = Rig()
    r.hold(300)
    r.hold(70, **PINCH[0])
    r.go(.004, .004, 130)
    r.hold(70, **PINCH[0])
    r.hold(100)
    spots = {e[2:] for e in r.os.log}
    assert r.os.buttons() == [("left", "down"), ("left", "up")] * 2 and len(spots) == 1


def test_a_held_pinch_drags_and_a_lost_picture_does_not_drop_it():
    r = Rig()
    r.hold(300)
    r.hold(70, **PINCH[0])
    r.go(.08, 0, 200, **PINCH[0])
    r.frame()                                         # the tracker loses the pinch once
    r.go(.08, 0, 200, **PINCH[0])
    assert r.os.buttons() == [("left", "down")] and r.os.at[0] > 1000
    r.hold(100)
    assert r.os.buttons() == [("left", "down"), ("left", "up")]


@pytest.mark.parametrize("finger,button", [(1, "right"), (3, "middle")])
def test_the_other_fingers_are_the_other_buttons(finger, button):
    r = Rig()
    r.hold(300)
    r.hold(200, **PINCH[finger])
    r.hold(150)
    assert r.os.buttons() == [(button, "down"), (button, "up")]


def test_a_closing_fist_is_no_button():
    r = Rig()
    r.hold(300)
    r.hold(300, near=(.35, .2, .3, .45), arch=(.9, .85, .85, .9), fist=True)
    r.hold(100, near=(.35, .2, .3, .45), arch=(.9, .85, .85, .9))
    assert r.os.buttons() == []


def test_two_fingers_scroll_and_a_flick_rolls_on():
    r = Rig()
    r.hold(300)
    at = r.os.at
    r.hold(120, scroll=True)
    r.go(0, -.12, 200, scroll=True)
    during = r.os.wheels[1]
    r.hold(1500)
    assert during < -200 and r.os.wheels[1] < during - 150 and r.os.at == at
    n = r.os.wheels[1]
    r.hold(500)
    assert r.os.wheels[1] == n, "it never came to rest"


def test_a_window_is_held_thrown_and_lands_on_the_half_it_was_thrown_to():
    r = Rig()
    r.os.at = (600, 400)
    r.hold(300)
    r.hold(120, **PINCH[2])
    r.go(.05, .02, 300, **PINCH[2])
    x = r.os.win[1][0]
    assert x > 330 and r.os.win[1][2:] == [800, 600] and not r.os.buttons()
    r.go(.25, 0, 170, **PINCH[2])
    r.hold(400)
    assert r.os.win[1] == [960, 0, 960, 1040]


def test_a_window_put_down_gently_stays():
    r = Rig()
    r.os.at = (600, 400)
    r.hold(300)
    r.hold(120, **PINCH[2])
    r.go(.06, 0, 500, **PINCH[2])
    r.hold(250, **PINCH[2])
    x = r.os.win[1][0]
    r.hold(400)
    assert abs(r.os.win[1][0] - x) < 6 and r.os.win[1][2:] == [800, 600]


def test_the_other_hand_stretches_the_window():
    r = Rig()
    r.os.at = (600, 400)
    r.hold(300)
    r.hold(120, **PINCH[2])
    r.go(.03, 0, 200, **PINCH[2])
    for k in range(10):
        r.frame(HM.View(.8 + k * .012, .3, **PINCH[0]), **PINCH[2])
    assert r.os.win[1][2] > 900 and r.os.win[1][3] > 650


@pytest.mark.parametrize("end", ["off", "gone", "locked", "camera"])
def test_nothing_stays_pressed(end):
    r = Rig()
    r.hold(300)
    r.go(.05, 0, 200, **PINCH[0])
    assert r.os.buttons()[-1] == ("left", "down")
    if end == "off":
        r.m.set_on(False)
    elif end == "gone":
        r.hold(400, gone=True)
    elif end == "locked":
        r.m.allowed = lambda: False
        r.hold(500, **PINCH[0])
    else:
        r.m.drop()
    assert r.os.buttons()[-1] == ("left", "up")


def test_the_real_mouse_takes_over_at_once():
    r = Rig()
    r.hold(300)
    r.go(.05, 0, 100, **PINCH[0])
    r.os.at = (50, 900)
    r.go(.05, 0, 70, **PINCH[0])
    r.os.at = (60, 910)
    r.go(.05, 0, 100, **PINCH[0])
    assert r.os.buttons()[-1] == ("left", "up") and r.states[-1].what == "away"
    assert r.os.at == (60, 910)
    r.hold(1600)
    r.go(.05, 0, 200)
    assert r.os.at[0] > 60, "the hand never got the pointer back"


def test_the_pointer_keeps_to_the_screens_there_are():
    r = Rig(screens=((0, 0, W, H), (W, 300, 1280, 720)))
    c = r.desk.cursor
    c.here()
    c.jump(W + 100, 20)
    assert r.os.at == (W - 1, 20) or r.os.at == (W + 100, 300)


# ── through the engine, from the 21 points ───────────────────────────────────

def seen(points):
    return [SimpleNamespace(x=float(x), y=float(y) * 16 / 9, z=0.0) for x, y in points]


def sign(name, at=(.5, .3), size=.12):
    p = np.asarray(shapes.typical(name), np.float32)[:, :2]
    p = p / shapes.size(p) * size
    return p - p[[5, 9]].mean(0) + np.array(at)


class Eng:
    def __init__(self, mouse=True, store=None):
        self.fired, self.dragged, self.followed = [], [], []
        self.e = G.GestureEngine(on_gesture=lambda n, m: self.fired.append(n), on_drag=lambda *a: self.dragged.append(a), on_resize=lambda r: None,
                                 on_dial=lambda *a: self.fired.append(a), on_follow=lambda g, what, at: self.followed.append((what, at)))
        self.e._pose_model = None
        self.r = Rig()
        self.r.m.set_on(mouse)
        self.e.mouse = self.r.m
        self.e.mine = mg.Watcher(things=store, follow=lambda g, what, at: self.followed.append((what, at))) if store else None

    def show(self, *hands, ms=300):
        for _ in range(max(1, round(ms / 33.3))):
            self.e._process(self.r.clock.t * 1000, [seen(h) for h in hands], 9 / 16, 1.0, handed=["Right"] * len(hands))
            for _ in range(4):
                self.r.clock.t += 1 / 120
                self.r.desk.step(1 / 120)


def test_real_points_point_and_click_and_the_orb_is_left_alone():
    r = Eng()
    r.show(sign("palm"), ms=400)
    for k in range(10):
        r.show(sign("palm", (.5 + k * .01, .3)), ms=33)
    assert r.r.os.at[0] > 950
    r.show(sign("ok", (.6, .3)), ms=200)
    r.show(sign("palm", (.6, .3)), ms=200)
    assert r.r.os.buttons() == [("left", "down"), ("left", "up")]
    assert not r.fired and not r.dragged, "the pinch also woke Jarvis or moved the orb"


def test_with_the_hand_mouse_off_a_pinch_still_wakes_jarvis():
    r = Eng(mouse=False)
    r.show(sign("palm"), ms=400)
    r.show(sign("ok"), ms=200)
    r.show(sign("palm"), ms=200)
    assert r.fired == ["wake"] and r.r.os.buttons() == []


# ── a sign that carries something ────────────────────────────────────────────

def test_a_held_sign_follows_the_hand_and_ends_when_it_opens(tmp_path):
    st = mg.Store(tmp_path / "m.json")
    st.put(mg.Gesture("Three", "Carry the window", known="three", action="carry_window"))
    r = Eng(mouse=False, store=st)
    r.show(sign("three"), ms=800)
    for k in range(15):
        r.show(sign("three", (.5 + k * .02, .3)), ms=33)
    r.show(sign("palm", (.8, .3)), ms=300)
    whats = [w for w, _a in r.followed]
    assert whats[0] == "start" and whats.count("start") == 1 and whats[-1] == "end" and whats.count("move") > 12
    assert r.followed[-2][1][0] - r.followed[0][1][0] > .2


def test_the_camera_going_away_ends_it(tmp_path):
    st = mg.Store(tmp_path / "m.json")
    st.put(mg.Gesture("Three", "Carry the window", known="three", action="carry_window"))
    r = Eng(mouse=False, store=st)
    r.show(sign("three"), ms=800)
    r.e._let_go()
    assert r.followed[-1][0] == "end"


def test_one_sign_does_different_things_in_different_programs(tmp_path):
    st, front, ran = mg.Store(tmp_path / "m.json"), ["Google Chrome"], []
    st.put(mg.Gesture("Rock", "Next tab", known="rock", action="next_tab", where="chrome"))
    st.put(mg.Gesture("Rock", "Next song", known="rock", action="next_track"))
    assert len(st.items) == 2
    w = mg.Watcher(lambda g: ran.append(g.action), st, front=lambda: front[0])
    t = 0
    for name in ("Google Chrome", "Spotify"):
        front[0] = name
        for _ in range(40):
            t += 33
            w.update(t, [{"points": sign("rock")}])
        for _ in range(50):
            t += 33
            w.update(t, [])
    assert ran == ["next_tab", "next_track"]


def test_a_repeating_sign_goes_on_while_it_is_held(tmp_path):
    st, ran = mg.Store(tmp_path / "m.json"), []
    st.put(mg.Gesture("Up", "Louder", known="thumbs_up", action="louder", repeat=True))
    w = mg.Watcher(lambda g: ran.append(1), st)
    for i in range(90):
        w.update(i * 33, [{"points": sign("thumbs_up")}])
    assert 4 <= len(ran) <= 7


def test_gestures_saved_before_actions_existed_still_load(tmp_path):
    (tmp_path / "m.json").write_text('{"gestures": [{"name": "Up", "command": "play my music", "known": "thumbs_up"}]}')
    g = mg.Store(tmp_path / "m.json").items[0]
    assert g.command == "play my music" and g.action == "" and not g.live


# ── where windows go ─────────────────────────────────────────────────────────

ONE = [{"full": (0, 0, W, H), "work": (0, 0, W, H - 40)}]
TWO = ONE + [{"full": (W, 0, W, H), "work": (W, 0, W, H)}]


@pytest.mark.parametrize("v,want", [((-4000, 0), ("to", (0, 0, 960, 1040))), ((4000, 0), ("to", (960, 0, 960, 1040))), ((0, -4000), ("maximise", (0, 0, W, 1040))),
                                    ((0, 4000), ("minimise", None)), ((3000, -3000), ("to", (960, 0, 960, 520))), ((900, 0), ("glide", None)), ((0, 0), ("stay", None))])
def test_a_throw_lands_where_it_points(v, want):
    assert D.landing((500, 200, 800, 600), *v, ONE) == want


def test_thrown_on_from_the_edge_it_goes_to_the_next_screen():
    what, where = D.landing((1100, 200, 800, 600), 5000, 0, TWO)
    assert what == "to" and W <= where[0] < 2 * W


def test_pushed_over_an_edge_and_let_go_it_takes_that_half():
    assert D.landing((-400, 200, 800, 600), 0, 0, ONE) == ("to", (0, 0, 960, 1040))
    assert D.landing((500, -120, 800, 600), 0, 0, ONE)[0] == "maximise"


@pytest.mark.parametrize("n", range(1, 13))
def test_tiled_windows_fit_and_do_not_overlap(n):
    rs = D.grid(n, (0, 0, W, H - 40))
    assert len(rs) == n
    for i, (x, y, w, h) in enumerate(rs):
        assert x >= 0 and y >= 0 and x + w <= W and y + h <= H - 40 and w > 200 and h > 150
        for a, b, c, d in rs[i + 1:]:
            assert x + w <= a or a + c <= x or y + h <= b or b + d <= y


# ── the list of actions ──────────────────────────────────────────────────────

def doer(**kw):
    o, clock = Desktop(**kw), Clock()
    d = D.Desk(o, clock=clock, thread=False)
    c = GA.Doer(d, ui=lambda name, value: c.shown.append((name, value)), command=lambda t: c.shown.append(("told", t)))
    c.shown, c.clock = [], clock
    return c


def settle(c, s=2.5):
    for _ in range(int(s * 120)):
        c.clock.t += 1 / 120
        c.desk.step(1 / 120)


def test_the_list_is_wide_and_every_row_is_whole():
    from pathlib import Path
    import theme
    assert len(GA.ACTIONS) > 250 and sum(a.live for a in GA.ACTIONS.values()) >= 25
    groups = {k for k, _n, _i in GA.GROUPS}
    names = [a.name for a in GA.ACTIONS.values()]
    assert len(set(names)) == len(names)
    for a in GA.ACTIONS.values():
        assert a.group in groups and callable(a.do) and (a.group == "live") == a.live
    for _k, _n, icon in GA.GROUPS:
        assert (Path(theme.ICONS) / f"{icon}.svg").exists(), icon


def test_every_shortcut_in_the_list_is_made_of_keys_windows_has():
    from core.win import input as winput
    pressed = []

    class Keys(Desktop):
        def tap(self, *names): pressed.append(names)
        def hold(self, names, down): pressed.append(tuple(names))
    c = doer()
    c.os.__class__ = Keys
    for a in GA.ACTIONS.values():
        if a.do.__qualname__.startswith(("keys.", "system_keys.")):
            a.do(c, "")
    assert len(pressed) >= 80
    for names in pressed:
        assert all(winput.key_code(n) is not None for n in names), names


@pytest.mark.parametrize("key", [k for k, a in GA.ACTIONS.items() if k.startswith(("snap_", "fx_", "screen_"))
                                 or k in ("maximise", "minimise", "next_screen", "bigger", "smaller", "tile", "cascade", "side_by_side", "main_and_rest", "swap",
                                          "move_round", "minimise_others", "minimise_all", "see_through", "undo_windows", "on_top")])
def test_window_actions_leave_windows_on_the_screen(key):
    c = doer(screens=((0, 0, W, H), (W, 0, W, H)))
    if key != "screen_off":
        GA.ACTIONS[key].do(c, "")
    settle(c)
    for x, y, w, h in c.os.win.values():
        assert -1 <= x and x + w <= 2 * W + 1 and -1 <= y and y < H - 60, (key, x, y, w, h)


def test_windows_come_back_from_a_dance_and_from_a_tiling():
    c = doer()
    before = {h: list(r) for h, r in c.os.win.items()}
    GA.ACTIONS["fx_orbit"].do(c, "")
    settle(c)
    assert c.os.win == before
    GA.ACTIONS["tile"].do(c, "")
    settle(c)
    assert c.os.win != before
    GA.ACTIONS["undo_windows"].do(c, "")
    settle(c)
    assert c.os.win == before


@pytest.mark.parametrize("key", [k for k, a in GA.ACTIONS.items() if a.live and k not in ("volume_slide", "app_volume_slide", "brightness_slide", "seek_slide")])
def test_everything_that_follows_the_hand_starts_moves_and_ends(key):
    import time
    c = doer()
    g = mg.Gesture("x", "x", known="three", action=key)
    c.follow(g, "start", (.5, .4))
    time.sleep(.06)                                   # the tab is looked for on another thread
    for i in range(30):
        time.sleep(.002)
        c.follow(g, "move", (.5 + i * .006, .4 - i * .006))
        c.clock.t += 1 / 30
        c.desk.step(1 / 30)
    assert c._live
    c.follow(g, "end", None)
    settle(c)
    assert not c._live
    assert c.os.log + c.shown or c.os.wheels != [0, 0] or c.os.at != (900, 500) or c.os.glass or c.os.win[1] != [300, 200, 800, 600] \
        or c.os.win[2] != [900, 100, 700, 500]
    held = [e for e in c.os.log if len(e) == 2 and isinstance(e[1], bool)]
    assert sum(1 if e[1] else -1 for e in held) == 0, "a key stayed down"
    clicks = [e for e in c.os.log if e[0] in ("left", "right", "middle") and len(e) == 4]
    assert sum(1 if e[1] == "down" else -1 for e in clicks) == 0, "a button stayed down"


def test_what_cannot_be_undone_asks_first(monkeypatch):
    from core import confirm
    asked = []
    monkeypatch.setattr(confirm, "request", lambda key, title, detail, run: asked.append(title) or "")
    c = doer()
    for key in ("shut_down", "restart_pc", "sign_out", "empty_bin", "close_all"):
        assert GA.ACTIONS[key].asks
        c.run(key)
    c.run("chain", "shut_down=")
    import time
    time.sleep(.2)
    assert len(asked) == 6


def test_nothing_runs_while_the_pc_is_locked():
    c = doer()
    c.allowed = lambda: False
    assert not c.run("minimise") and not c.os.mini
    c.follow(mg.Gesture("x", "x", known="three", action="carry_window"), "start", (.5, .5))
    assert not c._live


@pytest.mark.parametrize("said,first", [("move tab", "tab"), ("screen shot", "Screenshot"), ("throw window", "Carry the window"), ("full brightness", "Full brightness"),
                                        ("mute", "ound"), ("gravity", "drop"), ("reopen tab", "closed tab"), ("volum", "olume"), ("scrol", "croll")])
def test_searching_finds_it(said, first):
    assert any(first in a.name for a in GA.search(said)[:3]), [a.name for a in GA.search(said)[:5]]


def test_nonsense_finds_nothing():
    assert GA.search("qzxv wkjq") == []


def test_a_shortcut_written_by_hand():
    assert GA.shortcut("Ctrl + Shift + T") == ("ctrl", "shift", "t")
    with pytest.raises(ValueError):
        GA.shortcut("Ctrl + Banana")


def test_the_ready_made_set_is_sound():
    for sign_, key, _v in GA.STARTER:
        assert sign_ in mg.FREE and key in GA.ACTIONS
        assert not (GA.is_live(key) and sign_ in mg.moves.NAMES)


def test_spoken_gestures_use_a_direct_action_where_one_is_meant(tmp_path, monkeypatch):
    from actions import my_gestures as act
    st = mg.Store(tmp_path / "m.json")
    monkeypatch.setattr(mg, "_store", st)
    act.my_gestures({"action": "add", "gesture": "three fingers", "command": "carry the window"})
    act.my_gestures({"action": "add", "gesture": "thumbs up", "command": "play my liked songs on Spotify"})
    assert [(g.known, g.action) for g in st.items] == [("three", "carry_window"), ("thumbs_up", "")]
    assert "movement" in act.my_gestures({"action": "add", "gesture": "wave", "command": "carry the window"})


def test_the_form_picks_searches_and_chains(tmp_path):
    from hub_gestures import Form, GesturesPage
    done = []
    page = GesturesPage(lambda: None, lambda t: None, things=mg.Store(tmp_path / "m.json"), do=lambda k, v: done.append((k, v)))
    page.open_form()
    f = page._side.currentWidget()
    assert isinstance(f, Form)
    f._pick("rock")
    f._job.words.setText("carry window")
    f._job._picked(f._job.list.rows[0][3])
    assert f._job.key == "carry_window" and f._save.isEnabled()
    f._pick("wave")
    assert not f._save.isEnabled(), "a movement cannot carry anything"
    f._pick("rock")
    f._job.put("open_app")
    assert not f._save.isEnabled(), "no program was named"
    f._job._value.setText("Spotify")
    f._where.setText("Chrome")
    assert f._save.isEnabled()
    f._keep()
    g = page.things.items[0]
    assert (g.action, g.value, g.where, g.command) == ("open_app", "Spotify", "Chrome", "Open Spotify")
    page.open_form(g)
    f = page._side.currentWidget()
    f._job.put("chain", "open_app=Spotify")
    f._job._adding.put("snap_right")
    f._job._take_step()
    assert f._job.value == "open_app=Spotify\nsnap_right=" and "then" in f._job.text
    f._keep()
    page.add_starter()
    page.open_form()
    page._side.currentWidget()._job.words.setText("Say something kind")
    assert page._side.currentWidget()._job.text == "Say something kind"


def test_the_real_mouse_keeps_the_pointer_and_hands_it_over_without_a_jump():
    r = Rig()
    r.hold(300)
    r.go(.05, 0, 200)
    for k in range(60):                               # two seconds of a slow real mouse, while the hand moves too
        r.os.at = (r.os.at[0] - 5, r.os.at[1] + 4)
        r.x += .001 if k % 2 else -.001
        r.frame()
    at = r.os.at
    assert at[1] > 700, "the hand pulled the pointer away from the mouse"
    r.hold(1300)
    r.go(.02, 0, 200)
    assert 0 < math.dist(r.os.at, at) < 120, "the pointer leapt back to where the hand had left it"


def test_one_picture_costs_almost_nothing():
    """The camera's thread has 33 ms for a picture and the tracker takes most of it."""
    import time
    r = Rig()
    t = time.perf_counter()
    r.hold(6000)
    per = (time.perf_counter() - t) / 180 * 1000
    assert per < 5, f"{per:.1f} ms"


def test_real_hands_press_the_right_button():
    """Sixteen people's hands: the tracker's 21 points from short films of the ASL numbers 6 to 9, which are these very
    four pinches (Hugging Face, akasheroor/American-Sign-Language-Dataset, MIT). Points only, no pictures."""
    import gzip
    import json
    from pathlib import Path
    films = json.loads(gzip.decompress((Path(__file__).parent / "data" / "pinches.json.gz").read_bytes()))
    assert len(films) == 16
    for film in films:
        r, pressed = Eng(), []
        r.r.m.on_press = lambda k, x, y: pressed.append(k)
        for t, aspect, sides, hands in film["frames"]:
            r.r.clock.t = 100 + t / 1000
            r.e._process(r.r.clock.t * 1000, [[SimpleNamespace(x=x, y=y, z=0.0) for x, y in h] for h in hands], aspect, 1.0, handed=sides)
        assert pressed and set(pressed) == {film["finger"]}, (film["finger"], pressed)
