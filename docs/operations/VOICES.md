# Voices

Three voices: JARVIS, EDITH and ULTRON (`core/voices.py`). They are original voices in the manner of the characters. No recording of an actor or a film was used to make them.

## How a voice is made

| Where | What speaks |
| --- | --- |
| Online | Gemini Live, one stock voice each, directed by a written description |
| On the PC | Pocket TTS, following a short reference made for the character (`assets/voices/<id>-ref.pcm`) |
| On the PC before that is downloaded, and on a Mac | Kokoro, one stock speaker each |

Then, for every one of them, on the way to the speaker (`core/voice_style.py`):

1. Speed and pitch.
2. The top octave (`core/voice_detail.py`). Every engine above stops at 12 kHz. A small network adds what belongs between 12 and 24 kHz, and the speaker runs at 48 kHz. The speech below that is not altered. Set `"voice_detail": false` in `config/api_keys.json` to turn it off. A sound card that refuses 48 kHz gets 24 kHz.
3. The character: tone, and for ULTRON some metal.

Short replies ("On it.", "Done.") are recordings of the designed voices (`assets/voices/phrases`), so they start at once.

Pocket TTS sometimes loses its place and keeps talking. Each sentence has a longest sensible length; one that reaches it is thrown away and said again.

## Where the references come from

Qwen3-TTS VoiceDesign made each one from a written description (age, accent, pitch, manner). Several takes were made and one was chosen by measurement: pitch, words understood by the speech recogniser, a speech quality meter (DNSMOS), and for JARVIS an accent classifier, because many takes drifted from British to American.

## Licences

| Part | Licence |
| --- | --- |
| Qwen3-TTS (used once, to design the voices) | Apache-2.0 |
| Pocket TTS by Kyutai, ONNX export by KevinAHM | CC-BY-4.0 |
| LavaSR v2 by Yatharth Sharma (`detail.npz`, weights rounded to 8 bits) | Apache-2.0 |
| Kokoro | Apache-2.0 |
| sherpa-onnx | Apache-2.0 |

To make the samples in Settings again: `python -m tools.voice_samples FOLDER`, with the unpacked Pocket TTS.
