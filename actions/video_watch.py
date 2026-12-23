"""The `watch` tool: JARVIS watches the video on your screen with you.

"What's this video about?", "explain what he just said", "how do I set this
up?" -- answered from the video itself, not from a guess.

What it reads:
  transcript   For YouTube, the captions, timestamped (the page's URL comes
               from the front browser tab). Cached per video, so the second
               question about a video costs no fetch at all.
  the moment   Where you are in the video: the player's own clock when the
               browser allows it, otherwise a recent frame (the progress bar
               is legible to the vision model).
  frames       While watching, a screenshot every few seconds into a short
               rolling buffer (~27 ms each, only while a watch is active), so
               "what's on screen now" and videos without captions still work.
  the video    No captions? Gemini watches the YouTube video itself, once, as
               a last resort (slower, so only when nothing else exists).

On "start" a one-line digest (what the video teaches, its sections) is built
in the background; later questions use it as a map and the transcript as the
evidence, so answers come from one fast model call.
"""
from __future__ import annotations

import sys
import json
import re
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = BASE_DIR / "config" / "cache" / "youtube"
FRAME_EVERY = 4.0          # seconds between frames while watching
FRAMES_KEPT = 15           # ~1 minute of picture
IDLE_STOP = 30 * 60        # stop sampling after this long without a question
FULL_TRANSCRIPT = 60_000   # characters: below this the whole transcript is sent
WINDOW_S = 6 * 60          # otherwise: this much either side of where you are
FETCH_TIMEOUT = 8.0        # seconds a transcript fetch may take
_BROWSERS = {"Safari": "safari", "Google Chrome": "chromium", "Arc": "chromium", "Brave Browser": "chromium",
             "Microsoft Edge": "chromium", "Chromium": "chromium", "Opera": "chromium", "Vivaldi": "chromium"}


# ── what is on screen ─────────────────────────────────────────────────────────
def _osa(script: str, timeout: float = 2.5) -> str:
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def front_video() -> dict:
    """{app, url, title, t} for the frontmost browser tab ('' / None where unknown)."""
    try:
        from core.selection import front_app
        _pid, app = front_app()
    except Exception:
        app = ""
    kind = _BROWSERS.get(app)
    out = {"app": app, "url": "", "title": "", "t": None}
    if not kind:
        return out
    if sys.platform == "win32":
        return _windows_video(out)
    # One osascript call for URL, title and the player clock (the last needs
    # "Allow JavaScript from Apple Events"; without it that part is just empty).
    js = "(()=>{const v=document.querySelector('video');return v?String(v.currentTime):''})()"
    if kind == "safari":
        script = (f'tell application "Safari" to tell current tab of front window\n'
                  f'set u to URL\nset n to name\nset c to ""\n'
                  f'try\nset c to (do JavaScript "{js}")\nend try\n'
                  f'return u & linefeed & n & linefeed & c\nend tell')
    else:
        script = (f'tell application "{app}" to tell active tab of front window\n'
                  f'set u to URL\nset n to title\nset c to ""\n'
                  f'try\nset c to (execute javascript "{js}")\nend try\n'
                  f'return u & linefeed & n & linefeed & c\nend tell')
    raw = _osa(script).split("\n")
    out["url"] = raw[0] if raw else ""
    out["title"] = re.sub(r"\s*-\s*YouTube$", "", raw[1]) if len(raw) > 1 else ""
    try:
        out["t"] = float(raw[2]) if len(raw) > 2 and raw[2].strip() else None
    except ValueError:
        out["t"] = None
    if out["t"] is None:                                   # ?t=90 / &t=1m30s in the URL
        q = parse_qs(urlparse(out["url"]).query).get("t", [""])[0]
        m = re.fullmatch(r"(?:(\d+)m)?(\d+)s?", q or "")
        if m:
            out["t"] = float(int(m.group(1) or 0) * 60 + int(m.group(2)))
    return out


def _windows_video(out: dict) -> dict:
    """The same from the address bar and the media session, no browser add-on."""
    from core.win import system, uia, windows
    w = windows.foreground()
    if w is None:
        return out
    out["url"] = uia.browser_url(w.hwnd)
    if out["url"] and "://" not in out["url"]:
        out["url"] = "https://" + out["url"]
    title = re.sub(r"\s+[-\u2013\u2014]\s+(Google Chrome|Microsoft\W*Edge|Brave|Opera|Vivaldi|Chromium|"
                   r"Mozilla Firefox|Arc)$", "", w.title)
    out["title"] = re.sub(r"\s*-\s*YouTube$", "", title)
    playing = system.now_playing()
    # The session names the video; only trust its clock when it is this one.
    if playing.get("title") and playing["title"].lower()[:30] in out["title"].lower():
        out["t"] = playing.get("position")
    if out["t"] is None:
        m = re.fullmatch(r"(?:(\d+)m)?(\d+)s?", parse_qs(urlparse(out["url"]).query).get("t", [""])[0] or "")
        if m:
            out["t"] = float(int(m.group(1) or 0) * 60 + int(m.group(2)))
    return out


def youtube_id(url: str) -> str:
    u = urlparse(url or "")
    host = (u.netloc or "").lower()
    if host.endswith("youtu.be"):
        return u.path.strip("/")[:11]
    if "youtube.com" in host:
        if u.path == "/watch":
            return (parse_qs(u.query).get("v") or [""])[0][:11]
        m = re.match(r"/(shorts|embed|live)/([\w-]{11})", u.path)
        if m:
            return m.group(2)
    return ""


# ── transcripts (youtube-transcript-api >= 1.0: instance API) ─────────────────
def transcript(video_id: str) -> list[tuple[float, str]]:
    """[(start_seconds, text)] -- cached on disk. [] when the video has no captions."""
    if not video_id:
        return []
    f = CACHE_DIR / f"{video_id}.json"
    try:
        return [tuple(x) for x in json.loads(f.read_text(encoding="utf-8"))]
    except Exception:
        pass
    def fetch():
        from youtube_transcript_api import YouTubeTranscriptApi
        api = YouTubeTranscriptApi()
        langs = ["en", "en-US", "en-GB", "ar", "tr", "fr", "de", "es"]
        try:
            fetched = api.fetch(video_id, languages=langs)
        except Exception:
            tl = api.list(video_id)                         # any language rather than nothing
            fetched = next(iter(tl)).fetch()
        return [(float(getattr(s, "start", 0.0)), str(getattr(s, "text", "")).replace("\n", " ").strip())
                for s in fetched]
    # The library has no timeout of its own: a slow or blocking YouTube must
    # never hold an answer hostage. Past FETCH_TIMEOUT the screen frames carry it.
    import concurrent.futures as cf
    ex = cf.ThreadPoolExecutor(max_workers=1)
    try:
        segs = ex.submit(fetch).result(timeout=FETCH_TIMEOUT)
    except cf.TimeoutError:
        print(f"[Watch] transcript for {video_id} timed out after {FETCH_TIMEOUT:.0f}s")
        return []
    except Exception as exc:
        print(f"[Watch] no transcript for {video_id}: {str(exc).splitlines()[0][:120]}")
        return []
    finally:
        ex.shutdown(wait=False)
    segs = [s for s in segs if s[1]]
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(segs), encoding="utf-8")
    except Exception:
        pass
    return segs


def stamp(t: float) -> str:
    t = int(max(0, t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def render(segs: list[tuple[float, str]], around: float | None = None) -> str:
    """Timestamped transcript text: the whole thing, or a window around `around`."""
    if around is not None and sum(len(x) for _t, x in segs) > FULL_TRANSCRIPT:
        segs = [s for s in segs if abs(s[0] - around) <= WINDOW_S]
    out, last = [], -999.0
    for t, text in segs:
        if t - last >= 25:                                  # a timestamp every ~25 s is plenty
            out.append(f"\n[{stamp(t)}] ")
            last = t
        out.append(text + " ")
    return "".join(out).strip()


# ── the watch itself ──────────────────────────────────────────────────────────
class Watch:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = False
        self.video: dict = {}
        self.segs: list[tuple[float, str]] = []
        self.digest = ""
        self.frames: deque = deque(maxlen=FRAMES_KEPT)      # (time, jpeg bytes)
        self.last_ask = 0.0
        self._thread: threading.Thread | None = None

    def start(self) -> dict:
        v = front_video()
        vid = youtube_id(v.get("url", ""))
        with self.lock:
            same = self.active and self.video.get("id") == vid and vid
            self.video = dict(v, id=vid)
            self.active, self.last_ask = True, time.time()
            if not same:
                self.segs, self.digest = (transcript(vid) if vid else []), ""
                self.frames.clear()
        if not same and self.segs:
            threading.Thread(target=self._build_digest, daemon=True, name="watch-digest").start()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._sample, daemon=True, name="watch-frames")
            self._thread.start()
        return self.video

    def stop(self) -> None:
        with self.lock:
            self.active = False
            self.frames.clear()

    def _sample(self) -> None:
        from actions.screen_processor import _capture_screen
        while True:
            with self.lock:
                if not self.active:
                    return
                if time.time() - self.last_ask > IDLE_STOP:
                    self.active = False
                    return
            try:
                jpg, _mime = _capture_screen()
                with self.lock:
                    self.frames.append((time.time(), jpg))
            except Exception:
                pass
            time.sleep(FRAME_EVERY)

    def _build_digest(self) -> None:
        try:
            from core import models
            text = render(self.segs)[:120_000]
            r = models.call("fast", "In at most 120 words: what this video teaches (the core principle), then its main "
                                    "sections as '[m:ss] title' lines. Video transcript:\n" + text,
                            config_overrides={"thinking_config": {"thinking_budget": 0}})
            with self.lock:
                self.digest = (getattr(r, "text", "") or "").strip()
        except Exception as exc:
            print(f"[Watch] digest skipped: {exc}")

    def ask(self, question: str) -> str:
        """Answer `question` about the video on screen. Blocking: run off the event loop."""
        v = front_video()
        vid = youtube_id(v.get("url", ""))
        if not self.active or (vid and vid != self.video.get("id")) or (not vid and v.get("title") != self.video.get("title")):
            self.start()
        with self.lock:
            self.last_ask = time.time()
            if v.get("t") is not None:
                self.video["t"] = v["t"]
            video, segs, digest = dict(self.video), list(self.segs), self.digest
            frames = list(self.frames)
        if not frames:                                        # first question: take a look right now
            try:
                from actions.screen_processor import _capture_screen
                frames = [(time.time(), _capture_screen()[0])]
            except Exception:
                frames = []
        return answer(question, video, segs, digest, frames)


def answer(question: str, video: dict, segs, digest: str, frames) -> str:
    from google.genai import types
    from core import models
    t = video.get("t")
    where = f"The user is at about {stamp(t)} in the video." if t is not None else \
        "Where the user is in the video: read it off the player in the latest screenshot if visible."
    parts: list = []
    if segs:
        src = (f"TRANSCRIPT (timestamped){' -- the part around where they are' if t is not None and sum(len(x) for _t, x in segs) > FULL_TRANSCRIPT else ''}:\n"
               + render(segs, around=t))
        pics = frames[-2:]                                    # the words carry it; a frame for "what's on screen"
    elif video.get("id"):
        src = ("No captions exist, so the video itself is attached -- watch it. The latest screenshot shows where "
               "the user is.")
        pics = frames[-1:]
    else:
        src = "No transcript is available -- work from the screenshots (taken a few seconds apart, oldest first)."
        pics = frames[-6:]
    head = (f"You are JARVIS, watching a video with the user. Video: \"{video.get('title') or 'unknown'}\" "
            f"({video.get('app') or 'screen'}). {where}\n"
            + (f"Overview: {digest}\n" if digest else "")
            + f"\n{src}\n\nTHE USER ASKS: {question}\n\n"
            "Answer from the video. If they ask how to do or set something up and the video shows it, give clear "
            "numbered steps with the [m:ss] where each step appears, including exact settings, commands or values "
            "said in the video. If the video doesn't cover something, say so, then add your own knowledge marked as "
            "such. Be concise and direct; no preamble.")
    parts.append(head)
    for _ts, jpg in pics:
        parts.append(types.Part.from_bytes(data=jpg, mime_type="image/jpeg"))
    if not segs and video.get("id"):                          # last resort: Gemini watches the video itself
        parts.append(types.Part(file_data=types.FileData(file_uri=f"https://www.youtube.com/watch?v={video['id']}")))
    try:
        r = models.call("vision" if (pics or not segs) else "fast", parts,
                        config_overrides={"thinking_config": {"thinking_budget": 0}})
        return (getattr(r, "text", "") or "").strip() or "I couldn't make out an answer from the video."
    except Exception as exc:
        return f"I couldn't analyse the video: {str(exc).splitlines()[0][:140]}"


_watch = Watch()


def watch(parameters: dict | None = None, player=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "ask").strip().lower()
    if action == "stop":
        _watch.stop()
        return "Stopped watching."
    if action == "status":
        v = _watch.video
        return (f"Watching \"{v.get('title') or 'the screen'}\" ({len(_watch.segs)} transcript lines)."
                if _watch.active else "Not watching anything.")
    if action == "start":
        v = _watch.start()
        if not v.get("url") and not v.get("app"):
            return "I'm watching your screen. Ask me anything about what's playing."
        cap = f"with its transcript ({stamp(_watch.segs[-1][0])} long)" if _watch.segs else "from the picture (no captions found)"
        return f"Watching \"{v.get('title') or v.get('app')}\" {cap}. Ask me anything about it."
    q = str(p.get("question") or "").strip() or "Explain the overall principle of this video, briefly."
    out = _watch.ask(q)
    if player is not None and re.search(r"(?m)^\s*\d+[.)]\s", out) and hasattr(player, "show_content"):
        try:
            player.show_content(f"FROM THE VIDEO — {(_watch.video.get('title') or '')[:40]}", out)   # steps stay on screen
        except Exception:
            pass
    return out + "\n\n(Say this to the user naturally. If it is a list of steps, summarise the steps out loud -- they are also on screen.)"
