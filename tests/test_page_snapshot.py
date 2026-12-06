"""Page snapshots, with a fake page standing in for Playwright.

What matters: a prepared payload comes back normalised with stable refs, a
failing evaluate is an error dict rather than an exception, hidden nodes are
filtered in JS (asserted on the script string) and the element cap is passed
through, and the text/find/describe helpers stay compact and safe.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from actions import page_snapshot as ps  # noqa: E402


class _FakePage:
    """Records evaluate() calls; returns a payload or raises."""

    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.calls = []

    async def evaluate(self, script, arg=None):
        self.calls.append((script, arg))
        if self.error:
            raise self.error
        return self.payload


def _payload(elements, text="Hello", url="https://example.com",
             title="Example", truncated=False):
    return {"url": url, "title": title, "elements": elements,
            "text": text, "truncated": truncated}


def _run(page, **kwargs):
    return asyncio.run(ps.capture(page, **kwargs))


def _snap():
    return {
        "url": "https://example.com",
        "title": "Example",
        "truncated": False,
        "elements": [
            {"ref": "e1", "role": "button", "name": "Continue", "tag": "button"},
            {"ref": "e3", "role": "textbox", "name": "Email", "tag": "input",
             "type": "text", "placeholder": "Email", "value": ""},
        ],
    }


def test_capture_normalises_payload_and_assigns_refs():
    page = _FakePage(_payload(
        [
            {"role": "BUTTON", "name": "Continue", "tag": "BUTTON",
             "bbox": [10.4, 20.0, 100.0, 30.0]},
            {"role": "textbox", "name": "Email", "tag": "input", "type": "email",
             "placeholder": "Email", "value": "a@b.c", "disabled": True},
            "not an element",
        ],
        text="Sign in", url="https://example.com/login", title="Login",
    ))

    snap = _run(page)

    assert snap["url"] == "https://example.com/login"
    assert snap["title"] == "Login"
    assert snap["text"] == "Sign in"
    assert snap["truncated"] is False
    assert [el["ref"] for el in snap["elements"]] == ["e1", "e2"]

    button, email = snap["elements"]
    assert button["role"] == "button"
    assert button["tag"] == "button"
    assert button["bbox"] == [10, 20, 100, 30]
    assert email["type"] == "email"
    assert email["placeholder"] == "Email"
    assert email["value"] == "a@b.c"
    assert email["disabled"] is True
    assert email["checked"] is False
    assert email["bbox"] is None


def test_capture_returns_error_dict_when_evaluate_raises():
    snap = _run(_FakePage(error=RuntimeError("page crashed")))

    assert snap["ok"] is False
    assert "page crashed" in snap["error"]


def test_hidden_nodes_are_filtered_in_js_and_cap_is_passed_through():
    page = _FakePage(_payload(
        [{"role": "button", "name": f"B{i}", "tag": "button"} for i in range(5)]
    ))

    snap = _run(page, max_elements=3, max_text_chars=50)

    script, arg = page.calls[0]
    assert "aria-hidden" in script
    assert "offsetParent" in script
    assert 'visibility !== "hidden"' in script
    assert 'display !== "none"' in script
    assert arg == {"maxElements": 3, "maxTextChars": 50}
    assert len(snap["elements"]) == 3


def test_to_text_formats_and_truncates_safely():
    out = ps.to_text(_snap())
    lines = out.splitlines()

    assert lines[0] == "URL: https://example.com"
    assert lines[1] == "TITLE: Example"
    assert "[e1] button 'Continue'" in out
    assert "[e3] input text placeholder='Email' value=''" in out

    for limit in (40, 60, 200):
        assert len(ps.to_text(_snap(), max_chars=limit)) <= limit


def test_find_by_text_and_role_and_ref_for():
    snap = _snap()

    assert [el["ref"] for el in ps.find(snap, "continue")] == ["e1"]
    assert [el["ref"] for el in ps.find(snap, "EMAIL")] == ["e3"]
    assert ps.find(snap, "continue", role="link") == []
    assert [el["ref"] for el in ps.find(snap, "continue", role="button")] == ["e1"]
    assert ps.ref_for(snap, "e3")["tag"] == "input"
    assert ps.ref_for(snap, "e99") is None


def test_empty_page_has_no_elements_and_describe_says_zero():
    page = _FakePage(_payload([], text="", url="about:blank", title=""))

    snap = _run(page)

    assert snap["elements"] == []
    assert snap["text"] == ""
    line = ps.describe(snap)
    assert "0 interactive elements" in line
    assert "0 links" in line
    assert "0 inputs" in line
    assert "truncated" not in line
