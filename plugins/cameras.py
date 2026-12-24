"""Public live cameras on the globe: "show London traffic cameras", "fly to Tokyo"."""
PLUGIN = {
    "name": "cameras",
    "description": ("Official public cameras on JARVIS's globe. show = open the cameras around a city (London, Sydney and New South Wales, "
                    "Austin, California, Finland, Singapore; more with a free Windy key); fly = just move the globe to a place; border = the "
                    "Saudi customs land-port cameras, on ZATCA's own page; street = street-level photos of a place; where = which cities have "
                    "cameras; close = put them away."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "show | fly | border | street | where | close"},
        "place": {"type": "STRING", "description": "City or place"}}, "required": ["action"]},
}


def run(parameters: dict, player=None) -> str:
    from actions import cameras as cam, maps_core as mc
    from core.fast import apps
    from hub_globe import request
    act, place = str(parameters.get("action") or "show").lower(), str(parameters.get("place") or "").strip()
    if act == "close":
        request("cameras", list=[], place="")
        return "Cameras closed."
    if act == "where":
        return "There are official cameras in " + ", ".join(cam.CITIES) + "."
    if act == "border":
        apps.open_url(cam.BORDER_PAGE)
        return "The customs port cameras are open on ZATCA's page."
    found = mc.geocode(place) if place else [mc.location()]
    if not found:
        return f"I can't find a place called {place}."
    lat, lon = found[0]["lat"], found[0]["lon"]
    if player is not None:
        player.show_hub("globe")
    if act == "street":
        apps.open_url(f"https://api.panoramax.xyz/#focus=map&map=17/{lat:.5f}/{lon:.5f}")
        return f"Street photos around {place} are open."
    if act == "fly":
        request("focus", target=f"{lat},{lon}")
        return f"Flying to {place}."
    got = cam.near(lat, lon)
    request("cameras", list=got[:300], place=place.title(), lat=lat, lon=lon)
    if not got:
        return f"I found no official public cameras near {place}. There are some in {', '.join(cam.CITIES[:5])}."
    return f"{len(got)} cameras around {place}."
