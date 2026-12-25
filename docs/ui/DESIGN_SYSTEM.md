# The hub's look

The hub is an instrument, and each voice has its own. Changing the voice (Settings, or "change your voice to Ultron") changes the whole hub with it.

| | JARVIS | EDITH | Ultron |
| --- | --- | --- | --- |
| Material | blue steel, pale ice, brass | optical glass, pearl, apricot | gunmetal, a banked ember |
| Cards | a hairline frame with one bright run | corner brackets | armour plate with two corners cut |
| Round the reactor | a chronograph | a sight | six plates that part when he speaks |

## Rules

- **Everything is a reading.** The rings show the voice, processor, memory and seconds; the four figures beside them say it in numbers. Do not add marks that measure nothing.
- **No neon.** Accents are tints of the metal, kept under 62% saturation (`tests/test_hub_look.py`). Nothing in the hub glows except the reactor.
- **One movement at a time.** A page opens with a line running along its frames (460 ms). The marker on the menu slides. Nothing else moves unless something happened.
- **Still when idle.** The rings stop when Jarvis sleeps, when the window is not in use, and when Windows is set to show no animations.
- **Type.** Saira SemiCondensed for headings and readings, Inter for what is read, JetBrains Mono for logs. Sentence case.

## Where things are

| File | What it decides |
| --- | --- |
| `theme.py` | `LIVERIES`: the colours of each voice. A colour picked in Settings replaces the accent only |
| `hub_frame.py` | `plate()`: every card. Use it instead of `drawRoundedRect` |
| `hub_instrument.py` | the instrument, and the voice line in the header |
| `hub_motion.py` | how pages change |

See it without a screen: `python tools/ui_shots.py --out DIR --offscreen --voice ultron --level .7`

The floating orb is not part of this and keeps its own look.
