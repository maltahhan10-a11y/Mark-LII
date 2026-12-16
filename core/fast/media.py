"""Music without a window: play, pause, skip, and play something by name.

Talks to whichever of Spotify and Music is already running, Music otherwise.
"""
from __future__ import annotations

from core import scripts
from core.fast import apps

PLAYERS = {"Spotify": "com.spotify.client", "Music": "com.apple.Music"}
_VERBS = {"play": "play", "pause": "pause", "toggle": "playpause", "next": "next track", "previous": "previous track"}
_NOW = '''on go()
tell application "%s"
if player state is stopped then return ""
return {name of current track, artist of current track}
end tell
end go'''
# In the library; Apple's catalogue cannot be searched by script.
_PLAY_NAMED = '''on go(q)
tell application "Music"
set hits to (every playlist whose name is q)
if (count of hits) > 0 then
play item 1 of hits
return name of item 1 of hits
end if
set hits to (search library playlist 1 for q)
if (count of hits) > 0 then
play item 1 of hits
return name of item 1 of hits
end if
end tell
return ""
end go'''
_PLAY_URI = '''on go(u)
tell application "Spotify" to play track u
end go'''


def player() -> str:
    try:
        import AppKit
        for name, bundle in PLAYERS.items():
            if AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):
                return name
    except ImportError:
        pass
    return "Music"


def control(verb: str) -> str:
    scripts.run(f'on go()\ntell application "{player()}" to {_VERBS[verb]}\nend go')
    return {"play": "Playing.", "pause": "Paused.", "toggle": "Done.", "next": "Next.", "previous": "Back one."}[verb]


def now_playing() -> str:
    out = scripts.run(_NOW % player()).split("\n")
    return f"{out[0]} by {out[1]}" if len(out) > 1 else "Nothing is playing."


def play_named(query: str) -> str:
    """From the library if it is there; otherwise the search opens in the running player."""
    if player() == "Spotify":
        from core.fast import links
        apps.open_url(links.search("spotify", query))
        return f"Spotify is open on {query}."
    name = scripts.run(_PLAY_NAMED, query)
    if name:
        return f"Playing {name}."
    from core.fast import links
    apps.open_url(links.search("youtube", query + " music"))
    return f"{query} isn't in your library, so I opened it on YouTube."
