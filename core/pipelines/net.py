"""The broken-IPv6 guard moved to core/net.py, where main.py runs it at start-up."""
from core.net import STATE, ensure, ipv6_works  # noqa: F401
