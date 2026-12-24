"""Sums said aloud, worked out exactly. The small model on the machine guesses at them ("17 times 23 is 191")."""
from __future__ import annotations

import re
from decimal import Decimal, DivisionByZero, InvalidOperation

from core.fast import when

_N = r"(-?\d[\d,]*(?:\.\d+)?|" + "|".join(sorted(when.WORDS, key=len, reverse=True)) + ")"
_OPS = {"plus": "+", "+": "+", "minus": "-", "-": "-", "take away": "-", "times": "x", "multiplied by": "x", "x": "x", "*": "x", "×": "x",
        "divided by": "/", "over": "/", "/": "/", "÷": "/"}
# "24/7" and "3-4" are not sums; "24 / 7" is.
_SUM = re.compile(rf"^{_N}(?:\s+(plus|minus|take away|times|multiplied by|divided by|over|[-+x*×/÷])\s+|([+x*×÷])){_N}$")
_PART = re.compile(rf"^{_N}\s*(?:%|per ?cent) of {_N}$")
_ASK = re.compile(r"^(?:(?:what(?:'s| is)|how much is|calculate|work out)\s+)(.+?)(?:\s+equals?)?\s*[?.!]*$", re.I)


def _num(s: str) -> Decimal | None:
    v = when.number(s.replace(",", ""))
    if v is None and s.startswith("-"):
        v = when.number(s[1:].replace(",", ""))
        v = None if v is None else -v
    return None if v is None else Decimal(str(v))


def _say(v: Decimal) -> str:
    near = round(v, 4)
    text = f"{near:,.4f}".rstrip("0").rstrip(".")
    return text if near == v else f"about {text}"


def answer(said: str) -> str | None:
    """"17 times 23 is 391.", or None when it is not one plain sum."""
    asked = _ASK.match(" ".join(str(said or "").replace("’", "'").split()))
    if not asked:
        return None
    s = asked[1].lower()
    m = _PART.match(s)
    m, part = (m, True) if m else (_SUM.match(s), False)
    if not m:
        return None
    a, b = _num(m[1]), _num(m[m.lastindex])
    if a is None or b is None:
        return None
    try:
        if part:
            return f"{_say(a)} percent of {_say(b)} is {_say(a * b / 100)}."
        op = _OPS[m[2] or m[3]]
        if op == "/" and b == 0:
            return "Nothing can be divided by 0."
        got = a + b if op == "+" else a - b if op == "-" else a * b if op == "x" else a / b
    except (InvalidOperation, DivisionByZero):
        return None
    word = {"+": "plus", "-": "minus", "x": "times", "/": "divided by"}[op]
    return f"{_say(a)} {word} {_say(b)} is {_say(got)}."
