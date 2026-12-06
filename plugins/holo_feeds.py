"""Holo feeds: four live Holo Desk displays.

    HEADLINES   world news (BBC, keyless), one story at a time, typed in
    FORECAST    the next 24 hours where you are: temperature curve + rain odds
    COMMS LOG   the conversation as it happens, terminal-style
    SPECTRUM    JARVIS's voice (and any music, with the visualiser on) as a
                circular spectrum
"""
import json
import math
import re
import sys
import threading
import time
from collections import deque
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainterPath, QPen, QRadialGradient

PLUGIN = {"name": "holo_feeds", "description": "Holo Desk displays: live headlines, 24-hour forecast, conversation log, voice/music spectrum."}
D: dict = {"news": [], "news_at": 0.0, "wx": None, "wx_at": 0.0, "log": deque(maxlen=40), "ctx": None}


def _f(size, mono=False, display=False):
    from hub_fonts import F
    return F(size, mono=mono, display=display)


def _a(c: QColor, a: float) -> QColor:
    k = QColor(c); k.setAlpha(max(0, min(255, int(a)))); return k


def _get(url: str) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0 JARVIS"}), timeout=10) as f:
        return f.read()


def fetch_news() -> list[dict]:
    root = ElementTree.fromstring(_get("https://feeds.bbci.co.uk/news/world/rss.xml"))
    out = []
    for it in root.iter("item"):
        t, d = (it.findtext("title") or "").strip(), re.sub(r"<[^>]+>", "", it.findtext("description") or "").strip()
        if t:
            out.append({"title": t, "desc": d})
    return out[:15]


def fetch_forecast() -> dict:
    from actions import maps_core as mc
    loc = mc.location()
    d = json.loads(_get(f"https://api.open-meteo.com/v1/forecast?latitude={loc['lat']:.3f}&longitude={loc['lon']:.3f}"
                        "&hourly=temperature_2m,precipitation_probability&forecast_hours=24&timezone=auto"))
    h = d.get("hourly", {})
    return {"t": h.get("temperature_2m", []), "rain": h.get("precipitation_probability", []),
            "hours": [x[-5:] for x in h.get("time", [])], "where": (loc.get("label") or "").upper()}


# ── painters ──────────────────────────────────────────────────────────────
def paint_news(p, r, col, now):
    news = D["news"]
    if not news:
        p.setFont(_f(8, mono=True)); p.setPen(col); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "TUNING IN…"); return
    per = 7.0
    i, k = int(now // per) % len(news), (now % per) / per
    item = news[i]
    shown = item["title"][: int(len(item["title"]) * min(1, k * 4))]  # typed in over the first ~2 s
    p.setFont(_f(6.5, mono=True)); p.setPen(_a(col, 200))
    p.drawText(QPointF(r.left(), r.top() + 9), f"● LIVE · BBC WORLD · {i + 1:02d}/{len(news):02d}")
    p.setFont(_f(11.5)); p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(r.left(), r.top() + 16, r.width(), 46), Qt.TextFlag.TextWordWrap, shown + ("▍" if k < .25 and int(now * 4) % 2 else ""))
    if k > .25:
        p.setFont(_f(8.5)); p.setPen(_a(QColor("#cfeff8"), 200 * min(1, (k - .25) * 6)))
        p.drawText(QRectF(r.left(), r.top() + 64, r.width(), r.height() - 76), Qt.TextFlag.TextWordWrap, item["desc"][:180])
    p.fillRect(QRectF(r.left(), r.bottom() - 3, r.width() * k, 2), col.lighter(140))


def paint_forecast(p, r, col, now):
    w = D["wx"]
    if not w or not w["t"]:
        p.setFont(_f(8, mono=True)); p.setPen(col); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "READING THE SKY…"); return
    t, rain = w["t"], w["rain"] or [0] * len(w["t"])
    lo, hi = min(t), max(t)
    p.setFont(_f(22, display=True)); p.setPen(QColor("#ffffff")); p.drawText(QPointF(r.left(), r.top() + 22), f"{t[0]:.0f}°")
    p.setFont(_f(6.5, mono=True)); p.setPen(_a(col, 200))
    p.drawText(QPointF(r.left() + 62, r.top() + 10), w["where"][:22]); p.drawText(QPointF(r.left() + 62, r.top() + 22), f"H {hi:.0f}°  L {lo:.0f}°")
    g = QRectF(r.left(), r.top() + 32, r.width(), r.height() - 46)
    n = len(t)
    bw = g.width() / n
    for i, rp in enumerate(rain):                                       # rain odds as bars
        if rp:
            h = g.height() * rp / 100 * .6
            p.fillRect(QRectF(g.left() + i * bw + 1, g.bottom() - h, bw - 2, h), _a(QColor("#4aa8ff"), 70 + rp))
    pts = [QPointF(g.left() + bw * (i + .5), g.bottom() - 6 - (v - lo) / ((hi - lo) or 1) * (g.height() - 16)) for i, v in enumerate(t)]
    path = QPainterPath(pts[0])
    for a, b in zip(pts, pts[1:]):
        m = (a.x() + b.x()) / 2
        path.cubicTo(QPointF(m, a.y()), QPointF(m, b.y()), b)
    fill = QPainterPath(path); fill.lineTo(pts[-1].x(), g.bottom()); fill.lineTo(pts[0].x(), g.bottom()); fill.closeSubpath()
    fg = QLinearGradient(g.topLeft(), g.bottomLeft()); fg.setColorAt(0, _a(QColor("#ffb347"), 90)); fg.setColorAt(1, _a(QColor("#ffb347"), 0))
    p.fillPath(fill, fg)
    for wd, a in ((5, 50), (1.8, 255)):
        p.setPen(QPen(_a(QColor("#ffc46b"), a), wd)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
    k = int(now * 2) % n                                                # a scanning cursor reads the hours out
    p.setPen(QPen(_a(col, 160), 1)); p.drawLine(QPointF(pts[k].x(), g.top()), QPointF(pts[k].x(), g.bottom()))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor("#ffffff")); p.drawEllipse(pts[k], 3, 3)
    p.setFont(_f(6.5, mono=True)); p.setPen(QColor("#e8fbff"))
    p.drawText(QPointF(min(pts[k].x() + 5, g.right() - 60), g.top() + 8), f"{w['hours'][k]}  {t[k]:.0f}°  {rain[k]}%")
    for i in range(0, n, 6):
        p.setPen(_a(col, 160)); p.drawText(QPointF(g.left() + bw * i, r.bottom()), w["hours"][i])


def paint_log(p, r, col, now):
    lines = list(D["log"])[-9:]
    if not lines:
        p.setFont(_f(8, mono=True)); p.setPen(_a(col, 180)); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "AWAITING COMMS"); return
    p.setFont(_f(7.5, mono=True))
    fm = p.fontMetrics()
    y = r.bottom()
    for who, text, at in reversed(lines):
        age = now - at
        shown = text[: int(max(0, age) * 90)] if age < 3 else text           # newest lines type themselves out
        tag = "YOU " if who == "user" else "JRVS"
        el = fm.elidedText(shown, Qt.TextElideMode.ElideRight, int(r.width() - 44))
        p.setPen(QColor("#ffcf8a") if who == "user" else col.lighter(150)); p.drawText(QPointF(r.left(), y), tag)
        p.setPen(_a(QColor("#e8fbff"), 255 if age < 6 else 170)); p.drawText(QPointF(r.left() + 40, y), el)
        y -= 14
        if y < r.top() + 8:
            break


def paint_spectrum(p, r, col, now):
    win = D["ctx"].win if D["ctx"] else None
    voice = float(getattr(getattr(win, "orb", None), "_amp_disp", 0.0) or 0.0)
    viz = sys.modules.get("plugins.music_visualizer")
    live = getattr(viz, "LATEST", None) if viz else None
    music = live if live and live.get("playing") and time.monotonic() - live.get("t", 0) < 1.5 else None
    bands = music["bands"] if music else [voice * (.55 + .45 * math.sin(now * 9 + i * 1.7)) for i in range(16)]
    c, R0 = r.center(), min(r.width(), r.height()) * .22
    g = QRadialGradient(c, R0 * 1.4); g.setColorAt(0, _a(col.lighter(170), 120 + 135 * max(bands))); g.setColorAt(1, _a(col, 0))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(c, R0 * 1.4, R0 * 1.4)
    N = 64
    for i in range(N):                                                  # mirrored: 16 bands round a full circle
        b = bands[min(15, int(abs((i / N) * 32 - 16)))]
        a = 2 * math.pi * i / N + now * .2
        h = 3 + b * R0 * 1.6
        p.setPen(QPen(_a(col.lighter(120 + int(60 * b)), 160 + 90 * b), 2.4))
        p.drawLine(QPointF(c.x() + math.cos(a) * R0, c.y() + math.sin(a) * R0), QPointF(c.x() + math.cos(a) * (R0 + h), c.y() + math.sin(a) * (R0 + h)))
    p.setPen(QPen(_a(col, 150), 1)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(c, R0 * .92, R0 * .92)
    p.setFont(_f(6.5, mono=True)); p.setPen(_a(col, 200))
    p.drawText(r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, "MUSIC" if music else ("VOICE" if voice > .03 else "IDLE"))


# ── data ──────────────────────────────────────────────────────────────────
def _open(ctx):
    view = getattr(ctx.win, "_camera_view", None) if ctx.win else None
    if view is None or not getattr(view, "active", False):
        return set()
    return {p.kind for p in view.panels if p.closing < 0}


def _loop(ctx, stop):
    while not stop.is_set():
        kinds, now = _open(ctx), time.time()
        try:
            if "news" in kinds and now - D["news_at"] > 900:
                D["news_at"] = now; D["news"] = fetch_news()
            if "forecast" in kinds and now - D["wx_at"] > 1800:
                D["wx_at"] = now; D["wx"] = fetch_forecast()
        except Exception as exc:
            print(f"[holo_feeds] {exc}")
        stop.wait(1.5)


def start(ctx):
    D["ctx"] = ctx
    ctx.state["stop"] = ev = threading.Event()
    threading.Thread(target=_loop, args=(ctx, ev), daemon=True, name="holo-feeds").start()


def stop(ctx):
    if ctx.state.get("stop"):
        ctx.state["stop"].set()


def on_event(ctx, kind, *args):
    if kind == "transcript" and len(args) >= 2:
        who, text = str(args[0]), " ".join(str(args[1]).split())
        if D["log"] and D["log"][-1][0] == who and time.monotonic() - D["log"][-1][2] < 4:
            w, t, at = D["log"].pop()                                  # chunks of one utterance join up
            D["log"].append((who, (t + " " + text)[-220:], at))
        else:
            D["log"].append((who, text[-220:], time.monotonic()))


HOLO = {"news": ("HEADLINES", paint_news, (330, 170)), "forecast": ("FORECAST · 24H", paint_forecast, (330, 180)),
        "log": ("COMMS LOG", paint_log, (340, 170)), "spectrum": ("SPECTRUM", paint_spectrum, (230, 230))}

