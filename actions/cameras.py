"""Public cameras, from the agencies that publish them for everyone to watch.

London (TfL JamCams), New South Wales (Live Traffic NSW), Austin, California
(Caltrans), Finland (Digitraffic) and Singapore (data.gov.sg), none needing a
key; and tourism webcams through Windy's free API when `windy_key` is set.
Most are still pictures that change every few minutes; a few have video.

Only feeds an agency publishes itself belong here. Lists of cameras found open
on the internet are other people's, and are never used.
"""
from __future__ import annotations

import gzip
import json
import math
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

CACHE = Path(__file__).resolve().parent.parent / "config" / "cache" / "cameras"
LIST_AGE_S = 12 * 3600                               # cameras rarely move
NEAR_KM, SHOW = 60.0, 12
MAX_LIVE, LIVE_FPS, LIVE_WIDTH, LIVE_LONGEST_S = 4, 6, 640, 600
BORDER_PAGE = "https://zatca.gov.sa/en/Pages/live-camera.aspx"     # Saudi customs, on its own site
CREDIT = {"tfl": "TfL JamCams", "nsw": "Transport for NSW", "austin": "City of Austin", "caltrans": "Caltrans",
          "finland": "Fintraffic / digitraffic.fi, CC BY 4.0", "singapore": "LTA, data.gov.sg", "windy": "Webcams provided by windy.com"}
_lock = threading.Lock()


def _get(url: str, headers: dict | None = None, timeout: float = 20):
    with urlopen(Request(url, headers={"User-Agent": "JARVIS/1.0 (personal use)", "Accept-Encoding": "gzip", **(headers or {})}), timeout=timeout) as r:
        b = r.read()
    return json.loads(gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b)


def _cam(src: str, id_, name: str, lat, lon, image: str, video: str = "") -> dict:
    return {"id": f"{src}:{id_}", "src": src, "name": " ".join(str(name).split()).title() if str(name).isupper() else " ".join(str(name).split()),
            "lat": round(float(lat), 5), "lon": round(float(lon), 5), "image": image, "video": video, "credit": CREDIT[src]}


def _tfl() -> list[dict]:
    out = []
    for p in _get("https://api.tfl.gov.uk/Place/Type/JamCam"):
        a = {x["key"]: x["value"] for x in p.get("additionalProperties", [])}
        if a.get("available") == "true" and a.get("imageUrl"):
            out.append(_cam("tfl", p["id"], p["commonName"], p["lat"], p["lon"], a["imageUrl"], a.get("videoUrl", "")))
    return out


def _nsw() -> list[dict]:
    return [_cam("nsw", f["id"], f["properties"]["title"], f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0], f["properties"]["href"])
            for f in _get("https://data.livetraffic.com/cameras/traffic-cam.json")["features"]]


def _austin() -> list[dict]:
    rows = _get("https://data.austintexas.gov/resource/b4k4-adkb.json?$limit=2000&camera_status=TURNED_ON")
    return [_cam("austin", r["camera_id"], r["location_name"], r["location"]["coordinates"][1], r["location"]["coordinates"][0], r["screenshot_address"])
            for r in rows if r.get("location") and r.get("screenshot_address")]


def _caltrans() -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor
    out, districts = [], (3, 4, 7, 11, 12)           # Sacramento, San Francisco, Los Angeles, San Diego, Orange County

    def rows_of(d: int) -> list[dict]:
        try:
            return _get(f"https://cwwp2.dot.ca.gov/data/d{d}/cctv/cctvStatusD{d:02d}.json", timeout=40)["data"]
        except (OSError, ValueError):
            return []
    with ThreadPoolExecutor(len(districts)) as pool:
        lists = list(pool.map(rows_of, districts))
    for d, rows in zip(districts, lists):
        for r in rows:
            c, loc = r["cctv"], r["cctv"]["location"]
            img = c["imageData"]
            if c.get("inService") == "true" and img["static"].get("currentImageURL"):
                out.append(_cam("caltrans", f"{d}-{c['index']}", f"{loc['locationName']}, {loc['nearbyPlace']}", loc["latitude"], loc["longitude"],
                                img["static"]["currentImageURL"], img.get("streamingVideoURL") or ""))
    return out


def _finland() -> list[dict]:
    out = []
    for f in _get("https://tie.digitraffic.fi/api/weathercam/v1/stations", {"Digitraffic-User": "JARVIS/personal"})["features"]:
        shots = [p["id"] for p in f["properties"].get("presets", []) if p.get("inCollection")]
        if shots:
            lon, lat = f["geometry"]["coordinates"][:2]
            out.append(_cam("finland", f["id"], f["properties"]["name"].split("_", 1)[-1].replace("_", " "), lat, lon, f"https://weathercam.digitraffic.fi/{shots[0]}.jpg"))
    return out


def _singapore() -> list[dict]:
    return [_cam("singapore", c["camera_id"], f"Expressway camera {c['camera_id']}", c["location"]["latitude"], c["location"]["longitude"], c["image"])
            for c in _get("https://api.data.gov.sg/v1/transport/traffic-images")["items"][0]["cameras"]]


# source -> (fetch, centre, how far its cameras reach in km, how long its list is good for)
SOURCES = {"tfl": (_tfl, (51.51, -.12), 45, LIST_AGE_S), "nsw": (_nsw, (-33.5, 151), 700, LIST_AGE_S), "austin": (_austin, (30.27, -97.74), 60, LIST_AGE_S),
           "caltrans": (_caltrans, (36.5, -119.8), 650, LIST_AGE_S), "finland": (_finland, (64.5, 26), 700, LIST_AGE_S),
           "singapore": (_singapore, (1.35, 103.82), 40, 240)}     # Singapore's picture links change with every picture
CITIES = ("London", "Sydney", "Austin", "Los Angeles", "San Francisco", "San Diego", "Helsinki", "Singapore")


def km(a, b, c, d) -> float:
    p, q = math.radians(a), math.radians(c)
    h = math.sin((q - p) / 2) ** 2 + math.cos(p) * math.cos(q) * math.sin(math.radians(d - b) / 2) ** 2
    return 12742 * math.asin(min(1, math.sqrt(h)))


def listing(src: str) -> list[dict]:
    f = CACHE / f"{src}.json"
    with _lock:
        fetch, _c, _r, good_for = SOURCES[src]
        old = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        if old is not None and time.time() - f.stat().st_mtime < good_for:
            return old
        try:
            got = fetch()
        except (OSError, ValueError, KeyError) as exc:
            print(f"[Cameras] {src}: {exc}")
            return old or []
        CACHE.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(got), encoding="utf-8")
        return got


def _windy(lat: float, lon: float) -> list[dict]:
    from core import models
    key = models.config().get("windy_key")
    if not key:
        return []
    try:
        d = _get(f"https://api.windy.com/webcams/api/v3/webcams?nearby={lat},{lon},{int(NEAR_KM)}&include=images,location,urls&limit=30",
                 {"x-windy-api-key": str(key)})
    except (OSError, ValueError) as exc:
        print(f"[Cameras] windy: {exc}")
        return []
    return [{**_cam("windy", w["webcamId"], w["title"], w["location"]["latitude"], w["location"]["longitude"], w["images"]["current"]["preview"]),
             "page": (w.get("urls") or {}).get("detail", "")} for w in d.get("webcams", []) if w.get("images")]


def near(lat: float, lon: float, radius: float = NEAR_KM) -> list[dict]:
    """Cameras around a point, nearest first. Only the sources that cover it are asked."""
    out = []
    for s, (_f, (a, b), reach, _g) in SOURCES.items():
        if km(lat, lon, a, b) <= reach + radius:
            out += listing(s)
    out += _windy(lat, lon)
    for c in out:
        c["km"] = round(km(lat, lon, c["lat"], c["lon"]), 1)
    return sorted((c for c in out if c["km"] <= radius), key=lambda c: c["km"])


# ── live pictures ──────────────────────────────────────────────────────────
class Live:
    """Video from one opened camera as small JPEGs. QtWebEngine has no H.264, so OpenCV decodes it here."""
    _open: dict[str, "Live"] = {}

    def __init__(self, cam: dict, on_frame):
        self.cam, self._on_frame, self._stop = cam, on_frame, threading.Event()

    @classmethod
    def start(cls, cam: dict, on_frame) -> bool:
        if not cam.get("video"):
            return False
        for k in [k for k in cls._open if k == cam["id"]] + list(cls._open)[:max(0, len(cls._open) - MAX_LIVE + 1)]:
            cls.stop(k)
        cls._open[cam["id"]] = live = cls(cam, on_frame)
        threading.Thread(target=live._run, daemon=True, name="camera-live").start()
        return True

    @classmethod
    def stop(cls, cam_id: str = "") -> None:
        for k in [cam_id] if cam_id else list(cls._open):
            live = cls._open.pop(k, None)
            if live:
                live._stop.set()

    def _run(self) -> None:
        import base64

        import cv2
        began, loops = time.monotonic(), 0
        while not self._stop.is_set() and time.monotonic() - began < LIVE_LONGEST_S and loops < 200:
            cap = cv2.VideoCapture(self.cam["video"])
            fps = cap.get(cv2.CAP_PROP_FPS) or 15
            fps = fps if 1 <= fps <= 60 else 15
            skip, n, t0 = max(1, round(fps / LIVE_FPS)), 0, time.monotonic()
            while not self._stop.is_set():
                ok, img = cap.read()
                if not ok:
                    break
                n += 1
                if n % skip:
                    continue
                h, w = img.shape[:2]
                if w > LIVE_WIDTH:
                    img = cv2.resize(img, (LIVE_WIDTH, int(h * LIVE_WIDTH / w)))
                ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    self._on_frame(self.cam["id"], "data:image/jpeg;base64," + base64.b64encode(jpg).decode())
                self._stop.wait(max(0, t0 + n / fps - time.monotonic()))
            cap.release()
            loops += 1                               # London's are ten-second clips: play them round again
            if n == 0:
                break
        self._open.pop(self.cam["id"], None)
