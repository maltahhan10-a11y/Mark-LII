# Gestures

The Gestures page is where Jarvis's hand control is seen and extended. It does not replace any built-in gesture.

## What it shows

- The hand as the camera tracks it, the name of what it is read as, how sure the reading is, how straight each finger is, and how many pictures a second are read. Every number comes from the tracker.
- The same reading is drawn in a small strip under the floating orb.
- The user's own gestures with a switch each, and the built-in ones for reference.

## Adding one

Pick a sign or movement Jarvis already knows, or record your own (a few seconds). Then write the command the way you would say it. By voice: "when I give a thumbs up, play my music".

A gesture runs its command through the same path as typed text (`core/my_gestures.py`, `ui.py`), so the approval rules hold: anything that sends, buys, books or deletes asks first. Gestures do nothing while the screen is locked, or while the Holo Desk is using the hands.

## The hand mouse

Switched on by the card on the Gestures page or by "turn on the hand mouse". A ring round the pointer shows what the hand is about to do.

| Hand | Does |
| --- | --- |
| Open hand | Moves the pointer: slowly for precision, quickly for distance |
| Thumb and index | Click, double-click, and drag while held |
| Thumb and middle | Right click |
| Thumb and ring | Takes hold of the window under the pointer: carry it, or throw it to a side, up (full screen), down (away) or on to the next screen. A pinch of the other hand stretches it |
| Thumb and little | Middle click: opens a link in a new tab, closes a tab |
| Index and middle up, thumb in | Scrolls, and rolls on after a flick |

The knuckles steer, because they hardly move when the fingers pinch, and a click lands where the hand pointed 85 ms earlier. Moving the real mouse takes over at once. Nothing stays pressed when the hand is lost, the PC locks or gestures are switched off. While it is on, the steering hand no longer moves the orb or wakes Jarvis; the fist, the clap, the volume dial and the user's own signs still work.

Windows does not let a normal program click in a window that runs as administrator. Jarvis says so when that happens.

## The list of actions

A gesture can run one of the actions in `core/gesture_actions.py`, a chain of them, or any command in words. Some "follow the hand": the sign is held and a window, a tab, the volume, the zoom or a light on the screen goes with it. A gesture can be kept to one program, so the same sign can do something else elsewhere, and a simple action can repeat while the sign is held. Actions run directly, without a model. Shutting down, restarting, signing out, closing everything and emptying the bin ask first.

To add one, add a row to that file.

## Where it lives

| Part | File |
| --- | --- |
| The hand as a mouse | `core/hand_mouse.py` |
| Pointer, wheel and windows moved 120 times a second | `core/desk.py`, `core/win/hand_driver.py`, `core/win/arrange.py` |
| The actions, and those that follow the hand | `core/gesture_actions.py`, `core/gesture_live.py` |
| The ring and the lights on the screen | `core/hand_overlay.py` |

| Hand signs, read from 21 points | `core/hand_shapes.py`, `assets/gestures/shapes.npz` |
| Movements (swipes, circles, drawn signs) | `core/hand_moves.py` |
| The user's gestures, saved and matched | `core/my_gestures.py` |
| The page | `hub_gestures.py` |
| Training the signs again | `tools/train_hand_shapes.py` |

No picture is stored. A recording keeps only hand points, on this computer.

## Measured

On people the model never saw: 96.7% right, 3.1% "not sure", 0.2% wrong. On a different camera's data some signs are read less often (palm 63%, fist 68%, point 73%, OK 100%), and at most 4.4% are read as something else. Hold a sign for the time set on the page, and raise the strictness if one fires by accident.

The four pinches of the hand mouse were tried on 153 short films of people signing 6 to 9 in American Sign Language, which are the same four pinches: 152 pressed the right button, and 147 pressed nothing else. `tests/desk_run.py` measures the delay on a real Windows desktop.

## Data used for training

- Hand points from HaGRID (CC BY-SA 4.0 variant), through github.com/sokaryy/hand-gesture-classification-hagrid.
- Hand points from kinivi/hand-gesture-recognition-mediapipe (Apache-2.0).
- Hands are found by MediaPipe (Apache-2.0).

The idea of tying your own gestures to commands comes from the owner's own app, Gesture Maxer. None of its code is used.
