"""The pose vocabulary the hand classifier is trained on.

The geometric engine in `core.gestures` decides what a hand is doing from
fitted thresholds -- gap ratios, arch contrasts, palm aspect. Those thresholds
are sharp where the hand is frontal and well lit, and blunt everywhere else,
which is why a fist read side-on can land under the pinch ceiling and why a
hand parked on a chin can drift through half a signature.

The fix is not more thresholds. It is examples. This module is the label
sheet: every pose MARK LII is meant to act on, and -- just as important --
every pose it must learn to sit still through. A classifier trained only on
commands has no way to say "this is nothing"; it can only pick the nearest
command. The `none_*` classes below are what give it that vocabulary, and
they are the majority of the sheet on purpose.

Each entry carries the prompt the capture tool reads out, and the variations
the user is walked through while a class is being recorded. The variations
matter more than the count: two hundred frames of one still pose teach less
than sixty frames taken at four angles and two distances.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Pose:
    """One class in the label sheet."""

    label: str
    title: str
    prompt: str                       # what to do with your hand
    variations: tuple[str, ...] = ()  # walked through while recording
    # Which engine gestures this pose is allowed to drive. Empty means the
    # pose is a negative: seeing it suppresses every gesture on that hand.
    allows: tuple[str, ...] = ()
    # Poses this one is most often confused with. The capture tool records
    # these back to back so the boundary between them is densely sampled,
    # and the trainer reports their confusion pair explicitly.
    confused_with: tuple[str, ...] = ()
    samples: int = 160                # frames to collect by default
    # For a *scoped* negative: the engine gestures this pose vetoes. A hand on
    # the chin recorded during the pinch session says "this is not a pinch";
    # it says nothing about fists. Empty on a global negative, which vetoes
    # everything.
    blocks: tuple[str, ...] = ()
    # The command this pose was recorded against, if any.
    guards: str | None = None
    # Both hands may be in frame while this is recorded (talking, reaching).
    two_hands: bool = False

    @property
    def negative(self) -> bool:
        return not self.allows


# The turn-by-turn variation set almost every pose wants. Angle coverage is
# what kills the side-on misreads; distance coverage is what stops a pose
# from being learned at exactly one hand size.
_STD = (
    "hold it square to the camera",
    "rotate the wrist slowly left, then right",
    "tilt the hand toward the camera, then away",
    "bring it closer, then push it back to arm's length",
    "drift it around the frame -- corners too",
    "now the same thing with your other hand",
)

POSES: tuple[Pose, ...] = (
    # ── commands ────────────────────────────────────────────────────────────
    Pose(
        label="pinch",
        title="Pinch",
        prompt="Thumb and index pad touching, the other three fingers out.",
        variations=_STD,
        allows=("pinch", "tap", "drag", "resize"),
        confused_with=("fist", "none_holding", "dial_brightness"),
        samples=220,
    ),
    Pose(
        label="fist",
        title="Closed fist",
        prompt="A closed fist, thumb wrapped across the fingers.",
        variations=_STD + ("roll the knuckles toward the camera and away",),
        allows=("fist",),
        confused_with=("pinch", "thumbs_up", "none_relaxed"),
        samples=220,
    ),
    Pose(
        label="open_palm",
        title="Open palm",
        prompt="All five fingers spread, palm facing the camera.",
        variations=_STD,
        allows=("palm", "swipe", "thrust", "clap"),
        confused_with=("none_talking", "none_transition"),
        samples=200,
    ),
    Pose(
        label="dial_volume",
        title="Volume knob",
        prompt="Index and middle out together, thumb held out to the side.",
        variations=_STD + ("turn it like a knob through its whole range",),
        allows=("dial_volume",),
        confused_with=("dial_brightness", "point", "pinch"),
        samples=200,
    ),
    Pose(
        label="dial_brightness",
        title="Brightness slider",
        prompt="Index and middle out together, thumb tucked against the palm.",
        variations=_STD + ("slide it up and down while you hold it",),
        allows=("dial_brightness",),
        confused_with=("dial_volume", "point", "pinch"),
        samples=200,
    ),
    # Neither of these drives anything. They are here because they are the
    # two poses a hand most often passes through on the way to a command,
    # and an unlabelled confusable is worse than no example at all.
    Pose(
        label="point",
        title="Pointing",
        prompt="Index finger only, everything else folded.",
        variations=_STD,
        confused_with=("dial_volume", "dial_brightness"),
        samples=140,
    ),
    Pose(
        label="thumbs_up",
        title="Thumbs up",
        prompt="Thumbs up -- fingers folded, thumb straight out.",
        variations=_STD,
        confused_with=("fist",),
        samples=140,
    ),

    # ── the quiet majority: poses that must do nothing ──────────────────────
    Pose(
        label="none_relaxed",
        title="Relaxed hand",
        prompt="Let the hand hang the way it does when you're not thinking "
               "about it -- fingers loosely curled, no shape at all.",
        variations=(
            "at your side, just in frame",
            "resting on the desk in front of you",
            "hanging over the back of the chair",
            "the same with the other hand",
        ),
        confused_with=("fist", "pinch"),
        samples=240,
    ),
    Pose(
        label="none_chin",
        title="Hand on chin",
        prompt="Chin in your hand, the way you sit when you're thinking.",
        variations=(
            "knuckles under the chin",
            "fingers curled against the cheek",
            "index along the jaw, thumb under it",
            "the same with the other hand",
        ),
        confused_with=("fist", "pinch"),
        samples=240,
    ),
    Pose(
        label="none_face_touch",
        title="Touching your face",
        prompt="Scratch your head, push your hair back, adjust your glasses, "
               "rub an eye. Keep going for the whole clip.",
        variations=(
            "hair and forehead",
            "glasses, nose, ear",
            "back of the neck",
            "the same with the other hand",
        ),
        confused_with=("pinch", "fist", "open_palm"),
        samples=240,
    ),
    Pose(
        label="none_talking",
        title="Talking with your hands",
        prompt="Talk out loud and gesture the way you normally would. Don't "
               "perform any of the commands -- just talk.",
        variations=(
            "open-handed, both hands",
            "counting things off on your fingers",
            "one hand, small gestures near the chest",
            "big gestures, hands crossing the frame",
        ),
        confused_with=("open_palm", "point"),
        samples=280,
        two_hands=True,
    ),
    Pose(
        label="none_typing",
        title="Typing and mousing",
        prompt="Type on the keyboard and use the mouse or trackpad normally.",
        variations=(
            "typing",
            "on the mouse / trackpad",
            "reaching for something on the desk",
        ),
        confused_with=("pinch", "none_relaxed"),
        samples=220,
    ),
    Pose(
        label="none_holding",
        title="Holding something",
        prompt="Hold a phone, a mug, a pen, a cable -- whatever's to hand. "
               "Swap objects as you go.",
        variations=(
            "phone, both orientations",
            "mug or glass",
            "pen or pencil, and write with it",
            "the same with the other hand",
        ),
        confused_with=("pinch", "fist"),
        samples=240,
    ),
    Pose(
        label="none_edge",
        title="Edge of frame",
        prompt="Let the hand sit half in frame, side-on, or right at the "
               "border where the tracker only half sees it.",
        variations=(
            "cut off at the left edge, then the right",
            "edge-on to the camera, palm facing sideways",
            "at the very top and bottom of the frame",
            "far back, small in frame",
        ),
        confused_with=("pinch", "fist", "dial_volume"),
        samples=220,
    ),
    Pose(
        label="none_transition",
        title="In between",
        prompt="Move continuously between the commands without holding any of "
               "them -- open to fist to pinch to open, over and over.",
        variations=(
            "slowly",
            "quickly",
            "reaching in and out of frame",
        ),
        confused_with=("pinch", "fist", "open_palm"),
        samples=280,
        two_hands=True,
    ),
)


BY_LABEL: dict[str, Pose] = {p.label: p for p in POSES}   # rebuilt below


# ── per-command distractors ─────────────────────────────────────────────────
#
# The global `none_*` classes above say "a hand doing this drives nothing".
# That is true but blunt: what actually trips a pinch is a thumb and index
# meeting on a chin or in your hair, and what trips a fist is a hand resting
# loosely curled -- and neither of those looks anything like a volume knob.
# So every command carries its own short list of the ordinary movements that
# most resemble *it*, recorded right after it so the boundary between them is
# densely sampled, and each one vetoes only the command it guards.
#
# Labels are `not_<command>_<what>`. The `blocks` are inherited from the
# command's `allows`, so a `not_pinch_*` read withdraws pinch, tap, drag and
# resize on that hand and leaves the rest of the geometry alone.

def _distractor(command: str, what: str, title: str, prompt: str,
                variations: tuple[str, ...] = (), samples: int = 200,
                two_hands: bool = False) -> Pose:
    cmd = BY_LABEL[command]
    return Pose(
        label=f"not_{command}_{what}",
        title=title,
        prompt=prompt,
        variations=variations,
        confused_with=(command,),
        samples=samples,
        blocks=cmd.allows,
        guards=command,
        two_hands=two_hands,
    )


_OTHER_HAND = "the same with the other hand"

DISTRACTORS: dict[str, tuple[Pose, ...]] = {
    "pinch": (
        _distractor(
            "pinch", "chin", "Hand on chin",
            "Rest your chin on your hand, thumb and index against the jaw -- "
            "the way you sit when you're thinking.",
            ("knuckles under the chin", "thumb and index pinching the chin",
             "fingers against the cheek", _OTHER_HAND),
        ),
        _distractor(
            "pinch", "hair", "Running through hair",
            "Run your fingers through your hair, push it back, scratch your "
            "head. Keep going the whole time.",
            ("forehead and hairline", "over the top", "back of the head",
             _OTHER_HAND),
        ),
        _distractor(
            "pinch", "pass", "Hand crossing the screen",
            "Move your hand across the frame the way you do reaching for "
            "things -- relaxed, fingers loosely together, no shape held.",
            ("left to right and back", "reaching toward the camera and away",
             "up to your face and back down", "both hands crossing"),
            two_hands=True,
        ),
        _distractor(
            "pinch", "holding", "Holding something",
            "Hold a pen, your phone, a cable -- thumb and finger closed on an "
            "object. Swap objects as you go.",
            ("pen, and write with it", "phone", "a cable or a cup handle",
             _OTHER_HAND),
        ),
    ),
    "fist": (
        _distractor(
            "fist", "rest", "Relaxed hand",
            "Let the hand hang the way it does when you're not thinking about "
            "it -- fingers loosely curled, no shape at all.",
            ("at your side, just in frame", "resting on the desk",
             "hanging over the back of the chair", _OTHER_HAND),
        ),
        _distractor(
            "fist", "chin", "Knuckles under chin",
            "Prop your chin on the back of your fingers, hand curled under "
            "it -- the classic thinking pose.",
            ("knuckles under the chin", "curled fingers against the cheek",
             "fist against the temple", _OTHER_HAND),
        ),
        _distractor(
            "fist", "grip", "Gripping something",
            "Hold a mug, a bottle, the mouse, the arm of the chair -- a "
            "closed hand with something in it.",
            ("mug or glass, and drink from it", "the mouse", "a bottle",
             _OTHER_HAND),
        ),
    ),
    "open_palm": (
        _distractor(
            "open_palm", "talking", "Talking with your hands",
            "Talk out loud and gesture the way you normally would. Don't "
            "hold a palm up at the camera -- just talk.",
            ("open-handed, both hands", "small gestures near the chest",
             "big gestures, hands crossing the frame"),
            samples=240, two_hands=True,
        ),
        _distractor(
            "open_palm", "face", "Open hand on face",
            "Rub your face with an open hand, push your hair back with your "
            "palm, rest your cheek in it.",
            ("palm over the face", "pushing hair back", "cheek in palm",
             _OTHER_HAND),
        ),
        _distractor(
            "open_palm", "pass", "Hand crossing the screen",
            "Wave your hand across the frame loosely as you reach, stretch, "
            "or move something on the desk. No held palm.",
            ("left to right and back", "stretching arms up and out",
             "reaching for the keyboard and away", "both hands"),
            two_hands=True,
        ),
    ),
    "dial_volume": (
        _distractor(
            "dial_volume", "point", "Pointing and counting",
            "Point at things on the screen, count off on your fingers, "
            "make a peace sign while talking -- fingers out, nothing held.",
            ("pointing at the screen", "counting one-two-three",
             "peace sign while talking", _OTHER_HAND),
        ),
        _distractor(
            "dial_volume", "glasses", "Adjusting glasses",
            "Push your glasses up, rub your temple with two fingers, "
            "scratch your eyebrow.",
            ("bridge of the nose", "temple", "eyebrow and forehead",
             _OTHER_HAND),
        ),
        _distractor(
            "dial_volume", "pass", "Two fingers crossing the screen",
            "Move a loosely open hand across the frame as if reaching, "
            "fingers slightly apart, thumb out.",
            ("left to right", "reaching toward the camera and back",
             "up to your face and down", _OTHER_HAND),
        ),
    ),
    "dial_brightness": (
        _distractor(
            "dial_brightness", "scroll", "Scrolling and typing",
            "Two fingers on the trackpad scrolling, then type a little, "
            "then back to the trackpad.",
            ("scrolling on the trackpad", "typing", "reaching for the mouse"),
        ),
        _distractor(
            "dial_brightness", "face", "Two fingers on the face",
            "Two fingers on your cheek, along your jaw, on your temple -- "
            "thumb tucked, the way a hand rests on a face.",
            ("cheek", "jaw", "temple", _OTHER_HAND),
        ),
        _distractor(
            "dial_brightness", "pass", "Hand crossing the screen",
            "Move a relaxed hand up and down through the frame, fingers "
            "together, as you reach for things.",
            ("up and down", "left to right", "toward the camera and away",
             _OTHER_HAND),
        ),
    ),
}

# Fold the distractors into the sheet so every tool sees one label space.
POSES = POSES + tuple(p for group in DISTRACTORS.values() for p in group)

BY_LABEL: dict[str, Pose] = {p.label: p for p in POSES}
LABELS: tuple[str, ...] = tuple(p.label for p in POSES)

# The commands, in the order an enrolment walks them.
COMMAND_LABELS: tuple[str, ...] = tuple(p.label for p in POSES if p.allows)

# Scoped negatives: label -> the gestures it withdraws on that hand.
BLOCKS: dict[str, frozenset[str]] = {
    p.label: frozenset(p.blocks) for p in POSES if p.blocks
}


def distractors_for(command: str) -> tuple[Pose, ...]:
    """The don't-fire poses recorded alongside `command`."""
    return DISTRACTORS.get(command, ())

# Every label that must never drive anything. A vote for one of these is the
# classifier saying "sit still", which is a positive answer, not a failure.
NEGATIVE_LABELS: frozenset[str] = frozenset(
    p.label for p in POSES if not p.allows
)

# Reverse map: engine gesture -> the pose labels allowed to produce it.
ALLOWED_BY_GESTURE: dict[str, frozenset[str]] = {}
for _p in POSES:
    for _g in _p.allows:
        ALLOWED_BY_GESTURE.setdefault(_g, set()).add(_p.label)  # type: ignore[arg-type]
ALLOWED_BY_GESTURE = {k: frozenset(v) for k, v in ALLOWED_BY_GESTURE.items()}


def allows(label: str | None, gesture: str) -> bool:
    """May a hand classified `label` drive `gesture`?

    An unknown or missing label is permissive: the classifier is an optional
    layer over the geometric engine, and a pose sheet that has never been
    trained must not silently disable gesture control.
    """
    if not label:
        return True
    pose = BY_LABEL.get(label)
    if pose is None:
        return True
    if pose.blocks:                      # scoped: bars only what it guards
        return gesture not in pose.blocks
    return gesture in pose.allows


def total_samples() -> int:
    return sum(p.samples for p in POSES)
