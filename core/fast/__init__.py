"""Doing things directly: a system call, a script or a prefilled link.

The first rung of the ladder. Each module here finishes in well under half a
second with no model and no clicking; the screen agent is what is left for the
things nothing here can do. No module imports Qt, and every one is safe to call
from any thread.
"""
