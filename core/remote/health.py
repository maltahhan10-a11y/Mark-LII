"""Is JARVIS alive, or only still there? The keeper asks every half minute.

Answers on this Mac only (127.0.0.1). "Yes" means the window thread ticked lately and the session's loop
did a small errand just now; a frozen JARVIS cannot say it. Runs only when the keeper started him.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, KEPT, STALE_S = 8766, "JARVIS_KEPT", 25
_beat = time.monotonic()
_loop = None


def beat() -> None:
    """From a timer on the window thread."""
    global _beat
    _beat = time.monotonic()


def watch_loop(loop) -> None:
    global _loop
    _loop = loop


def well() -> tuple[bool, str]:
    if time.monotonic() - _beat > STALE_S:
        return False, "the window thread is stuck"
    if _loop is not None:
        try:
            asyncio.run_coroutine_threadsafe(asyncio.sleep(0), _loop).result(5)
        except Exception:
            return False, "the session is stuck"
    return True, "well"


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *a):
        pass

    def do_GET(self):
        ok, why = well() if self.path == "/health" else (False, "nothing here")
        body = json.dumps({"ok": ok, "state": why, "pid": os.getpid()}).encode()
        self.send_response(200 if ok else 503 if self.path == "/health" else 404)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


def serve(port: int = PORT) -> ThreadingHTTPServer | None:
    if not os.environ.get(KEPT):
        return None
    try:
        s = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    except OSError as exc:
        print(f"[Health] {exc}")
        return None
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True, name="health").start()
    return s


def ask(port: int = PORT, timeout: float = 8) -> bool:
    from urllib.request import ProxyHandler, build_opener
    try:
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False
