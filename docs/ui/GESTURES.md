# Gestures

The Gestures page is where Jarvis's hand control is seen and extended. It does not replace any built-in gesture.

## What it shows

- The hand as the camera tracks it, the name of what it is read as, how sure the reading is, how straight each finger is, and how many pictures a second are read. Every number comes from the tracker.
- The same reading is drawn in a small strip under the floating orb.
- The user's own gestures with a switch each, and the built-in ones for reference.

## Adding one

Pick a sign or movement Jarvis already knows, or record your own (a few seconds). Then write the command the way you would say it. By voice: "when I give a thumbs up, play my music".

A gesture runs its command through the same path as typed text (`core/my_gestures.py`, `ui.py`), so the approval rules hold: anything that sends, buys, books or deletes asks first. Gestures do nothing while the screen is locked, or while the Holo Desk is using the hands.

## Where it lives

| Part | File |
| --- | --- |
| Hand signs, read from 21 points | `core/hand_shapes.py`, `assets/gestures/shapes.npz` |
| Movements (swipes, circles, drawn signs) | `core/hand_moves.py` |
| The user's gestures, saved and matched | `core/my_gestures.py` |
| The page | `hub_gestures.py` |
| Training the signs again | `tools/train_hand_shapes.py` |

No picture is stored. A recording keeps only hand points, on this computer.

## Measured

On people the model never saw: 96.7% right, 3.1% "not sure", 0.2% wrong. On a different camera's data some signs are read less often (palm 63%, fist 68%, point 73%, OK 100%), and at most 4.4% are read as something else. Hold a sign for the time set on the page, and raise the strictness if one fires by accident.

## Data used for training

- Hand points from HaGRID (CC BY-SA 4.0 variant), through github.com/sokaryy/hand-gesture-classification-hagrid.
- Hand points from kinivi/hand-gesture-recognition-mediapipe (Apache-2.0).
- Hands are found by MediaPipe (Apache-2.0).

The idea of tying your own gestures to commands comes from the owner's own app, Gesture Maxer. None of its code is used.
