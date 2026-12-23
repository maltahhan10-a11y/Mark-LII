"""Native Windows support, used only on Windows and safe to import anywhere.

Each module exposes plain functions and does nothing at import time beyond
defining them. `IS_WIN` is what callers branch on.
"""
from __future__ import annotations

import sys

IS_WIN = sys.platform == "win32"
