"""Draw the app icon and the painted stand-in from the real reactor.

    python tools/make_icon.py

Opens orb3d/icon.html headlessly, asks it for a few still pictures and writes

    config/jarvis.ico       Windows: the bare reactor, every size it asks for
    tools/jarvis.icns       macOS: the reactor on a rounded dark tile
    assets/reactor/*.png    what presence.py paints when there is no WebGL:
                            the metal, the light on it, the hottest light

Run it after changing the reactor. There is one model, and the icon is a
photograph of it, so the two cannot drift apart.
"""
from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PAGE = BASE / "orb3d" / "icon.html"
OUT_ICNS = BASE / "tools" / "jarvis.icns"
OUT_ICO = BASE / "config" / "jarvis.ico"
OUT_LAYERS = BASE / "assets" / "reactor"
RENDER = 1024
FLAT = {"tilt": 0, "turn": 0, "distance": 10.2}
SHOTS = {
    "icon": (RENDER, {"distance": 10.0}),
    "small": (RENDER, {"distance": 9.6, "amp": 0.3, "energy": 0.8, "tilt": 0, "turn": 0}),     # 16 to 48 px: bolder light
    "metal": (640, {**FLAT, "glow": 0}),
    "full": (640, {**FLAT, "hex": 0xFFFFFF}),
}


def render(shots: dict = SHOTS) -> dict:
    """{name: picture on transparency}. The pixels come from the page's own
    canvas; painting a QWebEngineView into an image returns a half-composited
    surface, because the page is drawn in another process."""
    from PIL import Image
    from PyQt6.QtCore import QTimer, QUrl
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)
    view, out, todo = QWebEngineView(), {}, list(shots.items())
    view.resize(400, 400)
    view.setUrl(QUrl.fromLocalFile(str(PAGE)))
    view.show()

    def ask() -> None:
        if not todo:
            return app.quit()
        name, (size, how) = todo[0]
        view.page().runJavaScript(f"window.__iconReady ? picture({size}, {json.dumps(how)}) : ''",
                                  lambda url: got(name, url))

    def got(name: str, url) -> None:
        if url and "," in url:
            out[name] = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGBA")
            todo.pop(0)
        QTimer.singleShot(200, ask)

    QTimer.singleShot(1500, ask)
    QTimer.singleShot(90000, app.quit)
    app.exec()
    if todo:
        raise RuntimeError("the icon page did not render: " + ", ".join(n for n, _ in todo))
    return out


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


def layers(metal: "Image.Image", full: "Image.Image") -> dict:             # noqa: F821
    """The light on its own: what the lit picture has that the dark one lacks."""
    import numpy as np
    from PIL import Image

    a, b = np.asarray(metal, float) / 255, np.asarray(full, float) / 255
    light = np.clip(b[..., :3].max(2) - a[..., :3].max(2) * 0.9, 0, 1)
    y, x = np.indices(light.shape) / light.shape[0] - 0.5
    light *= np.clip((0.452 - np.hypot(x, y)) / 0.012, 0, 1)         # only what falls on the reactor; the glow round it is painted
    def white(alpha):
        px = np.full(alpha.shape + (4,), 255, np.uint8)
        px[..., 3] = (np.clip(alpha, 0, 1) * 255).astype(np.uint8)
        return Image.fromarray(px)
    return {"metal": metal, "light": white(light * 1.1), "hot": white(np.clip((light - 0.55) / 0.45, 0, 1) ** 2)}


def main() -> int:
    from PIL import Image

    shot = render()
    ico = [(shot["icon"] if px > 48 else shot["small"]).resize((px, px), Image.LANCZOS) for px in (256, 128, 64, 48, 40, 32, 24, 20, 16)]
    ico[0].save(OUT_ICO, sizes=[i.size for i in ico], append_images=ico[1:])
    squircle(shot["icon"]).save(OUT_ICNS)
    OUT_LAYERS.mkdir(parents=True, exist_ok=True)
    for name, img in layers(shot["metal"], shot["full"]).items():
        img.resize((512, 512), Image.LANCZOS).save(OUT_LAYERS / f"{name}.png", optimize=True)
    for f in (OUT_ICO, OUT_ICNS, *sorted(OUT_LAYERS.glob("*.png"))):
        print(f"wrote {f.relative_to(BASE)} ({f.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
