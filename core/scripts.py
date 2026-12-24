"""AppleScript through one warm helper instead of a new osascript per command.

Starting osascript costs about 67 ms before the script runs; the helper
(core/native.py, "hands") keeps compiled scripts and answers in about 0.1 ms
plus the script's own work. A script is a handler, `on go(a, b) ... end go`,
and the arguments travel as data: nothing the user says is pasted into code.

Falls back to osascript when the helper is not there.
"""
from __future__ import annotations

import subprocess
import sys

from core import native


class ScriptError(RuntimeError):
    pass


def run(source: str, *args, timeout: float = 15.0) -> str:
    """Call the script's `go` with `args` (as text). Returns text; lists come back one item a line."""
    words = [str(a) for a in args]
    if sys.platform != "darwin":
        raise ScriptError("AppleScript runs only on a Mac")
    if native.built():
        try:
            head, body = native.part("hands").fetch("script", timeout=timeout, source=source, args=words)
            if head.get("script_error"):
                raise ScriptError(head["script_error"])
            if not head.get("error"):
                return body.decode("utf-8", "replace")
        except native.Unavailable as exc:
            if "timed out" in str(exc):
                raise ScriptError("the app did not answer in time") from exc
    return _osascript(source, words, timeout)


# Same output shape as the helper: lists one item a line, inner lists tab separated.
_SHOW = '''
on run argv
set r to my go(%s)
if class of r is not list then return r as text
set out to {}
repeat with x in r
set x to contents of x
if class of x is list then
set AppleScript's text item delimiters to tab
set x to x as text
end if
set end of out to x as text
end repeat
set AppleScript's text item delimiters to linefeed
return out as text
end run
'''


def _osascript(source: str, words: list[str], timeout: float) -> str:
    call = ", ".join(f"item {i + 1} of argv" for i in range(len(words)))
    try:
        r = subprocess.run(["osascript", "-e", source + _SHOW % call, *words],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ScriptError("the app did not answer in time") from exc
    if r.returncode:
        raise ScriptError(r.stderr.strip()[-200:] or "the script failed")
    return r.stdout.rstrip("\n")


def denied(exc: Exception) -> bool:
    """Was this macOS refusing (Privacy & Security > Automation) rather than the script failing?"""
    return "-1743" in str(exc) or "not allowed" in str(exc).lower() or "not authorized" in str(exc).lower()
