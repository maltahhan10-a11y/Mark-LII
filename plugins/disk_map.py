"""Disk map: what's eating your storage, as a picture.

"What's taking up space?", "show me my disk map", "find my biggest files",
"how much space is in Downloads?". Read-only: it never deletes anything.

A parallel `du` over your home folder (or a folder you name) sizes every
folder two levels deep, and Spotlight lists the biggest files; the result is drawn as a squarified treemap -- one coloured block
per folder, sized by bytes, with its biggest children inside -- saved to
~/Pictures/JARVIS/Disk Map.png and shown on the Holo Desk.
"""
import sys
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from core.opener import open_path

PLUGIN = {
    "name": "disk_map",
    "description": (
        "Show what's using disk space: action='map' (path optional, default home) draws a treemap and names the biggest "
        "folders; 'big_files' lists the largest files; 'free' says free space. Read-only -- never deletes. Use for "
        "'what's taking space', 'storage', 'biggest files', 'disk map'."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "map | big_files | free"},
        "path": {"type": "STRING", "description": "folder to look at (optional)"},
    }},
}
PALETTE = ["#00d4ff", "#7c4dff", "#3dffa2", "#ffb347", "#ff6b9d", "#4aa8ff", "#c084fc", "#ffd166", "#34d399", "#f87171"]
LAST: dict = {}


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _du(path: Path, timeout: float) -> dict | None:
    """One folder and its children via `du` (C-fast); None if it ran out of time."""
    try:
        out = subprocess.run(["du", "-k", "-d", "1", str(path)], capture_output=True, text=True, timeout=max(1.0, timeout)).stdout
    except subprocess.TimeoutExpired:
        return None
    node, kids = {"name": path.name, "size": 0, "kids": []}, []
    for line in out.splitlines():
        size, _, p = line.partition("\t")
        if not size.isdigit():
            continue
        if Path(p) == path:
            node["size"] = int(size) * 1024
        else:
            kids.append({"name": Path(p).name, "size": int(size) * 1024, "kids": []})
    node["kids"] = sorted(kids, key=lambda k: -k["size"])[:24]
    return node


def big_files(root: Path, limit: int = 15) -> list[tuple[int, str]]:
    """The largest files, from Spotlight's index (instant, no walking)."""
    try:
        if sys.platform == "win32":
            from core.win import search
            out = search.larger_than(104857600, root)
        else:
            out = subprocess.run(["mdfind", "-onlyin", str(root), "kMDItemFSSize > 104857600"], capture_output=True, text=True,
                                 timeout=10).stdout.splitlines()
    except Exception:
        return []
    sized = []
    for f in out[:400]:
        try:
            sized.append((os.stat(f).st_size, f))
        except OSError:
            pass
    return sorted(sized, reverse=True)[:limit]


def scan(root: Path, budget: float = 20.0):
    """-> (tree, big_files, complete). tree = {"name", "size", "kids": [...]} two levels deep."""
    from concurrent.futures import ThreadPoolExecutor
    deadline = time.monotonic() + budget
    tree, dirs = {"name": root.name or str(root), "size": 0, "kids": []}, []
    try:
        with os.scandir(root) as it:
            for e in it:
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        dirs.append(Path(e.path))
                    else:
                        st = e.stat(follow_symlinks=False)
                        tree["size"] += st.st_blocks * 512 if hasattr(st, "st_blocks") else st.st_size
                except OSError:
                    pass
    except OSError:
        pass
    complete = True
    with ThreadPoolExecutor(max_workers=8) as ex:                 # every top-level folder at once
        futs = {d: ex.submit(_du, d, deadline - time.monotonic()) for d in dirs}
        big = ex.submit(big_files, root)
        for d, f in futs.items():
            node = f.result()
            if node is None:
                complete = False
                continue
            tree["kids"].append(node)
            tree["size"] += node["size"]
        big = big.result()
    tree["kids"] = sorted(tree["kids"], key=lambda k: -k["size"])[:24]
    return tree, big, complete


def squarify(items: list[tuple[float, object]], x: float, y: float, w: float, h: float) -> list[tuple]:
    """Lay sized items into the rectangle as near-square blocks -> [(x, y, w, h, item)]."""
    items = [(s, it) for s, it in items if s > 0]
    out = []
    total = sum(s for s, _ in items)
    if not items or w <= 0 or h <= 0 or total <= 0:
        return out
    scale = w * h / total
    items = [(s * scale, it) for s, it in items]

    def worst(row, side):
        s = sum(a for a, _ in row)
        return max(max(side * side * a / (s * s), (s * s) / (side * side * a)) for a, _ in row)
    while items:
        side = min(w, h)
        row = [items.pop(0)]
        while items and worst(row + [items[0]], side) <= worst(row, side):
            row.append(items.pop(0))
        s = sum(a for a, _ in row)
        if w >= h:                                                   # a column on the left
            cw, yy = s / h, y
            for a, it in row:
                out.append((x, yy, cw, a / cw, it)); yy += a / cw
            x, w = x + cw, w - cw
        else:                                                        # a row on top
            rh, xx = s / w, x
            for a, it in row:
                out.append((xx, y, a / rh, rh, it)); xx += a / rh
            y, h = y + rh, h - rh
    return out


def draw(p, tree: dict, r, now: float = 0.0, labels: bool = True) -> None:
    from PyQt6.QtCore import QRectF, Qt
    from PyQt6.QtGui import QColor, QLinearGradient, QPen
    from hub_fonts import F
    for i, (x, y, w, h, kid) in enumerate(squarify([(k["size"], k) for k in tree["kids"]], r.left(), r.top(), r.width(), r.height())):
        base = QColor(PALETTE[i % len(PALETTE)])
        box = QRectF(x + 1, y + 1, w - 2, h - 2)
        g = QLinearGradient(box.topLeft(), box.bottomRight())
        g.setColorAt(0, QColor(base.red(), base.green(), base.blue(), 120)); g.setColorAt(1, QColor(base.red(), base.green(), base.blue(), 45))
        p.fillRect(box, g)
        inner = box.adjusted(3, 18 if h > 40 else 3, -3, -3)
        for (ix, iy, iw, ih, gk) in squarify([(g2["size"], g2) for g2 in kid["kids"]], inner.left(), inner.top(), inner.width(), inner.height()):
            p.setPen(QPen(QColor(base.red(), base.green(), base.blue(), 110), 1)); p.setBrush(QColor(0, 0, 0, 0)); p.drawRect(QRectF(ix, iy, iw, ih))
            if labels and iw > 80 and ih > 26:                         # name the big children too
                p.setFont(F(6.5 if iw < 160 else 7.5)); p.setPen(QColor(230, 245, 255, 190))
                p.drawText(QRectF(ix + 4, iy + 2, iw - 8, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(f"{gk['name']}  {human(gk['size'])}", Qt.TextElideMode.ElideRight, int(iw - 8)))
        p.setPen(QPen(base.lighter(130), 1.2)); p.setBrush(QColor(0, 0, 0, 0)); p.drawRect(box)
        if labels and w > 46 and h > 16:
            p.setFont(F(7 if w < 120 else 8.5)); p.setPen(QColor("#ffffff"))
            p.drawText(box.adjusted(4, 2, -4, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                       p.fontMetrics().elidedText(f"{kid['name']}  {human(kid['size'])}", Qt.TextElideMode.ElideRight, int(w - 8)))


def render_png(tree: dict, out: Path) -> Path:
    from PyQt6.QtCore import QRectF, Qt
    from PyQt6.QtGui import QColor, QImage, QPainter
    from hub_fonts import F
    img = QImage(1800, 1100, QImage.Format.Format_ARGB32_Premultiplied); img.fill(QColor(4, 10, 16))
    p = QPainter(img); p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setFont(F(22, display=True)); p.setPen(QColor("#e8fbff"))
    p.drawText(QRectF(40, 24, 1720, 40), Qt.AlignmentFlag.AlignVCenter, f"DISK MAP · {tree['name']} · {human(tree['size'])}")
    draw(p, tree, QRectF(40, 80, 1720, 990))
    p.end()
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    return out


def _run_scan(path: Path):
    tree, big, complete = scan(path)
    LAST.update(tree=tree, big=big, complete=complete, at=time.time(), path=str(path))
    return tree, big, complete


def run(parameters, player=None):
    p = parameters or {}
    action = str(p.get("action") or "map").lower()
    root = Path(os.path.expanduser(str(p.get("path") or "~"))).resolve()
    if not root.exists():
        return f"There's no folder at {root}."
    if action == "free":
        u = shutil.disk_usage(root.anchor)
        return f"{human(u.free)} free of {human(u.total)} ({u.free / u.total:.0%})."
    tree, big, complete = _run_scan(root)
    if action == "big_files":
        if not big:
            return "No single file over 50 MB here."
        return "Biggest files: " + "; ".join(f"{Path(f).name} ({human(s)}, in {Path(f).parent.name})" for s, f in big[:8]) + "."
    png = render_png(tree, Path.home() / "Pictures" / "JARVIS" / "Disk Map.png")
    threading.Thread(target=lambda: open_path(png), daemon=True).start()
    top = "; ".join(f"{k['name']} {human(k['size'])}" for k in tree["kids"][:5])
    u = shutil.disk_usage(root.anchor)
    return (f"{tree['name']} uses {human(tree['size'])}{'' if complete else ' (and counting -- it is big, this is a partial scan)'}. "
            f"Largest: {top}. {human(u.free)} free on the disk. The map is open and on the Holo Desk.")


def paint_disk(p, r, col, now):
    from PyQt6.QtCore import Qt
    from hub_fonts import F
    if not LAST.get("tree"):
        p.setFont(F(8, mono=True)); p.setPen(col); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "SAY “SHOW ME MY DISK MAP”"); return
    draw(p, LAST["tree"], r, now, labels=True)


HOLO = {"disk": ("DISK MAP", paint_disk, (360, 240))}
