"""Hand-written seed phrasings for the tools v6 never saw, and the confusions it kept.

Model-generated data is diverse but slow on this laptop and occasionally
mislabelled; these are the opposite -- fast, exact, a little regular. Each
template is filled from realistic slot values and wrapped in the ways people
actually address the assistant, then deduplicated against the corpus. The
local generator adds variety on top when there is time.

    python -m brain.seed_v7      -> appends to brain/corpus/tool_pairs.jsonl
"""
from __future__ import annotations

import json
import random

TOPICS = ["solar panels", "the french revolution", "climate change", "black holes", "the history of rome",
          "electric cars", "photosynthesis", "world war one", "renewable energy", "artificial intelligence",
          "the water cycle", "ancient egypt", "our q3 sales", "healthy eating", "the stock market"]
IMAGES = ["a lion wearing a crown", "a sunset over the desert", "a futuristic city", "a cute robot",
          "our company logo", "a mountain lake at dawn", "a poster for my birthday party", "a dragon", "iron man's suit"]
CALLSIGNS = ["EK202", "SV1020", "QR1181", "BA107", "FZ1823", "XY315", "UAE2", "SVA1455", "EY411", "TK144", "MS911"]
FILES = ["my essay", "the budget spreadsheet", "the project report", "resume.pdf", "notes.txt", "the downloads folder",
         "my documents folder", "the presentation", "vacation photos", "invoice 2024", "the physics homework"]
NAMES = ["Sarah", "Omar", "Mum", "Ahmed", "Lina", "Dad", "Yusuf", "Noura"]
FEATURES = ["a pomodoro timer", "a dark mode toggle", "better gesture detection", "a crypto price widget",
            "faster startup", "a weather widget on the hub", "a sleep timer"]

PRE = ["", "", "", "jarvis ", "hey jarvis, ", "jarvis, ", "can you ", "could you ", "please ", "i need you to "]
POST = ["", "", "", " please", " for me", " now", " jarvis", " real quick"]


def _wrap(rng, s: str) -> str:
    p, q = rng.choice(PRE), rng.choice(POST)
    out = (p + s + q).strip()
    return out[0].lower() + out[1:] if rng.random() < .7 else out[0].upper() + out[1:]


def _fill(rng, t: str) -> tuple[str, dict]:
    slots = {}
    for key, pool in (("{topic}", TOPICS), ("{image}", IMAGES), ("{cs}", CALLSIGNS), ("{file}", FILES),
                      ("{name}", NAMES), ("{feature}", FEATURES)):
        if key in t:
            slots[key] = rng.choice(pool)
            t = t.replace(key, slots[key])
    return t, slots


# (tool, action, templates, args(slots)->dict)
SEEDS = [
    ("create_document", "document", [
        "write me a report on {topic}", "make a word document about {topic}", "create an essay on {topic}",
        "draft a two page report about {topic}", "put together a presentation on {topic}",
        "make a spreadsheet of {topic}", "write a letter about {topic}", "create a doc summarising {topic}",
        "i need a report about {topic}", "make me slides on {topic}", "write up notes on {topic} in a document"],
     lambda s: {"brief": s.get("{topic}", "")}),
    ("create_document", "image", [
        "draw me {image}", "generate an image of {image}", "make a picture of {image}", "create {image}",
        "design {image}", "paint {image}", "render an image of {image}", "make me a wallpaper of {image}"],
     lambda s: {"prompt": s.get("{image}", "")}),
    ("create_document", "edit", [
        "add a conclusion to {file}", "edit {file} and fix the typos", "change the title of {file}",
        "append a summary to {file}", "rewrite the intro of {file}", "make {file} more formal"],
     lambda s: {"name": s.get("{file}", "")}),
    ("file_controller", "open", [
        "open {file}", "pull up {file}", "show me {file}", "open up {file}", "bring up {file}", "launch {file}"],
     lambda s: {"name": s.get("{file}", "")}),
    ("file_controller", "reveal", [
        "where is {file}", "show {file} in finder", "reveal {file}", "where did you save {file}",
        "find {file} in finder"], lambda s: {"name": s.get("{file}", "")}),
    ("file_controller", "organize", [
        "organise my downloads", "tidy up my downloads folder", "sort my desktop into folders",
        "clean up the downloads folder", "organize the desktop", "sort out my downloads by type",
        "declutter my desktop"], lambda s: {}),
    ("self_dev", "status", [
        "check your systems", "run diagnostics", "is everything working", "run a self check",
        "are all your systems ok", "diagnose yourself", "run a health check on yourself", "system check jarvis"],
     lambda s: {}),
    ("self_dev", "propose", [
        "add {feature} to yourself", "give yourself {feature}", "optimise your own code",
        "improve yourself", "update yourself with {feature}", "upgrade your code", "fix your gesture code",
        "make yourself faster"], lambda s: {"goal": s.get("{feature}", "improve performance")}),
    ("self_dev", "apply", ["apply it", "apply that change", "go ahead and apply the update", "install that change to yourself"],
     lambda s: {}),
    ("self_dev", "rollback", ["roll back your last change", "undo your self update", "revert your code change",
                              "go back to your previous version"], lambda s: {}),
    ("self_dev", "history", ["what changes have you made to yourself", "show your update history",
                             "list your self updates"], lambda s: {}),
    ("world", "overhead", [
        "what planes are above me", "which flights are flying over me", "any aircraft nearby", "flight detector",
        "what's that plane", "what plane is flying over the house", "show me planes near me",
        "how many planes are overhead", "scan the sky for aircraft", "detect planes near me"], lambda s: {}),
    ("world", "track", [
        "track flight {cs}", "where is {cs}", "find flight {cs}", "follow {cs} on the map", "where's flight {cs} right now",
        "is {cs} in the air", "track {cs}"], lambda s: {"callsign": s.get("{cs}", "")}),
    ("world", "quakes", [
        "any earthquakes today", "were there any earthquakes", "show me recent earthquakes",
        "biggest earthquake this week", "earthquake report", "did an earthquake just happen"], lambda s: {}),
    ("world", "iss", [
        "where is the iss", "where's the international space station", "track the space station",
        "where is the space station now", "show me the iss"], lambda s: {}),
    ("world", "show", [
        "show me the globe", "open the world map", "open the 3d globe", "show the earth", "pull up the globe view",
        "show me the map of the world"], lambda s: {}),
    ("face_id", "whoami", [
        "who am i", "do you recognise me", "what do you know about me", "tell me who i am",
        "can you see who i am", "do you know me", "recognise my face"], lambda s: {}),
    ("face_id", "scan", [
        "scan nearby faces", "who's in the room", "how many people can you see", "scan for faces",
        "who is here", "look around and tell me who you see"], lambda s: {}),
    ("face_id", "lookup_me", [
        "look me up online", "search the web for me", "what's online about me", "look me up",
        "find public info about me", "google me"], lambda s: {}),
    ("face_id", "enroll", [
        "remember this face as {name}", "learn {name}'s face", "this is {name}, remember them",
        "save this face as {name}"], lambda s: {"name": s.get("{name}", "")}),
    ("face_id", "identify", ["who is this", "who is that person", "do you know who this is", "identify this person"],
     lambda s: {}),
    ("face_id", "list", ["whose faces do you know", "list the faces you know", "who can you recognise"], lambda s: {}),
    ("face_id", "forget", ["forget {name}'s face", "delete {name}'s face", "stop recognising {name}"],
     lambda s: {"name": s.get("{name}", "")}),
    ("web_search", None, [
        "who won the {topic} debate", "what's the latest on {topic}", "find out about {topic}", "search the web for {topic}",
        "look up {topic}", "what's new with {topic}", "news about {topic}", "research {topic} for me",
        "who won the champions league final", "what's the price of bitcoin today", "who is the president of france"],
     lambda s: {"query": s.get("{topic}", "")}),
    ("apple_reminders", "add", [
        "remind me to call {name} at 6", "remind me to buy milk tomorrow", "set a reminder to email {name}",
        "remind me about the dentist on friday", "add a reminder to pay rent", "don't let me forget to call {name}"],
     lambda s: {}),
    ("undo", None, ["undo that", "take that back", "revert what you just did", "put it back how it was",
                    "cancel what you did", "that was wrong, undo it"], lambda s: {}),
    ("guardian", "lock", ["lock my mac", "lock the screen", "lock it", "i'm heading out, lock the laptop",
                          "secure my computer", "lock up", "ekranı kilitle", "bilgisayarı kilitle", "اقفل الشاشة", "اقفل الجهاز"],
     lambda s: {}),
    ("guardian", "unlock", ["unlock my mac", "let me back in", "unlock the screen", "open it back up it's me"], lambda s: {}),
    ("weather_report", None, ["what's the weather", "is it going to rain", "how hot is it today", "do i need an umbrella",
                              "hava nasıl", "bugün hava nasıl olacak", "كيف الطقس", "هل ستمطر اليوم", "what's the forecast for tomorrow"],
     lambda s: {}),
]

NEGATIVES = [
    "i saw a plane fly over earlier", "planes are so loud around here", "that earthquake documentary was wild",
    "who am i to judge", "i wrote an essay yesterday", "my downloads folder is a mess but whatever",
    "i love space stations", "the globe in my room is broken", "i drew a lion when i was a kid",
    "you did a great job on that report", "do you think ai will take over", "reports are so boring",
    "what a face", "i can't remember his face", "flights are expensive these days", "i hate earthquakes",
    "that's a nice picture", "my code is working now thanks", "diagnostics sounds complicated",
    "i should organise my life", "nothing, never mind", "ok cool", "thanks jarvis", "haha nice",
]


def generate(per_action: int = 70, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    out, seen = [], set()
    for tool, action, templates, argf in SEEDS:
        got, tries = 0, 0
        while got < per_action and tries < per_action * 12:
            tries += 1
            core, slots = _fill(rng, rng.choice(templates))
            say = _wrap(rng, core)
            if say.lower() in seen:
                continue
            seen.add(say.lower())
            args = {k: v for k, v in argf(slots).items() if v}
            if action:
                args["action"] = action
            out.append({"say": say, "tool": tool, "args": args})
            got += 1
    for n in NEGATIVES:
        for _ in range(3):
            say = _wrap(rng, n)
            if say.lower() not in seen:
                seen.add(say.lower())
                out.append({"say": say, "tool": "none", "args": {}})
    return out


def append_to_corpus() -> dict:
    from brain.bench import COMMANDS
    from brain.bench import NEGATIVES as BENCH_NEG
    from brain.data import PAIRS, _existing
    held = {c.lower() for c, _ in COMMANDS} | {n.lower() for n in BENCH_NEG}
    have = _existing()
    added = 0
    with PAIRS.open("a", encoding="utf-8") as fh:
        for r in generate():
            k = r["say"].lower()
            if k in have or k in held:
                continue
            have.add(k)
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            added += 1
    return {"added": added}


if __name__ == "__main__":
    print(append_to_corpus())
