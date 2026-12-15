"""The start-up screen itself: its own process, drawn by Core Animation.

Run by core/boot.py, never imported by JARVIS. Reads one JSON object per line:

    {"step": "plugins", "state": "ok" | "off" | "fail", "detail": "27"}
    {"finale": "ALL SYSTEMS ONLINE"}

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
import objc
import Quartz
from AppKit import (NSApplication, NSBackingStoreBuffered, NSColor, NSFont, NSScreen, NSSound, NSView, NSWindow,
                    NSWorkspace)
from Foundation import NSObject, NSTimer

BASE = Path(__file__).resolve().parent.parent
FONTS = BASE / "orb3d" / "fonts"
CACHE = BASE / "config" / "cache"
SR = 44100
LINES = (("interface", "INTERFACE"), ("plugins", "PLUGINS"), ("memory", "MEMORY"),
         ("tracking", "HAND TRACKING"), ("voice", "VOICE LINK"))
WORD = {"ok": "READY", "off": "OFF", "fail": "UNAVAILABLE"}
MIN_SHOW = 1.6                  # the rings finish drawing in before the finale may land
RINGS = ((90, 2.0, 100, False), (150, 1.2, -170, True), (230, 3.0, 80, False), (330, 1.0, -55, True), (460, 1.4, 36, False))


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


def set_text(layer, string, font, size, colour, spacing=0.0):
    f = NSFont.fontWithName_size_(font, size) or NSFont.monospacedSystemFontOfSize_weight_(size, 0)
    layer.setString_(AppKit.NSAttributedString.alloc().initWithString_attributes_(string, {
        AppKit.NSFontAttributeName: f, AppKit.NSKernAttributeName: spacing,
        AppKit.NSForegroundColorAttributeName: NSColor.colorWithCGColor_(colour)}))


def text_width(string, font, size, spacing=0.0) -> float:
    f = NSFont.fontWithName_size_(font, size) or NSFont.systemFontOfSize_(size)
    return AppKit.NSAttributedString.alloc().initWithString_attributes_(string, {
        AppKit.NSFontAttributeName: f, AppKit.NSKernAttributeName: spacing}).size().width


def layout(w: float, h: float, pos, scale) -> dict:
    """Where everything goes. The rings sit on the orb wherever it was left;
    the words stay whole and on screen even when the orb is in a corner."""
    try:
        s = min(2.6, max(0.55, float(scale or 1)))
    except (TypeError, ValueError):
        s = 1.0
    box, foot = 168 * s, 46 * s
    if isinstance(pos, (list, tuple)) and len(pos) == 2 and all(isinstance(v, (int, float)) for v in pos):
        x, y = float(pos[0]), float(pos[1])
    else:
        x, y = w - box - 28, h - box - foot - 40
    cx = min(max(x, 0), w - box) + box / 2
    cy = min(max(y, 0), h - box) + box / 2
    list_w, list_h = 330, 190
    spots = [x for gap in (510, 250) for x in (cx - gap - list_w, cx + gap) if 40 <= x <= w - list_w - 40]
    left = spots[0] if spots else 40.0                         # clear of the outer ring if it can be
    top = min(max(cy - list_h / 2, 60), h - list_h - 140)
    return {"c": (cx, cy), "list": (left, top), "title_y": min(max(cy + 200, 80), h - 90)}


class Screen:
    def __init__(self, look: dict, size, scale: float, calm: bool):
        self.w, self.h = size
        self.scale, self.calm, self.look = scale, calm, look
        self.accent = look.get("accent") or "#00d4ff"
        self.at = layout(self.w, self.h, look.get("orb_pos"), look.get("orb_scale"))
        self.state: dict[str, str] = {}
        self.sounds: dict[str, object] = {}
        self.root = Quartz.CALayer.layer()
        self.root.setFrame_(((0, 0), size))
        self.root.setGeometryFlipped_(True)                   # top-left origin, like the rest of JARVIS
        self._build()

    def _build(self):
        w, h = self.w, self.h
        dim = Quartz.CALayer.layer()
        dim.setFrame_(((0, 0), (w, h))); dim.setBackgroundColor_(rgb("#000408", 0.62))
        self.root.addSublayer_(dim)
        cx, cy = self.at["c"]
        glow = Quartz.CAGradientLayer.layer()                 # light pooling round the orb
        glow.setType_(Quartz.kCAGradientLayerRadial)
        r = 620
        glow.setFrame_(((cx - r, cy - r), (2 * r, 2 * r)))
        glow.setStartPoint_((0.5, 0.5)); glow.setEndPoint_((1, 1))
        glow.setColors_([rgb(self.accent, .20), rgb(self.accent, .05), rgb(self.accent, 0)])
        self.root.addSublayer_(glow)
        self.hub = Quartz.CALayer.layer()
        self.hub.setFrame_(((cx - 500, cy - 500), (1000, 1000)))
        self.root.addSublayer_(self.hub)
        for i, (rad, lw, deg_s, dashed) in enumerate(RINGS):
            self._ring(i, rad, lw, deg_s, dashed)
        if not self.calm:
            scan = Quartz.CAGradientLayer.layer()             # one pass down the screen
            scan.setFrame_(((0, -60), (w, 60)))
            scan.setColors_([rgb(self.accent, 0), rgb(self.accent, .10), rgb(self.accent, .45)])
            scan.setLocations_([0, .96, 1])
            scan.addAnimation_forKey_(anim("position.y", -60, h + 60, 2.2, ease="linear"), "scan")
            self.root.addSublayer_(scan)
        lx, ly = self.at["list"]
        self.root.addSublayer_(text("J.A.R.V.I.S  ·  MARK LII", "Orbitron", 12, rgb(self.accent, .8),
                                    lx, ly, 330, 20, scale=self.scale, spacing=2))
        self.rows = {}
        for i, (key, label) in enumerate(LINES):
            y = ly + 36 + i * 28
            name = text(label, "JetBrainsMono-Regular", 13, rgb("#9fc4d4", .85), lx + 20, y, 190, 20, scale=self.scale)
            word = text("STARTING", "JetBrainsMono-Regular", 13, rgb("#9fc4d4", .45), lx + 200, y, 130, 20, scale=self.scale)
            dot = Quartz.CALayer.layer()
            dot.setFrame_(((lx, y + 6), (7, 7))); dot.setCornerRadius_(3.5)
            dot.setBackgroundColor_(rgb(self.accent, .9))
            if not self.calm:
                pulse = anim("opacity", 1.0, .2, .7, ease="easeInEaseOut", repeat=True)
                pulse.setAutoreverses_(True)
                dot.addAnimation_forKey_(pulse, "pulse")
            for k, layer in enumerate((dot, name, word)):
                layer.addAnimation_forKey_(anim("opacity", 0, 1, .3, .15 + i * .07), "in") if k else None
                self.root.addSublayer_(layer)
            self.rows[key] = (dot, word)

    def _ring(self, i, rad, lw, deg_s, dashed):
        turn = Quartz.CALayer.layer()                         # spins; the strokes inside draw themselves in
        turn.setFrame_(((0, 0), (1000, 1000)))
        sweep = math.radians(310 if i % 2 else 252)
        path = Quartz.CGPathCreateMutable()
        a0 = math.radians(i * 70)
        Quartz.CGPathAddArc(path, None, 500, 500, rad, a0, a0 + sweep, False)
        strokes = [(path, lw * 6, .08, None), (path, lw, .9, [2 * lw, 6 * lw] if dashed else None)]
        if i in (0, 2, 4):
            ticks = Quartz.CGPathCreateMutable()
            n = 36 if i < 4 else 72
            for j in range(n):
                a = math.radians(j * 360 / n)
                r1 = rad + (14 if j % 6 == 0 else 9)
                Quartz.CGPathMoveToPoint(ticks, None, 500 + math.cos(a) * (rad + 6), 500 + math.sin(a) * (rad + 6))
                Quartz.CGPathAddLineToPoint(ticks, None, 500 + math.cos(a) * r1, 500 + math.sin(a) * r1)
            strokes.append((ticks, 1.0, .5, None))
        for p, width, alpha, dash in strokes:
            s = Quartz.CAShapeLayer.layer()
            s.setFrame_(((0, 0), (1000, 1000))); s.setContentsScale_(self.scale)
            s.setPath_(p); s.setFillColor_(None); s.setLineWidth_(width); s.setStrokeColor_(rgb(self.accent, alpha))
            if dash:
                s.setLineDashPattern_(dash)
            s.addAnimation_forKey_(anim("opacity" if self.calm else "strokeEnd", 0, 1, .6, .05 + i * .10), "in")
            turn.addSublayer_(s)
        if not self.calm:
            turn.addAnimation_forKey_(anim("transform.rotation.z", 0, math.copysign(2 * math.pi, deg_s),
                                           360 / abs(deg_s), ease="linear", repeat=True), "spin")
        self.hub.addSublayer_(turn)

    # ── what JARVIS reports ───────────────────────────────────────────────
    def step(self, name, state, detail=""):
        row = self.rows.get(name)
        if row is None:
            return
        first = name not in self.state
        self.state[name] = state
        colour = {"ok": "#78ffbe", "fail": "#ffb454"}.get(state, "#9fc4d4")
        dot, word = row
        dot.removeAnimationForKey_("pulse")
        dot.setBackgroundColor_(rgb(colour, .4 if state == "off" else 1))
        set_text(word, detail.upper() or WORD.get(state, "READY"), "JetBrainsMono-Regular", 13,
                 rgb(colour, .6 if state == "off" else 1))
        if first and state == "ok" and not self.calm:
            dot.addAnimation_forKey_(anim("transform.scale", 2.4, 1.0, .35), "pop")
        if first and state == "ok":
            self.play("tick")

    def finale(self, title):
        good = title.endswith("ONLINE")
        size, gap = 26, 12
        tw = text_width(title, "Orbitron-Bold", size, gap)
        while tw > self.w - 80 and size > 14:                 # a small screen: shrink, never clip
            size, gap = size - 2, max(2, gap - 2)
            tw = text_width(title, "Orbitron-Bold", size, gap)
        x = min(max(self.at["c"][0] - tw / 2, 40), self.w - tw - 40)
        t = text(title, "Orbitron-Bold", size, rgb("#ebfcff" if good else "#ffd9a0"), x, self.at["title_y"],
                 tw + gap, size * 1.6, scale=self.scale, spacing=gap)
        t.setShadowColor_(rgb(self.accent if good else "#ffb454")); t.setShadowOpacity_(.9)
        t.setShadowRadius_(12); t.setShadowOffset_((0, 0))
        t.addAnimation_forKey_(anim("opacity", 0, 1, .3), "in")
        if not self.calm:
            t.addAnimation_forKey_(anim("transform.scale", 1.12, 1.0, .5), "settle")
            wave_ = Quartz.CAShapeLayer.layer()
            wave_.setFrame_(((0, 0), (1000, 1000))); wave_.setFillColor_(None)
            wave_.setStrokeColor_(rgb(self.accent)); wave_.setLineWidth_(3)
            wave_.setPath_(Quartz.CGPathCreateWithEllipseInRect(((420, 420), (160, 160)), None))
            wave_.addAnimation_forKey_(anim("transform.scale", .8, 9, .9), "grow")
            wave_.addAnimation_forKey_(anim("opacity", .9, 0, .9), "fade")
            self.hub.addSublayer_(wave_)
        self.root.addSublayer_(t)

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
        if "step" in msg:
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
        if self.title.endswith("ONLINE"):
            self.screen.play("land")
        self.screen.finale(self.title)
        say("landed")
        self.after_call_(1.15, "leave:")

    def gone_(self, _):                                       # JARVIS closed the pipe
        if not self.ending:
            self.ending = True
            self.leave_(None)

    def leave_(self, _):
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
    s = Screen(look, size, scale, calm=True)
    for k, st, d in (("interface", "ok", ""), ("plugins", "ok", "27 loaded"), ("memory", "ok", "41 facts"),
                     ("tracking", "off", ""), ("voice", "ok", "connected")):
        s.step(k, st, d)
    s.finale("ALL SYSTEMS ONLINE")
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
    screen = Screen(look, (frame.size.width, frame.size.height), scr.backingScaleFactor(), calm)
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
                          (.7, {"step": "voice", "detail": "connected"}), (0, {"finale": "ALL SYSTEMS ONLINE"})):
            time.sleep(wait)
            show.performSelectorOnMainThread_withObject_waitUntilDone_("message:", json.dumps(msg), False)
    threading.Thread(target=demo if "--demo" in sys.argv else listen, daemon=True).start()
    show.after_call_(25.0, "gone:")                           # never outstay a JARVIS that forgot about us
    app.run()


if __name__ == "__main__":
    main()
