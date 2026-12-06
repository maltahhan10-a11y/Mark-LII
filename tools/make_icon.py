#!/usr/bin/env python3
"""Build the app icon from the live 3D reactor.

Renders orb3d/icon.html headlessly, composites it onto the dark squircle
macOS expects, and writes tools/jarvis.icns (plus a .png for other
platforms). Run it after changing the reactor so the Dock keeps up:

    python tools/make_icon.py

Why render rather than draw: the icon was a hand-drawn approximation of an
older reactor, so every change to the real one left it a little further
out of date. This way there is one model and the icon is a photograph of
it.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PAGE = BASE / "orb3d" / "icon.html"
OUT_ICNS = BASE / "tools" / "jarvis.icns"
OUT_PNG = BASE / "tools" / "jarvis.png"
RENDER = 1024


def render(size: int = RENDER) -> "Image.Image":            # noqa: F821
    """The reactor on transparency, at `size` square.

    The pixels come from the page's own WebGL canvas (toDataURL, which is
    why icon.html asks for preserveDrawingBuffer). Painting a
    QWebEngineView into a QImage instead returns a partly-composited
    surface, because the web content is rendered in another process.
    """
    import base64
    import io

    from PIL import Image
    from PyQt6.QtCore import QTimer, QUrl
    from PyQt6.QtGui import QColor
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)
    view = QWebEngineView()
    view.resize(size, size)
    view.page().setBackgroundColor(QColor(0, 0, 0, 0))
    view.setUrl(QUrl.fromLocalFile(str(PAGE)))
    view.show()

    holder: dict = {}

    def grab() -> None:
        view.page().runJavaScript(
            "document.querySelector('canvas').toDataURL('image/png')", got)

    def got(url) -> None:
        if url and "," in url:
            holder["png"] = base64.b64decode(url.split(",", 1)[1])
        app.quit()

    QTimer.singleShot(3500, grab)
    QTimer.singleShot(15000, app.quit)
    app.exec()
    if "png" not in holder:
        raise RuntimeError("the icon page did not render")
    img = Image.open(io.BytesIO(holder["png"])).convert("RGBA")
    return img if img.size == (size, size) else img.resize((size, size), Image.LANCZOS)


def squircle(reactor: "Image.Image", size: int = RENDER) -> "Image.Image":  # noqa: F821
    """The reactor on the rounded dark tile macOS icons use."""
    from PIL import Image, ImageDraw, ImageFilter

    pad = int(size * 0.055)                 # Apple leaves a margin in the grid
    tile = size - 2 * pad
    radius = int(tile * 0.225)

    mask = Image.new("L", (tile, tile), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, tile - 1, tile - 1), radius, fill=255)

    # A dark tile with a faint vertical lift, so it is not a flat black square.
    base = Image.new("RGBA", (tile, tile), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    for y in range(tile):
        f = y / max(tile - 1, 1)
        d.line([(0, y), (tile, y)],
               fill=(int(9 + 16 * (1 - f)), int(18 + 26 * (1 - f)), int(26 + 34 * (1 - f)), 255))

    # A hairline rim, the way a machined bezel catches light at the top.
    ImageDraw.Draw(base).rounded_rectangle(
        (0, 0, tile - 1, tile - 1), radius, outline=(120, 200, 235, 90), width=max(2, tile // 340))

    body = reactor.resize((int(tile * 0.98), int(tile * 0.98)), Image.LANCZOS)

    # The reactor's own glow, spread into the tile so it lights the surface.
    glow = body.filter(ImageFilter.GaussianBlur(radius=tile * 0.035))
    layer = Image.new("RGBA", (tile, tile), (0, 0, 0, 0))
    off = ((tile - body.width) // 2, (tile - body.height) // 2)
    layer.alpha_composite(glow, off)
    layer.alpha_composite(body, off)
    base.alpha_composite(layer)

    base.putalpha(mask)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.alpha_composite(base, (pad, pad))
    return out


def write_icns(icon: "Image.Image") -> None:                # noqa: F821
    """Pack every size macOS asks for into the .icns."""
    from PIL import Image

    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "jarvis.iconset"
        iconset.mkdir()
        for px in (16, 32, 64, 128, 256, 512):
            icon.resize((px, px), Image.LANCZOS).save(iconset / f"icon_{px}x{px}.png")
            icon.resize((px * 2, px * 2), Image.LANCZOS).save(iconset / f"icon_{px}x{px}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(OUT_ICNS)], check=True)


def main() -> int:
    icon = squircle(render())
    icon.save(OUT_PNG)
    if sys.platform == "darwin":
        write_icns(icon)
        print(f"wrote {OUT_ICNS} ({OUT_ICNS.stat().st_size / 1024:.0f} KB) and {OUT_PNG}")
    else:
        print(f"wrote {OUT_PNG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
