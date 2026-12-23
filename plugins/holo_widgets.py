"""Holo Desk widgets: four more displays for the desk's wheel.

    WEATHER RADAR   live precipitation (RainViewer) over a dark map, animated,
                    with a radar sweep, centred on you
    NOW PLAYING     Music / Spotify track and progress, plus the live spectrum
                    when the music visualiser plugin is on
    MARKETS         price, day change and an intraday sparkline (Yahoo, keyless);
                    edit config/plugins/holo_widgets/stocks.json for your list
    3D MODEL        a turning wireframe of your newest .obj / .stl in
                    ~/Documents/JARVIS/Models (a torus knot until you add one)

Painting reads cached data only; a background thread fetches -- and only
for displays that are actually open on the desk.
"""
import json
import math
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen

PLUGIN = {
    "name": "holo_widgets",
    "description": "Extra Holo Desk displays: weather radar, now playing, markets ticker and a 3D model viewer.",
}
MODELS_DIR = Path.home() / "Documents" / "JARVIS" / "Models"
DEFAULT_STOCKS = ["AAPL", "NVDA", "TSLA", "BTC-USD"]
UA = {"User-Agent": "Mozilla/5.0 (JARVIS holo desk)"}
D: dict = {"radar": None, "radar_at": 0.0, "music": None, "music_at": 0.0, "stocks": [], "stocks_at": 0.0,
           "model": None, "model_src": "", "model_at": 0.0}


def _font(size, mono=False):
    from hub_fonts import F
    return F(size, mono=mono)


def _get(url, raw=False, timeout=8):
    with urlopen(Request(url, headers=UA), timeout=timeout) as r:
        b = r.read()
    return b if raw else json.loads(b.decode())


# ── data ───────────────────────────────────────────────────────────────────
def _tile_xy(lat, lon, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def fetch_radar():
    """Base map + the last few radar frames, as QImages (built off the GUI thread)."""
    from actions import maps_core as mc
    loc, z = mc.location(), 6
    fx, fy = _tile_xy(loc["lat"], loc["lon"], z)
    tx, ty = int(fx), int(fy)
    meta = _get("https://api.rainviewer.com/public/weather-maps.json")
    frames = (meta.get("radar") or {}).get("past", [])[-6:]
    size = 256 * 3
    base = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied); base.fill(QColor(4, 10, 16))
    p = QPainter(base)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            try:
                img = QImage.fromData(_get("https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/"
                                           f"MapServer/tile/{z}/{ty + dy}/{tx + dx}", raw=True))
                p.drawImage((dx + 1) * 256, (dy + 1) * 256, img)
            except Exception:
                pass
    p.end()
    layers = []
    for f in frames:
        img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied); img.fill(Qt.GlobalColor.transparent)
        q = QPainter(img)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                try:
                    t = QImage.fromData(_get(f"{meta['host']}{f['path']}/256/{z}/{tx + dx}/{ty + dy}/2/1_1.png", raw=True))
                    q.drawImage((dx + 1) * 256, (dy + 1) * 256, t)
                except Exception:
                    pass
        q.end()
        layers.append((f.get("time", 0), img))
    return {"base": base, "layers": layers, "me": ((fx - tx + 1) * 256, (fy - ty + 1) * 256), "where": loc.get("label", "")}


_NOW_PLAYING = '''
on np(appName)
  if application appName is running then
    tell application appName
      if player state is playing then return appName & "|" & (name of current track) & "|" & (artist of current track) & "|" & (player position as text) & "|" & ((duration of current track) as text)
    end tell
  end if
  return ""
end np
set r to np("Spotify")
if r is "" then set r to np("Music")
return r'''


def fetch_music():
    if sys.platform == "win32":
        from core.win import system
        np_ = system.now_playing()
        if not np_.get("title") or not np_.get("playing", True):
            return None
        return {"app": np_.get("app", ""), "name": np_["title"], "artist": np_.get("artist", ""),
                "pos": float(np_.get("position") or 0), "dur": float(np_.get("duration") or 0), "at": time.monotonic()}
    out = subprocess.run(["osascript", "-e", _NOW_PLAYING], capture_output=True, text=True, timeout=4).stdout.strip()
    if not out:
        return None
    app, name, artist, pos, dur = (out.split("|") + ["", "", "", "0", "0"])[:5]
    dur_s = float(dur or 0) / (1000 if app == "Spotify" else 1)       # Spotify reports milliseconds
    return {"app": app, "name": name, "artist": artist, "pos": float(pos or 0), "dur": dur_s, "at": time.monotonic()}


def fetch_stocks(symbols):
    rows = []
    for s in symbols[:6]:
        try:
            r = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?range=1d&interval=5m")["chart"]["result"][0]
            closes = [c for c in r["indicators"]["quote"][0]["close"] if c is not None]
            price = r["meta"].get("regularMarketPrice") or (closes[-1] if closes else 0)
            prev = r["meta"].get("chartPreviousClose") or r["meta"].get("previousClose") or price
            rows.append({"sym": s, "price": price, "chg": (price - prev) / prev * 100 if prev else 0, "spark": closes[-78:]})
        except Exception:
            rows.append({"sym": s, "price": None, "chg": 0, "spark": []})
    return rows


def load_model(path: Path | None):
    """(vertices, edges) normalised to a unit sphere, Y up, at most ~2400 edges."""
    if path is None:
        return _torus_knot(), "TORUS KNOT"
    verts, faces = [], []
    z_up = path.suffix.lower() == ".stl"                               # CAD/print files stand on Z
    if path.suffix.lower() == ".obj":
        text = path.read_text(errors="ignore")
        z_up = "Z up" in text[:200]
        for line in text.splitlines():
            if line.startswith("v "):
                verts.append(tuple(float(v) for v in line.split()[1:4]))
            elif line.startswith("f "):
                faces.append([int(t.split("/")[0]) - 1 for t in line.split()[1:]])
    else:                                                               # binary STL
        b = path.read_bytes()
        n = struct.unpack_from("<I", b, 80)[0]
        for i in range(min(n, 60000)):
            tri = struct.unpack_from("<12f", b, 84 + i * 50)
            base = len(verts)
            verts += [tri[3:6], tri[6:9], tri[9:12]]
            faces.append([base, base + 1, base + 2])
    edges = set()
    for f in faces:
        for a, b in zip(f, f[1:] + f[:1]):
            edges.add((min(a, b), max(a, b)))
    edges = list(edges)
    if len(edges) > 2400:
        edges = edges[:: math.ceil(len(edges) / 2400)]
    if z_up:
        verts = [(x, z, -y) for x, y, z in verts]
    return _normalise(verts, edges), path.stem.upper()


def _normalise(verts, edges):
    cx, cy, cz = (sum(v[i] for v in verts) / len(verts) for i in range(3))
    r = max(math.dist(v, (cx, cy, cz)) for v in verts) or 1
    return [((x - cx) / r, (y - cy) / r, (z - cz) / r) for x, y, z in verts], edges


def _torus_knot(p=2, q=3, n=220, m=8):
    verts, edges = [], []
    for i in range(n):
        u = i / n * 2 * math.pi * p
        cu, su, qu = math.cos(u), math.sin(u), q / p * u
        rr = 2 + math.cos(qu)
        c = (rr * cu, rr * su, -math.sin(qu))
        for j in range(m):                                               # a thin tube round the curve
            a = j / m * 2 * math.pi
            verts.append((c[0] + .45 * math.cos(a) * cu, c[1] + .45 * math.cos(a) * su, c[2] + .45 * math.sin(a)))
            k = i * m + j
            edges.append((k, i * m + (j + 1) % m))
            edges.append((k, ((i + 1) % n) * m + j))
    return _normalise(verts, edges)


def _newest_model():
    try:
        files = [f for f in MODELS_DIR.glob("*") if f.suffix.lower() in (".obj", ".stl")]
        return max(files, key=lambda f: f.stat().st_mtime) if files else None
    except OSError:
        return None


# ── the fetch loop: only what's on the desk ───────────────────────────────
def _open_kinds(ctx):
    view = getattr(ctx.win, "_camera_view", None)
    if view is None or not getattr(view, "active", False):
        return set()
    return {p.kind for p in view.panels if p.closing < 0}


def _loop(ctx, stop):
    while not stop.is_set():
        kinds, now = _open_kinds(ctx), time.time()
        try:
            if "music" in kinds and now - D["music_at"] > 3:
                D["music"], D["music_at"] = fetch_music(), now
            if "stocks" in kinds and now - D["stocks_at"] > 120:
                f = ctx.data_dir / "stocks.json"
                syms = json.loads(f.read_text()) if f.exists() else DEFAULT_STOCKS
                D["stocks"], D["stocks_at"] = fetch_stocks(syms), now
            if "radar" in kinds and now - D["radar_at"] > 600:
                D["radar_at"] = now
                D["radar"] = fetch_radar()
            if "model" in kinds and now - D["model_at"] > 20:
                D["model_at"] = now
                src = _newest_model()
                if str(src) != D["model_src"] or D["model"] is None:
                    D["model"], D["model_src"] = load_model(src), str(src)
        except Exception as exc:
            print(f"[holo_widgets] {exc}")
        stop.wait(1.0)


def start(ctx):
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    ctx.state["stop"] = ev = threading.Event()
    threading.Thread(target=_loop, args=(ctx, ev), daemon=True, name="holo-widgets").start()


def stop(ctx):
    if ctx.state.get("stop"):
        ctx.state["stop"].set()


# ── painting (GUI thread, cached data only) ──────────────────────────────
def _wait(p, r, col, text):
    p.setFont(_font(8, mono=True)); p.setPen(QColor(col.red(), col.green(), col.blue(), 170))
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)


def paint_radar(p, r, col, now):
    d = D["radar"]
    if not d:
        return _wait(p, r, col, "SCANNING…")
    mx, my = d["me"]
    span = 140                                                          # source px each side of you
    src = QRectF(mx - span * r.width() / r.height(), my - span, 2 * span * r.width() / r.height(), 2 * span)
    clip = QPainterPath(); clip.addRoundedRect(r, 8, 8)
    p.save(); p.setClipPath(clip)
    p.setOpacity(0.85); p.drawImage(r, d["base"], src)
    if d["layers"]:
        i = int(now * 2) % (len(d["layers"]) + 2)                       # loop, holding the newest a beat
        p.setOpacity(0.9); p.drawImage(r, d["layers"][min(i, len(d["layers"]) - 1)][1], src)
    p.setOpacity(1)
    c = r.center()
    for k in (1, 2, 3):                                                 # range rings + a sweep
        p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 60), 1)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, r.height() * .16 * k, r.height() * .16 * k)
    a = (now * 1.4) % (2 * math.pi)
    for k in range(18):
        aa = a - k * .035
        p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), max(0, 150 - k * 9)), 2))
        p.drawLine(c, QPointF(c.x() + math.cos(aa) * r.width(), c.y() + math.sin(aa) * r.width()))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor("#ffffff")); p.drawEllipse(c, 3, 3)
    p.restore()
    if d["layers"]:
        p.setFont(_font(7, mono=True)); p.setPen(QColor(230, 250, 255, 200))
        stamp = time.strftime("%H:%M", time.localtime(d["layers"][min(int(now * 2) % (len(d["layers"]) + 2), len(d["layers"]) - 1)][0]))
        p.drawText(r.adjusted(6, 4, -6, -4), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, stamp)


def paint_music(p, r, col, now):
    m, viz = D["music"], sys.modules.get("plugins.music_visualizer")
    live = getattr(viz, "LATEST", None) if viz else None
    playing = live and live.get("playing") and time.monotonic() - live.get("t", 0) < 1.5
    if not m and not playing:
        return _wait(p, r, col, "NOTHING PLAYING")
    white = QColor("#e8fbff")
    p.setFont(_font(10.5)); p.setPen(white)
    title = m["name"] if m else "System audio"
    p.drawText(QRectF(r.left(), r.top(), r.width(), 18), Qt.AlignmentFlag.AlignVCenter,
               p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, int(r.width())))
    p.setFont(_font(7.5, mono=True)); p.setPen(QColor(col.red(), col.green(), col.blue(), 210))
    p.drawText(QRectF(r.left(), r.top() + 18, r.width(), 14), Qt.AlignmentFlag.AlignVCenter,
               ((m["artist"] + "  ·  " + m["app"].upper()) if m else "LIVE").upper()[:48])
    bands = live["bands"] if playing else [0.12 + 0.1 * math.sin(now * 3 + i) for i in range(16)]
    bw = r.width() / 16
    base = r.bottom() - 14
    for i, b in enumerate(bands):
        h = max(2.0, b * (r.height() - 52))
        g = QLinearGradient(0, base - h, 0, base)
        g.setColorAt(0, col.lighter(160)); g.setColorAt(1, QColor(col.red(), col.green(), col.blue(), 70))
        p.fillRect(QRectF(r.left() + i * bw + 1.5, base - h, bw - 3, h), g)
    if m and m["dur"] > 0:
        pos = min(m["dur"], m["pos"] + (time.monotonic() - m["at"]))
        bar = QRectF(r.left(), r.bottom() - 6, r.width(), 3)
        p.fillRect(bar, QColor(255, 255, 255, 30))
        p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * pos / m["dur"], 3), col.lighter(140))


def paint_stocks(p, r, col, now):
    rows = D["stocks"]
    if not rows:
        return _wait(p, r, col, "CONNECTING TO MARKETS…")
    h = min(26.0, r.height() / max(1, len(rows)))
    for i, s in enumerate(rows):
        y = r.top() + i * h
        up = s["chg"] >= 0
        tint = QColor("#3dffa2") if up else QColor("#ff5577")
        p.setFont(_font(8, mono=True)); p.setPen(QColor("#e8fbff"))
        p.drawText(QRectF(r.left(), y, 70, h), Qt.AlignmentFlag.AlignVCenter, s["sym"])
        price = "—" if s["price"] is None else (f"{s['price']:,.0f}" if s["price"] > 999 else f"{s['price']:.2f}")
        p.drawText(QRectF(r.right() - 120, y, 64, h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, price)
        p.setPen(tint)
        p.drawText(QRectF(r.right() - 54, y, 54, h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   f"{'▲' if up else '▼'}{abs(s['chg']):.1f}%")
        sp = s["spark"]
        if len(sp) > 2:                                                 # the day, as a line
            lo, hi = min(sp), max(sp)
            x0, w = r.left() + 62, r.width() - 190
            pts = [QPointF(x0 + w * k / (len(sp) - 1), y + h - 4 - (v - lo) / ((hi - lo) or 1) * (h - 8)) for k, v in enumerate(sp)]
            p.setPen(QPen(QColor(tint.red(), tint.green(), tint.blue(), 200), 1.3))
            p.drawPolyline(pts)


def paint_model(p, r, col, now):
    m = D["model"]
    if not m:
        return _wait(p, r, col, "LOADING MODEL…")
    (verts, edges), name = m
    ay, ax = now * .6, .45 + .15 * math.sin(now * .4)
    cy, sy, cx, sx = math.cos(ay), math.sin(ay), math.cos(ax), math.sin(ax)
    s, c = min(r.width(), r.height()) * .42, r.center()
    proj = []
    for x, y, z in verts:
        x, z = x * cy - z * sy, x * sy + z * cy
        y, z = y * cx - z * sx, y * sx + z * cx
        k = 2.6 / (2.6 + z)
        proj.append((c.x() + x * s * k, c.y() - y * s * k, z))
    near, far = [], []
    for a, b in edges:
        pa, pb = proj[a], proj[b]
        (near if pa[2] + pb[2] < 0 else far).append(QLineF(pa[0], pa[1], pb[0], pb[1]))
    p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 70), 1)); p.drawLines(far)
    p.setPen(QPen(col.lighter(150), 1.1)); p.drawLines(near)
    p.setFont(_font(7, mono=True)); p.setPen(QColor(230, 250, 255, 170))
    p.drawText(r.adjusted(2, 0, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, f"{name} · {len(edges)} EDGES")


HOLO = {"radar": ("WEATHER RADAR", paint_radar), "music": ("NOW PLAYING", paint_music),
        "stocks": ("MARKETS", paint_stocks), "model": ("3D MODEL", paint_model)}
