---
name: brief-to-video
description: Makes a short narrated video (MP4, 1080p, captions track) from a brief - storyboard, a keyframe per shot, offline narration, push-in motion, edit. Use for "make a video / explainer / clip / trailer / reel about X". Not for watching or summarising an existing video (video_watch).
version: 1.0.0
license: MIT
allowed-tools: [pipeline]
---

# Brief to video

Run: `pipeline action=run pipeline=brief_to_video request=<brief>
shots=<2-6> seconds=<target length>`. Defaults: 4 shots, ~20 s.

## Shape the brief first

Audience, tone, length, one core message. Keep it short: 2-6 shots of
3-12 seconds each. Longer films need the agent team or a real editor.

## Stages

1. Storyboard (`storyboard.json`): per shot a concrete visual and 1-2
   spoken sentences, one shared visual style.
2. Keyframes: one generated picture per shot, cropped to 1920x1080. If
   generation fails (quota), that shot becomes a typographic title card of
   its narration line and the run is marked degraded with the reason.
3. Narration: macOS `say`, offline; `voice` picks a system voice.
4. Edit: ffmpeg push-in/pull-out per shot, fades, shots joined, narration
   muxed, captions as a soft subtitle track plus `captions.srt`.
5. Verify: ffprobe must see video and audio streams with a real duration.

## Reporting back

Length, shot count, and how many shots are real pictures vs title cards.
Never call a title-card video "illustrated".
