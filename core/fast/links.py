"""Prefilled links: YouTube, maps, shops, weather, and any site after one search by hand.

Many sites show a search in their address without documenting it. learn() takes
the address after the user has searched once, finds the search values in it and
keeps the address with blanks in their place. fill() puts new values in.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import quote, quote_plus, unquote_plus, urlparse

STORE = Path(__file__).resolve().parents[2] / "config" / "link_templates.json"

SITES = {
    "google": "https://www.google.com/search?q={q}", "images": "https://www.google.com/search?tbm=isch&q={q}",
    "news": "https://news.google.com/search?q={q}", "youtube": "https://www.youtube.com/results?search_query={q}",
    "amazon": "https://www.amazon.sa/s?k={q}", "noon": "https://www.noon.com/saudi-en/search/?q={q}",
    "ebay": "https://www.ebay.com/sch/i.html?_nkw={q}", "maps": "https://www.google.com/maps/search/{q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}", "github": "https://github.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}", "x": "https://x.com/search?q={q}", "twitter": "https://x.com/search?q={q}",
    "spotify": "spotify:search:{q}", "netflix": "https://www.netflix.com/search?q={q}",
    "weather": "https://www.google.com/search?q=weather+{q}", "translate": "https://translate.google.com/?sl=auto&text={q}",
    "pinterest": "https://www.pinterest.com/search/pins/?q={q}", "tiktok": "https://www.tiktok.com/search?q={q}",
}
HOMES = {
    "youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
    "google docs": "https://docs.google.com", "google drive": "https://drive.google.com", "github": "https://github.com",
    "chatgpt": "https://chatgpt.com", "netflix": "https://www.netflix.com", "amazon": "https://www.amazon.sa",
    "noon": "https://www.noon.com/saudi-en/", "twitter": "https://x.com", "x": "https://x.com", "reddit": "https://www.reddit.com",
    "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com", "tiktok": "https://www.tiktok.com",
    "linkedin": "https://www.linkedin.com", "wikipedia": "https://www.wikipedia.org", "claude": "https://claude.ai",
    "google maps": "https://www.google.com/maps", "google calendar": "https://calendar.google.com",
    "google classroom": "https://classroom.google.com", "twitch": "https://www.twitch.tv", "whatsapp web": "https://web.whatsapp.com",
}


def directions(destination: str, origin: str = "", mode: str = "driving") -> str:
    url = f"https://www.google.com/maps/dir/?api=1&destination={quote_plus(destination)}&travelmode={mode}"
    return url + (f"&origin={quote_plus(origin)}" if origin else "")


def search(site: str, query: str) -> str | None:
    """A search address on a known or learned site, or None."""
    key = re.sub(r"\.(com|net|org|sa)$", "", str(site or "").lower().strip())
    if key in SITES:
        enc = quote if key in ("spotify", "maps") else quote_plus
        return SITES[key].format(q=enc(query))
    return fill(key, {"query": query})


# ── learned sites ──────────────────────────────────────────────────────────
def _learned() -> dict:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_DATES = {"iso": "%Y-%m-%d", "compact": "%Y%m%d", "short": "%y%m%d", "dmy": "%d-%m-%Y", "dmy/": "%d/%m/%Y", "mdy/": "%m/%d/%Y",
          "dmy8": "%d%m%Y", "dMon": "%d-%b-%Y"}


def site_name(url: str) -> str:
    host = (urlparse(url).hostname or "").removeprefix("www.")
    parts = host.split(".")
    return parts[-2] if len(parts) > 1 and len(parts[-2]) > 3 else parts[0]


def learn(url: str, values: dict) -> tuple[str, list[str]]:
    """Keep `url` as a template. Returns (site, the blanks found). Raises ValueError when none are."""
    if not re.match(r"https://", url):
        raise ValueError("I can only learn https addresses.")
    if re.search(r"(checkout|payment|/pay\b|/book/|token=|session=|password)", url, re.I):
        raise ValueError("That address belongs to a payment or a login, so I won't keep it.")
    out, found = url.replace("{", "%7B").replace("}", "%7D"), []
    for name, v in values.items():
        if v in (None, "", 0):
            continue
        if isinstance(v, date):
            tries = [(v.strftime(f), f"{{{name}:{k}}}") for k, f in _DATES.items()]
            tries += [(quote(a, safe=""), b) for a, b in tries if "/" in a]
        elif isinstance(v, int):
            # A bare number is everywhere: only where its own name says so.
            m = re.search(rf"((?:{name}|{name[:-1]}|adt|pax|passengers?)s?[=:/-]){v}\b", out, re.I)
            if m:
                out = out[:m.end(1)] + f"{{{name}}}" + out[m.end():]
                found.append(name)
            continue
        else:
            s = str(v)
            tries = [(quote_plus(s), f"{{{name}:plus}}"), (quote(s), f"{{{name}}}"), (s.lower(), f"{{{name}:lower}}"),
                     (quote_plus(s.lower()), f"{{{name}:lowerplus}}"), (s.replace(" ", "-").lower(), f"{{{name}:dash}}")]
        for have, blank in tries:
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(have)}(?![A-Za-z0-9])")
            if have and pat.search(out):
                out = pat.sub(lambda _m: blank, out)
                found.append(name)
                break
    if not found:
        raise ValueError("I couldn't find your search in that address, so this site can't be opened by link.")
    key = site_name(url)
    d = _learned()
    d[key] = {"template": out, "blanks": found, "learned": date.today().isoformat()}
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(d, indent=1), encoding="utf-8")
    return key, found


def fill(site: str, values: dict) -> str | None:
    """The learned address for `site` with these values, or None if it was never learned or one is missing."""
    got = _learned().get(str(site).lower())
    if not got:
        return None
    missing = [b for b in got["blanks"] if values.get(b) in (None, "")]
    if missing:
        return None

    def put(m: re.Match) -> str:
        v, how = values.get(m[1]), m[2] or ""
        if isinstance(v, date):
            return quote(v.strftime(_DATES.get(how, "%Y-%m-%d")), safe="-")
        s = str(v)
        return {"plus": quote_plus(s), "lower": quote(s.lower()), "lowerplus": quote_plus(s.lower()),
                "dash": quote(s.lower().replace(" ", "-"))}.get(how, quote(s))
    return re.sub(r"\{(\w+)(?::([\w/]+))?\}", put, got["template"])


def forget(site: str) -> bool:
    d = _learned()
    if d.pop(str(site).lower(), None) is None:
        return False
    STORE.write_text(json.dumps(d, indent=1), encoding="utf-8")
    return True


def sites() -> list[str]:
    return sorted(_learned())


def readable(url: str) -> str:
    return unquote_plus(url)
