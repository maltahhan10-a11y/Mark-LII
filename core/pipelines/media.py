"""Media pipelines.

brief_to_image  brief -> art-directed prompt (1 model call, skipped for a
                prompt that is already detailed) -> N images (image model) ->
                verified PNGs -> contact sheet when N > 1.
brief_to_video  brief -> storyboard (1 model call: 3-6 shots, each a visual +
                a line of narration) -> one keyframe per shot (image model;
                when that fails, a typographic title card, and the run says
                so) -> narration per shot (macOS `say`, offline) -> ffmpeg:
                slow push-in per shot, shots joined, narration muxed, SRT
                captions as a soft subtitle track -> ffprobe-verified MP4.

Nothing here claims a picture or a clip it did not write and check.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

W, H, FPS = 1920, 1080, 30
STYLE_HINT = ("cinematic lighting, strong composition, coherent colour palette, high detail, no text, "
              "no watermark, no logos")


# ── images ──────────────────────────────────────────────────────────────────
def art_direct(brief: str, ask=None) -> str:
    """Expand a short brief into a production prompt; leave a detailed one alone."""
    if len(brief.split()) >= 35:
        return brief
    from core.pipelines.llm import llm_text
    p = (ask or llm_text)(
        "Rewrite this image request as ONE production prompt (60-110 words) for an image model: subject, setting, "
        "composition and camera, lighting, palette, style/medium, mood. Keep every detail the user gave; add no "
        f"text or logos unless asked. Reply with the prompt only.\nRequest: {brief}", max_tokens=400)
    p = re.sub(r"^(prompt:)\s*", "", (p or "").strip().strip('"'), flags=re.I)
    return p if len(p.split()) >= 8 else brief


def save_image(data: bytes, out: Path, size: tuple[int, int] | None = None) -> Path:
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    if size:
        im = cover(im, size)
    im.save(out)
    return out


def cover(im, size):
    """Scale + centre-crop to exactly `size` (no letterboxing)."""
    from PIL import Image
    tw, th = size
    s = max(tw / im.width, th / im.height)
    im = im.resize((max(tw, int(im.width * s + 0.5)), max(th, int(im.height * s + 0.5))), Image.LANCZOS)
    x, y = (im.width - tw) // 2, (im.height - th) // 2
    return im.crop((x, y, x + tw, y + th))


def contact_sheet(paths: list[Path], out: Path, cell: int = 640) -> Path:
    from PIL import Image
    cols = min(3, len(paths))
    rows = (len(paths) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell + (cols + 1) * 16, rows * cell + (rows + 1) * 16), (16, 16, 20))
    for i, p in enumerate(paths):
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((cell, cell))
            r, c = divmod(i, cols)
            sheet.paste(im, (16 + c * (cell + 16) + (cell - im.width) // 2, 16 + r * (cell + 16) + (cell - im.height) // 2))
    sheet.save(out)
    return out


def image_pipeline(run, request: str, variants: int = 1, refine: bool = True, ask_text=None, gen=None) -> str:
    from core.pipelines.llm import image_bytes
    gen = gen or image_bytes
    variants = max(1, min(4, int(variants or 1)))
    with run.stage("art direction", "turn the brief into a production prompt") as st:
        prompt = request
        if refine:
            try:
                prompt = art_direct(request, ask_text)
            except Exception as exc:
                run.degrade(st, f"prompt refinement unavailable ({exc}); used the brief as written")
        run.path("prompt.txt").write_text(prompt, encoding="utf-8")
        run.artefact(run.path("prompt.txt"), "text", "final prompt")
    made, errors = [], []
    with run.stage("generate", f"{variants} image(s)") as st:
        for i in range(variants):
            run.check_cancel()
            angle = "" if i == 0 else f" Variation {i + 1}: a distinctly different composition and camera angle."
            try:
                p = save_image(gen(prompt + angle), run.path(f"image-{i + 1}.png"))
                run.artefact(p, "image", f"image {i + 1}")
                made.append(p)
            except Exception as exc:
                errors.append(str(exc).splitlines()[0][:160])
        st["detail"] = f"{len(made)}/{variants} made"
        if not made:
            raise RuntimeError("no image was generated: " + "; ".join(errors))
        if errors:
            run.degrade(st, f"{len(errors)} variant(s) failed: {errors[0]}")
    if len(made) > 1:
        with run.stage("contact sheet"):
            run.artefact(contact_sheet(made, run.path("contact-sheet.png")), "image", "all variants")
    return f"{len(made)} image(s) made from an art-directed prompt."


# ── video ───────────────────────────────────────────────────────────────────
def storyboard(brief: str, shots: int, seconds: int, ask=None) -> dict:
    from core.pipelines.llm import llm_json
    d = (ask or llm_json)(
        f"Storyboard a short narrated video ({shots} shots, about {seconds} seconds total). JSON only: "
        '{"title": "...", "style": "one visual style line shared by every shot", "shots": [{"visual": "what the '
        'frame shows, concrete, no on-screen text", "narration": "one or two spoken sentences", "seconds": 4}]}\n'
        f"Brief: {brief}", max_tokens=2500)
    out = []
    for s in (d.get("shots") or [])[:6]:
        if isinstance(s, dict) and str(s.get("visual") or "").strip():
            out.append({"visual": str(s["visual"]).strip(), "narration": str(s.get("narration") or "").strip(),
                        "seconds": max(2.5, min(12.0, float(s.get("seconds") or seconds / max(1, shots))))})
    if not out:
        raise ValueError("the storyboard had no shots")
    return {"title": str(d.get("title") or brief[:60]), "style": str(d.get("style") or ""), "shots": out}


def title_card(text: str, out: Path, index: int) -> Path:
    """A designed typographic frame -- the honest fallback when no picture can be generated."""
    from PIL import Image, ImageDraw, ImageFont
    pal = [((10, 6, 32), (192, 132, 252)), ((2, 22, 20), (52, 211, 153)), ((26, 7, 16), (251, 113, 133)),
           ((3, 13, 22), (0, 212, 255))][index % 4]
    im = Image.new("RGB", (W, H), pal[0])
    d = ImageDraw.Draw(im)
    for r in range(0, 900, 6):                                   # soft radial glow
        a = max(0, 60 - r // 15)
        d.ellipse((W * 0.7 - r, H * 0.3 - r, W * 0.7 + r, H * 0.3 + r), outline=tuple(min(255, c + a // 3) for c in pal[0]))
    font = None
    for f in ("/System/Library/Fonts/Supplemental/Avenir Next.ttc", "/System/Library/Fonts/Helvetica.ttc", "segoeui.ttf"):
        try:
            font = ImageFont.truetype(f, 64)
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) > 38:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    lines = (lines + [cur])[:5]
    y = H // 2 - len(lines) * 44
    d.rectangle((140, y - 40, 152, y + len(lines) * 88 - 20), fill=pal[1])
    for ln in lines:
        d.text((190, y), ln, font=font, fill=(240, 240, 245))
        y += 88
    im.save(out)
    return out


def _ff(args: list[str], timeout: int = 300) -> None:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + (r.stderr.strip().splitlines() or ["failed"])[-1][:300])


def _duration(p: Path) -> float:
    from core import opener
    return opener.media_info(p)[1]


def _srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def video_pipeline(run, request: str, shots: int = 4, seconds: int = 20, voice: str = "", narrate: bool = True,
                   ask_json=None, gen=None) -> str:
    from core.pipelines.llm import image_bytes
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is not installed (brew install ffmpeg)")
    gen = gen or image_bytes
    shots = max(2, min(6, int(shots or 4)))
    with run.stage("storyboard", f"{shots} shots") as st:
        sb = storyboard(request, shots, int(seconds or 20), ask_json)
        run.path("storyboard.json").write_text(json.dumps(sb, indent=2, ensure_ascii=False), encoding="utf-8")
        run.artefact(run.path("storyboard.json"), "json", "storyboard")
        st["detail"] = f"{len(sb['shots'])} shots: {sb['title']}"
    frames, fallbacks = [], []
    with run.stage("keyframes", "one picture per shot") as st:
        for i, s in enumerate(sb["shots"], 1):
            run.check_cancel()
            out = run.path(f"shot-{i}.png")
            try:
                prompt = f"{s['visual']}. {sb['style']}. {STYLE_HINT}. 16:9 widescreen frame."
                save_image(gen(prompt), out, (W, H))
            except Exception as exc:
                title_card(s["narration"] or s["visual"], out, i)
                fallbacks.append(f"shot {i}: {str(exc).splitlines()[0][:120]}")
            run.artefact(out, "image", f"keyframe {i}")
            frames.append(out)
        st["detail"] = f"{len(frames) - len(fallbacks)} generated, {len(fallbacks)} title card(s)"
        if fallbacks:
            run.degrade(st, f"{len(fallbacks)} shot(s) used a title card because image generation failed "
                            f"({fallbacks[0]})")
    audio = []
    with run.stage("narration", "speak each shot's line (the system's voice, offline)") as st:
        for i, s in enumerate(sb["shots"], 1):
            a = None
            if narrate and s["narration"] and sys.platform == "win32":
                from core.win import speech
                wav = run.path(f"shot-{i}.wav")
                try:
                    a = wav if speech.to_wav(s["narration"], wav) and wav.exists() else None
                except Exception as exc:
                    print(f"[Pipelines] narration: {exc}")
            elif narrate and s["narration"] and shutil.which("say"):
                aiff = run.path(f"shot-{i}.aiff")
                cmd = ["say", "-o", str(aiff)] + (["-v", voice] if voice else []) + [s["narration"]]
                if subprocess.run(cmd, capture_output=True, timeout=120).returncode == 0 and aiff.exists():
                    a = aiff
            audio.append(a)
        spoken = sum(1 for a in audio if a)
        st["detail"] = f"{spoken}/{len(audio)} line(s) voiced"
        if narrate and spoken < len([s for s in sb["shots"] if s["narration"]]):
            run.degrade(st, "some narration could not be voiced; those shots are silent")
    clips, t, srt = [], 0.0, []
    with run.stage("render", "animate shots and join them"):
        for i, (img, a, s) in enumerate(zip(frames, audio, sb["shots"]), 1):
            run.check_cancel()
            dur = max(s["seconds"], (_duration(a) + 0.6) if a else 0)
            n = int(dur * FPS)
            z = "min(zoom+0.0006,1.12)" if i % 2 else "if(eq(on,0),1.12,max(zoom-0.0006,1.0))"
            vf = (f"scale={W * 2}:{H * 2},zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s={W}x{H}:"
                  f"fps={FPS},format=yuv420p,fade=t=in:st=0:d=0.4,fade=t=out:st={dur - 0.4:.2f}:d=0.4")
            clip = run.path(f"clip-{i}.mp4")
            ain = ["-i", str(a)] if a else ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
            _ff(["-loop", "1", "-i", str(img), *ain, "-filter_complex",
                 f"[0:v]{vf}[v];[1:a]apad,atrim=0:{dur:.2f},aresample=44100[a]", "-map", "[v]", "-map", "[a]",
                 "-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                 "-c:a", "aac", "-ac", "2", str(clip)], timeout=600)
            clips.append(clip)
            if s["narration"]:
                srt.append(f"{len(srt) + 1}\n{_srt_time(t + 0.2)} --> {_srt_time(t + dur - 0.3)}\n{s['narration']}\n")
            t += dur
        (run.path("clips.txt")).write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
        run.path("captions.srt").write_text("\n".join(srt), encoding="utf-8")
        joined = run.path("joined.mp4")
        _ff(["-f", "concat", "-safe", "0", "-i", str(run.path("clips.txt")), "-c", "copy", str(joined)])
        final = run.path("video.mp4")
        if srt:
            _ff(["-i", str(joined), "-i", str(run.path("captions.srt")), "-map", "0", "-map", "1", "-c", "copy",
                 "-c:s", "mov_text", "-metadata:s:s:0", "language=eng", "-movflags", "+faststart", str(final)])
            run.artefact(run.path("captions.srt"), "text", "captions (SRT)")
        else:
            _ff(["-i", str(joined), "-c", "copy", "-movflags", "+faststart", str(final)])
        joined.unlink(missing_ok=True)
        for c in clips:
            c.unlink(missing_ok=True)
        run.path("clips.txt").unlink(missing_ok=True)
        for a in audio:
            if a:
                a.unlink(missing_ok=True)
        run.artefact(final, "video", f"video ({t:.0f}s)")
    return f"'{sb['title']}': a {t:.0f}-second narrated video of {len(clips)} shots."
