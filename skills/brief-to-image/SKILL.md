---
name: brief-to-image
description: Makes a SET of art-directed images from a brief - a production prompt, 1-4 distinct variants and a contact sheet. Use when the user wants options, variations, concepts or several versions (logo concepts, poster options, moodboard). For ONE quick picture call creator directly instead.
version: 1.0.0
license: MIT
allowed-tools: [pipeline, creator]
---

# Brief to image set

Run: `pipeline action=run pipeline=brief_to_image request=<brief> variants=<1-4>`.

## Brief checklist (fill gaps with stated assumptions)

Subject, use (poster, logo, wallpaper, slide), format/aspect, style or
medium, palette, mood, anything that must NOT appear. Text inside images
renders unreliably: suggest adding wording later in slides/doc_studio.

## What the pipeline does

1. Art direction: a short brief becomes one 60-110 word production prompt
   (subject, composition, camera, light, palette, medium, mood). A prompt
   already 35+ words long is used as written. The final prompt is saved as
   `prompt.txt`.
2. Generation: each variant asks for a distinctly different composition.
3. Contact sheet when there is more than one image.

## Honesty

Image generation has a daily quota. If some variants fail the run is
degraded and says how many; if all fail, nothing is claimed. Tell the user
the real reason (usually "quota used up, resets daily").

Logos come back as raster PNGs: never promise vector files or trademark
clearance.
