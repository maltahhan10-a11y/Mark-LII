""" "Hey Siri, Jarvis": one address, POST /order, that only answers on the Mac's own Tailscale address.

It is never bound to anything else: with Tailscale off there is simply no server. The Shortcut sends a
long random key that lives in the Keychain. Siri waits a few seconds and says the answer itself; whatever
takes longer, or needs a yes, goes to Telegram like everybody else's. One sentence can hold several orders.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core.remote import settings

TAILNET = ipaddress.ip_network("100.64.0.0/10")
PER_MINUTE, BIGGEST = 10, 8192
WAIT_S = 15.0                                        # Siri gives a Shortcut about half a minute in all
_TOOLS = ("/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")


def _tools() -> tuple:
    from core import opener
    return tuple(t for t in (*_TOOLS, opener.tailscale()) if t)


def tailscale_ip(run=subprocess.run) -> str:
    """This Mac's address on the private network, or ""."""
    for tool in _tools():
        try:
            r = run([tool, "ip", "-4"], capture_output=True, text=True, timeout=8)
        except (OSError, subprocess.SubprocessError):
            continue
        ip = (r.stdout or "").strip().splitlines()[:1]
        if r.returncode == 0 and ip and on_tailnet(ip[0]):
            return ip[0]
    return ""


def on_tailnet(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in TAILNET
    except ValueError:
        return False


class Siri:
    def __init__(self, desk, port: int = 8765, key=lambda: settings.secret(settings.SIRI_SERVICE), find=tailscale_ip, allowed=on_tailnet):
        self.desk, self.port, self._key, self._find, self._allowed = desk, port, key, find, allowed
        self._quit, self._server = threading.Event(), None
        self._calls: deque = deque()
        self._lock = threading.Lock()
        self.state = "waiting for Tailscale"
        self.address = ""
        self.wait_s = WAIT_S

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="siri").start()

    def stop(self) -> None:
        self._quit.set()
        self._close()

    def _close(self) -> None:
        s, self._server = self._server, None
        if s is not None:
            s.shutdown(); s.server_close()

    def _run(self) -> None:
        key = self._key()
        if len(key) < 20:
            self.state = "no key in the Keychain"
            return
        while not self._quit.is_set():                         # Tailscale comes and goes; follow it
            ip = self._find()
            if ip != self.address:
                self._close()
                self.address = ip
                self.state = self._open(ip, key) if ip else "waiting for Tailscale"
            self._quit.wait(60)

    def _open(self, ip: str, key: str) -> str:
        try:
            s = ThreadingHTTPServer((ip, self.port), self._handler(key))
        except OSError as exc:
            self.address = ""
            return f"port {self.port} is taken ({exc.strerror})"
        s.daemon_threads = True
        self.port = s.server_address[1]
        self._server = s
        threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 1}, daemon=True, name="siri-http").start()
        return "on"

    def _too_many(self) -> bool:
        with self._lock:
            now = time.monotonic()
            while self._calls and now - self._calls[0] > 60:
                self._calls.popleft()
            if len(self._calls) >= PER_MINUTE:
                return True
            self._calls.append(now)
            return False

    def _handler(self, key: str):
        me = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10
            server_version, sys_version = "JARVIS", ""

            def log_message(self, *a):
                pass

            def _say(self, code: int, reply: str) -> None:
                body = json.dumps({"reply": reply}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.send_header("Connection", "close")
                self.end_headers(); self.wfile.write(body)

            def do_GET(self):
                self._say(404, "Nothing here.")

            def do_POST(self):
                if not me._allowed(self.client_address[0]):
                    return self._say(403, "Not from here.")
                if me._too_many():
                    return self._say(429, "Too many orders. Wait a minute.")
                if not hmac.compare_digest(str(self.headers.get("X-Jarvis-Key") or "").encode(), key.encode()):
                    me.desk.log(f"[Siri] wrong key from {self.client_address[0]}")
                    return self._say(401, "Wrong key.")
                if self.path.rstrip("/") != "/order":
                    return self._say(404, "Nothing here.")
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if not 0 < n <= BIGGEST:
                        return self._say(413, "That order is too long.")
                    text = json.loads(self.rfile.read(n)).get("text")
                except (ValueError, AttributeError, OSError):
                    return self._say(400, "I couldn't read that.")
                if not isinstance(text, str) or not text.strip():
                    return self._say(400, "I didn't hear an order.")
                if settings.load()["locked"]:
                    return self._say(423, "I'm locked. Unlock me at the Mac.")
                o = me.desk.queue.add("siri", text)
                me.desk.bot.accepted(o)
                self._say(200, me.desk.wait_for(o.id, me.wait_s))
        return Handler
