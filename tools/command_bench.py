"""Which model should pick the skill? The same sentences for each, scored the same way.

    python -m tools.command_bench apple
    python -m tools.command_bench gemma

Right = the right tool (and, where listed, the right argument). Wrong fire = it
would have done something nobody asked for, which is worse than declining.
"""
import resource
import statistics
import sys
import time

from brain.bench import COMMANDS, NEGATIVES
from core.commands import picker, registry, shortlist

SAME = {"open_app": {"mac_app", "quick_link"}, "browser_control": {"quick_link", "mac_app"}, "send_message": {"imessage"},
        "screen_agent": {"screen_process"}, "reminder": {"apple_reminders"}, "computer_control": {"computer_settings"},
        "weather_report": {"weather_report"}, "hub_control": {"hub_control", "orb_control"}}
# (sentence, skill, argument, words its value must contain)
ARGS = [("add milk to my groceries note", "note_add", "text", "milk"), ("add milk to my groceries note", "note_add", "title", "groceries"),
        ("open my gym note", "note_open", "title", "gym"), ("set a timer for 12 minutes for the pasta", "timer_set", "minutes", "12"),
        ("text Sarah that I'm running late", "text_send", "to", "sarah"), ("text Sarah that I'm running late", "text_send", "message", "late"),
        ("remind me to call the dentist tomorrow at 4", "remind", "due", "4"), ("set the volume to 35", "volume_set", "value", "35"),
        ("search amazon for a usb c hub", "search_site", "site", "amazon"), ("how long would it take to drive to khobar corniche", "directions", "destination", "corniche"),
        ("play the weeknd", "music_play_named", "query", "weeknd"), ("show me the traffic cameras in london", "cameras", "place", "london"),
        ("plan a weekend in abha and save it as a note", "big_task", "goal", "abha"), ("what's 18 percent of 250", "question", "", ""),
        ("make a note called shopping with eggs and bread", "note_new", "title", "shopping"), ("wake me up at 6:45 on weekdays", "alarm_set", "time", "6:45")]


def run(by: str) -> dict:
    picker.backend(by).warm()
    picker.backend(by).pick("warm up", shortlist.pick("open notes"))
    right = fired = 0
    ms, misses = [], []

    def ask(said):
        t = time.perf_counter()
        try:
            return picker.choose(said, shortlist.pick(said), by=by)
        except registry.BadCall as exc:
            return picker.Choice(f"bad: {exc}", {})
        finally:
            ms.append((time.perf_counter() - t) * 1000)
    for said, want in COMMANDS:
        want = want if isinstance(want, tuple) else (want,)
        ok = set().union(*[{w} | SAME.get(w, set()) for w in want])
        c = ask(said)
        s = registry.get(c.skill)
        if s is not None and s.tool in ok:
            right += 1
        else:
            fired += s is not None
            misses.append(f"{said} -> {c.skill} {c.args}")
    quiet = 0
    for said in NEGATIVES:
        c = ask(said)
        if registry.get(c.skill) is None or c.skill in ("web_answer", "big_task", "flights"):
            quiet += 1
        else:
            fired += 1
            misses.append(f"[not a command] {said} -> {c.skill} {c.args}")
    good = 0
    for said, skill, arg, has in ARGS:
        c = ask(said)
        if c.skill == skill and (not arg or has in str(c.args.get(arg, "")).lower()):
            good += 1
        else:
            misses.append(f"[argument] {said} -> {c.skill} {c.args}")
    ms.sort()
    return {"by": by, "commands": f"{right}/{len(COMMANDS)}", "left alone": f"{quiet}/{len(NEGATIVES)}", "arguments": f"{good}/{len(ARGS)}",
            "wrong fires": fired, "ms typical": round(statistics.median(ms)), "ms slow": round(ms[int(len(ms) * .95)]),
            "peak MB": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6), "misses": misses}


if __name__ == "__main__":
    r = run(sys.argv[1] if len(sys.argv) > 1 else "apple")
    for m in r.pop("misses"):
        print("  ", m)
    print(r)
