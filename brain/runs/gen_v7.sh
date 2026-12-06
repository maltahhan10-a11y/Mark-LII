#!/bin/zsh
cd /Users/mohammadaltahhan/Mark-LII
export HF_HUB_OFFLINE=1
venv/bin/python -u - <<'PY' > brain/runs/gen_v7.log 2>&1
import brain.local_gen as g
print('== positives'); print(g.generate_positives(min_examples=64), flush=True)
g.CONTRAST = [
    ("face_id", "whoami", "the user asks who THEY are / what JARVIS knows about THEM / whether it recognises them, using the camera"),
    ("face_id", "scan", "scan the faces in front of the camera / who is in the room / how many people can you see"),
    ("face_id", "lookup_me", "the OWNER asks JARVIS to search the web for themselves: look me up, what's online about me"),
    ("world", "overhead", "which aeroplanes / flights / aircraft are flying above or near the user right now; flight detector; what's that plane"),
    ("world", "track", "track or find a specific flight by its number or callsign (EK202, SV1020, BA107, QR1181)"),
    ("world", "quakes", "recent earthquakes: any earthquakes today, was there a quake, biggest earthquake this week"),
    ("world", "iss", "where the International Space Station is right now"),
    ("world", "show", "open/show the 3D globe or world map in the hub"),
    ("create_document", "document", "make/write/create a Word document, report, essay, letter, spreadsheet or presentation about a topic (NOT code)"),
    ("create_document", "image", "draw / generate / make a picture, poster, logo or image of something"),
    ("code_helper", "build", "write and run a PROGRAM or script: code me a calculator, build a snake game in python, make a script that renames files"),
    ("file_controller", "open", "open an existing FILE or FOLDER by rough name: open my essay, open the downloads folder, open budget.xlsx (NOT an app)"),
    ("file_controller", "organize", "tidy / organise / sort the downloads or desktop folder into folders"),
    ("self_dev", "status", "JARVIS checking its OWN systems: run diagnostics, is everything working, check your systems"),
    ("self_dev", "propose", "JARVIS improving or changing ITS OWN code: optimise yourself, add a feature to yourself, fix your gesture code"),
    ("web_search", None, "find information online with NO browser named: what's the latest on X, who won X, price of X, news about X. WRITE 4 IN TURKISH AND 4 IN ARABIC"),
    ("apple_reminders", "add", "remind me to do something at a time: remind me to call mum at 6, set a reminder for the dentist tomorrow"),
    ("undo", None, "reverse JARVIS's OWN last action: undo that, take that back, revert that, put it back how it was"),
    ("guardian", "lock", "lock the Mac / the screen / secure the laptop / let me back in is guardian.unlock -- this set is LOCK only, English, casual phrasing"),
]
print('== contrast'); print(g.generate_contrast(per=48), flush=True)
print('== DONE', flush=True)
PY
