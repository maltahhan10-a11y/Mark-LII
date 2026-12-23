"""One mail account over IMAP and SMTP, for a PC without classic Outlook.

config: mail_address, mail_password (an app password, not the account's own),
and for a provider not listed here mail_imap_host and mail_smtp_host.
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import imaplib
import re
import smtplib
import ssl
import time
from contextlib import contextmanager
from email.header import decode_header, make_header
from email.message import EmailMessage

_HOSTS = {"gmail.com": ("imap.gmail.com", "smtp.gmail.com"), "googlemail.com": ("imap.gmail.com", "smtp.gmail.com"),
          "icloud.com": ("imap.mail.me.com", "smtp.mail.me.com"), "me.com": ("imap.mail.me.com", "smtp.mail.me.com"),
          "yahoo.com": ("imap.mail.yahoo.com", "smtp.mail.yahoo.com"),
          "fastmail.com": ("imap.fastmail.com", "smtp.fastmail.com"), "gmx.com": ("imap.gmx.com", "mail.gmx.com")}
_FIELDS = "BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)]"


def _account() -> tuple[str, str, str, str]:
    from core import models
    c = models.config()
    who = str(c.get("mail_address") or "").strip()
    known = _HOSTS.get(who.rsplit("@", 1)[-1].lower(), ("", ""))
    return (who, str(c.get("mail_password") or "").replace(" ", ""),
            str(c.get("mail_imap_host") or known[0]), str(c.get("mail_smtp_host") or known[1]))


def configured() -> bool:
    who, pw, imap, _smtp = _account()
    return bool(who and pw and imap)


@contextmanager
def _imap():
    who, pw, host, _ = _account()
    box = imaplib.IMAP4_SSL(host, ssl_context=ssl.create_default_context(), timeout=20)
    try:
        box.login(who, pw)
        yield box
    finally:
        try:
            box.logout()
        except Exception:
            pass


def _plain(value) -> str:
    try:
        return " ".join(str(make_header(decode_header(value or ""))).split())
    except Exception:
        return str(value or "")


def _lines(box, ids: list[bytes]) -> list[str]:
    if not ids:
        return []
    _ok, data = box.fetch(b",".join(ids), f"({_FIELDS})")
    got = {}
    for part in data:
        if isinstance(part, tuple):
            m = email.message_from_bytes(part[1])
            got[part[0].split()[0]] = f"{_plain(m['Subject'])} | {_plain(m['From'])} | {_plain(m['Date'])}"
    return [got[i] for i in ids if i in got]


def recent(count: int) -> list[str]:
    with _imap() as box:
        _ok, n = box.select("INBOX", readonly=True)
        total = int(n[0] or 0)
        return _lines(box, [str(i).encode() for i in range(total, max(0, total - count), -1)])


def unread() -> int:
    with _imap() as box:
        _ok, data = box.status("INBOX", "(UNSEEN)")
        return int(re.search(rb"UNSEEN (\d+)", data[0]).group(1))


def search(query: str, count: int) -> list[str]:
    with _imap() as box:
        box.select("INBOX", readonly=True)
        q = re.sub(r'[\r\n"\\]', " ", query).strip()
        box.literal = None
        try:
            _ok, data = box.search(None, "OR", "SUBJECT", f'"{q}"', "FROM", f'"{q}"')
        except UnicodeEncodeError:
            box.literal = q.encode("utf-8")
            _ok, data = box.search("UTF-8", "SUBJECT")
        return _lines(box, data[0].split()[::-1][:count])


def last_from(name: str, limit: int) -> str:
    with _imap() as box:
        box.select("INBOX", readonly=True)
        who = re.sub(r'[\r\n"\\]', " ", name).strip()
        _ok, data = box.search(None, "FROM", f'"{who}"')
        ids = data[0].split()
        if not ids:
            return ""
        _ok, data = box.fetch(ids[-1], "(BODY.PEEK[])")
        m = email.message_from_bytes(data[0][1], policy=email.policy.default)
        part = m.get_body(("plain", "html"))
        text = part.get_content() if part else ""
        if part is not None and part.get_content_type() == "text/html":
            text = " ".join(re.sub(r"(?s)<(style|script).*?</\1>|<[^>]+>", " ", text).split())
        return f"Subject: {m['Subject']}\nFrom: {m['From']}\nDate: {m['Date']}\n\n{text[:limit]}"


def folders() -> list[str]:
    with _imap() as box:
        return [name for _flags, name in _folders(box)]


def _folders(box) -> list[tuple[str, str]]:
    out = []
    for row in box.list()[1]:
        m = re.match(rb'\((.*?)\) (?:"[^"]*"|NIL) "?(.*?)"?$', row or b"")
        if m:
            out.append((m.group(1).decode(), m.group(2).decode()))
    return out


def _message(to: str, subject: str, body: str) -> EmailMessage:
    m = EmailMessage(policy=email.policy.SMTP)
    one_line = lambda s: " ".join(str(s).split())    # noqa: E731 - a newline here would add headers
    m["From"], m["To"], m["Subject"] = _account()[0], one_line(to), one_line(subject)
    m["Date"] = email.utils.formatdate(localtime=True)
    m["Message-ID"] = email.utils.make_msgid(domain=_account()[0].rsplit("@", 1)[-1])
    m.set_content(body or "")
    return m


def draft(to: str, subject: str, body: str) -> None:
    """Into the Drafts folder. Nothing is sent."""
    with _imap() as box:
        all_ = _folders(box)
        name = next((n for f, n in all_ if "\\drafts" in f.lower()),
                    next((n for _f, n in all_ if "draft" in n.lower()), "Drafts"))
        ok, why = box.append(f'"{name}"', r"(\Draft)", imaplib.Time2Internaldate(time.time()),
                             _message(to, subject, body).as_bytes())
        if ok != "OK":
            raise RuntimeError(f"the draft was refused: {why}")


def send(to: str, subject: str, body: str) -> None:
    who, pw, _imap_host, host = _account()
    if not host:
        raise RuntimeError("set mail_smtp_host in config/api_keys.json to send mail")
    with smtplib.SMTP(host, 587, timeout=20) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(who, pw)
        s.send_message(_message(to, subject, body))
