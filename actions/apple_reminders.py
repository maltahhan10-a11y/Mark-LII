# apple_reminders.py
# Reminders.app integration via AppleScript (macOS only).
#
# This is the assistant's to-do list and its dated reminders in one place --
# the same list the user sees on their phone and watch, because Reminders.app
# syncs through iCloud. It replaces the Google Calendar integration: what
# people actually asked Jarvis for was "remind me to X on Friday", and that is
# a reminder, not a calendar event.
#
# Each public helper takes plain arguments and returns a human-readable
# string; `apple_reminders()` at the bottom routes on parameters["action"].

import platform
import sys
from datetime import datetime

from actions.apple_native import _escape_applescript, _run_applescript

_OS = platform.system()

# Reminders.app can hold thousands of items; listing them all through
# AppleScript is slow and nobody wants to hear them. Every listing action is
# capped.
_MAX_LISTED = 25


def _check_macos() -> str | None:
    if _OS != "Darwin":
        return "Apple Reminders is only available on macOS."
    return None


def _date_script(var: str, dt: datetime) -> str:
    """AppleScript that leaves a `date` in `var`, built from parts."""
    return f'''
    set {var} to current date
    set year of {var} to {dt.year}
    set month of {var} to {dt.month}
    set day of {var} to {dt.day}
    set hours of {var} to {dt.hour}
    set minutes of {var} to {dt.minute}
    set seconds of {var} to 0
'''


def _parse(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(value, fmt)
        except ValueError:
            continue
        if fmt == "%Y-%m-%d":
            dt = dt.replace(hour=9, minute=0)
        return dt
    return None


# Reminders renders `date as string` in the machine's locale and calendar --
# on a Hijri-calendar Mac that is "2 Rabiʻ II 1448 AH", which the model then
# reads out. Components are calendar-independent.
_FMT_DATE = '''
on fmt(d)
    set m to (month of d as integer)
    set dd to day of d
    set hh to hours of d
    set mm to minutes of d
    set txt to (year of d as string) & "-" & (text -2 thru -1 of ("0" & m)) & "-" & (text -2 thru -1 of ("0" & dd))
    set txt to txt & " " & (text -2 thru -1 of ("0" & hh)) & ":" & (text -2 thru -1 of ("0" & mm))
    return txt
end fmt
'''


def _list_target(list_name: str | None) -> str:
    """AppleScript that leaves the target list in `targetList`."""
    if not list_name:
        return "    set targetList to default list\n"
    safe = _escape_applescript(list_name)
    return f'''
    set targetList to missing value
    repeat with l in lists
        if name of l is "{safe}" then
            set targetList to l
            exit repeat
        end if
    end repeat
    if targetList is missing value then
        return "List \\"{safe}\\" not found."
    end if
'''


# ===========================================================================
# actions
# ===========================================================================

def reminders_lists() -> str:
    err = _check_macos()
    if err:
        return err
    script = '''
tell application "Reminders"
    set output to ""
    repeat with l in lists
        set n to count of (reminders of l whose completed is false)
        set output to output & (name of l) & " (" & n & " open)" & linefeed
    end repeat
    if output is "" then return "No reminder lists found."
    return output
end tell
'''
    ok, out = _run_applescript(script, timeout=30)
    return out if ok else f"Failed to list reminder lists: {out}"


def reminders_open(list_name: str | None = None, days_ahead: int | None = None) -> str:
    """Open reminders, soonest due first; undated ones after."""
    err = _check_macos()
    if err:
        return err

    horizon = ""
    if days_ahead is not None and days_ahead > 0:
        horizon = f'''
            if due date of r is not missing value and due date of r > ((current date) + {int(days_ahead)} * days) then
                set keep to false
            end if
'''
    scope = "reminders of targetList" if list_name else "reminders"
    script = f'''
tell application "Reminders"
{_list_target(list_name) if list_name else ""}
    set output to ""
    set n to 0
    set dated to {{}}
    set undated to {{}}
    repeat with r in ({scope} whose completed is false)
        set keep to true
{horizon}
        if keep then
            if due date of r is missing value then
                set end of undated to r
            else
                set end of dated to r
            end if
        end if
    end repeat
    repeat with r in dated
        if n < {_MAX_LISTED} then
            set output to output & "- " & (name of r) & " — due " & my fmt(due date of r)
            if name of container of r is not "" then
                set output to output & " [" & (name of container of r) & "]"
            end if
            set output to output & linefeed
            set n to n + 1
        end if
    end repeat
    repeat with r in undated
        if n < {_MAX_LISTED} then
            set output to output & "- " & (name of r)
            if name of container of r is not "" then
                set output to output & " [" & (name of container of r) & "]"
            end if
            set output to output & linefeed
            set n to n + 1
        end if
    end repeat
    if output is "" then return "Nothing open."
    if ((count of dated) + (count of undated)) > n then
        set output to output & "…and " & (((count of dated) + (count of undated)) - n) & " more." & linefeed
    end if
    return output
end tell
'''
    ok, out = _run_applescript(_FMT_DATE + script, timeout=45)
    return out if ok else f"Failed to read reminders: {out}"


def reminders_add(title: str, due: str | None = None, notes: str | None = None,
                  list_name: str | None = None) -> str:
    err = _check_macos()
    if err:
        return err
    if not title:
        return "Please provide the reminder text."

    dt = _parse(due) if due else None
    if due and dt is None:
        return "Please give the due date as YYYY-MM-DD HH:MM (or YYYY-MM-DD)."

    safe_title = _escape_applescript(title)
    safe_notes = _escape_applescript(notes or "")
    props = f'name:"{safe_title}"'
    if notes:
        props += f', body:"{safe_notes}"'
    date_part = ""
    if dt is not None:
        date_part = _date_script("dueDate", dt)
        props += ", due date:dueDate, remind me date:dueDate"

    when = f" for {dt.strftime('%a %d %b %H:%M')}" if dt else ""
    script = f'''
tell application "Reminders"
{_list_target(list_name)}
{date_part}
    tell targetList
        make new reminder with properties {{{props}}}
    end tell
    return "ok"
end tell
'''
    ok, out = _run_applescript(script)
    if not ok:
        return f"Failed to add reminder: {out}"
    if out != "ok":
        return out                      # the list-not-found message
    return f"Reminder \"{title}\" added{when}."


def _find_script(query: str, open_only: bool = True) -> str:
    """Leave the id and name of the first matching reminder in `hitId`/`nm`.

    The reference an iteration hands back is an index into "every reminder",
    and mutating the list (delete, complete) through it fails with -1728. The
    id is stable, so the mutation is done by id instead.
    """
    safe = _escape_applescript(query)
    scope = "reminders whose completed is false" if open_only else "reminders"
    return f'''
    set hitId to missing value
    set nm to ""
    repeat with r in ({scope})
        if name of r contains "{safe}" then
            set hitId to id of r
            set nm to name of r
            exit repeat
        end if
    end repeat
    if hitId is missing value then
        return "No {'open ' if open_only else ''}reminder matching \\"{safe}\\"."
    end if
'''


def reminders_complete(query: str) -> str:
    err = _check_macos()
    if err:
        return err
    if not query:
        return "Which reminder should be marked done?"
    script = f'''
tell application "Reminders"
{_find_script(query)}
    set completed of (reminder id hitId) to true
    return "Done: " & nm
end tell
'''
    ok, out = _run_applescript(script, timeout=45)
    return out if ok else f"Failed to complete reminder: {out}"


def reminders_delete(query: str) -> str:
    err = _check_macos()
    if err:
        return err
    if not query:
        return "Which reminder should be deleted?"
    script = f'''
tell application "Reminders"
{_find_script(query, open_only=False)}
    delete (reminder id hitId)
    return "Deleted: " & nm
end tell
'''
    ok, out = _run_applescript(script, timeout=45)
    return out if ok else f"Failed to delete reminder: {out}"


def reminders_search(query: str) -> str:
    err = _check_macos()
    if err:
        return err
    if not query:
        return "Please provide a search query."
    safe = _escape_applescript(query)
    script = f'''
tell application "Reminders"
    set output to ""
    set n to 0
    repeat with r in (reminders whose name contains "{safe}")
        if n < {_MAX_LISTED} then
            set output to output & "- " & (name of r)
            if completed of r then set output to output & " (done)"
            if due date of r is not missing value then
                set output to output & " — due " & my fmt(due date of r)
            end if
            set output to output & linefeed
            set n to n + 1
        end if
    end repeat
    if output is "" then return "No reminders match \\"{safe}\\"."
    return output
end tell
'''
    ok, out = _run_applescript(_FMT_DATE + script, timeout=45)
    return out if ok else f"Failed to search reminders: {out}"


# ===========================================================================
# entry point
# ===========================================================================

ACTIONS = ("list", "add", "complete", "delete", "search", "lists")


def apple_reminders(parameters: dict, player=None) -> str:
    params = parameters or {}
    action = (params.get("action", "") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if action in ("upcoming", "open", "todo", "todos", "show"):
        action = "list"
    if action in ("create", "new", "remind"):
        action = "add"
    if action in ("done", "finish", "check", "tick"):
        action = "complete"
    if action in ("remove",):
        action = "delete"

    if player:
        player.write_log(f"[Reminders] {action}")

    if action == "list":
        days = params.get("days_ahead")
        return reminders_open(
            list_name=params.get("list_name"),
            days_ahead=int(days) if days not in (None, "") else None,
        )
    if action == "add":
        return reminders_add(
            title=params.get("title", ""),
            due=params.get("due"),
            notes=params.get("notes"),
            list_name=params.get("list_name"),
        )
    if action == "complete":
        return reminders_complete(params.get("query") or params.get("title", ""))
    if action == "delete":
        return reminders_delete(params.get("query") or params.get("title", ""))
    if action == "search":
        return reminders_search(params.get("query", ""))
    if action == "lists":
        return reminders_lists()
    return f"Unknown reminders action '{action}'. Available: {', '.join(ACTIONS)}"


if sys.platform == "win32":
    from core.win.todo import (  # noqa: E402,F401,F811
        reminders_add, reminders_complete, reminders_delete, reminders_lists, reminders_open, reminders_search)
