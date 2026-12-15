"""The phone side of JARVIS: who may connect, and the app they connect to.

Access, in three locks:

  1. A one-time key that only the Mac can show (the hub's Remote button):
     a 6-character code, or the QR that carries it. 10 minutes, one use.
  2. Approval on the Mac. Using the key does NOT let a phone in: it opens a
     pairing request, and the Mac asks -- banner plus Touch ID -- "Pair this
     phone?". The phone waits until the owner says yes at the Mac.
  3. A device token, stored on the phone, that the server keeps only as a
     SHA-256 hash (config/phone_devices.json). It mints short-lived access
     tokens (12 h). Every paired phone is listed and revocable.

Failed keys are rate-limited per address, so the 6-character code cannot be
walked in its ten minutes. Use Tailscale to reach the Mac away from home;
never forward the port to the open internet.

The app: "/" is a full-screen PWA (static/phone.html) -- the reactor, voice,
the conversation, quick actions and the phone actions JARVIS sends (maps,
calls, messages, Shortcuts). The older command centre lives on at /console.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).parent / "static"
DEVICES_FILE = BASE_DIR / "config" / "phone_devices.json"
TOKEN_TTL = 12 * 3600
PAIR_TTL = 180                 # a pairing request the Mac never answered expires
ORB_FILES = {"three.min.js", "fx.js", "reactor.js"}


def _h(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class DeviceRegistry:
    """Paired phones. Only hashes of device tokens ever touch the disk."""

    def __init__(self, path: Path = DEVICES_FILE):
        self.path = path
        self._lock = threading.Lock()
        self._d: dict[str, dict] = {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._d = data
        except Exception:
            pass

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._d, indent=1), encoding="utf-8")
            tmp.replace(self.path)
            try:
                self.path.chmod(0o600)
            except Exception:
                pass
        except Exception as exc:
            print(f"[Phone] could not save devices: {exc}")

    def add(self, session_key: str, name: str = "iPhone", ua: str = "") -> tuple[str, str]:
        """New device -> (device_token, device_id). The token is shown once, to the phone."""
        dev_tok = secrets.token_urlsafe(32)
        did = secrets.token_hex(4)
        with self._lock:
            self._d[_h(dev_tok)] = {"id": did, "name": name[:40] or "iPhone", "ua": ua[:160],
                                   "key": session_key, "created": int(time.time()), "seen": int(time.time())}
            self._save()
        return dev_tok, did

    def lookup(self, dev_tok: str) -> dict | None:
        if not dev_tok:
            return None
        with self._lock:
            rec = self._d.get(_h(dev_tok))
            if rec is not None:
                rec["seen"] = int(time.time())
                self._save()
            return dict(rec) if rec else None

    def list(self) -> list[dict]:
        with self._lock:
            return [{k: v for k, v in r.items() if k != "key"} for r in self._d.values()]

    def revoke(self, device_id: str | None = None) -> int:
        """One device by id, or every device when id is None."""
        with self._lock:
            before = len(self._d)
            self._d = {} if device_id is None else {h: r for h, r in self._d.items() if r["id"] != device_id}
            self._save()
            return before - len(self._d)

    def __len__(self) -> int:
        return len(self._d)


class RateLimiter:
    """At most `limit` failures per address per `window` seconds."""

    def __init__(self, limit: int = 5, window: float = 600.0):
        self.limit, self.window = limit, window
        self._fails: dict[str, list[float]] = {}

    def blocked(self, addr: str) -> bool:
        now = time.time()
        hits = [t for t in self._fails.get(addr, []) if now - t < self.window]
        self._fails[addr] = hits
        return len(hits) >= self.limit

    def fail(self, addr: str) -> None:
        self._fails.setdefault(addr, []).append(time.time())

    def clear(self, addr: str) -> None:
        self._fails.pop(addr, None)


class PairingBook:
    """Pairing requests waiting for the owner to approve them at the Mac."""

    def __init__(self):
        self._p: dict[str, dict] = {}
        self._lock = threading.Lock()

    def open(self, session_key: str, name: str, ua: str, addr: str) -> str:
        pid = secrets.token_urlsafe(12)
        with self._lock:
            now = time.time()
            self._p = {k: v for k, v in self._p.items() if now - v["at"] < PAIR_TTL}
            self._p[pid] = {"key": session_key, "name": name, "ua": ua, "addr": addr, "at": now,
                            "state": "pending", "grant": None}
        return pid

    def get(self, pid: str) -> dict | None:
        with self._lock:
            p = self._p.get(pid)
            if p and time.time() - p["at"] > PAIR_TTL and p["state"] == "pending":
                p["state"] = "expired"
            return dict(p) if p else None

    def decide(self, pid: str, ok: bool, grant: dict | None = None) -> None:
        with self._lock:
            if pid in self._p and self._p[pid]["state"] == "pending":
                self._p[pid]["state"] = "approved" if ok else "denied"
                self._p[pid]["grant"] = grant

    def take(self, pid: str) -> dict | None:
        """Hand an approved grant over exactly once."""
        with self._lock:
            p = self._p.get(pid)
            if p and p["state"] == "approved" and p["grant"]:
                g, p["grant"], p["state"] = p["grant"], None, "done"
                return g
        return None


def device_name(ua: str) -> str:
    u = ua or ""
    for k in ("iPhone", "iPad", "Android", "Macintosh", "Windows"):
        if k in u:
            return {"Macintosh": "Mac browser", "Windows": "Windows browser"}.get(k, k)
    return "Phone"


def make_icons() -> None:
    """apple-touch-icon / PWA icons from the app icon, once."""
    out = {180: STATIC_DIR / "icon-180.png", 512: STATIC_DIR / "icon-512.png"}
    if all(p.exists() for p in out.values()):
        return
    try:
        from PIL import Image
        src = BASE_DIR / "tools" / "jarvis.icns"
        im = Image.open(src)
        best = max(im.info.get("sizes") or [im.size])     # icns sizes are (w, h, scale)
        if len(best) == 3:
            im.size = best[:2]
            im.load(scale=best[2])
        else:
            im.size = best
            im.load()
        im = im.convert("RGBA")
        for size, path in out.items():
            bg = Image.new("RGBA", (size, size), (2, 8, 14, 255))
            ic = im.resize((size, size), Image.LANCZOS)
            bg.alpha_composite(ic)
            bg.convert("RGB").save(path)
    except Exception as exc:
        print(f"[Phone] icons unavailable ({exc})")


MANIFEST = {
    "name": "JARVIS", "short_name": "JARVIS", "start_url": "/", "display": "standalone",
    "background_color": "#01060b", "theme_color": "#01060b", "orientation": "portrait",
    "icons": [{"src": "/icon-180.png", "sizes": "180x180", "type": "image/png"},
              {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}],
}


# ── a real certificate, via Tailscale ─────────────────────────────────────────
# iOS gives a page the microphone (and a proper home-screen app) only over
# trusted HTTPS. A self-signed certificate means warnings and no mic. With
# Tailscale on the Mac and the phone, and "HTTPS Certificates" enabled for the
# tailnet, `tailscale cert` issues a real certificate for the Mac's
# <name>.<tailnet>.ts.net address -- private to your tailnet, valid everywhere.
TS_CERT = BASE_DIR / "config" / "certs" / "tailscale.crt"
TS_KEY = BASE_DIR / "config" / "certs" / "tailscale.key"


def _ts_exe() -> str:
    import shutil
    exe = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    return exe if Path(exe).exists() else ""


def tailscale_name() -> str:
    """This Mac's MagicDNS name (e.g. 'macbook.tail1234.ts.net'), or ''."""
    exe = _ts_exe()
    if not exe:
        return ""
    import subprocess
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=4)
        name = (json.loads(out.stdout or "{}").get("Self") or {}).get("DNSName", "")
        return name.rstrip(".")
    except Exception:
        return ""


def ensure_tailscale_cert() -> str:
    """Fetch/renew the tailnet certificate. Returns the hostname it is valid for, or ''."""
    name = tailscale_name()
    if not name:
        return ""
    fresh = TS_CERT.exists() and time.time() - TS_CERT.stat().st_mtime < 30 * 86400
    if not fresh:
        import subprocess
        try:
            TS_CERT.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run([_ts_exe(), "cert", "--cert-file", str(TS_CERT), "--key-file", str(TS_KEY), name],
                           capture_output=True, text=True, timeout=60)
            try:
                TS_KEY.chmod(0o600)
            except Exception:
                pass
        except Exception as exc:
            print(f"[Phone] tailscale cert failed: {exc}")
    return name if TS_CERT.exists() and TS_KEY.exists() else ""
