# MARK LII (52)
### The Ultimate Cross-Platform Personal AI Assistant — By FatihMakes

> **[Watch the full setup video on YouTube](https://www.youtube.com/@FatihMakes)**

A real-time voice AI that can hear, see, understand, and control your computer — on any OS. Supports Windows, macOS, and Linux. Built on the Gemini Live API for native audio streaming, delivering zero subscriptions and total digital autonomy.

---

## Overview

MARK LII is the **personalization** release: the assistant that becomes *yours*. Pick the voice it speaks with, tune the colour of the whole HUD, and watch it power on with a boot chime and a swelling animation like a machine coming to life. The interface now breathes with you too — the waveform and the arc-reactor core pulse to your **real** voice while you speak and to JARVIS's own voice while it answers.

All of that sits on the Mark LI foundation: a plugin engine you extend without ever touching the core, native audio that hears the emotion in your voice, knows when you're not talking to it, and can hold one conversation for hours.

It's not just an assistant — it's an extension of your digital life.

---

## Command Center Upgrade

The remote dashboard has been rebuilt as a **responsive Command Center** without changing its pairing, encryption, microphone relay, file-transfer, WebSocket, or dashboard API contracts. It now provides an operations-style interface with live connection telemetry, quick missions, voice-channel feedback, a resilient reconnect loop, an accessible mobile layout, and a richer conversation surface. The server now bounds command buffering and command size, preventing an unavailable live session or an accidental rapid-fire client from consuming unbounded memory.

The live audio pipeline now also has bounded queues that discard stale audio under temporary load rather than growing memory use or creating several seconds of conversational lag. The development agent validates model-generated project paths and dependency declarations before writing or installing them, preserving its autonomous build workflow while keeping generated files inside the requested project workspace. Finally, the local LLM text helper now correctly honors the configured OpenAI-compatible backend for agent and coding flows.

---

## Capabilities

### Core Features
| Feature | Description |
|---|---|
| Voice Picker | Choose from 5 native Gemini voices and switch live from the UI — no restart |
| Live Theming | Recolour the entire HUD from a hue wheel or hex — applied instantly across every panel |
| 〰Reactive HUD | Waveform and reactor core pulse to real audio — your mic while listening, JARVIS while speaking |
| Recallable Memory | No size limit and nothing silently forgotten — the prompt carries what fits, the rest is looked up on demand from a local search |
| Memory Panel | See every fact JARVIS has stored about you, when it learned it, and delete any of it in one click |
| Undo | Take back what the assistant did — files it moved, renamed, created or wrote, and settings it changed |
| Real Confirmation | Shutdown, restart and WiFi wait for a button **you** press — the model cannot confirm its own irreversible actions |
| Audio Device Picker | Choose the microphone and speakers by name, filtered to the short list your OS shows — and measured, so every entry actually works |
| Session Continuity | A dropped connection, a voice change or a device change no longer wipes the conversation |
| Plugin System | Drop a single `.py` file into `plugins/` — JARVIS learns a new skill on next launch |
| Real-time Voice | Ultra-low latency conversation in any language via Gemini Live API |
| Affective Dialog | Hears the emotion in your voice and adapts its tone in response |
| Proactive Audio | Knows when you're not talking to it — background chatter never triggers a reply |
| Unlimited Sessions | Sliding-window context compression — one conversation can last for hours |
| System Control | Launch apps, adjust volume/brightness, WiFi, shortcuts, power — all by voice |
| Autonomous Tasks | High-level planning for complex multi-step goals via agent mode |
| Visual Awareness | Real-time screen capture and webcam vision piped into your main Gemini session |
| Persistent Memory | Deeply remembers projects, preferences, and personal context across sessions |
| Hybrid Input | Seamlessly switch between keyboard typing and voice commands |
| Morning Briefing | On first boot: greets you, reads the time, recaps yesterday, and fetches live news |
| Proactive 2.0 | Time-aware, context-aware check-ins — knows the time of day, your projects, and what you've been discussing |
| Session Memory | Summarises each conversation and mentions it naturally next morning — consumed after use, never repeats |
| Background Monitoring | User-configured topic watching — checks for new headlines once a day and alerts naturally |
| Hardware Monitoring | Continuous CPU, RAM, GPU and temperature telemetry with localized voice alerts |
| Weather Report | Live weather data for your city, personalized from memory |
| Dynamic Content Panel | Scrollable display layer beneath the HUD that renders web results, news, and search data |
| Multi-Mode Web Search | `news` / `research` / `price` / `compare` / `search` — Gemini Grounded first, DDG fallback |
| Smart Reminders | OS-native scheduled notifications (Windows Task Scheduler / macOS LaunchAgent / Linux systemd) |
| Flight Finder | Live flight price and availability lookup |
| Game Updater | Checks and triggers game updates on Steam and Epic Games on demand |
| File Processor | Read, summarize, and answer questions about local files |
| Code Helper | Inline code review, debugging, and generation |
| Browser Control | Open URLs, navigate tabs, and interact with the browser by voice |
| Send Message | Compose and send messages through WhatsApp, Telegram, and more |
| YouTube Control | Search, play, and control YouTube playback by voice |
| Desktop Control | Taskbar, window management, and desktop-level operations |
| Silent Language Memory | Detects spoken language on first use — all future sessions adapt automatically |
| Remote Dashboard | Control the assistant from your phone via QR code pairing |
| Auto-Start on Boot | Registers with the OS startup system (registry / LaunchAgent / .desktop) |
| Clipboard Intelligence | Copy any text → floating panel with Translate / Summarise / Explain / Fix |
| Assistant Customization | Change the assistant name, your name, voice, and colour from the UI — takes effect immediately |

---

## What's New in Mark LII

Mark LII is about making JARVIS feel like *your own* machine. Four small-but-delightful upgrades — all universal: no hardcoded values, no bundled asset files, and no assumptions about your language or operating system.

### Voice Picker — Give JARVIS the Voice You Want
Three voices, each with its own way of speaking: **JARVIS** (calm, dry, British), **EDITH** (clear, composed, precise) and **ULTRON** (deep, slow, unsettling). Choose one under **Settings**, or say "use the Ultron voice". Each has an online voice and a matching one that runs on this computer. They are original voices styled after the characters, not copies of the actors. All of them play at 48 kHz with the top octave restored (`docs/operations/VOICES.md`). The change is live: the session rebuilds itself and the conversation carries on.

Under the voice, the speaker path (`core/speech_output.py`) keeps the answer clean at its edges: the card is never sent pure digital silence between answers (an inaudible dither keeps built-in speakers, USB DACs and Bluetooth amps from sleeping and popping on the first word), Gemini's hot peaks get headroom and a soft limiter so CoreAudio's resampler cannot clip them into crackle, and every answer ramps in — and an interrupted one ramps out — over a few milliseconds. Turn-taking is tuned for speed: the model's own voice-activity detector runs at high sensitivity with a 400 ms end-of-speech window, so it answers as soon as you stop rather than a long beat later. `stt_silence_ms`, `stt_start_sensitivity`, `stt_end_sensitivity`, `speaker_headroom` and `speaker_keepalive` in `config/api_keys.json` adjust all of that.

### The arc reactor, and light and dark

JARVIS's face is a 3D arc reactor: a machined housing, a ring of clear acrylic lit from inside, ten coils of wound copper, a perforated plate, two rotors turning against each other, a three-armed frame and a glass lens over the plasma. The ring's light really falls on the metal beside it. It powers up coil by coil, brightens with the voice, swings its outer rings like a gyroscope while thinking, dims on standby, turns red when muted, and comes apart and snaps back together when woken. It is on the desktop, on the overview page, on the phone, and it is the app icon.

It runs at 60 frames a second while something is happening and 30 at rest, lowers its own sharpness if the graphics card is slow, and stops completely when hidden. **Settings > Reactor > Light** swaps it for a painted one that costs almost nothing; a computer without WebGL gets that automatically.

**Settings > Appearance** has Light, Dark and System (follows Windows), and any accent colour. `theme` (`system`, `light`, `dark`) and `orb_style` (`reactor`, `minimal`) in `config/api_keys.json` are the same switches. After changing the reactor, `python tools/make_icon.py` redraws the icon from it.

**The floating orb is something you can handle.** With a hand in front of the camera, or the mouse:

| Do this | The orb |
|---|---|
| Hold a hand up, or point at it | turns to face you |
| Pinch and move, or drag | follows, leaning into the movement |
| Let go while still moving | flies on, slows, and bounces off the edges of the screen |
| Lean your hand while pinching | turns with it |
| Pinch with both hands, move apart or together, or scroll over it | grows and shrinks |
| Keep pulling once it is at its largest | comes apart into its layers; let go and it snaps shut |
| Turn both pinched hands like a wheel | turns, and keeps turning a little |
| Swipe an open palm | flips right over |
| Push your palm at the camera | is knocked back, and Jarvis stops talking |
| Two fingers, turned or slid | shows the volume or brightness on a ring |
| Hold a fist | draws in, microphone off |

### Live Theming — Recolour the Entire Interface
Drag the hue wheel (or type an exact hex code) and the whole HUD re-themes in real time — panels, borders, the reactor core, the waveform, every button. Make it classic arc-reactor cyan, Iron Man gold, hostile red, or anything in between. Your choice is saved and restored on the next launch.

### 〰Reactive HUD — The Interface Breathes With the Room
The waveform and the arc-reactor core now respond to **real audio**, not a random animation. While JARVIS listens, they pulse to your microphone; while JARVIS speaks, they pulse to its own voice — louder speech, taller bars and a brighter, wider core. When the room goes quiet, everything settles back into a gentle idle ripple. It makes the assistant feel genuinely alive and connected to what's happening.

Every launch now opens with a proper boot: a ~2.4-second cinematic **transform** sound — a reactor spinning up, servos locking into place, and a bright chord confirming "online" — plays as the HUD swells up from a dim point, rings spin up, and a bright pulse sweeps outward. It's synthesized entirely in code (no sound file to ship, identical on Windows, macOS and Linux), and you can turn it on or off any time from the **BOOT SOUND** toggle in the controls. If a machine has no audio output, it simply stays silent — never an error.

> Built on Mark LI's foundation: the **Plugin System** (extend JARVIS with a single drop-in file), **Affective Dialog**, **Proactive Audio**, and **Unlimited Sessions** are all still here and unchanged.

---

## The Foundation Update — in every Mark from LII

These four landed across **Mark LII, LIII, LIV and LV at the same time**, after each of those releases had already shipped. They are not what any one of those versions originally introduced; they are the floor all of them now stand on, so moving up a Mark never costs you something the one below it had.

No new dependencies. No bundled asset files. No hardcoded language, and nothing that assumes one operating system.

### A memory that actually remembers

The store was capped at **2,200 characters — the whole memory, not per entry** — because all of it was pasted into the system prompt on every connect, so growing the memory grew every request. When it filled, the oldest entries were deleted and one line was printed to a console nobody reads. An assistant advertised as remembering "projects, preferences and personal context" was in practice a two-page notepad that quietly forgot your sister's name after a few weeks.

Storage and prompt budget are now separate problems:

* **Nothing is deleted.** The cap is a runaway guard normal use never approaches, and if it is ever hit it says so in the activity log instead of on stdout.
* **The prompt carries a core, not a dump.** Identity in full, then the most recently updated facts, budgeted — measured at **under 1,000 characters on a memory holding 61 stored facts.** That is *smaller* than the old whole-store cap, so sessions now connect with fewer tokens than before.
* **The rest is fetched on demand.** A `recall_memory` tool searches the full store locally — no network, no second model, well under a millisecond.

The part that is easy to get wrong: **a model cannot look something up if it doesn't know the thing exists.** So the prompt also carries an **index of the keys** it had no room for. Without it, "who is Ayşe?" gets "I don't know" while `ayse_sister` sits on disk unread. That index interleaves categories rather than sorting by recency — sorted like the core, a memory with forty preferences pushed the one entry the index existed for off the end.

→ **MEMORY** shows every stored fact, when it was learned, and a to forget it. Everything stays in `memory/long_term.json` on your machine.

### Undo — it can take back what it did

JARVIS moves files, renames them, writes to them and changes your settings. None of that had a way back; if it misheard you, the only remedy was to fix it by hand.

Say **"undo"** — in any language — and it reverses its own last action:

| | |
|---|---|
| **Files** | move · rename · create · copy · write · delete · organize desktop |
| **Settings** | volume · brightness · dark mode |

Three things it deliberately does *not* do:

* **It does not guess.** Settings undo reads the current value *before* changing it. Where a platform won't report that value, nothing is registered — an undo that restores a guess is worse than no undo.
* **It does not hoard.** Undoing a write means keeping the old contents in memory, so files over 1 MB are excluded and it says so rather than holding a 200 MB log for the session.
* **It does not delete your files to undo a copy.** The reverse of a copy is removing the copy; the reverse of "create a folder" is removing it *only while it's still empty*.

`organize_desktop` gets special treatment — one command that moves dozens of files, which made it the least reversible thing the assistant could do. It journals every move and puts all of them back in one go, cleaning up the folders it created if they're still empty.

**Undo costs nothing at runtime.** It appends a closure to a list; nothing in it runs unless you ask.

### A confirmation the model can't forge

The old gate read like this:

```python
if action in _DANGEROUS_ACTIONS:            # {"restart", "shutdown"}
    confirmed = str(params.get("confirmed", "")).lower()
```

`confirmed` is a **tool parameter, which means the model fills it in.** Nothing stopped it sending `confirmed=yes` on the first call and nothing checked that a human was ever involved. It was a convention, not a gate. And its coverage was two actions — so `toggle_wifi`, which cuts the assistant's own connection to the Live API and therefore *cannot be asked to undo itself*, went through with no gate at all.

The token is now issued by the interface. Shutdown, restart and WiFi put a banner on the HUD and **return immediately**; the action runs only if you press CONFIRM. Nothing blocks — JARVIS keeps talking while the banner is up — so this is **cheaper than the old gate**, which burned two tool round trips on every power command.

> The split between the two mechanisms is about reversibility, not about how alarming a word sounds. Anything undoable is done at once; only the genuinely irreversible asks. An assistant that checks with you before turning the volume down is one you stop talking to.

### It finally asks which microphone

Both audio streams opened with no device argument at all, so they always took whatever the OS called "default" — and on Windows that *moves on its own* the moment you plug a headset in. "JARVIS can't hear me" almost always meant "JARVIS is listening to the webcam".

→ **AUDIO DEVICES** lets you pick the microphone and the speakers by name. Two things matter more than the dropdown:

**The list is short.** `query_devices()` returns one entry per *device × host API*, not per device — measured on an ordinary Windows machine, **41 entries for what the sound settings show as 4 microphones and 4 speakers.** The same microphone appears four times, under MME, DirectSound, WASAPI and WDM-KS, with nothing to say which is which. That is not a choice, it's a quiz. The picker takes one host API per direction, drops the "Sound Mapper" and "Primary Sound Driver" pseudo-devices that just mean "default", and deduplicates. **41 → 8.**

**Every entry has been measured, not assumed.** The obvious approach is to pick the host API with the nicest names — WASAPI on Windows, which in shared mode **doesn't resample**, so with 16 kHz in and 24 kHz out against 48 kHz hardware every open failed. Adding a rate check and moving to DirectSound passes that test on both sides, and PortAudio's DirectSound **output is a silent sink**: the stream opens, every write returns success in ~0 ms, and not one sample reaches the speakers.

| | write(2.0 s) took | |
|---|---|---|
| MME | **2.02 s** | consumed in real time |
| DirectSound | **0.00 s** | swallowed instantly |

No capability flag reports that. So the app measures it — once per host API per direction, on a background thread at startup, using silence. Two consequences worth stating plainly:

* **Each direction picks its own host API.** On Windows this lands on DirectSound for the microphone and MME for the speakers — a split no amount of reasoning would have produced.
* **The probe runs in the mode the app actually ships.** DirectSound input passes a callback stream and fails a blocking read; probing the wrong mode rejected a microphone that works perfectly.

Your choice is stored **by name, not by index** — indices shift whenever something is plugged in. If the saved device is gone, it falls back to the system default and says so in the log rather than failing to start.

### It stops forgetting the conversation when the connection drops

`session_resumption` was switched on in the config and the handle the server sent back was **never read** — so every reconnect started an empty session. A dropped packet, or simply changing the voice, wiped the conversation. "Unlimited sessions" leaked through exactly this hole.

The handle is captured and replayed now. A network blip, or switching your microphone, keeps the conversation intact.

It is held in memory only, deliberately: writing it to disk would make a fresh launch continue yesterday's chat, which sounds appealing but breaks the session-summary flow — a conversation that never ends never produces a summary, and the "yesterday we talked about…" line in the morning briefing silently disappears. Changing the **voice** also starts clean on purpose, since resuming restores the server's session state and would likely bring the old voice back with it.

### Fixes that came with it

* **The assistant could die on a log line.** Status lines carry emoji and arrows (`file_controller → Moved: a.txt → Documents/`). On a non-UTF-8 console — cp1254 on a Turkish Windows, cp1251 on a Russian one, cp932 on a Japanese one — printing one raises `UnicodeEncodeError`, and because that print sits *after* the tool's own `try/except`, it escaped into the receive loop and took the session down.
* **Every computer command paid for two model round trips.** `computer_settings` made an *entire second Gemini call, inside the tool*, purely to translate the request into one of its own action names — because the declaration only said "The action to perform", so the model rarely filled it in. When that second call failed, the fallback was `description.lower().replace(" ", "_")`, which turns the Turkish for "turn it down" into `sesi_kis` and straight into "Unknown action". The declaration now names all 56 actions and the rest is spelling tolerance handled locally by `difflib` in microseconds. When nothing matches it suggests real action names instead of dead-ending.
* An unresolvable saved audio device, or one the driver refuses to open, falls back to the system default and says so — on both the microphone and the speakers.
* A rejected session-resumption handle is dropped after one attempt, so an expired handle can never be replayed on every retry and prevent the reconnect it exists to protect.



---

## Voice Lock — it only answers to you

"Noise cancellation" removes hiss and fans. It does nothing about the TV, a
phone call in the next room, or a housemate answering a question that was
meant for you — those are voices, and a denoiser keeps voices. What works is a
**voice print**: you talk for fifteen seconds once, and from then on the
microphone is a gate that only lets your voice through. Everyone else becomes
silence before the audio ever leaves the machine.

```bash
python tools/voice_enroll.py            # beep, talk for ~15 s, beep — done
python tools/voice_enroll.py --test     # watch it decide, live: PASSING / blocked
```

…or just say **"learn my voice"** in a session. "Only listen to me" and
"listen to everyone" switch the lock; "who are you locked to" reports it.

How it works: Silero VAD finds speech; WeSpeaker's CAM++ model turns each
stretch of it into a speaker embedding and compares it with your print. The
first verdict needs ~0.8 s of speech, so the gate *holds* the start of every
utterance and releases it whole once it knows it's you — your first sentence
arrives a beat late and otherwise untouched, and a stranger's never arrives.
It keeps re-checking every third of a second, so you can cut in over someone
and they can't ride in behind you. Everything runs on the CPU in a few
milliseconds; nothing is uploaded. With no print enrolled it passes everything
through, so a missing model can never cost you the microphone.

The print lives in `config/voice_print.npz` (gitignored). `voice_lock_enabled`
in `config/api_keys.json` turns the gate off entirely.

---

## From Your Phone, and The Guardian

**Phone.** Press *Remote Control* on the orb, scan the QR code, and the phone
page is the whole assistant: type or speak (the phone mic streams straight
into the live session), every tool works exactly as it does at the desk, and
with **Listen** on, JARVIS's voice plays on the phone rather than the Mac.
The page also carries a **lock / unlock** button and shows guardian alerts
as they happen. On the home network the QR is enough; away from home install
[Tailscale](https://tailscale.com) on the Mac and the phone — when it is
present the log prints the away-from-home link next to the QR, no port
forwarding, and the tailnet's own login sits in front of the dashboard's.

**Guardian.** Every start-up begins with a mandatory face scan. If the owner
is seen within the scan window nothing happens. If not — a stranger, or
nobody — the Mac locks, the local microphone is ignored, every tool but the
guardian refuses, and the owner is asked on their phone: an iMessage saying
who the camera saw (with the photo), plus an alert on the dashboard page.
**ALLOW** from the owner's number, or *Unlock* on the phone page, wakes the
display and logs in; **DENY** or no answer keeps it locked. The same unlock
is what "unlock my Mac and open the report" does from the sofa: the phone
login is the authentication, the guardian types the password.

Setup, once:

```bash
# the account password goes in the Keychain, never in a config file
security add-generic-password -s MarkLII -a "$USER" -w
```

…then `owner_name`, `owner_phone` (your own iPhone number, for the ALLOW /
DENY text) and optionally `owner_faces` in `config/api_keys.json`, and enrol
your face once ("remember my face"). `guardian_enabled: false` switches the
whole thing off; `guardian_scan_seconds` sets how long it waits for you. The
unlock needs Accessibility permission for the app, and a camera that never
delivers a frame is logged and *not* treated as an intruder. A Mac that is
fully asleep cannot hear its phone — set *Prevent automatic sleeping when the
display is off* and *Wake for network access* in Energy settings and let the
guardian lock the screen instead; the session keeps running behind it.

---

## Screen Agent — look, understand, take over
### Orders from anywhere

Text or talk to JARVIS through your own Telegram bot, or say "Hey Siri, Jarvis": he does it on the Mac, even with the lid shut, and reports back. Free, off until you switch it on (hub, Phone page), and anything that sends, deletes or submits waits for your Approve button. Set-up, how to test each part and how to turn it all off: [docs/operations/PHONE_ORDERS.md](docs/operations/PHONE_ORDERS.md).

## 🖥️ Screen Agent — look, understand, take over

"Look at my screen" shows JARVIS the screen and it talks about what it sees.
The screen agent is everything after that sentence:

| Say | It does |
|---|---|
| "solve the problem on my screen" | works the maths / quiz / failing test / error shown and reads back the answer — "and type it in" puts it at the cursor |
| "copy the text on the screen" | transcribes everything legible (or a region) onto your clipboard |
| "what is this product / object?" | names it, gives the useful facts, and offers a web search to go deeper |
| "take over", "do it for me", "click the blue Continue button", "fill this form in", "copy the address and paste it into Maps" | a look → decide → act loop: screenshot, next action, execute, screenshot again, until the goal is visibly met |

The takeover clicks, double-clicks, right-clicks, types, pastes, uses
shortcuts, scrolls and drags. It is deliberately cautious: it comes back and
asks before anything that sends, buys, pays, deletes, signs or posts (and only
carries on after you say yes), it asks when it needs something only you know,
it stops the moment you say "stop" or push a palm at the camera, and flicking
the mouse into a screen corner aborts it. It runs ten steps at a time and
then reports back; "continue" picks the goal up again.

Positions are the part that usually breaks a screen agent, so they are done one
way everywhere: the model is shown a downscaled screenshot and answers on a
0–1000 grid of *that image*, which is mapped onto the logical screen the mouse
lives in. Retina scaling and capture size cancel out — which also fixed the
old element finder, which was clicking at twice the distance from the corner
on Retina displays. Perception calls run with thinking off (≈3–5 s a step);
only "solve" takes the slow, careful path.

---

## Improvising Mode — it writes, you approve

"Send a message to Sarah asking if we can go out for dinner." "Write an email
to my advisor asking to switch my courses from physics to business." "Reply to
Dad and tell him I'll be late." None of those are dictation — you gave the
gist, not the words — so JARVIS composes the message itself, in your voice,
using what it knows about the person and (for a reply) the last thing they
sent you. Because it is writing in your name, this is the one mode that always
asks: it reads the draft back to you word for word and waits for a yes.
"Change it to…" gets a new draft; "no" drops it; "yes, send it" is the only
thing that delivers, by iMessage, Mail, WhatsApp or Telegram.

Dictated messages ("text Mum: running late") are not gated — you already said
the words — and go straight through as before. The gate lives in
`actions/improvise.py`, not in the prompt: the send call refuses if nothing
was proposed, sends a draft exactly once, and drops one that has sat
unconfirmed for more than five minutes.

---

## Teaching the Gestures

Bare-hand control reads 21 landmarks per hand and decides what you meant. The
fitted thresholds that do that are sharp when your hand is square to the
camera and blunt everywhere else, which is where the two classic annoyances
come from: a fist seen side-on slipping under the pinch ceiling, and a hand
resting on your chin drifting through half a signature and waking the
assistant.

Three layers sit on top of the geometry now. Each can only withdraw or correct
a reading, never invent one, so nothing below has to be set up for gestures to
keep working.

**1. A canned prior — free, no setup.** MediaPipe's gesture recogniser, trained
by Google on a very large hand corpus, runs alongside the tracker and returns
the same landmarks plus a label. When it is confident a hand is a closed fist,
an open palm or a peace sign, that outranks the pinch ceiling. This alone
fixes most fist-read-as-pinch misfires, and it downloads itself on first run.

**2. Your own reference set — this is the real fix.** Record your hands making
each pose, and just as importantly *not* making them. The quick way is the
same as the voice lock — say **"learn my gestures"** in a session, or:

```bash
python tools/gesture_enroll.py               # spoken, hands-free, ~7 minutes
python tools/gesture_enroll.py --gestures pinch   # redo one
python tools/gesture_enroll.py --status
```

It goes down the list of five commands. For each one you hear the instruction,
a beep, then about fifteen seconds of recording while it talks you through the
angles ("turn your wrist", "closer", "other hand"), then a beep. Straight
after each command come **its own don't-fire movements** — the pinch is
followed by a hand on the chin, fingers through hair, a hand crossing the
screen, holding a pen; the fist by a loosely resting hand, knuckles under the
chin, gripping a mug; the open palm by talking with your hands; the two dials
by pointing, adjusting glasses, scrolling a trackpad. Those are recorded the
same way, fifteen seconds each, and they are *bound to the gesture they were
recorded against*: a hand on a chin learned in the pinch session vetoes the
pinch on that hand and nothing else. When the list is done it trains, and in
a running session the engine picks the new model up on the spot.

**It keeps learning.** Say *"learn my pinch again"* (or
`--gestures pinch`) and the new clips are **added** to what it already knows,
not swapped for it — a second take at a different hour, in different light,
with the laptop at a different angle is exactly the variety the classifier is
short of. So the archive only grows, and every take makes it better.

What does *not* grow is the cost of using it. The classifier scans its whole
reference set for every hand in every frame, on the camera thread — which
shares an interpreter with the audio callback, so letting it grow without
limit would eventually stutter the voice. Measured on an M5 Air: 27k reference
vectors cost 0.24 ms per hand, 218k cost 3.17 ms and scan 77 MB. Training
therefore keeps the newest 700 frames per pose and scales augmentation down as
real frames accumulate — 6 synthetic copies each when data is thin, 2 when it
is plentiful. The reference set stays near 45k vectors whether the archive
holds 4,000 frames or 120,000, and the quality *rises* as it grows, because a
real frame beats a jittered one. If a take was genuinely bad,
`--replace` throws that pose's frames away instead.

For a keyboard-driven session with a preview window and the full sheet,
including the global idle poses, there is the trainer:

```bash
python tools/gesture_trainer.py capture      # guided session, ~20 minutes
python tools/gesture_trainer.py train        # fit the model
python tools/gesture_trainer.py live         # watch it decide, in real time
```

`capture` walks you through the poses, one at a time, printing the prompt
and the variations on screen while it records: hold the pose, turn your wrist
through its range, tilt toward and away from the camera, near and far, both
hands. Five of the poses are the commands. **Ten of them are the poses that
must do nothing** — hand on your chin, hand at your side, scratching your
head, typing, holding a mug, talking with your hands, half out of frame,
mid-transition between commands. That half of the sheet is what teaches the
system to sit still, and a model trained without it will keep reaching for the
nearest command, because reaching for the nearest command is all a classifier
can do when "nothing" is not in its vocabulary. The trainer refuses to fit a
model with more command frames than idle frames unless you force it.

Every recorded frame keeps its raw landmarks, and one frame in six is saved as
a JPEG under `config/gestures/reference/<pose>/`, so the reference set is
yours to look through, prune and re-shoot. Already have images or video of
hands? Sort them into folders named after the poses and feed them straight in:

```bash
python tools/gesture_trainer.py ingest ~/hand-photos     # folder name = label
python tools/gesture_trainer.py ingest clip.mov --label none_talking
```

Each captured frame is stretched into seven during training — turned in the
plane, turned about the vertical axis using MediaPipe's depth, moved nearer and
further, and jittered the way the tracker jitters — so a couple of hundred real
frames per pose is enough. Poses are matched in a canonical space that is
wrist-centred, palm-scaled and mirrored to a single hand, so left and right,
near and far, and large and small hands all land in the same place. Anything
that lands far from every recorded pose is reported as unrecognised rather than
forced into the nearest command, and a pose has to win three frames out of five
before it is believed.

`train` prints a per-pose breakdown and names the pairs it still confuses; go
record more of both sides of any pair marked weak, and train again.

**3. A face zone.** A hand sitting inside the detected face box is held back —
that is the chin-rest case — unless the pose model positively recognises a
command there.

Each layer can be switched off in `config/api_keys.json`:
`gesture_canned_prior`, `gesture_pose_model`, `gesture_face_guard`, and
`gesture_pose_confidence` (how sure the model must be before it is believed).

---

## Mark Roadmap

| Mark | Focus |
|---|---|
| **XLVIII** | Instant interrupt · parallel news · two-phase briefing · exponential backoff · vision cooldown |
| **XLIX** | Auto-start · clipboard intelligence · assistant customization |
| **L** | Session memory · background monitoring · proactive 2.0 · instant vision · parallel news search |
| **LI** | Plugin system · affective dialog · proactive audio · unlimited sessions |
| **LII** | Voice picker · live theming · reactive HUD |
| **LIII+** | Plugin files: email · quiz mode · calendar · and more |

---

## The Windows Edition

The same Jarvis with a native Windows layer underneath (`core/win/`): no AppleScript stand-ins, no PowerShell in the hot path.

**Install the app.** Download `Jarvis-Setup` from the newest green [Windows app](../../actions/workflows/app.yml) run, unzip it and run `Jarvis-Setup.exe`. It needs no administrator and no Python, adds Jarvis to the Start menu, and can be removed in Settings. Running a newer one updates in place and keeps your settings. It is not signed, so Windows may show a SmartScreen notice.

**Or run from the source.** Windows 10 or 11. Double-click `install.bat`, then start Jarvis from the desktop shortcut or `start.bat`. It uses Python 3.12 in its own `venv` and offers to install it if missing. Paste your Gemini API key when asked.

**Face ID.** Say *"set up Face ID"*. From then on every launch checks your face, and until that passes nothing listens and no tool runs.

| `face_unlock` | What happens |
|---|---|
| `auto` (default) | Windows Hello when a face is enrolled there, otherwise the webcam |
| `hello` | Windows Hello only. With an infrared camera it reads depth, so a photo fails. Windows also accepts your PIN or fingerprint in the same prompt, and no program can turn that off |
| `camera` | Any webcam. Before unlocking it asks for a head turn in a random direction, which a photo cannot do. A video made for the purpose might still pass, so use Hello where it matters |
| `off` | No face check |

If it isn't you, the screen is covered and your phone is asked. To connect the phone, make a bot with @BotFather, put its token in `telegram_bot_token`, and say *"connect my Telegram"*. DENY sends the PC to the real Windows lock screen, which only a sign-in at the PC can open. Set `guardian_lock` to `windows` to use that screen from the start.

**What is different from the Mac.**

| On a Mac | On Windows |
|---|---|
| Apple Notes | Markdown files in `Documents\Jarvis Notes` (`notes_folder` moves them) |
| Reminders | Jarvis's own list, with pop-ups from the Task Scheduler |
| Calendar, Mail | Classic Outlook if installed; otherwise `calendar_ics_urls` and `mail_address` + `mail_password` (an app password) |
| iMessage | Your paired phone gets the text as a card and you tap send. Windows cannot read iMessages |
| Calls | Phone Link, after you pair your phone with it |
| Ctrl/Cmd shortcuts | The same ones on Ctrl. Settings shows the keys |

**Speed.** The screen agent reads the picture and the program's own controls at the same time, clicks controls by number, starts each action while the rest of the plan is still arriving, and does several steps per look. A request that names its target ("click Save", "press Ctrl+S", "scroll down") runs without the model. Jarvis keeps its own windows out of the way while it works, and parts of the screen that move by themselves do not hold it up. *"Watch my screen"* keeps a live view going, sending a frame only when something changed. Measure your own machine:

```bash
python tools/bench_screen.py
python tools/bench_screen.py "open Notepad and type hello"
```

`live_thinking_level` (`MINIMAL`, `LOW`, `MEDIUM`, `HIGH`) trades reply speed for deeper thought.

---

## Quick Start

On Windows, use `install.bat` and `start.bat` (see above). Anywhere:

```bash
git clone https://github.com/FatihMakes/Mark-LII.git
cd Mark-LII
pip install -r requirements.txt
python main.py
```

> **Installation Note:** Some OS-specific dependencies are not bundled in `requirements.txt` to keep the repo lightweight. If you hit a `ModuleNotFoundError`, install the missing package with `pip install <module_name>`.

---

## Requirements

| Requirement | Details |
| --- | --- |
| **OS** | Windows 10/11, macOS, or Linux |
| **Python** | 3.11 or 3.12 |
| **Microphone** | Required for voice interaction |
| **Speakers** | Required for voice replies |
| **API Key** | Free Gemini API key (`config/api_keys.json`) |

---

## Project Structure

```
Mark LII/
├── main.py                   # Core loop — Gemini Live session, audio I/O, live audio levels, tool dispatch
├── ui.py                     # PyQt6 HUD — reactive waveform, boot animation, log panel, plugin manager, camera feed
├── setup.py                  # First-run configuration wizard
├── install.bat · start.bat   # Windows: set up once, then start
├── core/win/                 # Windows layer: input, windows, controls, Hello, lock, notes, Outlook
├── plugins/
│   └── _template.py          # Copy this to write a new plugin — one file, drop in, done
├── actions/
│   ├── web_search.py         # Gemini + DDG parallel search (news, research, price, compare)
│   ├── screen_processor.py   # Screen capture & webcam vision via Gemini Live
│   ├── background_monitor.py # User-configured topic watching — daily DDG check, no crypto
│   ├── proactive.py          # Proactive 2.0 — time/context/rotation-aware check-ins
│   ├── reminder.py           # OS-native scheduled notifications
│   ├── system_monitor.py     # CPU / RAM / GPU / temperature telemetry
│   ├── computer_settings.py  # Volume, brightness, WiFi, power
│   ├── computer_control.py   # Keyboard shortcuts, mouse, window management
│   ├── open_app.py           # Application launcher
│   ├── browser_control.py    # Web browser control
│   ├── file_controller.py    # File system operations
│   ├── file_processor.py     # Document reading and summarization
│   ├── send_message.py       # Messaging integration
│   ├── weather_report.py     # Live weather data
│   ├── youtube_video.py      # YouTube playback control
│   ├── game_updater.py       # Game update management (Steam / Epic)
│   ├── code_helper.py        # Code review and generation
│   ├── dev_agent.py          # Developer task agent
│   └── desktop.py            # Desktop and taskbar control
├── memory/
│   ├── memory_manager.py     # Load/save long_term.json — sessions, monitors, identity
│   ├── config_manager.py     # api_keys.json access — key, OS, name, voice, colour, plugin toggles
│   └── long_term.json        # Persistent store: identity, preferences, projects, sessions, monitors
├── tools/
│   ├── gesture_enroll.py     # "Learn my gestures" from the terminal — spoken, hands-free
│   ├── gesture_trainer.py    # Record, ingest, train and verify your hand-pose reference set
│   └── voice_enroll.py       # Enrol your voice print; watch the voice lock decide
├── core/
│   ├── prompt.txt            # Assistant personality and tool-routing rules
│   ├── gestures.py           # Bare-hand control — tracking, pose gate, gesture detection
│   ├── gesture_poses.py      # The label sheet — five commands, their own don't-fire poses, global idle poses
│   ├── gesture_model.py      # Landmark pose classifier trained on your own reference frames
│   ├── guardian.py           # Start-up face scan, lock, ask the phone, unlock from the phone
│   ├── gesture_enroll.py     # The spoken enrolment session: gesture, then its distractors, then train
│   ├── voice_gate.py         # Voice lock — VAD + speaker verification on the microphone
│   ├── speech_output.py      # Jitter-buffered speaker path for the assistant's voice
│   ├── plugin_loader.py      # Plugin engine — discovery, validation, crash isolation
│   ├── undo.py               # One shared undo stack — actions register how to reverse themselves
│   ├── confirm.py            # Irreversible-action gate — the token is issued by the UI, not the model
│   └── audio_devices.py      # Microphone / speaker list — filtered, measured, resolved by name
└── config/
    ├── api_keys.json         # API key, OS setting, assistant name, user name, voice, UI colour, audio devices
    └── gestures/             # Your recorded poses: dataset.jsonl, model.npz, reference/<pose>/*.jpg (local only)
```

---

## License

Personal and non-commercial use only.
Licensed under **[Creative Commons BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)**.

---

## Connect with the Creator

Engineered by a developer building a real-world JARVIS-style assistant.
**Star the repository to support the journey to Mark 100.**

| Platform | Link |
| --- | --- |
| YouTube | [@FatihMakes](https://www.youtube.com/@FatihMakes) |
| Instagram | [@fatihmakes](https://www.instagram.com/fatihmakes) |
