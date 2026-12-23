"""Automation objects (Outlook, the shell, WMI, speech) on whatever thread asks."""
from __future__ import annotations


def create(progid: str):
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()                         # per thread, harmless when repeated
    return win32com.client.Dispatch(progid)


def get(moniker: str):
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    return win32com.client.GetObject(moniker)
