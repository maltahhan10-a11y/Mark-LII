"""Shared by the making plugins (documents, slides, diagrams, 3D, the agent
team): design themes, model calls, file naming, and rendering HTML to PDF /
SVG to PNG through Qt -- on the GUI thread, from any thread.

The leading underscore keeps the plugin loader from treating this as a plugin.
"""
from __future__ import annotations

import base64
import json
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
OUT = Path.home() / "Documents" / "JARVIS"
FONTS = BASE / "orb3d" / "fonts"

# Design tokens. Every making plugin speaks this one vocabulary, so a deck,
# a report and a diagram made for the same job can match.
THEMES = {
    "jarvis": {"bg": "#030d16", "bg2": "#0a2233", "panel": "rgba(10,40,60,.55)", "text": "#e6f7ff", "muted": "#8fb3c7",
               "accent": "#00d4ff", "accent2": "#7c4dff", "dark": True, "display": "Orbitron", "body": "Rajdhani"},
    "nebula": {"bg": "#0a0620", "bg2": "#2a0f4d", "panel": "rgba(60,20,110,.45)", "text": "#f5edff", "muted": "#b9a6d9",
               "accent": "#c084fc", "accent2": "#38bdf8", "dark": True, "display": "Avenir Next", "body": "Avenir Next"},
    "aurora": {"bg": "#021614", "bg2": "#06343a", "panel": "rgba(10,70,70,.45)", "text": "#eafff8", "muted": "#9fcfc4",
               "accent": "#34d399", "accent2": "#22d3ee", "dark": True, "display": "Avenir Next", "body": "Avenir Next"},
    "sunset": {"bg": "#1a0710", "bg2": "#4a1426", "panel": "rgba(110,30,50,.42)", "text": "#fff1ec", "muted": "#e3b3a8",
               "accent": "#fb7185", "accent2": "#fbbf24", "dark": True, "display": "Avenir Next", "body": "Avenir Next"},
    "carbon": {"bg": "#0a0a0b", "bg2": "#1c1c20", "panel": "rgba(255,255,255,.05)", "text": "#f4f4f5", "muted": "#a1a1aa",
               "accent": "#ff4d00", "accent2": "#e4e4e7", "dark": True, "display": "Helvetica Neue", "body": "Helvetica Neue"},
    "paper": {"bg": "#faf7f2", "bg2": "#efe7da", "panel": "rgba(0,0,0,.035)", "text": "#1d1b19", "muted": "#6b625a",
              "accent": "#c2410c", "accent2": "#1e3a8a", "dark": False, "display": "Georgia", "body": "Avenir Next"},
    "mono": {"bg": "#ffffff", "bg2": "#f2f2f2", "panel": "rgba(0,0,0,.04)", "text": "#111111", "muted": "#666666",
             "accent": "#ff3b30", "accent2": "#111111", "dark": False, "display": "Helvetica Neue", "body": "Helvetica Neue"},
}


def theme(name: str | None, default: str = "nebula") -> tuple[str, dict]:
    n = str(name or "").strip().lower()
    n = {"dark": "carbon", "light": "paper", "minimal": "mono", "swiss": "mono", "classic": "paper", "space": "nebula",
         "cosmic": "nebula", "green": "aurora", "warm": "sunset", "hud": "jarvis", "iron man": "jarvis"}.get(n, n)
    n = n if n in THEMES else default
    return n, THEMES[n]


def font_css(t: dict) -> str:
    """@font-face for the bundled fonts a theme uses (embedded: the file travels)."""
    files = {"Orbitron": ["Orbitron.ttf"], "Rajdhani": ["Rajdhani-SemiBold.ttf", "Rajdhani-Bold.ttf"]}
    out = []
    for fam in {t["display"], t["body"]}:
        for i, f in enumerate(files.get(fam, [])):
            p = FONTS / f
            if p.exists():
                data = base64.b64encode(p.read_bytes()).decode()
                out.append(f"@font-face{{font-family:'{fam}';font-weight:{600 + 100 * i};"
                           f"src:url(data:font/ttf;base64,{data}) format('truetype')}}")
    return "\n".join(out)


# ── the model ───────────────────────────────────────────────────────────────
def llm_json(prompt: str, task: str = "text", max_tokens: int | None = None) -> dict:
    from core import models
    cfg = {"response_mime_type": "application/json"}
    if max_tokens:
        cfg["max_output_tokens"] = max_tokens
    r = models.call(task, prompt, config_overrides=cfg)
    txt = (getattr(r, "text", "") or "").strip()
    m = re.search(r"\{.*\}|\[.*\]", txt, re.S)
    return json.loads(m.group(0) if m else txt)


def llm_text(prompt: str, task: str = "text", max_tokens: int | None = None) -> str:
    from core import models
    r = models.call(task, prompt, config_overrides={"max_output_tokens": max_tokens} if max_tokens else None)
    return (getattr(r, "text", "") or "").strip()


def strip_fences(s: str) -> str:
    m = re.search(r"```[a-zA-Z0-9_+-]*\n(.*?)```", s, re.S)
    return (m.group(1) if m else s).strip()


# ── files ──────────────────────────────────────────────────────────────────
def safe_name(s: str, limit: int = 60) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\- &'()]+", "", str(s or ""))).strip()[:limit] or "Untitled"


def out_path(folder: str, title: str, ext: str) -> Path:
    d = OUT / folder
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{safe_name(title)}.{ext.lstrip('.')}"
    k = 2
    while p.exists():
        p = d / f"{safe_name(title)} ({k}).{ext.lstrip('.')}"
        k += 1
    return p


def pretty(p: Path) -> str:
    try:
        return "~/" + str(Path(p).resolve().relative_to(Path.home()))
    except ValueError:
        return str(p)


def open_file(p: Path) -> None:
    try:
        subprocess.Popen(["open", str(p)])
    except Exception:
        pass


def esc(s) -> str:
    return (str(s if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


# ── the GUI thread ─────────────────────────────────────────────────────────
def on_gui(fn, timeout: float = 90.0):
    """Run fn(done) on the GUI thread and wait for done(result). From the GUI
    thread itself (tests) it pumps events while it waits instead."""
    from PyQt6.QtWidgets import QApplication
    ev, box = threading.Event(), {}

    def done(v=None):
        box["v"] = v
        ev.set()
    if threading.current_thread() is threading.main_thread():
        fn(done)
        end = time.time() + timeout
        app = QApplication.instance()
        while not ev.is_set() and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
    else:
        from core import plugin_host
        if plugin_host.HOST is None:
            raise RuntimeError("no GUI to render with")
        plugin_host.HOST.gui(lambda: fn(done))
        ev.wait(timeout)
    if not ev.is_set():
        raise TimeoutError("rendering timed out")
    return box.get("v")


_KEEP: list = []                     # pages alive until their callback lands


def _page():
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    page = QWebEnginePage()
    s = page.settings()
    s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
    s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
    _KEEP.append(page)
    return page


def _release(page) -> None:
    if page in _KEEP:
        _KEEP.remove(page)
    page.deleteLater()


def html_to_pdf(html: str, out: Path, size_mm=(210, 297), settle_ms: int = 700) -> Path:
    """HTML (with its CSS and fonts) -> a PDF, through Chromium's own printer."""
    from PyQt6.QtCore import QMarginsF, QSizeF, QTimer, QUrl
    from PyQt6.QtGui import QPageLayout, QPageSize
    tmp = Path(tempfile.mkdtemp(prefix="jarvis-pdf-")) / "doc.html"
    tmp.write_text(html, encoding="utf-8")

    def fn(done):
        page = _page()
        layout = QPageLayout(QPageSize(QSizeF(*size_mm), QPageSize.Unit.Millimeter, "custom"),
                             QPageLayout.Orientation.Portrait, QMarginsF(0, 0, 0, 0))
        page.pdfPrintingFinished.connect(lambda _p, ok: (done(ok), _release(page)))
        page.loadFinished.connect(lambda ok: QTimer.singleShot(settle_ms, lambda: page.printToPdf(str(out), layout))
                                  if ok else (done(False), _release(page)))
        page.load(QUrl.fromLocalFile(str(tmp)))
    ok = on_gui(fn)
    if not ok or not Path(out).exists():
        raise RuntimeError("PDF rendering failed")
    return Path(out)


def page_eval(html_file: Path, expr: str, ready: str, timeout: float = 30.0):
    """Load a page and return the value of `expr` once `ready` is truthy."""
    from PyQt6.QtCore import QTimer, QUrl

    def fn(done):
        page, t0 = _page(), time.time()

        def poll():
            if time.time() - t0 > timeout:
                done(None); _release(page); return
            page.runJavaScript(f"!!({ready})", lambda ok: page.runJavaScript(expr, lambda v: (done(v), _release(page)))
                               if ok else QTimer.singleShot(120, poll))
        page.loadFinished.connect(lambda ok: poll() if ok else (done(None), _release(page)))
        page.load(QUrl.fromLocalFile(str(html_file)))
    return on_gui(fn, timeout + 10)


def svg_to_png(svg: str, out: Path, width: int = 2400, bg: str | None = None) -> Path:
    """SVG text -> a crisp PNG (Qt's renderer: SVG text labels, no HTML)."""
    from PyQt6.QtCore import QByteArray, QRectF
    from PyQt6.QtGui import QColor, QImage, QPainter
    from PyQt6.QtSvg import QSvgRenderer
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not r.isValid():
        raise ValueError("invalid SVG")
    vb = r.viewBoxF()
    w, h = (vb.width(), vb.height()) if vb.width() > 0 else (r.defaultSize().width(), r.defaultSize().height())
    scale = width / max(1.0, w)
    img = QImage(int(w * scale) + 80, int(h * scale) + 80, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor(bg) if bg else QColor(0, 0, 0, 0))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p, QRectF(40, 40, w * scale, h * scale))
    p.end()
    img.save(str(out))
    return Path(out)
