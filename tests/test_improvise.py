"""Improvising mode: the draft is read back, and nothing is sent without a yes.

Every path through the tool that could deliver a message is checked for the
one property the feature rests on -- `propose` never sends, and `send` only
sends what was proposed, once, and only while it is fresh.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from actions import improvise as im  # noqa: E402


class _Wire:
    """Records every delivery attempt across all channels."""

    def __init__(self, monkeypatch):
        self.sent = []
        monkeypatch.setattr(im._im, "_resolve_contact",
                            lambda name: {"sarah": "+15551234567"}.get(name.lower(), name))
        monkeypatch.setattr(im._im, "_send_imessage",
                            lambda to, msg: self.sent.append(("imessage", to, msg)) or "iMessage sent.")
        monkeypatch.setattr(im._mail, "mail_send",
                            lambda to, subj, body: self.sent.append(("email", to, subj, body)) or "Email sent.")
        monkeypatch.setattr(im, "_lookup_email",
                            lambda name: {"advisor": "advisor@uni.edu"}.get(name.lower()))
        monkeypatch.setattr(im, "_pending", None)


def test_propose_reads_back_and_does_not_send(monkeypatch):
    wire = _Wire(monkeypatch)
    out = im.improvise({"action": "propose", "channel": "imessage", "to": "Sarah",
                        "body": "Hey, want to grab dinner tonight?"})
    assert out.startswith("[DRAFT_READY]")
    assert "Hey, want to grab dinner tonight?" in out
    assert "WORD FOR WORD" in out and "Do NOT send" in out
    assert wire.sent == []


def test_send_without_a_draft_refuses(monkeypatch):
    wire = _Wire(monkeypatch)
    out = im.improvise({"action": "send"})
    assert "no draft" in out.lower()
    assert wire.sent == []


def test_send_delivers_the_proposed_draft_exactly_once(monkeypatch):
    wire = _Wire(monkeypatch)
    im.improvise({"action": "propose", "channel": "imessage", "to": "Sarah",
                  "body": "Dinner tonight?"})
    assert "sent" in im.improvise({"action": "send"}).lower()
    assert wire.sent == [("imessage", "+15551234567", "Dinner tonight?")]
    # A second yes cannot send it again.
    assert "no draft" in im.improvise({"action": "send"}).lower()
    assert len(wire.sent) == 1


def test_a_revised_draft_replaces_the_first(monkeypatch):
    wire = _Wire(monkeypatch)
    im.improvise({"action": "propose", "channel": "imessage", "to": "Sarah", "body": "v1"})
    im.improvise({"action": "propose", "channel": "imessage", "to": "Sarah", "body": "v2 — softer"})
    im.improvise({"action": "send"})
    assert wire.sent == [("imessage", "+15551234567", "v2 — softer")]


def test_cancel_drops_the_draft(monkeypatch):
    wire = _Wire(monkeypatch)
    im.improvise({"action": "propose", "channel": "imessage", "to": "Sarah", "body": "x"})
    assert "dropped" in im.improvise({"action": "cancel"}).lower()
    assert "no draft" in im.improvise({"action": "send"}).lower()
    assert wire.sent == []


def test_a_stale_draft_is_not_sent(monkeypatch):
    wire = _Wire(monkeypatch)
    im.improvise({"action": "propose", "channel": "imessage", "to": "Sarah", "body": "x"})
    im._pending.at -= im.DRAFT_TTL_S + 1
    out = im.improvise({"action": "send"})
    assert "five minutes" in out
    assert wire.sent == []


def test_email_resolves_the_address_and_fills_a_subject(monkeypatch):
    wire = _Wire(monkeypatch)
    body = ("Hi Dr. Lee, I would like to switch my courses from physics to "
            "business this term. Would that be possible?")
    out = im.improvise({"action": "propose", "channel": "email", "to": "Advisor", "body": body})
    assert "advisor@uni.edu" in out and "Subject:" in out
    im.improvise({"action": "send"})
    assert wire.sent[0][:2] == ("email", "advisor@uni.edu")
    assert wire.sent[0][2] == "I would like to switch my courses from"
    assert wire.sent[0][3] == body


def test_an_unknown_recipient_fails_before_anything_is_read_out(monkeypatch):
    wire = _Wire(monkeypatch)
    out = im.improvise({"action": "propose", "channel": "email", "to": "Nobody", "body": "x"})
    assert "don't have an email address" in out and "[DRAFT_READY]" not in out
    out = im.improvise({"action": "propose", "channel": "imessage", "to": "Nobody", "body": "x"})
    assert "don't have a number" in out
    assert "no draft" in im.improvise({"action": "send"}).lower()
    assert wire.sent == []


def test_channel_defaults_follow_the_recipient(monkeypatch):
    assert im._normalise_channel("", "a@b.com") == "email"
    assert im._normalise_channel("", "Sarah") == "imessage"
    assert im._normalise_channel("text", "Sarah") == "imessage"
    assert im._normalise_channel("Mail", "x") == "email"
    assert im._normalise_channel("WhatsApp", "x") == "whatsapp"
