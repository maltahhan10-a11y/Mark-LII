"""Is this sentence meant for JARVIS, and is it a request at all?

Asked for a skill, a small model finds one for almost anything that mentions a
thing: "my screen is so dusty" becomes "look at the screen". Asking it first
whether the sentence is a request made it refuse real commands (tried: 64 of 67
fell to 47). How a sentence is built tells the two apart better, for nothing.
"""
from __future__ import annotations

import re
import time

NAME = re.compile(r"\b(?:j|ch|dj|g)[aeou]r+[vw][aeiou]s*\b", re.I)        # jarvis, jervis, garvis, jarvas
_HIS = re.compile(r"(?:(?<=[a-z] )(?=j[ae]rvis(?:'s)? (?:voice|settings)\b)|(?<=voice to )|(?<=voice back to )|(?<=talk like )|(?<=sound like ))(j[ae]rvis)\b", re.I)
FOLLOW_UP_S = 8.0                                                        # after a command or an answer

# Openings of a statement...
_STATES = re.compile(r"^(?:(?:oh|well|so|yeah|hmm+|ugh|man|honestly|and|but|because|like|wow|no|yes|okay|ok)\W+)*"
                     r"(?:i|i'm|i've|i'd|i'll|im|my|that|that's|this|this is|the|it|it's|he|she|they|we|we're|you|you're|he's|she's|they're|"
                     r"there|there's|everyone|someone|nobody|people|(?!(?:what|who|where|when|how|why|let)'s)\w+'s)\b", re.I)
# ...and what makes one a request all the same.
_WANTS = re.compile(r"\b(?:i (?:want|need|would like|wanna|have to see)|i'd like|i'm (?:stepping|going|leaving|heading)|"
                    r"can you|could you|would you|will you|please|remind me|let me|show me|tell me|help me|"
                    r"for me|too (?:loud|quiet|bright|dark)|can't (?:hear|see)|don't forget|jarvis)\b|\?\s*$", re.I)
_MUSING = re.compile(r"\b(?:don't you think|who am i kidding|should i|do you think i|honestly|is that (?:better|ok|normal))\b", re.I)
_NOT_OURS = re.compile(r"\b(?:un)?lock\b.*\b(?:car|front door|door|house|garage|bike)\b", re.I)
_THANKS = re.compile(r"^\W*(?:thanks?(?: you)?|thank you|cheers|nice one|good job|well done|cool|great|awesome|never ?mind|شكرا)\b[^?]{0,24}$", re.I)
_DOES = re.compile(r"^what does (?:the|this|that|your) .* (?:feature|thing|button|setting)? ?(?:actually )?do\b", re.I)


def strip_name(text: str) -> str:
    """Without "hey Jarvis," at either end, or "please" and the like around it."""
    s = str(text or "")
    s = _HIS.sub("\u0002", s)                        # "use the Jarvis voice" is about him, not to him
    s = NAME.sub("\u0001", s)
    s = re.sub(r"\b(?:hey|hi|okay|ok|yo|hello)\W*\u0001", "\u0001", s, flags=re.I)
    s = re.sub(r"\s*,?\s*\u0001\s*[,.!]?\s*", " ", s)
    return " ".join(s.replace("\u0002", "jarvis").split()).strip(" ,.")


def named(text: str) -> bool:
    return bool(NAME.search(str(text or "")))


def remark(text: str) -> bool:
    """Talk, not a request: nothing should happen because of it."""
    s = " ".join(str(text or "").replace("’", "'").split())
    if not s or _THANKS.match(s) or _MUSING.search(s) or _NOT_OURS.search(s) or _DOES.match(s):
        return True
    s = re.sub(r"[,\s]+(?:isn't|aren't|wasn't|doesn't|don't|right|innit|huh|eh)(?: (?:it|he|she|they|you|that))?\W*$", "", s, flags=re.I)
    return bool(_STATES.match(s)) and not _WANTS.search(s)


class Window:
    """The few seconds after a command in which a follow-up needs no name."""

    def __init__(self, clock=time.monotonic, seconds: float = FOLLOW_UP_S):
        self._clock, self.seconds, self._until = clock, seconds, 0.0

    def open(self) -> None:
        self._until = self._clock() + self.seconds

    def close(self) -> None:
        self._until = 0.0

    @property
    def is_open(self) -> bool:
        return self._clock() < self._until


def for_jarvis(text: str, window: Window, waiting: bool = False) -> bool:
    """His name anywhere, an answer he is waiting for, or a follow-up that is a request."""
    if not str(text or "").strip():
        return False
    if named(text) or waiting:
        return True
    return window.is_open and not remark(text)
