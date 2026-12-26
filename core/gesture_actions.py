"""Everything a gesture can do, one row each.

A row is carried out here and now: a call into Windows, a key, or something that
follows the hand. No model is asked and nothing is typed on the user's behalf that
they did not choose. What cannot be a row is said in words: a gesture may also hold
any command, which goes the way a typed one does.

    A(key, group, name, how to do it, other words people use for it)

`live` rows go on for as long as the sign is held (core/gesture_live.py). Rows with
`needs` ask for something when they are picked: a program, a site, keys, text.
`asks` rows cannot be undone, so Jarvis shows them and waits for a yes
(core/confirm.py), however sure the camera was.
"""
from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from core import desk as D
from core import gesture_live as L

GROUPS = (("live", "Follows your hand", "move"), ("mouse", "Mouse", "mouse-pointer-2"), ("windows", "Windows", "app-window"),
          ("apps", "Apps", "layout-grid"), ("tabs", "Browser and tabs", "globe"), ("desktops", "Desktops", "layers"),
          ("screen", "Screen", "monitor"), ("effects", "Animations", "sparkles"), ("media", "Sound and media", "volume-2"),
          ("edit", "Writing and editing", "pencil"), ("files", "Files", "folder"), ("capture", "Screenshots", "camera"),
          ("jarvis", "Jarvis", "bot"), ("pc", "This PC", "cpu"), ("own", "Your own", "user-round"))


@dataclass(frozen=True)
class Action:
    key: str
    group: str
    name: str
    do: Callable
    words: str = ""
    needs: str = ""              # what to ask for when it is picked
    hint: str = ""               # an example of that
    live: bool = False
    asks: str = ""               # what cannot be undone about it
    slow: bool = False           # may take a while: never in the way of the next gesture


ACTIONS: dict[str, Action] = {}


def A(key, group, name, do, words="", **kw) -> None:
    ACTIONS[key] = Action(key, group, name, do, words, **kw)


# ── ways of doing ────────────────────────────────────────────────────────────

def keys(*names):
    """A shortcut for the program the user is working in."""
    def go(c, _v):
        c.to_front()
        c.os.tap(*names)
    return go


def system_keys(*names):
    return lambda c, _v: c.os.tap(*names)


def ui(name, value=None):
    return lambda c, _v: c.ui(name, value)


def words(text):
    return lambda c, _v: c.command(text)


def on_front(fn):
    """`fn(c, window)` with the window the user is working in."""
    def go(c, _v):
        hwnd = c.os.front()
        if hwnd is None:
            return "no window is open"
        return fn(c, hwnd)
    return go


def snap(zone):
    return on_front(lambda c, h: c.desk.place(h, zone))


def setting(name, *args):
    def go(_c, _v):
        from core.win import settings
        return getattr(settings, name)(*args)
    return go


def start(target):
    def go(_c, _v):
        import os
        os.startfile(target)
    return go


# windows ---------------------------------------------------------------------

def _all(c):
    return c.os.open_windows()


def _screen_of(c, hwnd):
    s = c.os.screens()
    return s[D.home(c.os.rect(hwnd), s)]["work"]


def _maximise(c, h):
    if c.os.maximised(h):
        c.os.restore(h)
        return "back to its size"
    c.os.remember([h])
    c.os.maximise(h)


def _each_screen(c, layout):
    screens = c.os.screens()
    by: dict[int, list] = {}
    for h in _all(c):
        by.setdefault(D.home(c.os.rect(h), screens), []).append(h)
    c.desk.send([p for i, hs in by.items() for p in zip(hs, layout(len(hs), screens[i]["work"]))], took=.32)


def _side_by_side(c, _v):
    two = _all(c)[:2]
    if not two:
        return "no window is open"
    w = _screen_of(c, two[0])
    c.desk.send(list(zip(two, (D.zone("left", w), D.zone("right", w)))), took=.26)


def _main_and_rest(c, _v):
    hs = _all(c)[:5]
    if not hs:
        return "no window is open"
    x, y, w, h = _screen_of(c, hs[0])
    if len(hs) == 1:
        return c.desk.place(hs[0], "full")
    side = len(hs) - 1
    c.desk.send([(hs[0], (x, y, round(w * .64), h))] +
                [(k, (x + round(w * .64), y + round(i * h / side), w - round(w * .64), round(h / side))) for i, k in enumerate(hs[1:])], took=.3)


def _swap(c, _v):
    two = _all(c)[:2]
    if len(two) == 2:
        c.desk.send([(two[0], c.os.rect(two[1])), (two[1], c.os.rect(two[0]))], took=.3)


def _around(c, _v):
    hs = [h for h in _all(c) if not c.os.maximised(h)]
    rs = [c.os.rect(h) for h in hs]
    if len(hs) > 1:
        c.desk.send(list(zip(hs, rs[1:] + rs[:1])), took=.38)


def _other_screen(dx, dy=0):
    def go(c, h):
        s = c.os.screens()
        i = D.home(c.os.rect(h), s)
        j = D.beside(i, dx, dy, s) if dx or dy else ((i + 1) % len(s) if len(s) > 1 else None)
        if j is None:
            return "there is no other screen that way"
        big = c.os.maximised(h)
        c.desk.send([(h, D.moved_to(c.os.rect(h), s[i]["work"], s[j]["work"]))], took=.26, then=(lambda: c.os.maximise(h)) if big else None)
    return on_front(go)


def _size(by):
    def go(c, h):
        x, y, w, t = c.os.rect(h)
        a = _screen_of(c, h)
        nw, nh = max(320, min(a[2], w * by)), max(220, min(a[3], t * by))
        nx, ny = max(a[0], min(a[0] + a[2] - nw, x + (w - nw) / 2)), max(a[1], min(a[1] + a[3] - nh, y + (t - nh) / 2))
        c.desk.send([(h, (round(nx), round(ny), round(nw), round(nh)))], took=.16)
    return on_front(go)


def _minimise_others(c, h):
    c.os.remember([x for x in _all(c) if x != h])
    for x in _all(c):
        if x != h:
            c.os.minimise(x)


def _minimise_all(c, _v):
    hs = _all(c)
    c.os.remember(hs)
    for h in hs:
        c.os.minimise(h)


def _on_top(c, h):
    return "stays on top" if c.os.on_top(h) else "no longer on top"


def _see_through(c, h):
    now = c.os.opacity(h)
    c.os.set_opacity(h, 1.0 if now < .95 else .72)
    return "solid again" if now < .95 else "see-through"


def _undo_windows(c, _v):
    back = c.os.go_back()
    if back:
        c.desk.send(back, took=.3, remember=False)


def _next_window(step):
    def go(c, _v):
        hs = _all(c)
        if len(hs) > 1:
            if step > 0:
                c.os.to_back(hs[0])
                c.os.focus(hs[1])
            else:
                c.os.focus(hs[-1])
    return go


def _same_app(c, _v):
    from core.win import windows
    hs = _all(c)
    if hs:
        me = windows.pid_of(hs[0])
        last = next((h for h in reversed(hs[1:]) if windows.pid_of(h) == me), None)
        if last is None:
            return "it has one window"
        c.os.focus(last)


def _dance(path, took=1.3):
    return lambda c, _v: c.desk.add(L.Dance(c.desk, _all(c), path, took))


# apps ------------------------------------------------------------------------

def _open_app(c, name):
    from core.win import apps
    ok, label = apps.launch(name)
    return label if ok else f"I cannot find {name}"


def _toggle_app(c, name):
    """In front: put it away. Anywhere else: bring it, or open it."""
    from core.win import windows
    w, front = windows.find(name), c.os.front()
    if w is not None and w.hwnd == front:
        c.os.minimise(w.hwnd)
        return
    return _open_app(c, name)


def _close_app(c, name):
    from core.win import apps
    return None if apps.close(name) else f"{name} is not open"


def _restart_front(c, _v):
    from core.win import windows
    w = windows.working()
    if w is None:
        return "no window is open"
    name, exe = windows.app_name(w), windows.exe_of(w.pid)
    windows.close(w.hwnd)
    end = time.monotonic() + 20                       # it may ask to save first
    while c.os.alive(w.hwnd):
        if time.monotonic() > end:
            return f"{name} is still open"
        time.sleep(.1)
    time.sleep(.4)
    import os
    if exe:
        os.startfile(exe)
    return f"{name} restarted"


def _again(c, _v):
    """Another window of the program in front."""
    from core.win import windows
    w = windows.working()
    exe = windows.exe_of(w.pid) if w else ""
    if exe:
        import os
        os.startfile(exe)


def _taskbar(n):
    return system_keys("win", str(n))


# tabs ------------------------------------------------------------------------

def _open_site(c, value):
    import webbrowser

    from core.fast import links
    v = value.strip()
    url = links.HOMES.get(v.lower()) or (v if "://" in v else f"https://{v}" if "." in v else links.search("google", v))
    webbrowser.open(url)


def _copy_tab(c, _v):
    c.to_front()
    c.os.tap("ctrl", "l")
    c.os.tap("alt", "enter")                          # the address again, in a new tab: Chrome, Edge and Firefox alike


def _tab_out(c, h):
    """Pull the open tab into a window of its own, the way a hand on the mouse would."""
    r = c.os.tab(h)
    if r is None:
        return "no tab here"
    cur = c.desk.cursor
    was = cur.here()
    x, y = r[0] + min(60, r[2] / 2), r[1] + r[3] / 2
    c.os.focus(h)
    cur.jump(x, y)
    cur.press("left")
    try:
        for i in range(1, 19):
            cur.jump(x + i * 2, y + i * 11)
            time.sleep(.012)
    finally:
        cur.release()
    cur.jump(*was)


# sound and media -------------------------------------------------------------

def _media(action):
    def go(c, _v):
        from core.win import system
        if not system.media(action):
            c.os.tap({"toggle": "playpause", "next": "nexttrack", "previous": "prevtrack"}.get(action, "playpause"))
    return go


def seek(seconds):
    def go(c, _v=None):
        from core.win import system
        now = system.now_playing()
        if not now or not system.media("seek", now["position"] + seconds):
            c.to_front()
            c.os.tap("right" if seconds > 0 else "left")
    return go


def _volume(by):
    def go(c, _v):
        from core.win import system
        v = system.set_volume(system.get_volume() + by)
        c.ui("level", ("Volume", v))
    return go


def _volume_to(c, value):
    from core.win import system
    c.ui("level", ("Volume", system.set_volume(float("".join(ch for ch in value if ch.isdigit()) or 50))))


def _mute(c, _v):
    from core.win import system
    return "sound off" if system.set_mute(None) else "sound on"


def _sessions(c):
    """The sound of the program in front."""
    from core.win import windows
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    from pycaw.pycaw import AudioUtilities
    w = windows.working()
    exe = windows.exe_of(w.pid).lower().rsplit("\\", 1)[-1] if w else ""
    return [s.SimpleAudioVolume for s in AudioUtilities.GetAllSessions() if s.Process and s.Process.name().lower() == exe]


def _app_get(c):
    s = _sessions(c)
    if not s:
        raise RuntimeError("this program makes no sound")
    return s[0].GetMasterVolume() * 100


def _app_put(c, v):
    for s in _sessions(c):
        s.SetMasterVolume(v / 100, None)


def _app_mute(c, _v):
    s = _sessions(c)
    if not s:
        return "this program makes no sound"
    off = not s[0].GetMute()
    for x in s:
        x.SetMute(int(off), None)
    return "this program is silent" if off else "this program has its sound back"


def _mic(c, _v):
    from core.win import system
    ep = system._endpoint(capture=True)
    off = not ep.GetMute()
    ep.SetMute(int(off), None)
    return "microphone off for every program" if off else "microphone on"


# the screen ------------------------------------------------------------------

def _bright(by=None, to=None):
    def go(c, _v):
        from core.win import system
        v = system.set_brightness(to if to is not None else (system.get_brightness() or 50) + by)
        if v is None:
            return "no display here lets Windows change its brightness"
        c.ui("level", ("Brightness", v))
    return go


def _clean_desktop(c, _v):
    from core.win import arrange
    return "desktop icons shown" if arrange.desktop_icons() else "desktop icons hidden"


# writing ---------------------------------------------------------------------

def _type(c, text):
    from core.win import input as winput
    c.to_front()
    winput.type_text(text)


def _paste_plain(c, _v):
    from core.win import clipboard
    text = clipboard.get_text()
    if not text:
        return "nothing copied"
    c.to_front()
    clipboard.set_text(text)                          # as text only: the fonts and colours stay behind
    c.os.tap("ctrl", "v")


def _shortcut(c, value):
    names = shortcut(value)
    c.to_front()
    c.os.tap(*names)


def _date(c, _v):
    _type(c, time.strftime("%d %B %Y").lstrip("0"))


def _look_up(c, _v):
    import webbrowser

    from core.fast import links
    from core.win import clipboard
    text = clipboard.copy_selection().strip()
    if not text:
        return "select something first"
    webbrowser.open(links.search("google", text[:300]))


def _change_case(how):
    def go(c, _v):
        from core.win import clipboard
        text = clipboard.copy_selection()
        if not text:
            return "select something first"
        _type(c, getattr(text, how)())
    return go


def shortcut(value: str) -> tuple[str, ...]:
    """ "Ctrl + Shift + T" -> ("ctrl", "shift", "t"). Raises ValueError for a key there is not."""
    from core.win import input as winput
    v = value.strip().lower().replace(" plus ", "+")
    names = tuple(p.strip() or "+" for p in v.split("+")) if "+" in v[:-1] else tuple(v.split())
    for n in names:
        if winput.key_code(n) is None:
            raise ValueError(f"I do not know the key {n!r}")
    if not names:
        raise ValueError("no keys")
    return names


# files and the PC ------------------------------------------------------------

def _folder(name):
    def go(_c, _v):
        import os
        from pathlib import Path
        os.startfile(str(Path.home() / name))
    return go


def _open_path(_c, value):
    import os
    os.startfile(os.path.expandvars(value.strip().strip('"')))


def _run(*cmd):
    def go(_c, _v):
        import subprocess
        subprocess.Popen(cmd, creationflags=0x08000000)
    return go


def _shutdown(how):
    return _run("shutdown", *how)


def _close_all(c, _v):
    from core.win import windows
    for h in _all(c):
        windows.close(h)


def _empty_bin(_c, _v):
    import ctypes
    ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7)


def _shot(kind):
    def go(c, _v):
        import os
        from pathlib import Path

        from core.win import capture, clipboard, windows
        w = windows.working()
        region = None if kind == "all" else w.rect if kind == "window" and w else capture.monitor_of(w.hwnd if w else None)
        folder = Path.home() / "Pictures" / "Screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / time.strftime("Jarvis %Y-%m-%d %H%M%S.png")
        capture.image(region).save(path)
        c.ui("effect", ("flash", "once", *(region or (0, 0, 0, 0))[:2]))
        os.startfile(path) if kind == "open" else None
        return "saved in Pictures, Screenshots"
    return go


def _do_all(c, value):
    """Several, one after the other: "key=value" lines."""
    for key, v in steps(value):
        a = ACTIONS.get(key)
        if a is None or a.live or key == "chain":
            continue
        if a.asks:
            return c.ask(a, v)
        said = a.do(c, v)
        if said:
            c.say(str(said))
        time.sleep(.12)


def steps(value: str) -> list[tuple[str, str]]:
    out = []
    for line in str(value).splitlines():
        key, _, v = line.partition("=")
        if key.strip():
            out.append((key.strip(), v))
    return out


# ── the list ─────────────────────────────────────────────────────────────────

def live(cls, *a):
    return lambda c: cls(c, *a)


def _brightness_live(c):
    from core.win import system
    return L.Level(c, "Brightness", system.get_brightness, system.set_brightness)


def _volume_live(c):
    from core.win import system
    return L.Level(c, "Volume", system.get_volume, system.set_volume)


def _app_live(c):
    return L.Level(c, "Program volume", lambda: _app_get(c), lambda v: _app_put(c, v))


_ALT = ("ctrl", "win")
A("carry_window", "live", "Carry the window", live(L.CarryWindow), "grab move drag throw toss fling hold front window follow hand bounce", live=True)
A("stretch_window", "live", "Stretch the window", live(L.StretchWindow), "resize size bigger smaller corner pull", live=True)
A("spread_windows", "live", "Spread all windows apart", live(L.SpreadWindows), "expose overview tile lift fan open mission control", live=True)
A("fade_window", "live", "Fade the window", live(L.FadeWindow), "transparent see through opacity glass", live=True)
A("carry_tab", "live", "Carry the browser tab", live(L.CarryTab), "drag move tab tear off pull out drop other window chrome edge", live=True)
A("flick_tabs", "live", "Flick through tabs", live(L.Steps, ("ctrl", "shift", "tab"), ("ctrl", "tab"), .05), "switch tabs browse next previous", live=True)
A("order_tabs", "live", "Slide the tab along the bar", live(L.Steps, ("ctrl", "shift", "pageup"), ("ctrl", "shift", "pagedown"), .05), "reorder move tab left right", live=True)
A("flick_windows", "live", "Flick through windows", live(L.Switcher), "alt tab switch app program choose", live=True)
A("flick_desktops", "live", "Flick through desktops", live(L.Steps, (*_ALT, "left"), (*_ALT, "right"), .11), "virtual desktop space switch", live=True)
A("scroll_page", "live", "Scroll the page", live(L.ScrollPage), "scroll up down sideways momentum flick read", live=True)
A("zoom_page", "live", "Zoom the page", live(L.ZoomPage), "zoom in out bigger smaller text", live=True)
A("zoom_screen", "live", "Zoom the whole screen", live(L.Steps, ("win", "-"), ("win", "="), .05, True), "magnifier magnify lens enlarge", live=True)
A("point_fine", "live", "Move the mouse slowly", live(L.Pointer, .3), "precise precision fine pointer cursor accurate", live=True)
A("point_drag", "live", "Drag with the mouse button down", live(L.Pointer, .8, "left"), "drag select draw paint hold", live=True)
A("text_cursor", "live", "Move the text cursor", live(L.TextCursor), "caret arrow keys letters lines", live=True)
A("select_text", "live", "Select text", live(L.TextCursor, True), "highlight mark shift", live=True)
A("undo_slide", "live", "Slide back and forth through undo", live(L.Steps, ("ctrl", "z"), ("ctrl", "y"), .05), "undo redo history scrub time", live=True)
A("volume_slide", "live", "Slide the volume", _volume_live, "sound louder quieter fader", live=True)
A("app_volume_slide", "live", "Slide this program's volume", _app_live, "mixer sound louder quieter only app", live=True)
A("brightness_slide", "live", "Slide the brightness", _brightness_live, "dim light screen", live=True)
A("seek_slide", "live", "Slide through the video or song", lambda c: L.Steps(c, lambda: c.later(seek(-5)), lambda: c.later(seek(5)), .05), "scrub seek forward back rewind timeline", live=True)
A("laser", "live", "Laser pointer", live(L.Effect, "laser"), "present presentation point show light trail", live=True)
A("draw", "live", "Draw on the screen", live(L.Effect, "draw"), "pen annotate marker sketch ink", live=True)
A("spotlight", "live", "Spotlight", live(L.Effect, "spotlight"), "focus present darken highlight circle", live=True)
A("carry_orb", "live", "Carry the orb", live(L.Orb, "carry"), "move throw jarvis reactor", live=True)
A("turn_orb", "live", "Turn the orb", live(L.Orb, "turn"), "rotate spin jarvis reactor", live=True)
A("size_orb", "live", "Resize the orb", live(L.Orb, "size"), "bigger smaller scale jarvis reactor", live=True)

A("mouse_toggle", "mouse", "Hand mouse on or off", ui("hand_mouse", None), "pointer cursor control hand take over start stop")
A("mouse_on", "mouse", "Hand mouse on", ui("hand_mouse", True), "pointer cursor start")
A("mouse_off", "mouse", "Hand mouse off", ui("hand_mouse", False), "pointer cursor stop")
A("click", "mouse", "Click", lambda c, _v: (c.desk.cursor.here(), c.desk.cursor.click()), "left press select")
A("double_click", "mouse", "Double-click", lambda c, _v: (c.desk.cursor.here(), c.desk.cursor.click("left", 2)), "open twice")
A("triple_click", "mouse", "Triple-click (selects the paragraph)", lambda c, _v: (c.desk.cursor.here(), c.desk.cursor.click("left", 3)), "select line paragraph")
A("right_click", "mouse", "Right-click", lambda c, _v: (c.desk.cursor.here(), c.desk.cursor.click("right")), "menu context")
A("middle_click", "mouse", "Middle-click", lambda c, _v: (c.desk.cursor.here(), c.desk.cursor.click("middle")), "wheel new tab close tab")


def _middle(c, _v):
    c.desk.cursor.here()
    s = c.os.screens()
    l, t, w, h = s[D.home((*c.os.where(), 0, 0), s)]["full"]
    c.desk.cursor.to(l + w / 2, t + h / 2)


def _pointer_next_screen(c, _v):
    s = c.os.screens()
    if len(s) < 2:
        return "there is one screen"
    c.desk.cursor.here()
    l, t, w, h = s[(D.home((*c.os.where(), 0, 0), s) + 1) % len(s)]["full"]
    c.desk.cursor.to(l + w / 2, t + h / 2)


A("pointer_middle", "mouse", "Pointer to the middle of the screen", _middle, "centre cursor find")
A("pointer_screen", "mouse", "Pointer to the other screen", _pointer_next_screen, "monitor cursor jump")
A("find_pointer", "mouse", "Show where the pointer is", lambda c, _v: c.ui("effect", ("ripple", "once", *c.os.where())), "find cursor lost locate")
A("scroll_up", "mouse", "Scroll up", lambda c, _v: c.desk.wheel.by(0, 420), "page")
A("scroll_down", "mouse", "Scroll down", lambda c, _v: c.desk.wheel.by(0, -420), "page")
A("page_top", "mouse", "Jump to the top", keys("ctrl", "home"), "beginning start scroll")
A("page_bottom", "mouse", "Jump to the bottom", keys("ctrl", "end"), "end last scroll")

for _k, _n, _w in (("left", "Left half", "snap throw side"), ("right", "Right half", "snap throw side"), ("top", "Top half", "snap upper"),
                   ("bottom", "Bottom half", "snap lower"), ("top_left", "Top left quarter", "corner snap"), ("top_right", "Top right quarter", "corner snap"),
                   ("bottom_left", "Bottom left quarter", "corner snap"), ("bottom_right", "Bottom right quarter", "corner snap"),
                   ("left_third", "Left third", "snap ultrawide"), ("middle_third", "Middle third", "snap centre ultrawide"),
                   ("right_third", "Right third", "snap ultrawide"), ("left_two_thirds", "Left two thirds", "snap wide"),
                   ("right_two_thirds", "Right two thirds", "snap wide"), ("centre", "Centred", "center middle float"),
                   ("small", "Small, in the middle", "center"), ("tall", "Tall, in the middle", "column reading"),
                   ("corner", "Small, in the corner", "picture in picture mini video")):
    A(f"snap_{_k}", "windows", f"Window: {_n[0].lower() + _n[1:]}", snap(_k), f"{_w} place put move window")
A("maximise", "windows", "Maximise, or back to its size", on_front(_maximise), "maximize full big restore window")
A("minimise", "windows", "Minimise the window", on_front(lambda c, h: c.os.minimise(h)), "minimize hide down put away")
A("full_screen", "windows", "Full screen on or off", keys("f11"), "f11 immersive video")
A("close_window", "windows", "Close the window", on_front(lambda c, h: c.os.ask_close(h)), "quit exit x")
A("next_screen", "windows", "Window to the next screen", _other_screen(0), "monitor display move throw")
A("screen_left", "windows", "Window to the screen on the left", _other_screen(-1), "monitor display move")
A("screen_right", "windows", "Window to the screen on the right", _other_screen(1), "monitor display move")
A("bigger", "windows", "Window a little bigger", _size(1.15), "grow size larger")
A("smaller", "windows", "Window a little smaller", _size(1 / 1.15), "shrink size")
A("on_top", "windows", "Keep on top, or stop", on_front(_on_top), "pin always above float topmost")
A("see_through", "windows", "See-through, or solid again", on_front(_see_through), "transparent opacity glass")
A("send_back", "windows", "Send behind the others", on_front(lambda c, h: c.os.to_back(h)), "back lower below")
A("minimise_others", "windows", "Minimise all but this one", on_front(_minimise_others), "focus only shake")
A("minimise_all", "windows", "Minimise everything", _minimise_all, "clear desktop hide all")
A("undo_windows", "windows", "Put the windows back", _undo_windows, "undo restore previous layout position")
A("tile", "windows", "Tile all windows", lambda c, _v: _each_screen(c, D.grid), "grid arrange side by side see all organise")
A("cascade", "windows", "Stack all windows like stairs", lambda c, _v: _each_screen(c, D.staircase), "cascade arrange")
A("side_by_side", "windows", "The last two windows side by side", _side_by_side, "split compare two halves")
A("main_and_rest", "windows", "One big window, the rest beside it", _main_and_rest, "layout focus stack")
A("swap", "windows", "Swap the last two windows", _swap, "exchange switch places")
A("move_round", "windows", "Every window moves one place on", _around, "rotate shift cycle")

A("open_app", "apps", "Open a program", _open_app, "launch start run switch to bring", needs="Which program", hint="Spotify", slow=True)
A("toggle_app", "apps", "Show or hide a program", _toggle_app, "open minimise toggle summon", needs="Which program", hint="Discord", slow=True)
A("close_app", "apps", "Close a program", _close_app, "quit exit", needs="Which program", hint="Notepad", slow=True)
A("last_app", "apps", "Back to the last program", system_keys("alt", "tab"), "switch previous window alt tab")
A("next_window", "apps", "Next window", _next_window(1), "switch cycle")
A("previous_window", "apps", "Previous window", _next_window(-1), "switch cycle back")
A("same_app", "apps", "Next window of this program", _same_app, "switch cycle same")
A("new_window", "apps", "New window of this program", keys("ctrl", "n"), "open another")
A("another_copy", "apps", "Start this program once more", _again, "second instance copy", slow=True)
A("restart_app", "apps", "Restart the program in front", _restart_front, "reopen reload relaunch frozen", slow=True)
A("task_view", "apps", "Show all windows", system_keys("win", "tab"), "task view overview expose")
A("start_menu", "apps", "Start menu", system_keys("win"), "windows menu")
A("search_pc", "apps", "Search this PC", system_keys("win", "s"), "find file program")
for _i in range(1, 6):
    A(f"taskbar_{_i}", "apps", f"Program {_i} on the taskbar", _taskbar(_i), "pinned open switch number")

A("open_site", "tabs", "Open a website", _open_site, "web page link url visit", needs="Which site", hint="youtube.com")
A("next_tab", "tabs", "Next tab", keys("ctrl", "tab"), "switch right")
A("previous_tab", "tabs", "Previous tab", keys("ctrl", "shift", "tab"), "switch left")
A("new_tab", "tabs", "New tab", keys("ctrl", "t"), "open")
A("close_tab", "tabs", "Close the tab", keys("ctrl", "w"), "shut")
A("reopen_tab", "tabs", "Bring back the closed tab", keys("ctrl", "shift", "t"), "restore undo reopen")
A("tab_left", "tabs", "Move the tab left", keys("ctrl", "shift", "pageup"), "reorder")
A("tab_right", "tabs", "Move the tab right", keys("ctrl", "shift", "pagedown"), "reorder")
A("tab_out", "tabs", "Pull the tab into its own window", on_front(_tab_out), "tear detach separate new window", slow=True)
A("copy_tab", "tabs", "Copy this tab", _copy_tab, "duplicate")
A("last_tab", "tabs", "Last tab", keys("ctrl", "9"), "end")
A("first_tab", "tabs", "First tab", keys("ctrl", "1"), "beginning")
A("page_back", "tabs", "Back a page", keys("alt", "left"), "previous browser history")
A("page_forward", "tabs", "Forward a page", keys("alt", "right"), "next browser history")
A("reload", "tabs", "Reload the page", keys("ctrl", "r"), "refresh")
A("reload_hard", "tabs", "Reload the page from scratch", keys("ctrl", "shift", "r"), "refresh cache")
A("address", "tabs", "Go to the address bar", keys("ctrl", "l"), "url type link")
A("private_window", "tabs", "Private window", keys("ctrl", "shift", "n"), "incognito inprivate")
A("bookmark", "tabs", "Bookmark the page", keys("ctrl", "d"), "favourite save star")
A("find_page", "tabs", "Find on the page", keys("ctrl", "f"), "search text")
A("zoom_in", "tabs", "Zoom in", keys("ctrl", "="), "bigger text larger")
A("zoom_out", "tabs", "Zoom out", keys("ctrl", "-"), "smaller text")
A("zoom_reset", "tabs", "Normal zoom", keys("ctrl", "0"), "reset 100")
A("downloads", "tabs", "Downloads list", keys("ctrl", "j"), "files browser")
A("history", "tabs", "Browsing history", keys("ctrl", "h"), "visited")
A("web_search", "tabs", "Search the web for what is selected", _look_up, "google look up selection", slow=True)

A("desktop_next", "desktops", "Next desktop", system_keys(*_ALT, "right"), "virtual space switch right")
A("desktop_previous", "desktops", "Previous desktop", system_keys(*_ALT, "left"), "virtual space switch left")
A("desktop_new", "desktops", "New desktop", system_keys(*_ALT, "d"), "virtual space add")
A("desktop_close", "desktops", "Close this desktop", system_keys(*_ALT, "f4"), "virtual space remove")
A("show_desktop", "desktops", "Show the desktop, or the windows again", system_keys("win", "d"), "hide everything clear")
A("peek", "desktops", "Look at the desktop", system_keys("win", ","), "peek glance")

A("brighter", "screen", "Brighter", _bright(12), "brightness up light")
A("dimmer", "screen", "Dimmer", _bright(-12), "brightness down dark dim")
A("brightest", "screen", "Full brightness", _bright(to=100), "max")
A("dimmest", "screen", "Lowest brightness", _bright(to=5), "min night")
A("dark_mode", "screen", "Dark or light mode", setting("dark_mode"), "theme night")
A("night_light", "screen", "Night light settings", start("ms-settings:nightlight"), "blue warm evening")
A("magnify", "screen", "Magnify the screen", system_keys("win", "="), "zoom lens bigger")
A("magnify_off", "screen", "Stop magnifying", system_keys("win", "escape"), "zoom lens")
A("screen_off", "screen", "Turn the screen off", setting("sleep_display"), "display black sleep")
A("project", "screen", "Second screen: copy, extend or only one", system_keys("win", "p"), "projector monitor mirror duplicate")
A("cast", "screen", "Cast to a TV", system_keys("win", "k"), "wireless display miracast")
A("rotate_hdr", "screen", "HDR on or off", system_keys("win", "alt", "b"), "colour bright")
A("desktop_icons", "screen", "Hide or show the desktop icons", _clean_desktop, "clean tidy wallpaper")
A("display_settings", "screen", "Display settings", start("ms-settings:display"), "resolution scale")
A("focus_dim", "screen", "Darken everything but this window", ui("effect", ("focus", "toggle", 0, 0)), "focus concentrate dim spotlight cinema")

A("fx_pulse", "effects", "Pulse across the screen", ui("effect", ("pulse", "once", 0, 0)), "wave shock ring energy")
A("fx_scan", "effects", "Scan the screen", ui("effect", ("scan", "once", 0, 0)), "sweep line hud analyse")
A("fx_ripple", "effects", "Ripple from the pointer", lambda c, _v: c.ui("effect", ("ripple", "once", *c.os.where())), "water ring")
A("fx_orbit", "effects", "Windows circle once", _dance(L.orbit, 1.5), "spin swirl fly orbit")
A("fx_wave", "effects", "Windows do a wave", _dance(L.ripple, 1.2), "bob stadium")
A("fx_shiver", "effects", "Windows shake", _dance(L.shiver, .7), "tremble earthquake rumble")
A("fx_fall", "effects", "Windows drop to the floor", lambda c, _v: c.desk.add(L.Fall(c.desk, _all(c))), "gravity fall bounce")
A("fx_back", "effects", "Windows fly back into place", _undo_windows, "return reset gravity off")
A("orb_spin", "effects", "Spin the orb", ui("orb", "spin(1)"), "rotate reactor jarvis")
A("orb_pulse", "effects", "Pulse the orb", ui("orb", "pulse()"), "glow reactor energy")
A("orb_recoil", "effects", "Kick the orb", ui("orb", "recoil()"), "recoil push reactor")

A("play_pause", "media", "Play or pause", _media("toggle"), "music video stop song spotify youtube")
A("next_track", "media", "Next song", _media("next"), "skip track")
A("previous_track", "media", "Previous song", _media("previous"), "back track")
A("forward_10", "media", "Forward 10 seconds", seek(10), "skip seek video", slow=True)
A("back_10", "media", "Back 10 seconds", seek(-10), "rewind seek video again", slow=True)
A("restart_track", "media", "From the beginning", seek(-86400), "restart song video", slow=True)
A("louder", "media", "Louder", _volume(8), "volume up sound")
A("quieter", "media", "Quieter", _volume(-8), "volume down sound")
A("volume_to", "media", "Volume to a set level", _volume_to, "sound percent", needs="How loud, 0 to 100", hint="30")
A("mute", "media", "Sound off or on", _mute, "mute unmute silence")
A("app_mute", "media", "This program's sound off or on", _app_mute, "mute mixer silence only")
A("mic_mute", "media", "Microphone off or on, everywhere", _mic, "mute call meeting")
A("sound_output", "media", "Choose the speaker or headphones", system_keys("win", "ctrl", "v"), "output device mixer")
A("captions", "media", "Live captions", system_keys("win", "ctrl", "l"), "subtitles speech text")
A("video_full", "media", "Video full screen", keys("f"), "youtube netflix")
A("video_captions", "media", "Video subtitles", keys("c"), "youtube captions")
A("video_faster", "media", "Video faster", keys("shift", "."), "speed youtube")
A("video_slower", "media", "Video slower", keys("shift", ","), "speed youtube")

A("copy", "edit", "Copy", keys("ctrl", "c"), "clipboard")
A("cut", "edit", "Cut", keys("ctrl", "x"), "clipboard")
A("paste", "edit", "Paste", keys("ctrl", "v"), "clipboard insert")
A("paste_plain", "edit", "Paste as plain text", _paste_plain, "clipboard without formatting")
A("clipboard", "edit", "Clipboard history", system_keys("win", "v"), "copied earlier")
A("undo", "edit", "Undo", keys("ctrl", "z"), "back mistake")
A("redo", "edit", "Redo", keys("ctrl", "y"), "again forward")
A("select_all", "edit", "Select everything", keys("ctrl", "a"), "all")
A("save", "edit", "Save", keys("ctrl", "s"), "store file")
A("save_as", "edit", "Save as", keys("ctrl", "shift", "s"), "copy file")
A("print", "edit", "Print", keys("ctrl", "p"), "paper pdf")
A("find", "edit", "Find", keys("ctrl", "f"), "search")
A("enter", "edit", "Press Enter", keys("enter"), "return confirm ok")
A("escape", "edit", "Press Escape", keys("escape"), "cancel close menu")
A("space", "edit", "Press Space", keys("space"), "pause jump")
A("tab_key", "edit", "Next field", keys("tab"), "tab key form")
A("backspace", "edit", "Delete the last letter", keys("backspace"), "erase remove")
A("delete_word", "edit", "Delete the last word", keys("ctrl", "backspace"), "erase remove")
A("bold", "edit", "Bold", keys("ctrl", "b"), "format thick")
A("italic", "edit", "Italic", keys("ctrl", "i"), "format slanted")
A("underline", "edit", "Underline", keys("ctrl", "u"), "format line")
A("upper", "edit", "Selected text in capitals", _change_case("upper"), "uppercase case")
A("lower", "edit", "Selected text in small letters", _change_case("lower"), "lowercase case")
A("dictate", "edit", "Dictate with Windows", system_keys("win", "h"), "voice typing speech")
A("emoji", "edit", "Emoji and symbols", system_keys("win", "."), "smiley kaomoji gif")
A("date", "edit", "Type today's date", _date, "insert day")
A("keyboard", "edit", "On-screen keyboard", system_keys("win", "ctrl", "o"), "touch type letters")

A("explorer", "files", "File Explorer", system_keys("win", "e"), "folder open files")
A("downloads_folder", "files", "Downloads folder", _folder("Downloads"), "open")
A("documents", "files", "Documents folder", _folder("Documents"), "open")
A("desktop_folder", "files", "Desktop folder", _folder("Desktop"), "open")
A("pictures", "files", "Pictures folder", _folder("Pictures"), "open photos")
A("open_path", "files", "Open a file or folder", _open_path, "document path shortcut", needs="Which file or folder", hint=r"C:\Users\me\Documents\plan.docx")
A("new_folder", "files", "New folder here", keys("ctrl", "shift", "n"), "create make explorer")
A("rename", "files", "Rename", keys("f2"), "name file")
A("up_folder", "files", "Up one folder", keys("alt", "up"), "parent explorer")
A("preview", "files", "Preview pane", keys("alt", "p"), "look explorer")
A("empty_bin", "files", "Empty the recycle bin", _empty_bin, "trash delete", asks="Everything in the recycle bin is deleted for good.")

A("shot", "capture", "Screenshot", _shot("screen"), "picture capture screen save", slow=True)
A("shot_window", "capture", "Screenshot of the window", _shot("window"), "picture capture", slow=True)
A("shot_all", "capture", "Screenshot of every screen", _shot("all"), "picture capture monitors", slow=True)
A("shot_open", "capture", "Screenshot, and open it", _shot("open"), "picture capture edit", slow=True)
A("snip", "capture", "Cut out part of the screen", system_keys("win", "shift", "s"), "snipping tool area region copy")
A("record", "capture", "Record the window, or stop", system_keys("win", "alt", "r"), "video capture game bar film")
A("replay", "capture", "Save the last 30 seconds of the game", system_keys("win", "alt", "g"), "replay clip game bar")

A("wake", "jarvis", "Wake Jarvis", ui("wake"), "listen talk hey")
A("sleep_jarvis", "jarvis", "Put Jarvis to sleep", ui("sleep"), "quiet stop listening")
A("listen", "jarvis", "Jarvis's microphone off or on", ui("mic"), "mute unmute listen")
A("stop", "jarvis", "Stop what Jarvis is doing", ui("halt"), "interrupt quiet cancel silence")
A("hub", "jarvis", "Open or close the hub", ui("hub", ""), "window panel jarvis")
for _k, _n in (("reactor", "Overview"), ("screen", "Screen"), ("camera", "Holo Desk"), ("tasks", "Tasks"), ("telemetry", "System"), ("globe", "Globe"),
               ("sketch", "Sketchlab"), ("planner", "Planner"), ("command", "Agent Team"), ("content", "Results"), ("gestures", "Gestures")):
    A(f"hub_{_k}", "jarvis", f"Hub: {_n}", ui("hub", _k), "open page panel")
A("orb_toggle", "jarvis", "Show or hide the orb", ui("orb_action", "toggle"), "reactor hide")
A("orb_panel", "jarvis", "Open or fold the orb's panel", ui("orb_action", "panel"), "expand status")
A("orb_agents", "jarvis", "Show the agents on the orb", ui("orb_action", "agents"), "team launcher")
A("voice_next", "jarvis", "Next voice", ui("voice", ""), "jarvis edith ultron change speaker")
for _k, _n in (("jarvis", "JARVIS"), ("edith", "EDITH"), ("ultron", "ULTRON")):
    A(f"voice_{_k}", "jarvis", f"Voice: {_n}", ui("voice", _k), "speaker change")
A("look_screen", "jarvis", "Ask Jarvis what is on the screen", words("What's on my screen?"), "see explain read describe")
A("read_selection", "jarvis", "Read the selected text aloud", words("Read the selected text aloud"), "speak say")
A("translate_selection", "jarvis", "Translate the selected text", words("Translate the selected text"), "language")
A("summarise", "jarvis", "Sum up this page", words("Summarise this page"), "summary short tldr")
A("calendar", "jarvis", "What is on my calendar", words("What's on my calendar today"), "today agenda meetings")
A("weather", "jarvis", "The weather", words("What's the weather"), "forecast rain temperature")
A("news", "jarvis", "The news", words("What's the news"), "headlines today")
A("mails", "jarvis", "New mail", words("Check my email"), "inbox messages")
A("time", "jarvis", "The time", words("What time is it"), "clock")
A("timer_5", "jarvis", "Five-minute timer", words("Set a timer for 5 minutes"), "alarm countdown")
A("timer_25", "jarvis", "25-minute focus timer", words("Set a timer for 25 minutes"), "pomodoro work alarm")
A("clear_marks", "jarvis", "Wipe the drawings off the screen", ui("clear_marks"), "erase pen marks clean")

A("lock", "pc", "Lock the PC", setting("lock_screen"), "away leave secure")
A("sleep_pc", "pc", "Put the PC to sleep", _run("rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"), "standby suspend")
A("restart_pc", "pc", "Restart the PC", _shutdown(("/r", "/t", "10")), "reboot", asks="The PC restarts, and unsaved work is lost.")
A("shut_down", "pc", "Shut the PC down", _shutdown(("/s", "/t", "10")), "power off turn off", asks="The PC turns off, and unsaved work is lost.")
A("sign_out", "pc", "Sign out of Windows", _shutdown(("/l",)), "log off user", asks="Every program is closed, and unsaved work is lost.")
A("close_all", "pc", "Close every window", _close_all, "quit all programs clean", asks="Every open window is asked to close.")
A("task_manager", "pc", "Task Manager", setting("open_task_manager"), "processes cpu ram frozen")
A("wifi", "pc", "Wi-Fi off or on", setting("toggle_wifi"), "wireless internet network", slow=True)


def _bluetooth(_c, _v):
    from core.win import system
    return None if system.set_radio("bluetooth") else "this PC has no Bluetooth"


A("bluetooth", "pc", "Bluetooth off or on", _bluetooth, "headphones wireless", slow=True)
A("quick_settings", "pc", "Quick settings", system_keys("win", "a"), "wifi sound battery panel")
A("notifications", "pc", "Notifications and calendar", system_keys("win", "n"), "messages alerts")
A("settings", "pc", "Windows settings", system_keys("win", "i"), "options control panel")
A("game_bar", "pc", "Game Bar", system_keys("win", "g"), "xbox fps widgets")
A("widgets", "pc", "Widgets", system_keys("win", "w"), "news weather board")
A("run_box", "pc", "Run box", system_keys("win", "r"), "command execute")
A("terminal", "pc", "Terminal", lambda c, _v: _open_app(c, "Terminal"), "powershell command line cmd", slow=True)
A("fix_graphics", "pc", "Restart the graphics driver", system_keys("win", "ctrl", "shift", "b"), "black screen frozen display")

A("press_keys", "own", "Press a keyboard shortcut", _shortcut, "keys hotkey combination macro", needs="Which keys", hint="Ctrl + Shift + T")
A("type_text", "own", "Type something", _type, "write text snippet email address signature", needs="What to type", hint="On my way")
A("routine", "own", "Run one of your routines", lambda c, v: c.command(f"Run my {v} routine"), "macro good morning", needs="Which routine", hint="morning")
A("chain", "own", "Several things in a row", _do_all, "macro steps sequence combo many together", needs="steps", slow=True)


# ── finding one ──────────────────────────────────────────────────────────────

def get(key: str) -> Action | None:
    return ACTIONS.get(key)


def is_live(key: str) -> bool:
    a = ACTIONS.get(key)
    return a is not None and a.live


def title(key: str, value: str = "") -> str:
    """How a gesture's list names it."""
    a = ACTIONS.get(key)
    if a is None:
        return value
    if key == "chain":
        return ", then ".join(title(k, v) for k, v in steps(value)) or a.name
    short = {"open_app": "Open {}", "toggle_app": "Show or hide {}", "close_app": "Close {}", "open_site": "Open {}", "press_keys": "Press {}",
             "type_text": "Type “{}”", "volume_to": "Volume to {}", "open_path": "Open {}", "routine": "Run the {} routine"}.get(key)
    return short.format(value.strip()) if short and value.strip() else a.name


_DULL = {"the", "a", "an", "my", "this", "to", "it", "of", "please", "and", "or", "in", "on", "with", "up"}


def search(text: str, limit: int = 60) -> list[Action]:
    """Best first. Every word has to be found somewhere, even if only its beginning or with a slip of the finger."""
    want = [w for w in "".join(c.lower() if c.isalnum() else " " for c in text).split()]
    want = [w for w in want if w not in _DULL] or want
    if not want:
        return list(ACTIONS.values())[:limit]
    from rapidfuzz import fuzz
    groups = {k: n.lower() for k, n, _i in GROUPS}
    out = []
    for n, a in enumerate(ACTIONS.values()):
        name = "".join(c.lower() if c.isalnum() else " " for c in a.name).split()
        rest = a.words.split() + groups[a.group].split()
        score = 0.0
        for w in want:
            best = max([3.0 if x == w else 2.2 if x.startswith(w) else 0 for x in name] +
                       [1.6 if x == w else 1.1 if x.startswith(w) else 0 for x in rest])
            if not best and len(w) > 3:
                best = max((.8 for x in name + rest if fuzz.ratio(w, x) >= 80), default=0)
            if not best:
                break
            score += best
        else:
            out.append((-(score + sum(3 for x in name if x in want) / max(1, len(name))), n, a))
    if not out and len(want) == 2:
        return search("".join(want), limit)           # "screen shot"
    return [a for _s, _n, a in sorted(out, key=lambda r: r[:2])][:limit]


def meant(text: str) -> tuple[str, str] | None:
    """The row somebody plainly means by a spoken command, or None: then it stays a command in words."""
    low = " ".join(text.lower().replace("minimize", "minimise").replace("maximize", "maximise").strip(" .!").split())
    for a in ACTIONS.values():
        if not a.needs and low in (a.name.lower(), a.name.lower().removeprefix("window: ")):
            return a.key, ""
    said = {"carry the window": "carry_window", "move the window": "carry_window", "grab the window": "carry_window", "throw the window": "carry_window",
            "drag the window": "carry_window", "move the tab": "carry_tab", "drag the tab": "carry_tab", "grab the tab": "carry_tab", "carry the tab": "carry_tab",
            "scroll": "scroll_page", "click": "click", "hand mouse": "mouse_toggle", "toggle the hand mouse": "mouse_toggle", "be my mouse": "mouse_on",
            "turn on the hand mouse": "mouse_on", "turn off the hand mouse": "mouse_off", "switch tabs": "flick_tabs", "switch windows": "flick_windows",
            "switch desktops": "flick_desktops", "control the volume": "volume_slide", "control the brightness": "brightness_slide",
            "tile my windows": "tile", "put the windows back": "undo_windows", "laser": "laser"}
    return (said[low], "") if low in said else None


# ── doing one ────────────────────────────────────────────────────────────────

class Doer:
    """Carries rows out. `ui(name, value)` reaches the window's thread, `command(text)` is the way a typed command goes."""

    def __init__(self, desk, ui=lambda name, value: None, command=lambda text: None, allowed=lambda: True):
        self.desk, self.os = desk, desk.os
        self.ui, self.command, self.allowed = ui, command, allowed
        self._live: dict[str, L.Live] = {}
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def say(self, text: str) -> None:
        self.ui("say", text)

    def to_front(self) -> None:
        """Keys go to the user's program, even when Jarvis's own window was touched last."""
        hwnd = self.os.front()
        if hwnd is not None:
            self.os.focus(hwnd)

    def later(self, fn) -> None:
        self._jobs.put(lambda: fn(self))
        self._start()

    def _start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name="gesture-do", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while True:
            self._safely(self._jobs.get())

    def _safely(self, fn) -> None:
        try:
            said = fn()
            if isinstance(said, str) and said:
                self.say(said)
        except Exception as exc:
            print(f"[Gestures] {type(exc).__name__}: {exc}")
            self.say(str(exc)[:80] or "that did not work")

    def run(self, key: str, value: str = "") -> bool:
        """Do it, off the caller's thread. False when there is no such thing to do (or it is not allowed now)."""
        a = ACTIONS.get(key)
        if a is None or a.live or not self.allowed():
            return False
        if a.asks:
            self.ask(a, value)
        elif a.slow:                                  # its own thread: the next gesture does not wait for it
            threading.Thread(target=self._safely, args=(lambda: a.do(self, value),), daemon=True, name=f"gesture-{key}").start()
        else:
            self._jobs.put(lambda: a.do(self, value))
            self._start()
        return True

    def ask(self, a: Action, value: str) -> None:
        from core import confirm

        def go() -> str:
            self._safely(lambda: a.do(self, value))
            return "Done."
        confirm.request(f"gesture_{a.key}", a.name, a.asks, go)

    def follow(self, g, what: str, at) -> None:
        """A held sign: "start", "move" (every picture) and "end"."""
        now = self._live.get(g.id)
        if what == "start":
            if now is not None:
                self._over(g.id)
            if not self.allowed():
                return
            made = ACTIONS[g.action].do(self)
            self._live[g.id] = made
            try:
                made.begin(at)
            except Exception as exc:
                print(f"[Gestures] {type(exc).__name__}: {exc}")
                self._over(g.id)
        elif now is None:
            return
        elif what == "move":
            try:
                now.follow(at)
            except Exception as exc:                  # its window closed, or Windows refused: let go of it
                print(f"[Gestures] {type(exc).__name__}: {exc}")
                self._over(g.id)
        else:
            self._over(g.id)

    def _over(self, gid: str) -> None:
        made = self._live.pop(gid, None)
        if made is not None:
            try:
                made.end()
            except Exception as exc:
                print(f"[Gestures] {type(exc).__name__}: {exc}")


# A set to start from: signs that are easy to tell apart, on the things a mouse is used for most.
STARTER = (("rock", "mouse_toggle", ""), ("three", "carry_window", ""), ("four", "flick_tabs", ""), ("thumbs_up", "play_pause", ""),
           ("call", "scroll_page", ""), ("swipe_up", "task_view", ""), ("swipe_down", "minimise", ""), ("circle_right", "tile", ""),
           ("circle_left", "undo_windows", ""), ("check", "shot", ""))
