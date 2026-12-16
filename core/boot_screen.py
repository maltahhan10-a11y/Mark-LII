"""The start-up screen itself: its own process, drawn by Core Animation.

Run by core/boot.py, never imported by JARVIS. Reads one JSON object per line:

    {"step": "plugins", "state": "ok" | "off" | "fail", "detail": "27"}
    {"finale": "All systems online"}

and writes "landed" when the finale lands. End of input means JARVIS is gone:
it fades out. The rings, the fades and the shockwave are handed to the window
server as whole animations, so this process sleeps while they play.

    python core/boot_screen.py '{}' --demo          run through a pretend launch
    python core/boot_screen.py '{}' --still x.png   one finished frame, no window
"""
from __future__ import annotations

import json
import math
import sys
import threading
import time
import wave
from pathlib import Path

T0 = time.monotonic()

import AppKit
import objc  # noqa: F401
import Quartz
from AppKit import (NSApplication, NSBackingStoreBuffered, NSColor, NSFont, NSScreen, NSSound, NSView, NSWindow,
                    NSWorkspace)
from Foundation import NSObject, NSTimer

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
from core import look as LOOK  # noqa: E402  (pure Python: where the orb is, which accent)
FONTS = BASE / "orb3d" / "fonts"
CACHE = BASE / "config" / "cache"
SR = 44100
LINES = (("interface", "Interface"), ("plugins", "Plugins"), ("memory", "Memory"),
         ("tracking", "Hand tracking"), ("voice", "Voice"))
WORD = {"ok": "Ready", "off": "Off", "fail": "Unavailable"}
MIN_SHOW = 1.6                  # the rings finish drawing in before the finale may land
# Rings round the orb, as multiples of its radius: (radius, line width, degrees a second, dashed).
RINGS = ((1.22, 1.6, 42, False), (1.5, 1.0, -60, True), (1.9, 2.2, 26, False), (2.5, 1.0, -18, True), (3.3, 1.2, 10, False))
CARD_W, ROW_H = 300, 30


# ── the score, synthesised once and kept ──────────────────────────────────
def _env(np, n, attack, decay):
    t = np.arange(n) / SR
    return np.minimum(1, t / max(attack, 1e-3)) * np.exp(-np.maximum(0, t - attack) / max(decay, 1e-3))


def synth(kind: str):
    """charge: a rising sweep. tick: a part came up. land: the chord."""
    import numpy as np
    if kind == "tick":
        n = int(SR * 0.12)
        t = np.arange(n) / SR
        return (0.10 * np.sin(2 * np.pi * 1480 * t) * _env(np, n, .004, .028)).astype(np.float32)
    if kind == "land":
        n = int(SR * 1.5)
        t = np.arange(n) / SR
        chord = sum(np.sin(2 * np.pi * f * t) for f in (220, 277.2, 329.6, 440, 554.4))
        out = 0.09 * chord * _env(np, n, .02, .5)
        out += 0.35 * np.sin(2 * np.pi * (48 - 14 * t) * t) * _env(np, n, .005, .35)
    else:
        n = int(SR * 2.6)
        t = np.arange(n) / SR
        f = 70 * np.power(600 / 70, np.clip(t / 2.6, 0, 1) ** 1.6)
        ph = 2 * np.pi * np.cumsum(f) / SR
        k = np.clip(t / 2.2, 0, 1) * np.clip((2.6 - t) / .35, 0, 1)
        noise = np.convolve(np.random.default_rng(7).standard_normal(n), np.ones(40) / 40, "same")
        out = k * (0.16 * np.sin(ph) + 0.07 * np.sin(ph * 2.01) + 0.04 * np.sin(ph * 2.99)) + 0.09 * noise * k * k
    return np.clip(out * 0.8, -1, 1).astype(np.float32)


def sound(kind: str) -> Path:
    path = CACHE / f"boot_{kind}_1.wav"
    if not path.exists():
        data = (synth(kind) * 32767).astype("<i2").tobytes()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(data)
        tmp.replace(path)
    return path


# ── layers ────────────────────────────────────────────────────────────────
def rgb(hex_: str, alpha: float = 1.0):
    try:
        h = hex_.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (ValueError, AttributeError):
        r, g, b = 0.0, 0.83, 1.0
    return Quartz.CGColorCreateGenericRGB(r, g, b, alpha)


def anim(key: str, frm, to, dur: float, begin: float = 0.0, ease: str = "easeOut", repeat: bool = False):
    a = Quartz.CABasicAnimation.animationWithKeyPath_(key)
    a.setFromValue_(frm); a.setToValue_(to); a.setDuration_(dur)
    a.setFillMode_(Quartz.kCAFillModeBoth); a.setRemovedOnCompletion_(False)
    a.setTimingFunction_(Quartz.CAMediaTimingFunction.functionWithName_(ease))
    if begin:
        a.setBeginTime_(Quartz.CACurrentMediaTime() + begin)
    if repeat:
        a.setRepeatCount_(float("inf"))
    return a


def text(string, font, size, colour, x, y, w, h, align="left", scale=2.0, spacing=0.0):
    t = Quartz.CATextLayer.layer()
    t.setContentsScale_(scale)
    t.setFrame_(((x, y), (w, h)))
    t.setAlignmentMode_(align)
    set_text(t, string, font, size, colour, spacing)
    return t


def _font(name, size):
    """"system" and "system-bold" are the Mac's own typeface, as the hub uses."""
    if name.startswith("system"):
        return NSFont.systemFontOfSize_weight_(size, .4 if name.endswith("bold") else 0)
    return NSFont.fontWithName_size_(name, size) or NSFont.systemFontOfSize_(size)


def set_text(layer, string, font, size, colour, spacing=0.0):
    f = _font(font, size)
    layer.setString_(AppKit.NSAttributedString.alloc().initWithString_attributes_(string, {
        AppKit.NSFontAttributeName: f, AppKit.NSKernAttributeName: spacing,
        AppKit.NSForegroundColorAttributeName: NSColor.colorWithCGColor_(colour)}))


def text_width(string, font, size, spacing=0.0) -> float:
    f = _font(font, size)
    return AppKit.NSAttributedString.alloc().initWithString_attributes_(string, {
        AppKit.NSFontAttributeName: f, AppKit.NSKernAttributeName: spacing}).size().width


def layout(w: float, h: float, pos, scale, area=None, at=None) -> dict:
    """Where everything goes: the rings on the orb wherever it was left, and the list beside it,
    whole and on screen even when the orb is in a corner. `area` is the screen without the menu
    bar and Dock (where the hub puts the orb); `at` is (x, y, r) when JARVIS has said exactly."""
    cx, cy, r = at or LOOK.orb_centre(pos, scale, area or (0, 0, w, h))
    cx, cy = min(max(cx, 0), w), min(max(cy, 0), h)
    list_h = 54 + len(LINES) * ROW_H + 44
    gap = r * 2.1 + 20
    spots = [x for x in (cx - gap - CARD_W, cx + gap) if 24 <= x <= w - CARD_W - 24]
    left = spots[0] if spots else (24.0 if cx > w / 2 else w - CARD_W - 24)
    top = min(max(cy - list_h / 2, 40), h - list_h - 40)
    return {"c": (cx, cy), "r": r, "list": (left, top), "card_h": list_h, "title_y": top + list_h - 40}


class Screen:
    def __init__(self, look: dict, size, scale: float, calm: bool, area=None):
        self.w, self.h = size
        self.scale, self.calm, self.look = scale, calm, look
        self.accent = look.get("accent") or LOOK.THEME_ACCENT["graphite"]
        self.at = layout(self.w, self.h, look.get("orb_pos"), look.get("orb_scale"), area)
        self.state: dict[str, str] = {}
        self.sounds: dict[str, object] = {}
        self.root = Quartz.CALayer.layer()
        self.root.setFrame_(((0, 0), size))
        self.root.setGeometryFlipped_(True)                   # top-left origin, like the rest of JARVIS
        self._build()

    # The text in the card, in the colours of the dark themes (it sits on its own dark glass).
    INK, INK2, INK3 = "#e9ebee", "#a8afb9", "#7b8490"

    def _build(self):
        w, h = self.w, self.h
        dim = Quartz.CALayer.layer()
        dim.setFrame_(((0, 0), (w, h))); dim.setBackgroundColor_(rgb("#05070a", 0.42))
        self.root.addSublayer_(dim)
        cx, cy = self.at["c"]
        R = self.at["r"]
        self.glow = Quartz.CAGradientLayer.layer()            # light pooling round the orb
        self.glow.setType_(Quartz.kCAGradientLayerRadial)
        g = R * 5
        self.glow.setFrame_(((cx - g, cy - g), (2 * g, 2 * g)))
        self.glow.setStartPoint_((0.5, 0.5)); self.glow.setEndPoint_((1, 1))
        self.glow.setColors_([rgb(self.accent, .16), rgb(self.accent, .04), rgb(self.accent, 0)])
        self.root.addSublayer_(self.glow)
        self.hub = Quartz.CALayer.layer()                     # the rings: centred on the orb, and moved with it
        self.hub.setBounds_(((0, 0), (1000, 1000))); self.hub.setPosition_((cx, cy))
        self.root.addSublayer_(self.hub)
        for i, (k, lw, deg_s, dashed) in enumerate(RINGS):
            self._ring(i, R * k, lw, deg_s, dashed)
        self.card = Quartz.CALayer.layer()
        self._build_card()
        self.root.addSublayer_(self.card)

    def _build_card(self):
        lx, ly = self.at["list"]
        ch = self.at["card_h"]
        c = self.card
        c.setFrame_(((lx, ly), (CARD_W, ch))); c.setCornerRadius_(12)
        c.setBackgroundColor_(rgb("#14171b", .92)); c.setBorderColor_(rgb("#ffffff", .09)); c.setBorderWidth_(1)
        c.setShadowColor_(rgb("#000000")); c.setShadowOpacity_(.35); c.setShadowRadius_(18); c.setShadowOffset_((0, 8))
        c.addAnimation_forKey_(anim("opacity", 0, 1, .35, .1), "in")
        c.addSublayer_(text("Starting JARVIS", "system-bold", 14, rgb(self.INK), 20, 16, CARD_W - 40, 22, scale=self.scale))
        self.rows = {}
        for i, (key, label) in enumerate(LINES):
            y = 54 + i * ROW_H
            name = text(label, "system", 13, rgb(self.INK2), 40, y, 170, 20, scale=self.scale)
            word = text("Starting", "system", 13, rgb(self.INK3), CARD_W - 150, y, 130, 20, align="right", scale=self.scale)
            dot = Quartz.CALayer.layer()
            dot.setFrame_(((20, y + 6), (7, 7))); dot.setCornerRadius_(3.5)
            dot.setBackgroundColor_(rgb(self.INK3, .9))
            if not self.calm:
                pulse = anim("opacity", 1.0, .3, .8, ease="easeInEaseOut", repeat=True)
                pulse.setAutoreverses_(True)
                dot.addAnimation_forKey_(pulse, "pulse")
            for k, layer in enumerate((dot, name, word)):
                if k:
                    layer.addAnimation_forKey_(anim("opacity", 0, 1, .3, .2 + i * .06), "in")
                c.addSublayer_(layer)
            self.rows[key] = (dot, word)

    def _ring(self, i, rad, lw, deg_s, dashed):
        turn = Quartz.CALayer.layer()                         # spins round the orb; its strokes draw themselves in
        turn.setFrame_(((0, 0), (1000, 1000)))
        sweep = math.radians(300 if i % 2 else 240)
        path = Quartz.CGPathCreateMutable()
        a0 = math.radians(i * 70)
        Quartz.CGPathAddArc(path, None, 500, 500, rad, a0, a0 + sweep, False)
        fade = .75 - i * .1
        strokes = [(path, lw, fade, [2 * lw, 5 * lw] if dashed else None)]
        if i == 2:
            ticks = Quartz.CGPathCreateMutable()
            for j in range(60):
                a = math.radians(j * 6)
                r1 = rad + (9 if j % 5 == 0 else 5)
                Quartz.CGPathMoveToPoint(ticks, None, 500 + math.cos(a) * (rad + 3), 500 + math.sin(a) * (rad + 3))
                Quartz.CGPathAddLineToPoint(ticks, None, 500 + math.cos(a) * r1, 500 + math.sin(a) * r1)
            strokes.append((ticks, 1.0, .4, None))
        for p, width, alpha, dash in strokes:
            s = Quartz.CAShapeLayer.layer()
            s.setFrame_(((0, 0), (1000, 1000))); s.setContentsScale_(self.scale)
            s.setPath_(p); s.setFillColor_(None); s.setLineWidth_(width); s.setStrokeColor_(rgb(self.accent, alpha))
            s.setLineCap_(Quartz.kCALineCapRound)
            if dash:
                s.setLineDashPattern_(dash)
            s.addAnimation_forKey_(anim("opacity" if self.calm else "strokeEnd", 0, 1, .7, .05 + i * .09), "in")
            turn.addSublayer_(s)
        if not self.calm:
            turn.addAnimation_forKey_(anim("transform.rotation.z", 0, math.copysign(2 * math.pi, deg_s),
                                           360 / abs(deg_s), ease="linear", repeat=True), "spin")
        self.hub.addSublayer_(turn)

    def orb_at(self, x: float, y: float, r: float) -> None:
        """JARVIS placed the orb: put the rings on it (a quick glide if they were elsewhere)."""
        old = self.at
        self.at = layout(self.w, self.h, None, None, at=(x, y, r))
        dx, dy = x - old["c"][0], y - old["c"][1]
        if abs(dx) + abs(dy) < .5 and abs(r - old["r"]) < .5:
            return
        Quartz.CATransaction.begin(); Quartz.CATransaction.setAnimationDuration_(0 if self.calm else .3)
        self.hub.setPosition_((x, y))
        self.hub.setValue_forKeyPath_(r / old["r"], "transform.scale")
        g = r * 5
        self.glow.setFrame_(((x - g, y - g), (2 * g, 2 * g)))
        lx, ly = self.at["list"]
        self.card.setPosition_((lx + CARD_W / 2, ly + self.at["card_h"] / 2))
        Quartz.CATransaction.commit()

    # ── what JARVIS reports ───────────────────────────────────────────────
    def step(self, name, state, detail=""):
        row = self.rows.get(name)
        if row is None:
            return
        first = name not in self.state
        self.state[name] = state
        colour = {"ok": "#58b98a", "fail": "#d8b25c"}.get(state, self.INK3)
        dot, word = row
        dot.removeAnimationForKey_("pulse")
        dot.setBackgroundColor_(rgb(colour))
        set_text(word, (detail[:1].upper() + detail[1:]) if detail else WORD.get(state, "Ready"), "system", 13,
                 rgb(self.INK if state == "ok" else colour))
        if first and state == "ok" and not self.calm:
            dot.addAnimation_forKey_(anim("transform.scale", 2.0, 1.0, .3), "pop")
        if first and state == "ok":
            self.play("tick")

    def finale(self, title):
        good = title.upper().endswith("ONLINE")
        words = title.capitalize() if title.isupper() else title
        t = text(words, "system-bold", 14, rgb(self.INK if good else "#d8b25c"), 20, self.at["card_h"] - 36, CARD_W - 40, 22,
                 scale=self.scale)
        t.addAnimation_forKey_(anim("opacity", 0, 1, .3), "in")
        line = Quartz.CALayer.layer()
        line.setFrame_(((20, self.at["card_h"] - 46), (CARD_W - 40, 1))); line.setBackgroundColor_(rgb("#ffffff", .08))
        self.card.addSublayer_(line); self.card.addSublayer_(t)
        if not self.calm:                                    # one wave out from the orb, then the rings come home to it
            R = self.at["r"]
            wave_ = Quartz.CAShapeLayer.layer()
            wave_.setFrame_(((0, 0), (1000, 1000))); wave_.setFillColor_(None)
            wave_.setStrokeColor_(rgb(self.accent)); wave_.setLineWidth_(2)
            wave_.setPath_(Quartz.CGPathCreateWithEllipseInRect(((500 - R, 500 - R), (2 * R, 2 * R)), None))
            wave_.addAnimation_forKey_(anim("transform.scale", 1, 4.5, 1.0), "grow")
            wave_.addAnimation_forKey_(anim("opacity", .8, 0, 1.0), "fade")
            self.hub.addSublayer_(wave_)

    def gather(self):
        """Leaving: the rings close in on the orb as everything fades, so the eye ends on it."""
        if not self.calm:
            self.hub.addAnimation_forKey_(anim("transform.scale", 1, .55, .45, ease="easeIn"), "home")

    # ── sound ─────────────────────────────────────────────────────────────
    def load_sounds(self):
        for k in ("charge", "tick", "land"):
            s = NSSound.alloc().initWithContentsOfFile_byReference_(str(sound(k)), True)
            if s is not None:
                self.sounds[k] = s

    def play(self, kind):
        s = self.sounds.get(kind)
        if s is not None:
            if s.isPlaying():
                s.stop()
            s.play()


def fonts():
    import CoreText
    for p in FONTS.glob("*.ttf"):
        CoreText.CTFontManagerRegisterFontsForURL(AppKit.NSURL.fileURLWithPath_(str(p)), 1, None)


class Show(NSObject):
    """Lives on the main thread; everything from stdin is posted to it."""

    def message_(self, raw):
        try:
            msg = json.loads(raw)
        except ValueError:
            return
        if "orb" in msg:
            try:
                self.screen.orb_at(*(float(v) for v in msg["orb"][:3]))
            except (TypeError, ValueError):
                pass
        elif "step" in msg:
            self.screen.step(str(msg["step"]), str(msg.get("state") or "ok"), str(msg.get("detail") or ""))
        elif msg.get("finale"):
            wait = max(0.0, MIN_SHOW - (time.monotonic() - T0))
            self.title = str(msg["finale"])[:40]
            self.after_call_(wait, "land:")

    def after_call_(self, seconds, selector):
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(seconds, self, selector, None, False)

    def land_(self, _):
        if self.ending:
            return
        self.ending = True
        charge = self.screen.sounds.get("charge")
        if charge is not None:
            charge.stop()
        if self.title.upper().endswith("ONLINE"):
            self.screen.play("land")
        self.screen.finale(self.title)
        say("landed")
        self.after_call_(1.15, "leave:")

    def gone_(self, _):                                       # JARVIS closed the pipe
        if not self.ending:
            self.ending = True
            self.leave_(None)

    def leave_(self, _):
        self.screen.gather()
        self.screen.root.addAnimation_forKey_(anim("opacity", 1, 0, .45, ease="easeIn"), "out")
        self.after_call_(.5, "end:")

    def end_(self, _):
        self.window.orderOut_(None)
        self.after_call_(.9 if self.screen.sounds else 0.0, "quit:")       # let the chord ring out

    def quit_(self, _):
        stats(self)
        NSApplication.sharedApplication().terminate_(None)

    def tick_(self, link):
        self.ticks.append(link.timestamp())


def say(word: str) -> None:
    try:
        sys.stdout.write(word + "\n"); sys.stdout.flush()
    except (OSError, ValueError):
        pass


def stats(show) -> None:
    """For tools/startup_bench.py: how evenly the display link ran."""
    import os
    path = os.environ.get("JARVIS_BOOT_STATS")
    if path and len(show.ticks) > 2:
        gaps = [b - a for a, b in zip(show.ticks, show.ticks[1:])]
        Path(path).write_text(json.dumps({"first_frame_s": show.first, "gaps_s": gaps}))


def still(look: dict, path: str, size=(1470, 956), scale=2.0) -> None:
    """One frame of the finished state, rendered without a window."""
    s = Screen(look, size, scale, calm=True, area=(0, 24, size[0], size[1] - 24 - 70))
    for k, st, d in (("interface", "ok", ""), ("plugins", "ok", "27 loaded"), ("memory", "ok", "41 facts"),
                     ("tracking", "off", ""), ("voice", "ok", "connected")):
        s.step(k, st, d)
    s.finale("All systems online")
    stack = [s.root]
    while stack:                                              # final values, not the first instant of each fade
        layer = stack.pop()
        layer.removeAllAnimations()
        stack.extend(layer.sublayers() or [])
    W, H = int(size[0] * scale), int(size[1] * scale)
    ctx = Quartz.CGBitmapContextCreate(None, W, H, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                       Quartz.kCGImageAlphaPremultipliedLast)
    Quartz.CGContextSetRGBFillColor(ctx, .16, .20, .26, 1)    # a stand-in desktop
    Quartz.CGContextFillRect(ctx, ((0, 0), (W, H)))
    Quartz.CGContextScaleCTM(ctx, scale, scale)
    Quartz.CGContextTranslateCTM(ctx, 0, size[1]); Quartz.CGContextScaleCTM(ctx, 1, -1)
    s.root.renderInContext_(ctx)
    rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(Quartz.CGBitmapContextCreateImage(ctx))
    rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(path, True)


def main() -> None:
    look = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    fonts()
    if "--still" in sys.argv:
        still(look, sys.argv[sys.argv.index("--still") + 1])
        return
    app = NSApplication.sharedApplication()
    # No Dock icon and never takes focus. Not "prohibited": macOS does not show
    # that kind of process's windows at all.
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    scr = NSScreen.screens()[0]
    frame = scr.frame()
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, AppKit.NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    win.setOpaque_(False); win.setBackgroundColor_(NSColor.clearColor()); win.setHasShadow_(False)
    win.setIgnoresMouseEvents_(True); win.setReleasedWhenClosed_(False)
    win.setLevel_(AppKit.NSStatusWindowLevel)
    win.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                               | AppKit.NSWindowCollectionBehaviorStationary
                               | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                               | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
    if look.get("ghost"):                                     # the benchmark: real, but not seen or heard
        win.setAlphaValue_(0.01)
    calm = bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    vis = scr.visibleFrame()                                  # the hub keeps the orb inside this; flipped to top-left
    area = (vis.origin.x - frame.origin.x, frame.size.height - (vis.origin.y - frame.origin.y) - vis.size.height,
            vis.size.width, vis.size.height)
    screen = Screen(look, (frame.size.width, frame.size.height), scr.backingScaleFactor(), calm, area)
    view = NSView.alloc().initWithFrame_(((0, 0), (frame.size.width, frame.size.height)))
    view.setLayer_(screen.root); view.setWantsLayer_(True)
    win.setContentView_(view)
    screen.root.addAnimation_forKey_(anim("opacity", 0, 1, .3), "up")

    show = Show.alloc().init()
    show.screen, show.window, show.ending, show.title, show.ticks, show.first = screen, win, False, "", [], 0.0
    win.orderFrontRegardless()
    show.first = round(time.monotonic() - T0, 3)
    import os
    if os.environ.get("JARVIS_BOOT_STATS"):
        link = view.displayLinkWithTarget_selector_(show, "tick:")
        link.addToRunLoop_forMode_(AppKit.NSRunLoop.currentRunLoop(), AppKit.NSDefaultRunLoopMode)

    def ears():
        if look.get("sound", True) and not look.get("ghost"):
            try:
                screen.load_sounds()
                if not show.ending:
                    screen.play("charge")
            except Exception as exc:
                print(f"[Boot] no sound: {exc}", file=sys.stderr)
    threading.Thread(target=ears, daemon=True).start()

    def listen():
        for raw in iter(sys.stdin.readline, ""):
            show.performSelectorOnMainThread_withObject_waitUntilDone_("message:", raw, False)
        show.performSelectorOnMainThread_withObject_waitUntilDone_("gone:", None, False)

    def demo():
        for wait, msg in ((.5, {"step": "interface"}), (.2, {"step": "plugins", "detail": "27 loaded"}),
                          (.3, {"step": "memory", "detail": "41 facts"}), (.6, {"step": "tracking"}),
                          (.7, {"step": "voice", "detail": "connected"}), (0, {"finale": "All systems online"})):
            time.sleep(wait)
            show.performSelectorOnMainThread_withObject_waitUntilDone_("message:", json.dumps(msg), False)
    threading.Thread(target=demo if "--demo" in sys.argv else listen, daemon=True).start()
    show.after_call_(25.0, "gone:")                           # never outstay a JARVIS that forgot about us
    app.run()


if __name__ == "__main__":
    main()
