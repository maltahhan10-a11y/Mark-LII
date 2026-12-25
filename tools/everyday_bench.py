"""How many everyday commands are understood at once, without asking a model?

    python -m tools.everyday_bench           the score, and every miss

Each line is a sentence as somebody would say it at a PC, the skill it means, and what must be in its arguments.
Three numbers matter: right at once, wrong (something nobody asked for would happen, which must stay 0), and
left to the model (slower, not wrong). For those, `offered` says whether the right skill was on the model's list.

LINES were all known when the rules were written, so their score says that nothing broke, not how good he is.
FRESH was written afterwards and scored once before anything was changed for it: 41 of 67 at
once, none wrong (the rules before them: 20). Better scores since then come from having seen the misses.
"""
from __future__ import annotations

import sys

APPS = ("Spotify", "Google Chrome", "Notepad", "Calculator", "Discord", "Steam", "File Explorer", "Settings", "Visual Studio Code",
        "Microsoft Word", "Microsoft Excel", "Task Manager", "Paint", "OBS Studio", "Roblox Studio", "WhatsApp", "Microsoft Edge", "Snipping Tool")

LINES: list[tuple[str, str, dict]] = [
    ("can you open up spotify for me", "open_app", {"name": "spotify"}), ("fire up discord", "open_app", {"name": "discord"}),
    ("i need the calculator", "open_app", {"name": "calculator"}), ("get chrome open", "open_app", {"name": "chrome"}),
    ("pull up task manager", "open_app", {"name": "task manager"}), ("could you please launch steam", "open_app", {"name": "steam"}),
    ("switch to chrome", "open_app", {"name": "chrome"}), ("go to discord", "open_app", {"name": "discord"}),
    ("run notepad", "open_app", {"name": "notepad"}), ("load up roblox studio", "open_app", {"name": "roblox"}),
    ("close out of spotify", "close_app", {"name": "spotify"}), ("get rid of discord", "close_app", {"name": "discord"}),
    ("shut down steam", "close_app", {"name": "steam"}), ("kill chrome", "close_app", {"name": "chrome"}),
    ("crank it up", "volume_up", {}), ("turn that up", "volume_up", {}),
    ("it's too loud", "volume_down", {}), ("bring the volume down a bit", "volume_down", {}),
    ("it's too quiet", "volume_up", {}), ("a little louder please", "volume_up", {}),
    ("volume to max", "volume_set", {"value": 100}), ("full volume", "volume_set", {"value": 100}),
    ("half volume", "volume_set", {"value": 50}), ("put the volume at fifty percent", "volume_set", {"value": 50}),
    ("drop the volume to 20", "volume_set", {"value": 20}), ("raise the volume to eighty", "volume_set", {"value": 80}),
    ("make the volume 35", "volume_set", {"value": 35}), ("volume at twenty five", "volume_set", {"value": 25}),
    ("mute my pc", "mute", {}), ("mute everything", "mute", {}),
    ("turn the sound off", "mute", {}), ("turn off the sound", "mute", {}),
    ("the screen's too bright", "brightness_down", {}), ("lower the brightness", "brightness_down", {}),
    ("the screen is too dark", "brightness_up", {}), ("increase the brightness", "brightness_up", {}),
    ("play the next song", "music_next", {}), ("skip this one", "music_next", {}),
    ("next track please", "music_next", {}), ("go to the next song", "music_next", {}),
    ("play the last song again", "music_previous", {}), ("go back to the previous song", "music_previous", {}),
    ("stop playing", "music_pause", {}), ("pause that", "music_pause", {}),
    ("put some music on", "music_play", {}), ("keep playing", "music_play", {}),
    ("play blinding lights by the weeknd", "music_play_named", {"query": "blinding lights"}), ("play drake", "music_play_named", {"query": "drake"}),
    ("put on some lofi", "music_play_named", {"query": "lofi"}), ("play my gym playlist on spotify", "music_play_named", {"query": "gym"}),
    ("play some jazz", "music_play_named", {"query": "jazz"}), ("i want to listen to travis scott", "music_play_named", {"query": "travis scott"}),
    ("who sings this", "music_now", {}), ("what's the name of this song", "music_now", {}),
    ("play mr beast on youtube", "youtube_play", {"query": "mr beast"}), ("put on a minecraft video on youtube", "youtube_play", {"query": "minecraft"}),
    ("take a screen shot", "screenshot", {}), ("screenshot my screen", "screenshot", {}),
    ("capture my screen", "screenshot", {}), ("get a screenshot of this", "screenshot", {}),
    ("minimize everything", "show_desktop", {}), ("take me to the desktop", "show_desktop", {}),
    ("minimise all windows", "show_desktop", {}), ("hide all my windows", "show_desktop", {}),
    ("put this window on the left", "snap_left", {}), ("snap it to the left", "snap_left", {}),
    ("move this to the right side", "snap_right", {}), ("snap this window right", "snap_right", {}),
    ("lock up", "lock_mac", {}), ("lock the computer please", "lock_mac", {}),
    ("make this full screen", "full_screen", {}), ("fullscreen this", "full_screen", {}),
    ("get out of full screen", "full_screen", {}), ("leave full screen", "full_screen", {}),
    ("close this", "close_window", {}), ("close the current window", "close_window", {}),
    ("make this window bigger", "maximize", {}), ("maximize the window", "maximize", {}),
    ("10 minute timer", "timer_set", {"minutes": 10}), ("set a 10 minute timer", "timer_set", {"minutes": 10}),
    ("start a five minute timer", "timer_set", {"minutes": 5}), ("timer for an hour and a half", "timer_set", {"minutes": 90}),
    ("count down from 30 seconds", "timer_set", {"seconds": 30}), ("set a timer for 25 minutes to study", "timer_set", {"minutes": 25}),
    ("set a timer for 90 seconds", "timer_set", {"minutes": 1, "seconds": 30}), ("give me 20 minutes on the clock", "timer_set", {"minutes": 20}),
    ("wake me up tomorrow at 7", "alarm_set", {"time": "07:00"}), ("set an alarm at 6 30 am", "alarm_set", {"time": "06:30"}),
    ("set my alarm for half past six", "alarm_set", {"time": "06:30"}), ("i need to be up at 6", "alarm_set", {"time": "06:00"}),
    ("get me up at 5:45 tomorrow morning", "alarm_set", {"time": "05:45"}), ("alarm at quarter to eight", "alarm_set", {"time": "07:45"}),
    ("how much time is left on my timer", "timer_list", {}), ("how much longer on the timer", "timer_list", {}),
    ("kill the timer", "timer_cancel", {}), ("cancel my alarm", "timer_cancel", {}),
    ("remind me at 5 to call mum", "remind", {"title": "call mum", "due": "5"}), ("remind me to take the bins out tonight at 9", "remind", {"title": "bins", "due": "9"}),
    ("remind me tomorrow to email my teacher", "remind", {"title": "email my teacher", "due": "tomorrow"}), ("remind me in 20 minutes to check the oven", "remind", {"title": "check the oven", "due": "20 minutes"}),
    ("remind me to stretch in an hour", "remind", {"title": "stretch", "due": "hour"}), ("set a reminder to pay rent on friday", "remind", {"title": "pay rent", "due": "friday"}),
    ("set a reminder for 6 pm to feed the cat", "remind", {"title": "feed the cat", "due": "6"}), ("remind me about the dentist tomorrow at 4", "remind", {"title": "dentist", "due": "4"}),
    ("what do i have to do today", "reminders_list", {}), ("read me my reminders", "reminders_list", {}),
    ("what's my schedule today", "calendar_list", {}), ("do i have anything on tomorrow", "calendar_list", {}),
    ("what have i got on this week", "calendar_list", {}), ("what's happening today on my calendar", "calendar_list", {}),
    ("do i have any emails", "mail_unread", {}), ("read my emails", "mail_unread", {}),
    ("check my inbox", "mail_unread", {}), ("any new mail", "mail_unread", {}),
    ("what's it like outside", "weather", {}), ("how's the weather", "weather", {}),
    ("how hot is it", "weather", {}), ("what's the weather in dubai tomorrow", "weather", {"city": "dubai"}),
    ("will it rain today", "weather", {}), ("what's the temperature outside", "weather", {}),
    ("youtube", "open_site", {"site": "youtube"}), ("take me to gmail", "open_site", {"site": "gmail"}),
    ("open up youtube", "open_site", {"site": "youtube"}), ("go on netflix", "open_site", {"site": "netflix"}),
    ("youtube search lofi beats", "search_site", {"site": "youtube", "query": "lofi beats"}), ("look up roblox scripts on google", "search_site", {"site": "google", "query": "roblox scripts"}),
    ("search for black shoes on amazon", "search_site", {"site": "amazon", "query": "black shoes"}), ("search up how to tie a tie", "search_site", {"query": "how to tie a tie"}),
    ("google how to make pancakes", "search_site", {"site": "google", "query": "how to make pancakes"}), ("find gaming chairs on amazon", "search_site", {"site": "amazon", "query": "gaming chairs"}),
    ("how's the pc doing", "system_status", {}), ("how much ram is being used", "system_status", {}),
    ("what's my cpu usage", "system_status", {}), ("is my pc hot", "system_status", {}),
    ("undo what you just did", "undo", {}), ("change it back", "undo", {}),
    ("type hello everyone", "type_text", {"value": "hello everyone"}), ("type out see you at six", "type_text", {"value": "see you at six"}),
    ("scroll down a bit", "scroll_down", {}), ("scroll up a little", "scroll_up", {}),
    ("open another tab", "new_tab", {}), ("close that tab", "close_tab", {}),
    ("reload this", "refresh_page", {}), ("refresh", "refresh_page", {}),
    ("save", "save_file", {}), ("save my work", "save_file", {}),
    ("put my pc in dark mode", "dark_mode", {}), ("switch to light mode", "dark_mode", {}),
    ("turn off the monitor", "sleep_display", {}), ("turn my screen off", "sleep_display", {}),
    ("turn the wifi off", "wifi", {}), ("toggle the wifi", "wifi", {}),
    ("what can you see on my screen", "look_screen", {}), ("read what's on my screen", "look_screen", {}),
    ("what am i looking at", "look_screen", {}), ("look at this", "look_screen", {}),
    ("open the gestures panel", "hub_open", {"section": "gestures"}), ("show me the planner", "hub_open", {"section": "planner"}),
    ("open your settings", "hub_open", {"section": "settings"}), ("open jarvis settings", "hub_open", {"section": "settings"}),
    ("add a new gesture", "record_gesture", {}), ("i want to add a gesture", "record_gesture", {}),
    ("when i do a thumbs up play my music", "add_gesture", {"gesture": "thumbs up", "command": "play my music"}),
    ("make the rock sign open spotify", "add_gesture", {"gesture": "rock", "command": "open spotify"}),
    ("change your voice to ultron", "change_voice", {"voice": "ultron"}), ("talk like edith", "change_voice", {"voice": "edith"}),
    ("use the jarvis voice", "change_voice", {"voice": "jarvis"}), ("switch to the ultron voice", "change_voice", {"voice": "ultron"}),
    ("text sarah i'm on my way", "text_send", {"to": "sarah", "message": "on my way"}), ("tell omar that i'll be late", "text_send", {"to": "omar", "message": "be late"}),
    ("send a text to mum saying happy birthday", "text_send", {"to": "mum", "message": "happy birthday"}), ("message sarah that dinner is ready", "text_send", {"to": "sarah", "message": "dinner is ready"}),
    ("restart my pc", "restart_mac", {}), ("shut down the pc", "shutdown_mac", {}),
    ("turn off my computer", "shutdown_mac", {}), ("reboot", "restart_mac", {}),
    ("show me london traffic cameras", "cameras", {"place": "london"}), ("where is the space station", "space_station", {}),
    ("directions to the airport", "directions", {"destination": "airport"}), ("how do i get to riyadh park", "directions", {"destination": "riyadh park"}),
]

# Things said near a PC that are not orders, or need thought: no rule may take them.
NOT: list[str] = [
    "it's too loud in this restaurant every time", "i love that song", "the timer on the oven is broken", "open the question of funding", "play along with it",
    "what a great song", "close to the airport", "i might open a shop", "he said to turn it up", "remind me what we talked about",
    "tell me about the ultron movie", "why is my volume so weird", "how do i set an alarm on my iphone", "the weather was awful yesterday",
    "tell me a story about a timer", "write an email about the broken screen", "how loud is a jet engine", "i got up at 6 today",
    "text is hard to read here", "play dead", "who is edith wharton", "is ultron stronger than thanos", "what's the best way to lock a bike",
    "find me a cheap flight and put it in a note", "save money for a car", "how do i restart a stuck computer", "should i shut down my pc every night",
    "i want to listen", "type of car should i buy", "when i get home remind me to eat", "when i was young we played music", "make it make sense",
    "don't restart my pc", "never shut down the computer", "what does close this mean", "can you explain full screen mode",
    "go to sleep early he said", "look at this guy go", "run a marathon", "run it by me again", "switch to something else",
    "tell me the truth", "tell him i said hi", "i need the bathroom", "i need the answer to question five", "get rid of the background in this photo",
    "undo the damage they did", "minimize the risk", "maximize profits for the store", "capture the flag rules", "message in a bottle lyrics"]

# One message, several requests: how many, and how the first one begins.
SEVERAL: list[tuple[str, list[str]]] = [
    ("open spotify and play some jazz", ["open spotify", "play some jazz"]),
    ("turn it down and dim the screen", ["turn it down", "dim the screen"]),
    ("close discord, open chrome and set a timer for 20 minutes", ["close discord", "open chrome", "set a timer for 20 minutes"]),
    ("mute and lock my pc", ["mute", "lock my pc"]),
    ("open notepad and calculator", ["open notepad", "open calculator"]),
    ("play some music and text sarah that i'm working", ["play some music", "text sarah that i'm working"]),
    ("take a screenshot then close this window", ["take a screenshot", "close this window"]),
    ("remind me to call mum at 6 and set the volume to 30", ["remind me to call mum at 6", "set the volume to 30"]),
    ("what's the weather and what's on my calendar", ["what's the weather", "what's on my calendar"]),
    ("open chrome, then search youtube for lofi, then make it full screen", ["open chrome", "search youtube for lofi", "make it full screen"]),
    ("put chrome on the left and discord on the right", ["put chrome on the left", "put discord on the right"]),
    ("set an alarm for 7 and turn off my screen", ["set an alarm for 7", "turn off my screen"]),
    ("before you lock my pc take a screenshot", ["take a screenshot", "lock my pc"]),
    ("after you open spotify play my gym playlist", ["open spotify", "play my gym playlist"]),
    ("pause the music, turn the brightness down and start a focus session", ["pause the music", "turn the brightness down", "start a focus session"]),
    ("open discord but mute the sound first", ["mute the sound", "open discord"]),
]


FRESH: list[tuple[str, str, dict]] = [
    ("bring spotify up", "open_app", {"name": "spotify"}), ("start up obs studio please", "open_app", {"name": "obs"}), ("could you get discord going", "open_app", {"name": "discord"}),
    ("open vs code", "open_app", {"name": "visual studio code"}), ("quit out of chrome", "close_app", {"name": "chrome"}), ("exit steam please", "close_app", {"name": "steam"}),
    ("make it a bit quieter", "volume_down", {}), ("i can barely hear it", "volume_up", {}), ("volume thirty", "volume_set", {"value": 30}), ("sound at 60 percent", "volume_set", {"value": 60}),
    ("shush the sound", "mute", {}), ("give me sound back", "mute", {}), ("make my screen a bit brighter", "brightness_up", {}), ("brightness down a little", "brightness_down", {}),
    ("next one", "music_next", {}), ("i don't like this song skip it", "music_next", {}), ("run that song back", "music_previous", {}), ("hold the music", "music_pause", {}),
    ("play me some kendrick lamar", "music_play_named", {"query": "kendrick lamar"}), ("play the song starboy", "music_play_named", {"query": "starboy"}), ("what song is on right now", "music_now", {}),
    ("snap a screenshot", "screenshot", {}), ("screenshot please", "screenshot", {}), ("clear my screen", "show_desktop", {}), ("put this on the right half", "snap_right", {}),
    ("lock my computer now", "lock_mac", {}), ("i'm leaving lock the pc", "lock_mac", {}), ("make that full screen", "full_screen", {}), ("close this window please", "close_window", {}),
    ("start a timer for 45 minutes", "timer_set", {"minutes": 45}), ("timer 15 minutes", "timer_set", {"minutes": 15}), ("two hour timer", "timer_set", {"minutes": 120}), ("set a pasta timer for 9 minutes", "timer_set", {"minutes": 9}),
    ("wake me at 6 45", "alarm_set", {"time": "06:45"}), ("set an alarm for 8 am tomorrow", "alarm_set", {"time": "08:00"}), ("time left on my timer", "timer_list", {}), ("stop that alarm", "timer_cancel", {}),
    ("remind me to charge my phone at 10 pm", "remind", {"title": "charge my phone", "due": "10"}), ("remind me on monday to bring my laptop", "remind", {"title": "bring my laptop", "due": "monday"}),
    ("remind me to drink water in 30 minutes", "remind", {"title": "drink water", "due": "30 minutes"}), ("anything on my calendar tomorrow", "calendar_list", {}), ("am i free tomorrow", "calendar_list", {}),
    ("got any new emails", "mail_unread", {}), ("is it cold outside", "weather", {}), ("weather tomorrow", "weather", {}), ("what's the forecast for this weekend", "weather", {}),
    ("open youtube for me", "open_site", {"site": "youtube"}), ("search youtube for study music", "search_site", {"site": "youtube", "query": "study music"}), ("google best laptops 2026", "search_site", {"site": "google", "query": "best laptops"}),
    ("how is my pc running", "system_status", {}), ("undo that please", "undo", {}), ("write hello there", "type_text", {"value": "hello there"}), ("scroll down more", "scroll_down", {}),
    ("give me a new tab", "new_tab", {}), ("save this document", "save_file", {}), ("light mode please", "dark_mode", {}), ("wifi off", "wifi", {}), ("what's this on my screen", "look_screen", {}),
    ("open your planner", "hub_open", {"section": "planner"}), ("teach you a new gesture", "record_gesture", {}), ("when i show you a peace sign mute the pc", "add_gesture", {"command": "mute the pc"}),
    ("whenever i wave open youtube", "add_gesture", {"gesture": "wave", "command": "open youtube"}), ("switch your voice to edith", "change_voice", {"voice": "edith"}), ("text mum i'll be late", "text_send", {"to": "mum", "message": "late"}),
    ("restart the computer", "restart_mac", {}), ("put discord on the left side", "place_app", {"name": "discord", "side": "left"}), ("move chrome to the right", "place_app", {"name": "chrome", "side": "right"}),
]
FRESH_NOT: list[str] = [
    "play it cool", "the next one was better", "my timer app is bad", "write a poem about rain", "make a playlist for the gym", "how do i open a jar", "get out of here", "stop it hurts",
    "is my homework due tomorrow", "what's on tv tonight", "text me when you're done", "tell sarah's mum about it", "i need to be at school by 8", "when i wave at people they ignore me",
    "bring the laundry up", "run to the shop", "switch to a better plan", "put it on the left pile", "the sound of rain", "talk like a pirate", "go to the gym", "get some sleep"]


def world() -> None:
    """Made-up apps, notes and people, so the score is the same on every machine."""
    import time
    from core.commands import words
    from core.fast import apps, notes
    apps._apps, apps._read_at = {a.lower(): f"C:/Apps/{a}.lnk" for a in APPS}, time.monotonic()
    notes.titles = lambda: ["Gym", "Groceries"]
    words.contacts = lambda: ["Sarah", "Omar Ali", "Mum"]


def _fits(want: dict, got: dict) -> bool:
    return all(str(v).lower() in str(got.get(k, "")).lower() if isinstance(v, str) else got.get(k) == v for k, v in want.items())


def score(lines) -> dict:
    from core.commands import direct, shortlist
    right, wrong, later, lost = 0, [], [], []
    for said, skill, want in lines:
        m = direct.match(said)
        if m is None:
            (later if skill in [s.name for s in shortlist.pick(said)] else lost).append(f"{said}  ({skill})")
        elif m.skill == skill and _fits(want, m.args):
            right += 1
        else:
            wrong.append(f"{said}  -> {m.skill} {m.args}, not {skill} {want}")
    return {"right": right, "wrong": wrong, "later": later, "lost": lost, "of": len(lines)}


def main() -> int:
    from core.commands import compound, direct
    world()
    halves = {"known sentences": LINES, "fresh ones": FRESH}
    bad = 0
    for name, lines in halves.items():
        r = score(lines)
        bad += len(r["wrong"])
        print(f"{name}: {r['right']}/{r['of']} at once ({r['right'] / r['of']:.0%}), {len(r['wrong'])} wrong, "
              f"{len(r['later'])} left to the model, {len(r['lost'])} the model is not even offered")
        for k in ("wrong", "later", "lost"):
            for x in r[k]:
                print(f"   {k}: {x}")
    fired = [(s, m) for s in NOT + FRESH_NOT if (m := direct.match(s))]
    print(f"not orders: {len(NOT + FRESH_NOT) - len(fired)}/{len(NOT + FRESH_NOT)} left alone")
    for s, m in fired:
        print(f"   fired: {s} -> {m.skill} {m.args}")
    cut = [(s, w, compound.split(s)) for s, w in SEVERAL]
    print(f"several in one: {sum(w == g for _s, w, g in cut)}/{len(cut)}")
    for s, w, g in cut:
        if w != g:
            print(f"   {s} -> {g}")
    return 1 if bad or fired else 0


if __name__ == "__main__":
    sys.exit(main())
