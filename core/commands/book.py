"""Every skill. One call to S() each: name, what it does, tool, fixed arguments, arguments, phrases."""
from __future__ import annotations

import re

from config import for_this_machine, is_windows
from core.commands.registry import Arg, Skill

SKILLS: list[Skill] = []


def _here(phrase: str) -> str:
    """An example the way somebody at a PC would say it."""
    return re.sub(r"\bsafari\b", "chrome", re.sub(r"\bxcode\b", "word", re.sub(r"\bmac\b", "pc", phrase)))


def S(name, about, tool, fixed=None, args=(), say=(), reply="sound", rename=None):
    if is_windows():
        about, say = for_this_machine(about).replace("Cmd-Z", "Ctrl+Z"), [_here(p) for p in say]
    SKILLS.append(Skill(name, about, tool, fixed or {}, tuple(args), tuple(say), reply, rename or {}))


def T(name, about="", need=True):
    return Arg(name, about, "text", (), need)


def N(name, about="", need=True):
    return Arg(name, about, "number", (), need)


def C(name, *choices, about="", need=True):
    return Arg(name, about, "choice", choices, need)


_SET = "computer_settings"


def _setting(name, about, *say, action="", args=(), **kw):
    S(name, about, _SET, {"action": action or name}, args, say, **kw)


# ── apps and windows ───────────────────────────────────────────────────────
S("open_app", "Open an app on the Mac", "mac_app", {"action": "open"}, [T("name", "the app")],
  ["open safari", "launch spotify", "start xcode", "bring up calculator", "افتح سفاري"])
S("close_app", "Quit a named app", "mac_app", {"action": "close"}, [T("name", "the app")],
  ["close notes", "quit spotify", "shut down chrome", "exit safari"])
S("hide_app", "Hide a named app's windows", "mac_app", {"action": "hide"}, [T("name", "the app")], ["hide discord", "hide safari"])
S("list_open_apps", "Say which apps are open", "mac_app", {"action": "list"}, (), ["what apps are open", "what's running"], "answer")
S("place_app", "Put a named app on the left or right half of the screen", "mac_app", {"action": "place"}, [T("name", "the app"), C("side", "left", "right")],
  ["put chrome on the left", "move discord to the right side"])
if not is_windows():                                 # Shortcuts are Apple's; on a PC the same wish is a routine
    S("run_shortcut", "Run one of the user's Apple Shortcuts", "mac_app", {"action": "shortcut"}, [T("name", "the Shortcut's name")],
      ["run my leaving home shortcut", "run the shortcut battery saver"])
_setting("close_window", "Close the front window", "close this window", "close the window")
_setting("full_screen", "Make the front window full screen", "full screen", "make it full screen", "exit full screen")
_setting("minimize", "Minimise the front window", "minimize this", "minimise the window")
_setting("maximize", "Make the front window as big as possible", "maximize this window", "make the window bigger")
_setting("snap_left", "Put the window on the left half", "snap this left", "put it on the left side")
_setting("snap_right", "Put the window on the right half", "snap this right", "put it on the right half")
_setting("show_desktop", "Show the desktop", "show my desktop", "show the desktop")
_setting("switch_window", "Switch to the previous app", "switch window", "go to the last app")

# ── sound, screen, system ──────────────────────────────────────────────────
_setting("volume_up", "Turn the sound up a little", "turn it up", "volume up", "make it louder", "louder", "sesi biraz aç")
_setting("volume_down", "Turn the sound down a little", "turn it down", "volume down", "quieter", "lower the volume", "اخفض الصوت")
_setting("volume_set", "Set the volume to an exact percent", "set the volume to 40", "volume 70 percent",
         args=[N("value", "0 to 100")])
_setting("mute", "Mute or unmute the sound", "mute", "silence the sound", "unmute", "sesi kapat")
_setting("brightness_up", "Make the screen brighter", "brightness up", "make the screen brighter")
_setting("brightness_down", "Dim the screen", "dim the screen", "brightness down", "the screen is too bright")
_setting("dark_mode", "Switch between dark and light mode", "dark mode", "switch to light mode")
_setting("screenshot", "Take a screenshot", "take a screenshot", "screenshot this")
_setting("sleep_display", "Turn the display off", "turn off the screen", "sleep the display")
_setting("wifi", "Turn Wi-Fi off or on", "turn off the wifi", "toggle wifi", action="toggle_wifi")
_setting("restart_mac", "Restart the Mac", "restart my mac", "reboot the computer", action="restart")
_setting("shutdown_mac", "Shut the Mac down", "shut down my mac", "turn off the computer", action="shutdown")
S("lock_mac", "Lock the Mac", "guardian", {"action": "lock"}, (), ["lock my mac", "lock the screen", "i'm stepping away, lock it", "secure the mac", "ekranı kilitle"])
S("unlock_mac", "Unlock the Mac after the guardian locked it", "guardian", {"action": "unlock"}, (), ["unlock my mac", "let me back in"], "answer")
S("system_status", "Battery, processor, memory and temperature", "system_status", {}, (),
  ["how's my battery", "what's my cpu at", "how much ram am i using", "battery status"], "answer")
S("system_report", "Report on how the whole computer is doing", "system_status", {"report": True}, (),
  ["how's my pc doing", "system report", "status report", "run a system check", "how is the computer doing", "edith, status"], "answer")
S("undo", "Take back the last thing JARVIS changed", "undo", {"action": "undo"}, (), ["undo that", "put it back the way it was", "revert that"], "answer")

# ── keys and pages ─────────────────────────────────────────────────────────
_setting("copy", "Copy what is selected", "copy this", "copy that")
_setting("paste", "Paste", "paste it", "paste here")
_setting("undo_typing", "Undo the last edit in the front app (Cmd-Z)", "cmd z that typing", "undo my typing", action="undo")
_setting("save_file", "Save the front document", "save this", "save the file", action="save")
_setting("select_all", "Select everything", "select all")
_setting("type_text", "Type words at the cursor", "type hello world", "write my email address here", args=[T("value", "exactly what to type")])
_setting("scroll_up", "Scroll up", "scroll up")
_setting("scroll_down", "Scroll down", "scroll down", "keep scrolling")
_setting("new_tab", "Open a new browser tab", "new tab", "open a new tab")
_setting("close_tab", "Close the browser tab", "close this tab")
_setting("next_tab", "Go to the next tab", "next tab")
_setting("prev_tab", "Go to the previous tab", "previous tab")
_setting("go_back", "Go back a page", "go back", "previous page")
_setting("refresh_page", "Reload the page", "refresh the page", "reload")
_setting("zoom_in", "Zoom in", "zoom in", "make the text bigger")
_setting("zoom_out", "Zoom out", "zoom out")

# ── music and video ────────────────────────────────────────────────────────
S("music_play", "Start the music again", "media", {"action": "play"}, (), ["play music", "resume the music", "play some music"])
S("music_pause", "Pause the music", "media", {"action": "pause"}, (), ["pause the music", "stop the music", "pause"])
S("music_next", "Skip to the next song", "media", {"action": "next"}, (), ["next song", "skip this song", "skip"])
S("music_previous", "Go back to the last song", "media", {"action": "previous"}, (), ["previous song", "go back a song"])
S("music_play_named", "Play a song, artist or playlist by name", "media", {"action": "play_named"}, [T("query", "song, artist or playlist")],
  ["play blinding lights", "play my gym playlist", "put on some fairuz"])
S("music_now", "Say what song is playing", "media", {"action": "now_playing"}, (), ["what song is this", "what's playing"], "answer")
S("youtube_play", "Find and play a YouTube video", "youtube_video", {"action": "play"}, [T("query", "the video")],
  ["play relaxing rain on youtube", "play the mkbhd m5 video", "put a lofi video on"])
S("video_question", "Answer about the video now on screen", "watch", {"action": "ask"}, [T("question", "in the user's words")],
  ["what's this video about", "what did he just say", "summarise this video"], "answer")

# ── the web ────────────────────────────────────────────────────────────────
S("open_site", "Open a website's home page", "quick_link", {"action": "open"}, [T("site", "site name or address")],
  ["open youtube", "go to youtube.com", "open gmail", "open github"])
S("search_site", "Search one site, or Google, in the browser", "quick_link", {"action": "search"},
  [T("site", "youtube, google, amazon, noon, images, news...", False), T("query", "what to search for")],
  ["search amazon for headphones", "look for lofi on youtube", "google the weather in paris", "open google and search for coffee near me"])
S("web_answer", "Look something up and answer aloud: news, facts, prices, scores", "web_search", {"mode": "search"}, [T("query", "the question")],
  ["who won the champions league", "look up the price of the m5 macbook", "what's the latest on the mars rover", "search the web for m5 benchmarks"], "answer")
S("news", "The latest headlines, on a topic or in general", "web_search", {"mode": "news"}, [T("query", "topic, or top world news")],
  ["what's in the news", "any news about apple"], "answer")
S("flights", "Search flights with the route and dates filled in", "flights", {}, [T("request", "the whole request, word for word")],
  ["flights from riyadh to dubai next thursday", "find me a flight to london", "search flights to cairo tomorrow for two"], "answer")
S("learn_site", "Remember how to search the site that is open", "quick_link", {"action": "learn"},
  [T("query", "what they searched for", False), T("origin", "", False), T("destination", "", False)], ["learn this site", "remember how to search this website"], "answer")

# ── notes, reminders, calendar, mail ───────────────────────────────────────
_N = "apple_notes"
S("note_open", "Open a note that already exists", _N, {"action": "open_note"}, [T("title", "the note")],
  ["open my gym note", "show me the groceries note", "pull up my physics notes"])
S("note_new", "Make a new note", _N, {"action": "create_note"}, [T("title", "short title"), T("body", "the text", False)],
  ["make a new note called ideas", "take a note: call the dentist", "note down that the wifi code is 1234"])
S("note_add", "Add text to the end of an existing note", _N, {"action": "append_note"}, [T("title", "the note"), T("text", "what to add")],
  ["add milk to my groceries note", "add bench press 80 kilos to the gym note", "put eggs on my shopping note"], rename={"text": "body"})
S("note_read", "Read a note aloud", _N, {"action": "read_note"}, [T("title", "the note")], ["read my gym note", "what does my ideas note say"], "answer")
S("note_search", "Find notes about something", _N, {"action": "search_notes"}, [T("query", "what about")], ["find my notes about physics", "search my notes for passwords"], "answer")
_R = "apple_reminders"
S("remind", "Add a reminder or to-do, with a time if given", _R, {"action": "add"},
  [T("title", "what to do"), T("due", "the time in the user's words, like tomorrow 6 pm", False)],
  ["remind me to call mum at 6", "remind me to pay rent on friday", "add buy milk to my to-do list"])
S("reminders_list", "Read the reminders that are coming up", _R, {"action": "list"}, (), ["what are my reminders", "what's on my to-do list"], "answer")
S("reminder_done", "Tick off a reminder", _R, {"action": "complete"}, [T("query", "which one")], ["mark pay rent as done", "i finished the laundry, tick it off"])
S("calendar_list", "Say what is on the calendar", "apple_native", {"action": "calendar_events"}, [N("days_ahead", "how many days", False)],
  ["what's on my calendar", "what do i have tomorrow", "am i free this week"], "answer")
S("calendar_add", "Put an event in the calendar", "apple_native", {"action": "calendar_create"},
  [T("title", "the event"), T("start_date", "when, in the user's words")], ["add dentist on tuesday at 4 to my calendar", "schedule a meeting with omar tomorrow at 10"])
S("mail_unread", "Say what new email there is", "apple_native", {"action": "mail_unread"}, (), ["any new emails", "check my mail", "read my unread email"], "answer")

# ── messages and calls ─────────────────────────────────────────────────────
S("text_send", "Send a text message the user has worded", "imessage", {"action": "send"}, [T("to", "who"), T("message", "the words to send")],
  ["text sarah i'm running late", "message omar that i'm outside", "tell mum i'll be home at 7"])
S("text_read", "Read the latest messages from somebody", "imessage", {"action": "latest"}, [T("contact", "who", False)],
  ["read my last message", "what did omar text me", "any new messages"], "answer")

# ── time ───────────────────────────────────────────────────────────────────
S("timer_set", "Start a countdown timer", "timer", {"action": "set"}, [N("minutes", "", False), N("seconds", "", False), T("label", "what for", False)],
  ["set a timer for 10 minutes", "pasta timer 8 minutes", "timer 30 seconds"])
S("alarm_set", "Set an alarm for a time of day", "timer", {"action": "alarm"},
  [T("time", "like 7:30 am"), C("repeat", "once", "daily", "weekdays", "weekends", need=False)], ["wake me at 7", "alarm for 6:45 on weekdays"])
S("timer_list", "Say how long is left on timers and alarms", "timer", {"action": "list"}, (), ["how long left", "what timers do i have"], "answer")
S("timer_cancel", "Cancel a timer or alarm", "timer", {"action": "cancel"}, [T("label", "which one", False)], ["cancel the timer", "stop the alarm"])
S("focus_start", "Start a focus session", "timer", {"action": "focus_start"}, (), ["focus mode", "start a pomodoro", "help me study"])
S("focus_stop", "End the focus session", "timer", {"action": "focus_stop"}, (), ["stop focus", "end the focus session"])
S("routine_run", "Run one of the user's own routines", "routine", {"action": "run"}, [T("name", "the routine")], ["study mode", "morning mode", "good night routine"], "answer")

# ── places, weather, world ─────────────────────────────────────────────────
S("weather", "The weather now or soon, somewhere", "weather_report", {}, [T("city", "city, or here", False)],
  ["what's the weather", "weather in riyadh", "do i need a jacket today", "is it going to rain tomorrow", "hava nasıl", "كيف الطقس اليوم"], "answer")
S("directions", "How to get somewhere and how long it takes", "maps", {"action": "route"},
  [T("destination", "where to"), C("mode", "car", "walk", "bike", "plane", need=False)], ["how long to get home", "directions to the airport", "take me to khobar corniche"], "answer")
S("nearby", "Find places near the user", "maps", {"action": "nearby"}, [T("query", "what kind of place")], ["coffee near me", "nearest gas station"], "answer")
S("planes_overhead", "Say which planes are overhead", "world", {"action": "overhead"}, (), ["what planes are above me", "what's that plane"], "answer")
S("track_flight", "Follow one flight by its number", "world", {"action": "track"}, [T("callsign", "like EK202")], ["track flight EK202", "where is SV1020"], "answer")
S("earthquakes", "Recent earthquakes", "world", {"action": "quakes"}, (), ["any earthquakes today"], "answer")
S("space_station", "Where the space station is", "world", {"action": "iss"}, (), ["where is the iss", "where is the space station right now"], "answer")
S("globe", "Show the globe", "world", {"action": "show"}, (), ["show me the globe", "open the world map"])
S("fly_to", "Move the globe to a place", "cameras", {"action": "fly"}, [T("place", "city or country")], ["fly to tokyo", "show me paris on the globe"])
S("cameras", "Show public live cameras in a city on the globe", "cameras", {"action": "show"}, [T("place", "city")],
  ["show london traffic cameras", "open the cameras in austin", "show me live cameras in tokyo"])
S("home_on", "Turn a smart-home device on", "home_assistant", {"action": "turn_on"}, [T("entity_id", "the device, in the user's words")], ["turn on the living room light"])
S("home_temperature", "Set the thermostat", "home_assistant", {"action": "set_temperature"},
  [N("temperature", "degrees"), T("entity_id", "the device", False)], ["set the thermostat to 21", "make it 23 degrees in here"])
S("home_off", "Turn a smart-home device off", "home_assistant", {"action": "turn_off"}, [T("entity_id", "the device, in the user's words")], ["turn off the kitchen lights"])

# ── JARVIS himself ─────────────────────────────────────────────────────────
S("hub_open", "Open JARVIS's dashboard, at a section if named", "hub_control", {"action": "open"}, [T("section", "", False)], ["show the hub", "open your settings", "show me your skills"])
S("hub_close", "Close JARVIS's dashboard", "hub_control", {"action": "close"}, (), ["hide the hub", "close the dashboard"])
S("orb_hide", "Hide the floating orb", "orb_control", {"action": "hide"}, (), ["hide yourself", "hide the orb"])
S("orb_show", "Show the floating orb", "orb_control", {"action": "show"}, (), ["come back", "show the orb"])
S("core_open", "Open JARVIS's reactor core up into its layers", "reactor_show", {"action": "open"}, (), ["show me the core", "open up the core", "explode the reactor"])
S("core_close", "Put JARVIS's reactor core back together", "reactor_show", {"action": "close"}, (), ["close the core", "put the core back together", "assemble the reactor"])
S("look_screen", "Look at the screen and answer about it", "screen_process", {"angle": "screen"}, [T("text", "the question", False)],
  ["what's on my screen", "look at my screen", "what does this error mean"], "answer")
S("look_camera", "Look through the camera and answer", "screen_process", {"angle": "camera"}, [T("text", "the question", False)], ["what am i holding", "how do i look"], "answer")
S("close_camera", "Close the camera view", "close_camera", {}, (), ["close the camera"])
S("selected_text", "Explain, translate or summarise the selected text", "highlight", {"action": "read"}, [T("question", "what they want done")],
  ["explain what i highlighted", "translate this", "what does this word mean"], "answer")
S("who_am_i", "Recognise the person at the camera", "face_id", {"action": "whoami"}, (), ["who am i", "do you recognise me", "what do you know about me"], "answer")
S("scan_faces", "Say who is in front of the camera", "face_id", {"action": "scan"}, (), ["who's here", "scan the room for faces"], "answer")
S("voice_only_me", "Listen only to the user's voice", "voice_lock", {"action": "on"}, (), ["only listen to me", "only listen to my voice"])
S("voice_everyone", "Listen to everyone", "voice_lock", {"action": "off"}, (), ["listen to everyone again"])
S("add_gesture", "Make a hand gesture run a command", "my_gestures", {"action": "add"}, [T("gesture", "the hand sign"), T("command", "what it should do")],
  ["when i give a thumbs up play my music", "make the rock sign open spotify"], "answer")
S("list_gestures", "Say which gestures the user has made", "my_gestures", {"action": "list"}, (), ["what gestures do i have", "list my gestures"], "answer")
S("hand_mouse_on", "Let the user's hand move the mouse", "my_gestures", {"action": "mouse_on"}, (),
  ["turn on the hand mouse", "hand mouse on", "let me use my hand as a mouse", "be my mouse"])
S("hand_mouse_off", "Stop the hand moving the mouse", "my_gestures", {"action": "mouse_off"}, (), ["turn off the hand mouse", "hand mouse off", "stop the hand mouse"])
S("remove_gesture", "Remove a gesture the user made", "my_gestures", {"action": "remove"}, [T("gesture", "which")], ["remove my thumbs up gesture"], "answer")
S("record_gesture", "Open the Gestures panel to record a new one", "my_gestures", {"action": "record"}, (), ["add a gesture", "add a new gesture", "record a new gesture", "teach you a new gesture"], "answer")
S("change_voice", "Switch between the Jarvis, Edith and Ultron voices", "change_voice", {}, [C("voice", "jarvis", "edith", "ultron", about="which voice")],
  ["use the ultron voice", "switch to edith", "change your voice to jarvis"], "answer")
S("learn_gestures", "Learn the user's hand gestures", "gesture_learn", {"action": "learn"}, (), ["learn my gestures"], "answer")
S("self_check", "Check that all of JARVIS is working", "self_dev", {"action": "status"}, (), ["run a diagnostic on yourself", "is everything working"], "answer")
S("remember", "Remember a lasting fact about the user", "save_memory", {"category": "notes"}, [T("key", "two or three words"), T("value", "the fact")],
  ["remember that my locker is 214", "remember i'm allergic to nuts"])
S("recall", "Say something the user asked to be remembered", "recall_memory", {}, [T("query", "what about")], ["what's my locker number", "what did i tell you about my car"], "answer")
S("journal", "Say what was done or talked about on a day", "journal", {"action": "recall"}, [T("when", "like yesterday")], ["what did we do yesterday"], "answer")
S("goodbye", "Shut JARVIS himself down", "shutdown_jarvis", {}, (), ["shut yourself down", "goodbye jarvis, you can close"])

# ── files and making things ────────────────────────────────────────────────
S("file_open", "Find and open a file or folder by rough name", "file_controller", {"action": "open"}, [T("name", "the file")], ["open my essay", "open my downloads folder"])
S("files_tidy", "Sort a messy folder into groups", "file_controller", {"action": "organize"}, [C("path", "downloads", "desktop", "documents")], ["tidy up my downloads folder"], "answer")
S("write_document", "Write a report, essay, letter or slides as a file", "create_document", {"action": "document"},
  [T("brief", "what it is about, with every detail given"), C("kind", "docx", "pptx", "xlsx", "md", need=False)], ["write me a report on solar panels"], "answer")
S("make_image", "Make a picture from a description", "create_document", {"action": "image"}, [T("prompt", "the picture")], ["draw me a poster of a lion"], "answer")
S("write_code", "Write a small program", "code_helper", {"action": "build"}, [T("description", "what it should do")], ["code me a calculator in python"], "answer")
S("big_task", "Anything needing several different steps, research, planning, or clicking through an app or site", "agent", {}, [T("goal", "the whole request")],
  ["plan my trip to japan", "find three laptops under 4000 and put them in a note", "fill in this form with my details", "go through the settings and turn off notifications for tiktok"], "answer")
