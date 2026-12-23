"""Sketchlab's notebooks on disk, and the screen grab it imports from.

    ~/Documents/JARVIS/Sketchlab/<folder>/<page-id>.json

A folder is a directory, a page is one JSON file (strokes, text blocks,
images), and "Archive" is just another folder -- archiving is a move, so it
can always be undone by moving the page back. Names arriving from the page
are sanitised here, at the boundary: nothing the web view sends can reach
outside the Sketchlab directory.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

ROOT = Path.home() / "Documents" / "JARVIS" / "Sketchlab"
ARCHIVE = "Archive"
DEFAULT_FOLDER = "Notes"


def _clean(name: str, fallback: str) -> str:
    name = re.sub(r"[^\w \-().&']", "", str(name or "")).strip()[:60]
    return name if name and name not in (".", "..") else fallback


def _page_id(pid: str) -> str:
    pid = re.sub(r"[^a-z0-9]", "", str(pid or "").lower())[:32]
    if not pid:
        raise ValueError("bad page id")
    return pid


class Store:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or ROOT)
        (self.root / DEFAULT_FOLDER).mkdir(parents=True, exist_ok=True)
        (self.root / ARCHIVE).mkdir(parents=True, exist_ok=True)

    def _dir(self, folder: str) -> Path:
        d = self.root / _clean(folder, DEFAULT_FOLDER)
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ── reading ────────────────────────────────────────────────────────────
    def tree(self) -> dict:
        folders = []
        dirs = sorted((p for p in self.root.iterdir() if p.is_dir()),
                      key=lambda p: (p.name == ARCHIVE, p.name.lower()))
        for d in dirs:
            pages = []
            for f in d.glob("*.json"):
                try:
                    meta = json.loads(f.read_text(encoding="utf-8"))
                    pages.append({"id": f.stem, "title": meta.get("title") or "Untitled",
                                  "created": meta.get("created", 0), "updated": meta.get("updated", 0)})
                except Exception:
                    continue
            pages.sort(key=lambda p: p["created"])
            folders.append({"name": d.name, "pages": pages, "archive": d.name == ARCHIVE})
        return {"folders": folders}

    def load(self, folder: str, pid: str) -> dict | None:
        f = self._dir(folder) / f"{_page_id(pid)}.json"
        if not f.exists():
            return None
        return json.loads(f.read_text(encoding="utf-8"))

    # ── writing ────────────────────────────────────────────────────────────
    def new_page(self, folder: str = DEFAULT_FOLDER, title: str = "") -> dict:
        now = time.time()
        page = {"id": uuid.uuid4().hex[:12], "title": (title or "").strip()[:80] or time.strftime("Page %d %b %H:%M"),
                "created": now, "updated": now, "strokes": [], "items": [], "height": 2400}
        self.save(folder, page)
        return {**page, "folder": _clean(folder, DEFAULT_FOLDER)}

    def save(self, folder: str, page: dict) -> dict:
        pid = _page_id(page.get("id"))
        page = {**page, "id": pid, "updated": time.time()}
        page.pop("folder", None)
        f = self._dir(folder) / f"{pid}.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)                     # a crash mid-write never truncates a page
        return {"ok": True, "id": pid, "updated": page["updated"]}

    def new_folder(self, name: str) -> str:
        d = self._dir(_clean(name, "New folder"))
        return d.name

    def move(self, folder: str, pid: str, to: str) -> str:
        src = self._dir(folder) / f"{_page_id(pid)}.json"
        if not src.exists():
            raise FileNotFoundError(pid)
        dst_dir = self._dir(to)
        os.replace(src, dst_dir / src.name)
        return dst_dir.name

    def archive(self, folder: str, pid: str) -> str:
        return self.move(folder, pid, ARCHIVE)

    def rename(self, folder: str, pid: str, title: str) -> None:
        page = self.load(folder, pid)
        if page is not None:
            page["title"] = (title or "").strip()[:80] or page.get("title", "Untitled")
            self.save(folder, page)


# ── screen grab without JARVIS's own windows in it ──────────────────────────

def grab_screen(max_w: int = 1800):
    """The main display as a PIL image, minus every window this process owns
    (the hub would otherwise be the thing it imported)."""
    import PIL.Image
    if sys.platform == "win32":
        from core.win import windows
        return _shrunk(windows.without_us(_plain_grab), max_w)
    try:
        import Quartz
        me = os.getpid()
        wins = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
        ids = [w["kCGWindowNumber"] for w in wins
               if w.get("kCGWindowOwnerPID") != me and w.get("kCGWindowLayer", 0) < 1000]
        bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        cg = Quartz.CGWindowListCreateImageFromArray(bounds, ids, Quartz.kCGWindowImageBoundsIgnoreFraming)
        if cg is None:
            raise RuntimeError("no image")
        w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
        bpr = Quartz.CGImageGetBytesPerRow(cg)
        data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg))
        img = PIL.Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", bpr, 1).convert("RGB")
    except Exception:
        img = _plain_grab()
    return _shrunk(img, max_w)


def _plain_grab():
    import PIL.Image
    from actions.screen_processor import _capture_screen
    data, _mime = _capture_screen()
    return PIL.Image.open(io.BytesIO(data)).convert("RGB")


def _shrunk(img, max_w: int):
    import PIL.Image
    if img.width > max_w:
        img = img.resize((max_w, int(img.height * max_w / img.width)), PIL.Image.LANCZOS)
    return img


def to_data_url(img, quality: int = 85) -> str:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def crop_grid(img, box, margin: float = 0.02):
    """Crop by a [x0, y0, x1, y1] box on a 0-1000 grid, with a little margin."""
    try:
        x0, y0, x1, y1 = (float(v) / 1000.0 for v in box)
    except Exception:
        return img
    if not (0 <= x0 < x1 <= 1.01 and 0 <= y0 < y1 <= 1.01) or (x1 - x0) * (y1 - y0) < 0.002:
        return img
    W, H = img.size
    return img.crop((max(0, int((x0 - margin) * W)), max(0, int((y0 - margin) * H)),
                     min(W, int((x1 + margin) * W)), min(H, int((y1 + margin) * H))))
