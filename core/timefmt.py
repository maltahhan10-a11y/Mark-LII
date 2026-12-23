"""strftime without leading zeros on every system.

'%-d' is a Unix extension; Windows spells it '%#d' and raises ValueError on
the other one, which took the alarm announcement down with it.
"""
import sys


def strf(when, fmt: str) -> str:
    return when.strftime(fmt.replace("%-", "%#") if sys.platform == "win32" else fmt)
