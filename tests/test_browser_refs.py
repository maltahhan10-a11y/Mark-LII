"""Structured browser refs: snapshot -> click_ref/type_ref -> re-capture verify.

No browser: a fake page implements just what the session methods touch
(evaluate for the snapshot, get_by_role/locator for the action) and
asyncio.sleep is stubbed so the verification delay costs nothing.
"""
import asyncio

import pytest

from actions import browser_control as bc


class FakeLocator:
    def __init__(self, page, role=None, name=None):
        self.page, self.role, self.name = page, role, name
        self.first = self

    async def click(self, timeout=None):
        self.page.calls.append(("click", self.role, self.name))

    async def fill(self, text, timeout=None):
        self.page.calls.append(("fill", self.role, self.name, text))

    async def type(self, text, delay=None):
        self.page.calls.append(("type", self.role, self.name, text))


class FakePage:
    def __init__(self):
        self.calls = []
        self.elements = [
            {"ref": "e1", "role": "button", "name": "Continue", "tag": "button"},
            {"ref": "e2", "role": "textbox", "name": "Email", "tag": "input"},
        ]

    async def evaluate(self, js, arg=None):
        return {"title": "Example", "url": "https://example.com",
                "elements": self.elements, "text": "Hello page"}

    def get_by_role(self, role, name=None, exact=False):
        return FakeLocator(self, role, name)

    def locator(self, sel):
        return FakeLocator(self, "locator", sel)


def _session(fake):
    s = object.__new__(bc._BrowserSession)

    async def get_page():
        return fake

    s._get_page = get_page
    s._last_snapshot = None
    return s


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def _noop(_s):
        return None
    monkeypatch.setattr(bc.asyncio, "sleep", _noop)


def test_snapshot_then_click_ref_verifies():
    fake = FakePage()
    s = _session(fake)
    out = asyncio.run(s.snapshot())
    assert "[e1] button 'Continue'" in out
    assert s._last_snapshot and len(s._last_snapshot["elements"]) == 2
    res = asyncio.run(s.click_ref("e1"))
    assert ("click", "button", "Continue") in fake.calls
    assert "Clicked e1" in res and "Verified now" in res


def test_type_ref_fills_by_role_name():
    fake = FakePage()
    s = _session(fake)
    asyncio.run(s.snapshot())
    res = asyncio.run(s.type_ref("e2", "me@example.com"))
    assert ("fill", "textbox", "Email", "me@example.com") in fake.calls
    assert "Typed into e2" in res


def test_unknown_ref_is_a_message_not_a_crash():
    s = _session(FakePage())
    assert "take a snapshot first" in asyncio.run(s.click_ref("e99"))
    assert "take a snapshot first" in asyncio.run(s.type_ref("e99", "x"))


def test_snapshot_survives_evaluate_error():
    class Broken(FakePage):
        async def evaluate(self, js, arg=None):
            raise RuntimeError("navigation in progress")

    s = _session(Broken())
    out = asyncio.run(s.snapshot())
    assert "Could not read the page" in out
