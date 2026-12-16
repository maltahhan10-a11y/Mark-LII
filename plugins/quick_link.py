"""Straight to the right page: prefilled searches, directions, and sites learned from one search."""
from datetime import date

PLUGIN = {
    "name": "quick_link",
    "description": ("Open a web page or a search directly in the user's own browser, instantly. search = search a site (youtube, "
                    "google, images, news, amazon, noon, maps, wikipedia, github, reddit, spotify, netflix, weather, or a learned "
                    "site); open = a well-known site's home page; directions = Google Maps in the browser (only when they ask for "
                    "Google Maps; otherwise use maps); learn = the user just searched a site by hand and wants JARVIS to remember "
                    "how ('learn this site'); sites = what has been learned. Prefer this over browser_control for opening things."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "search | open | directions | learn | sites | forget"},
        "site": {"type": "STRING", "description": "Site name"},
        "query": {"type": "STRING", "description": "What to search for, or the destination"},
        "origin": {"type": "STRING", "description": "learn (flights): the from code they searched"},
        "destination": {"type": "STRING", "description": "learn (flights): the to code they searched"},
        "depart": {"type": "STRING", "description": "learn: YYYY-MM-DD they searched"},
        "back": {"type": "STRING", "description": "learn: return YYYY-MM-DD they searched"},
        "adults": {"type": "INTEGER", "description": "learn: passengers they searched"}}, "required": ["action"]},
}


def run(parameters: dict, player=None) -> str:
    from core.fast import apps, links as L
    act, site = str(parameters.get("action") or "search").lower(), str(parameters.get("site") or "").lower().strip()
    q = str(parameters.get("query") or "").strip()
    if act == "open":
        url = L.HOMES.get(site) or (f"https://{site}" if "." in site and " " not in site else "")
        if not url:
            return f"I don't know the address of {site}."
        apps.open_url(url)
        return f"Opened {site}."
    if act == "directions":
        apps.open_url(L.directions(q))
        return f"Directions to {q} are open."
    if act == "sites":
        got = L.sites()
        return "Learned sites: " + ", ".join(got) + "." if got else "No sites learned yet. Search one by hand, then say learn this site."
    if act == "forget":
        return f"Forgot {site}." if L.forget(site) else f"I hadn't learned {site}."
    if act == "learn":
        from actions.video_watch import front_video
        try:
            url = (front_video() or {}).get("url") or ""
            values = {"query": q, "from": parameters.get("origin"), "to": parameters.get("destination"),
                      "depart": _day(parameters.get("depart")), "back": _day(parameters.get("back")),
                      "adults": int(parameters.get("adults") or 0)}
            name, found = L.learn(url, values)
            return f"Learned {name}. Next time I can fill in {', '.join(found)} myself."
        except ValueError as exc:
            return str(exc)
    url = L.search(site or "google", q)
    if not url:
        return f"I can't search {site} by link yet. Search it once by hand, then say learn this site."
    apps.open_url(url)
    return f"Searching {site or 'Google'} for {q}."


def _day(s) -> date | None:
    try:
        return date.fromisoformat(str(s))
    except ValueError:
        return None
