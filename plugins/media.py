"""Play, pause, skip and "what's playing", without opening a window."""
import sys

PLUGIN = {
    "name": "media",
    "description": ("Music in Spotify or Apple Music: play, pause, next, previous, play_named (a song, artist or playlist), "
                    "now_playing. For YouTube videos use youtube_video."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "play | pause | toggle | next | previous | play_named | now_playing"},
        "query": {"type": "STRING", "description": "play_named: what to play"}}, "required": ["action"]},
}
if sys.platform == "win32":
    PLUGIN["description"] = ("Music and video in any player on this PC (Spotify, a browser tab, Media Player): play, pause, next, previous, "
                             "play_named (a song, artist or playlist), now_playing. For YouTube videos use youtube_video.")


def run(parameters: dict, player=None) -> str:
    from core import scripts
    from core.fast import media
    act = str(parameters.get("action") or "toggle").lower()
    try:
        if act == "now_playing":
            return media.now_playing()
        if act == "play_named" and parameters.get("query"):
            return media.play_named(str(parameters["query"]))
        return media.control(act if act in ("play", "pause", "next", "previous") else "toggle")
    except OSError as exc:
        return f"Windows didn't let me reach the player: {exc}"
    except scripts.ScriptError as exc:
        return ("macOS blocked me from controlling the music app. Allow it in System Settings, Privacy & Security, Automation."
                if scripts.denied(exc) else f"The music app didn't respond: {exc}")
