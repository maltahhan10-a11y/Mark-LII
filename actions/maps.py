"""The `maps` tool: routes, nearby places and saved destinations -- on the
hub's own map (Globe tab -> MAP), never Apple Maps unless asked for by name.

    route        "how long to the mall by bike", "directions to school"
    nearby       "coffee shops near me", "is there a pharmacy around here"
    save_place   "save 12 Baker Street as work", "save this place as gym"
    places       "what places have I saved"
    delete_place "forget my gym"
    where        "where am I"
    apple_maps   ONLY when the user says Apple Maps -- opens it on the Mac
"""
from __future__ import annotations

from urllib.parse import urlencode

from config import MACHINE
from core.opener import open_path

from actions import maps_core as mc


def _show(player, data: dict) -> None:
    """Open the Globe tab in MAP mode and draw `data` there."""
    try:
        import hub_globe
        hub_globe.request("map", data=data)
        if player is not None and hasattr(player, "show_hub"):
            player.show_hub("globe")
    except Exception as exc:
        print(f"[Maps] could not show the map: {exc}")


def maps(parameters: dict | None = None, player=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "route").strip().lower()

    if action == "route":
        dest = str(p.get("destination") or "").strip()
        if not dest:
            return "Where to?"
        r = mc.route(dest, p.get("mode") or "car", p.get("origin") or None, all_modes=True)
        if "error" not in r:
            _show(player, {"kind": "route", "route": r})
        return mc.describe_route(r)

    if action == "nearby":
        what = str(p.get("query") or "").strip()
        if not what:
            return "What should I look for?"
        res = mc.nearby(what, radius_km=float(p.get("radius_km") or 5))
        if "error" in res:
            return res["error"]
        _show(player, {"kind": "nearby", "nearby": res})
        rows = res["results"]
        if not rows:
            return f"I couldn't find any {what} within {res['radius_km']:.0f} km of {res['center']['label'].lower()}."
        top = "; ".join(f"{r['name']} ({mc.fmt_distance(r['km'] * 1000)})" for r in rows[:4])
        return (f"Nearest {what} to {res['center']['label'].lower()}: {top}. They're numbered on the map; "
                "say which one for directions.")

    if action == "recommend":
        want = str(p.get("query") or "").strip()
        res = mc.ask_places(want)
        if "error" in res:
            return res["error"]
        _show(player, {"kind": "nearby", "nearby": res})
        names = "; ".join(f"{r['name']} ({mc.fmt_distance(r['km'] * 1000)}{' -- ' + r['why'] if r.get('why') else ''})"
                          for r in res["results"][:4])
        return f"{res['answer']} {names}. They're on the map." if names else res["answer"]

    if action == "save_place":
        r = mc.save_place(str(p.get("name") or ""), str(p.get("address") or "here"))
        if "error" in r:
            return r["error"]
        _show(player, {"kind": "places"})
        return f"Saved {r['name']}: {r['address']}."

    if action == "places":
        ps = mc.places()
        if not ps:
            return "No saved places yet. Say, for example, 'save my school as <address>'."
        return "Saved places: " + "; ".join(f"{v['name']} ({v.get('address', '')})" for v in ps.values()) + "."

    if action == "delete_place":
        return "Forgotten." if mc.delete_place(str(p.get("name") or "")) else "I don't have a place by that name."

    if action == "where":
        loc = mc.location()
        how = {"device": f"from your {MACHINE}'s location", "home": "your saved Home (no live fix yet)",
               "ip": "roughly, from your internet connection"}.get(loc["source"], "")
        return f"You're at {loc['lat']:.5f}, {loc['lon']:.5f} -- {how}."

    if action == "apple_maps":
        dest = str(p.get("destination") or p.get("query") or "").strip()
        q = {"daddr": dest} if p.get("destination") else {"q": dest}
        open_path("https://maps.apple.com/?" + urlencode(q))
        return f"Opened Apple Maps for {dest}."

    return f"Unknown maps action '{action}'."
