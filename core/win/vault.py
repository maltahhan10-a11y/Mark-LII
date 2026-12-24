"""Secrets in Windows' own Credential Manager, encrypted for this user (the Keychain's part on a Mac)."""
from __future__ import annotations

from core.win import IS_WIN


def _name(service: str) -> str:
    return f"Jarvis/{service}"


def get(service: str) -> str:
    if not IS_WIN:
        return ""
    import pywintypes
    import win32cred
    try:
        blob = win32cred.CredRead(_name(service), win32cred.CRED_TYPE_GENERIC)["CredentialBlob"]
    except pywintypes.error:
        return ""
    return blob.decode("utf-16-le") if isinstance(blob, bytes) else str(blob)


def put(service: str, secret: str) -> None:
    """Save it, or take it away when it is empty."""
    import pywintypes
    import win32cred
    if not secret:
        try:
            win32cred.CredDelete(_name(service), win32cred.CRED_TYPE_GENERIC)
        except pywintypes.error:
            pass
        return
    win32cred.CredWrite({"Type": win32cred.CRED_TYPE_GENERIC, "TargetName": _name(service), "UserName": "jarvis",
                         "CredentialBlob": secret, "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE}, 0)
