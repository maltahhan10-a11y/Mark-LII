"""Open a file, folder or link the way a double click would, on every system."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def open_path(target) -> bool:
    target = str(target)
    try:
        if sys.platform == "win32":
            os.startfile(target)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError as exc:
        print(f"[Open] {exc}")
        return False


def reveal(path) -> bool:
    """Show a file selected in Explorer or Finder."""
    path = Path(path)
    try:
        if sys.platform == "win32":
            # One string: explorer parses its own command line and wants the
            # quotes around the path only.
            subprocess.Popen(f'explorer /select,"{path}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
        return True
    except OSError as exc:
        print(f"[Open] {exc}")
        return False


def program(name: str, mac: tuple = (), windows: tuple = ()) -> str:
    """Where a command-line program lives: PATH first, then its usual folders.
    `windows` entries are globs below Program Files, newest version first."""
    import shutil
    hit = shutil.which(name)
    if hit:
        return hit
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        for root in filter(None, roots):
            for pattern in windows:
                found = sorted(Path(root).glob(pattern), reverse=True)
                if found:
                    return str(found[0])
        return ""
    return next((p for p in mac if Path(p).exists()), "")


def media_info(path) -> tuple[list[str], float]:
    """(["video", "audio"], seconds) of a media file, with ffprobe or, without it, PyAV."""
    import json
    if probe := program("ffprobe", mac=("/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe")):
        r = subprocess.run([probe, "-v", "error", "-show_entries", "stream=codec_type:format=duration", "-of", "json", str(path)],
                           capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise OSError(r.stderr.strip()[:200] or "not a media file")
        d = json.loads(r.stdout or "{}")
        return [s["codec_type"] for s in d.get("streams", []) if s.get("codec_type")], float((d.get("format") or {}).get("duration") or 0)
    import av
    try:
        with av.open(str(path)) as f:
            return [s.type for s in f.streams], (f.duration or 0) / 1e6
    except av.error.FFmpegError as exc:
        raise OSError(str(exc)[:200]) from exc


def tailscale() -> str:
    return program("tailscale", ("/Applications/Tailscale.app/Contents/MacOS/Tailscale",), ("Tailscale/tailscale.exe",))
