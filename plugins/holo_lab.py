"""Holo lab: five more Holo Desk displays, drawn like a workshop hologram.

    EARTH     a dot-matrix globe turning, your location pinging, the last day's
              earthquakes (USGS) flaring where they struck
    CORE      the machine as a reactor: CPU, memory, battery, disk as rings
    NET SCOPE network down / up as an oscilloscope trace
    CLOCKS    four world clocks (edit config/plugins/holo_lab/clocks.json)
    ORRERY    the planets where they really are today, on their orbits

Static parts are drawn once into pixmaps; a sampler thread runs only while
one of these displays is open.
"""
import json
import tempfile
import math
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainterPath, QPen, QPolygonF, QRadialGradient

PLUGIN = {"name": "holo_lab", "description": "Holo Desk displays: Earth globe with quakes, system core rings, network scope, world clocks, live orrery."}
BASE = Path(__file__).resolve().parent.parent
TOPO = BASE / "orb3d" / "globe" / "countries-110m.json"
CLOCKS = [("RIYADH", "Asia/Riyadh"), ("LONDON", "Europe/London"), ("NEW YORK", "America/New_York"), ("TOKYO", "Asia/Tokyo")]
D: dict = {"land": None, "quakes": [], "quakes_at": 0.0, "me": None, "net": deque(maxlen=120), "sys": {}, "ctx": None}


def _f(size, mono=False, display=False):
    from hub_fonts import F
    return F(size, mono=mono, display=display)


def _a(c: QColor, a: float) -> QColor:
    k = QColor(c); k.setAlpha(max(0, min(255, int(a)))); return k


# ── EARTH ─────────────────────────────────────────────────────────────────
def land_points(step: float = 2.2) -> np.ndarray:
    """(n, 3) unit vectors of land, from the globe's TopoJSON (cached on disk)."""
    cache = (D["ctx"].data_dir if D["ctx"] else Path(tempfile.gettempdir())) / f"land_{step}.npy"
    if cache.exists():
        return np.load(cache)
    topo = json.loads(TOPO.read_text(encoding="utf-8"))
    sc, tr = topo["transform"]["scale"], topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        x = y = 0
        pts = []
        for dx, dy in arc:
            x += dx; y += dy
            pts.append((x * sc[0] + tr[0], y * sc[1] + tr[1]))
        arcs.append(pts)

    def ring(idx):
        out = []
        for i in idx:
            a = arcs[i] if i >= 0 else arcs[~i][::-1]
            out += a[1:] if out else a
        return np.array(out)
    rings = []
    for g in topo["objects"]["countries"]["geometries"]:
        polys = g.get("arcs") or []
        polys = [polys] if g.get("type") == "Polygon" else polys
        for poly in polys:
            if poly:
                rings.append(ring(poly[0]))                        # outer ring only
    lons, lats = np.meshgrid(np.arange(-180, 180, step), np.arange(-88, 88, step))
    lon, lat = lons.ravel(), lats.ravel()
    land = np.zeros(lon.shape, bool)
    for rg in rings:
        x0, x1, y0, y1 = rg[:, 0].min(), rg[:, 0].max(), rg[:, 1].min(), rg[:, 1].max()
        m = (lon >= x0) & (lon <= x1) & (lat >= y0) & (lat <= y1) & ~land
        if not m.any():
            continue
        px, py = lon[m], lat[m]
        inside = np.zeros(px.shape, bool)
        xs, ys = rg[:, 0], rg[:, 1]
        xj, yj = np.roll(xs, 1), np.roll(ys, 1)
        for xa, ya, xb, yb in zip(xs, ys, xj, yj):                 # ray casting, vectorised over points
            hit = ((ya > py) != (yb > py)) & (px < (xb - xa) * (py - ya) / ((yb - ya) or 1e-12) + xa)
            inside ^= hit
        land[np.where(m)[0][inside]] = True
    la, lo = np.radians(lat[land]), np.radians(lon[land])
    pts = np.stack([np.cos(la) * np.cos(lo), np.sin(la), np.cos(la) * np.sin(lo)], axis=1).astype(np.float32)
    try:
        np.save(cache, pts)
    except OSError:
        pass
    return pts


def _sph(lat, lon):
    la, lo = math.radians(lat), math.radians(lon)
    return np.array([math.cos(la) * math.cos(lo), math.sin(la), math.cos(la) * math.sin(lo)])


def paint_earth(p, r, col, now):
    land = D["land"]
    if land is None:
        p.setFont(_f(8, mono=True)); p.setPen(col); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "MAPPING THE PLANET…"); return
    c, R = r.center(), min(r.width(), r.height()) * .46
    me = D["me"] or (24.7, 46.7)
    yaw = math.radians(me[1]) - math.pi / 2 + now * .1                # starts on you, then turns east-to-west
    tilt = math.radians(-20)                                          # lean the north toward you
    cy, sy, ct, st = math.cos(yaw), math.sin(yaw), math.cos(tilt), math.sin(tilt)
    rot = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]) @ np.array([[1, 0, 0], [0, ct, -st], [0, st, ct]]).T

    def proj(v):
        w = v @ rot.T
        return -w[..., 0], w[..., 1], w[..., 2]                       # east to the right
    g = QRadialGradient(c, R * 1.25)
    g.setColorAt(.75, _a(col, 40)); g.setColorAt(1, _a(col, 0))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(c, R * 1.25, R * 1.25)
    p.setBrush(QColor(2, 14, 22, 200)); p.setPen(QPen(_a(col, 120), 1)); p.drawEllipse(c, R, R)
    x, y, z = proj(land)
    front = z > 0
    for lo, hi, a in ((0, .35, 90), (.35, .7, 170), (.7, 1.01, 255)):  # three brightness bands: depth, one call each
        m = front & (z >= lo) & (z < hi)
        pen = QPen(_a(col.lighter(130), a), 2.2); pen.setCapStyle(Qt.PenCapStyle.RoundCap); p.setPen(pen)
        p.drawPoints(QPolygonF([QPointF(xi, yi) for xi, yi in zip(c.x() + x[m] * R, c.y() - y[m] * R)]))
    p.setPen(QPen(_a(col, 45), 1)); p.setBrush(Qt.BrushStyle.NoBrush)
    if D.get("grat") is None:
        D["grat"] = [np.array([_sph(lat, lo) for lo in range(-180, 181, 6)]) for lat in (-60, -30, 0, 30, 60)]
    for pts in D["grat"]:                                              # graticule
        gx, gy, gz = proj(pts)
        for i in range(len(pts) - 1):
            if gz[i] > 0 and gz[i + 1] > 0:
                p.drawLine(QPointF(c.x() + gx[i] * R, c.y() - gy[i] * R), QPointF(c.x() + gx[i + 1] * R, c.y() - gy[i + 1] * R))
    for qlat, qlon, mag in D["quakes"][:40]:
        qx, qy, qz = proj(_sph(qlat, qlon))
        if qz > 0:
            k = (now * .8 + qlon * .01) % 1
            p.setPen(QPen(QColor(255, 90, 90, int(200 * (1 - k))), 1.2)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(c.x() + qx * R, c.y() - qy * R), 2 + mag * 2.2 * k, 2 + mag * 2.2 * k)
    mx, my, mz = proj(_sph(*me))
    if mz > 0:
        q = QPointF(c.x() + mx * R, c.y() - my * R)
        k = (now * .9) % 1
        p.setPen(QPen(_a(QColor("#ffffff"), 230 * (1 - k)), 1.5)); p.drawEllipse(q, 3 + 14 * k, 3 + 14 * k)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor("#ffffff")); p.drawEllipse(q, 2.6, 2.6)
    p.setFont(_f(6.5, mono=True)); p.setPen(_a(col, 200))
    p.drawText(r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, f"{len(D['quakes'])} QUAKES · 24H")


# ── CORE ──────────────────────────────────────────────────────────────────
def paint_core(p, r, col, now):
    s = D["sys"]
    c, R = QPointF(r.center().x() - r.width() * .16, r.center().y()), min(r.height() * .46, r.width() * .3)
    rings = [("CPU", s.get("cpu", 0)), ("MEM", s.get("mem", 0)), ("BAT", s.get("bat", 0)), ("DISK", s.get("disk", 0))]
    for i, (name, v) in enumerate(rings):
        rr = R - i * R * .2
        rect = QRectF(c.x() - rr, c.y() - rr, 2 * rr, 2 * rr)
        p.setPen(QPen(_a(col, 35), 5)); p.drawArc(rect, 0, 360 * 16)
        hot = QColor("#ff5577") if v > 85 else col.lighter(120 + i * 10)
        pen = QPen(hot, 5); pen.setCapStyle(Qt.PenCapStyle.RoundCap); p.setPen(pen)
        p.drawArc(rect, 90 * 16, -int(360 * 16 * max(0, min(100, v)) / 100))
    p.setPen(QPen(_a(col, 160), 1))
    for k in range(24):                                                # a rotating tick ring outside
        a = math.radians(k * 15 + now * 20)
        p.drawLine(QPointF(c.x() + math.cos(a) * (R + 6), c.y() + math.sin(a) * (R + 6)),
                   QPointF(c.x() + math.cos(a) * (R + (12 if k % 3 == 0 else 9)), c.y() + math.sin(a) * (R + (12 if k % 3 == 0 else 9))))
    g = QRadialGradient(c, R * .32); g.setColorAt(0, col.lighter(180)); g.setColorAt(1, _a(col, 0))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(c, R * .32 * (1 + .08 * math.sin(now * 3)), R * .32 * (1 + .08 * math.sin(now * 3)))
    x = c.x() + R + 26
    for i, (name, v) in enumerate(rings):
        p.setFont(_f(7, mono=True)); p.setPen(_a(col, 200)); p.drawText(QPointF(x, r.top() + 22 + i * 30), name)
        p.setFont(_f(13, display=True)); p.setPen(QColor("#e8fbff")); p.drawText(QPointF(x + 40, r.top() + 24 + i * 30), f"{v:.0f}%")
    p.setFont(_f(6.5, mono=True)); p.setPen(_a(col, 170))
    p.drawText(QPointF(x, r.bottom() - 4), f"{s.get('procs', 0)} PROCS · UP {s.get('up', '')}")


# ── NET SCOPE ─────────────────────────────────────────────────────────────
def paint_scope(p, r, col, now):
    data = list(D["net"])
    p.setPen(QPen(_a(col, 30), 1))
    for k in range(1, 4):
        y = r.top() + r.height() * k / 4
        p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
    if len(data) < 2:
        return
    peak = max(1.0, max(max(d, u) for d, u in data))
    for idx, tint in ((0, col.lighter(140)), (1, QColor("#ff9f43"))):
        path = QPainterPath()
        for i, d in enumerate(data):
            x = r.left() + r.width() * i / (len(data) - 1)
            y = r.bottom() - 8 - (d[idx] / peak) * (r.height() - 22)
            path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
        for w, a in ((5, 40), (1.6, 240)):
            p.setPen(QPen(_a(tint, a), w)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
    d, u = data[-1]
    fmt = lambda v: f"{v / 1024:.1f} MB/s" if v > 1024 else f"{v:.0f} KB/s"
    p.setFont(_f(7, mono=True))
    p.setPen(col.lighter(150)); p.drawText(QPointF(r.left(), r.top() + 10), f"Down {fmt(d)}")
    p.setPen(QColor("#ff9f43")); p.drawText(QPointF(r.left() + 100, r.top() + 10), f"Up {fmt(u)}")


# ── CLOCKS ────────────────────────────────────────────────────────────────
def paint_clocks(p, r, col, now):
    cities = D.get("clocks") or CLOCKS
    n = len(cities)
    w = r.width() / n
    rad = min(w * .38, r.height() * .32)
    for i, (name, tz) in enumerate(cities):
        try:
            t = datetime.now(ZoneInfo(tz))
        except Exception:
            continue
        c = QPointF(r.left() + w * (i + .5), r.top() + rad + 6)
        day = 6 <= t.hour < 18
        p.setPen(QPen(_a(col, 150), 1.2)); p.setBrush(QColor(2, 14, 22, 160) if not day else _a(col, 28)); p.drawEllipse(c, rad, rad)
        p.setPen(QPen(_a(col, 120), 1))
        for k in range(12):
            a = math.radians(k * 30)
            p.drawLine(QPointF(c.x() + math.sin(a) * rad * .82, c.y() - math.cos(a) * rad * .82),
                       QPointF(c.x() + math.sin(a) * rad * .94, c.y() - math.cos(a) * rad * .94))
        sec = t.second + (now % 1)
        for frac, ln, wd, k in (((t.hour % 12 + t.minute / 60) / 12, .5, 2.4, QColor("#e8fbff")), ((t.minute + sec / 60) / 60, .74, 1.6, QColor("#e8fbff")),
                                (sec / 60, .86, 1, col.lighter(160))):
            a = 2 * math.pi * frac
            p.setPen(QPen(k, wd)); p.drawLine(c, QPointF(c.x() + math.sin(a) * rad * ln, c.y() - math.cos(a) * rad * ln))
        p.setFont(_f(7, mono=True)); p.setPen(_a(col, 220))
        p.drawText(QRectF(c.x() - w / 2, c.y() + rad + 4, w, 12), Qt.AlignmentFlag.AlignCenter, name)
        p.setFont(_f(9, display=True)); p.setPen(QColor("#e8fbff"))
        p.drawText(QRectF(c.x() - w / 2, c.y() + rad + 16, w, 14), Qt.AlignmentFlag.AlignCenter, t.strftime("%H:%M"))


# ── ORRERY ────────────────────────────────────────────────────────────────
# (name, semi-major axis AU, period years, mean longitude at J2000 deg, colour, size)
PLANETS = [("MERCURY", .387, .241, 252.25, "#b0a89a", 2), ("VENUS", .723, .615, 181.98, "#ffd28a", 3), ("EARTH", 1.0, 1.0, 100.46, "#4fc3ff", 3.2),
           ("MARS", 1.524, 1.881, 355.43, "#ff6b4a", 2.6), ("JUPITER", 5.203, 11.86, 34.40, "#ffcf99", 5), ("SATURN", 9.537, 29.46, 49.94, "#f3e2a9", 4.4),
           ("URANUS", 19.19, 84.01, 313.23, "#9ff5ff", 3.4), ("NEPTUNE", 30.07, 164.8, 304.88, "#6c8cff", 3.4)]


def planet_angles(when: datetime | None = None) -> list[float]:
    when = when or datetime.now(timezone.utc)
    yrs = (when - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / (365.25 * 86400)
    return [math.radians((L0 + 360 * yrs / P) % 360) for _n, _a_, P, L0, _c, _s in PLANETS]


def paint_orrery(p, r, col, now):
    c = r.center()
    R = min(r.width(), r.height()) * .48
    rad = lambda au: R * (math.sqrt(au) / math.sqrt(30.07))          # sqrt scale so the inner planets show
    sun = QRadialGradient(c, 12); sun.setColorAt(0, QColor("#fff6c8")); sun.setColorAt(1, QColor(255, 180, 60, 0))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(sun); p.drawEllipse(c, 12, 12)
    angs = planet_angles()
    for (name, au, _P, _L, hexc, size), a in zip(PLANETS, angs):
        rr = rad(au)
        p.setPen(QPen(_a(col, 45), 1)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(c, rr, rr * .62)
        a += now * .02 / max(.24, _P) ** .5                               # a little life on top of the real positions
        q = QPointF(c.x() + math.cos(a) * rr, c.y() - math.sin(a) * rr * .62)
        g = QRadialGradient(q, size * 2.4); g.setColorAt(0, QColor(hexc)); g.setColorAt(1, _a(QColor(hexc), 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(q, size * 2.4, size * 2.4)
        p.setBrush(QColor(hexc)); p.drawEllipse(q, size * .8, size * .8)
        if name in ("EARTH", "MARS", "JUPITER", "SATURN"):
            p.setFont(_f(5.5, mono=True)); p.setPen(_a(QColor(hexc), 210)); p.drawText(QPointF(q.x() + 5, q.y() - 4), name)
    p.setFont(_f(6.5, mono=True)); p.setPen(_a(col, 180))
    p.drawText(r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, datetime.now().strftime("%d %b %Y").upper())


# ── the sampler: only while something here is on the desk ────────────────
def _open(ctx):
    view = getattr(ctx.win, "_camera_view", None) if ctx.win else None
    try:
        if view is None or not getattr(view, "active", False):
            return set()
        return {p.kind for p in view.panels if p.closing < 0}
    except RuntimeError:                             # the window is closing and Qt has already deleted the desk
        return set()


def _loop(ctx, stop):
    import psutil
    last_net, last_t = psutil.net_io_counters(), time.time()
    while not stop.is_set():
        kinds = _open(ctx)
        try:
            if "earth" in kinds:
                if D["land"] is None:
                    D["land"] = land_points()
                if D["me"] is None:
                    from actions import maps_core as mc
                    loc = mc.location(); D["me"] = (loc["lat"], loc["lon"])
                if time.time() - D["quakes_at"] > 900:
                    D["quakes_at"] = time.time()
                    with urlopen(Request("https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson",
                                         headers={"User-Agent": "JARVIS"}), timeout=10) as f:
                        feats = json.loads(f.read())["features"]
                    D["quakes"] = sorted(((ft["geometry"]["coordinates"][1], ft["geometry"]["coordinates"][0], ft["properties"]["mag"] or 0)
                                          for ft in feats), key=lambda q: -q[2])
            if "core" in kinds:
                bat = psutil.sensors_battery()
                up = int(time.time() - psutil.boot_time())
                D["sys"] = {"cpu": psutil.cpu_percent(None), "mem": psutil.virtual_memory().percent, "bat": bat.percent if bat else 100,
                            "disk": psutil.disk_usage("/").percent, "procs": len(psutil.pids()), "up": f"{up // 86400}d {up % 86400 // 3600}h"}
            now, net = time.time(), psutil.net_io_counters()
            dt = max(.1, now - last_t)
            D["net"].append(((net.bytes_recv - last_net.bytes_recv) / 1024 / dt, (net.bytes_sent - last_net.bytes_sent) / 1024 / dt))
            last_net, last_t = net, now
        except Exception as exc:
            print(f"[holo_lab] {exc}")
        stop.wait(0.5 if kinds else 2.0)


def start(ctx):
    D["ctx"] = ctx
    try:
        D["clocks"] = [tuple(x) for x in json.loads((ctx.data_dir / "clocks.json").read_text())]
    except (OSError, ValueError, TypeError):
        D["clocks"] = CLOCKS
    ctx.state["stop"] = ev = threading.Event()
    threading.Thread(target=_loop, args=(ctx, ev), daemon=True, name="holo-lab").start()


def stop(ctx):
    if ctx.state.get("stop"):
        ctx.state["stop"].set()


HOLO = {"earth": ("EARTH", paint_earth, (300, 300)), "core": ("SYSTEM CORE", paint_core, (300, 190)),
        "scope": ("NET SCOPE", paint_scope, (280, 150)), "clocks": ("WORLD CLOCKS", paint_clocks, (340, 150)),
        "orrery": ("ORRERY", paint_orrery, (320, 240))}

