"""JARVIS in the car: what the iPhone's CarPlay app (ios/JarvisDrive) asks for.

The car app pairs exactly like the phone app (one-time key, approved at the
Mac, device token kept as a hash) and then uses:

  GET  /api/car/state       the dash: JARVIS's state, the reactor skin, timers
                            and alarms, the agent team's mission, the last
                            words said, and the id of the last planned route.
                            ?lat=&lon= tells JARVIS where the car is, so
                            "nearest petrol" means near the car.
  POST /api/car/ask         {text} -> JARVIS's spoken answer as text (Siri's
                            "Ask JARVIS" in CarPlay, which works without any
                            CarPlay entitlement).
  POST /api/car/route       {to, lat, lon} -> a road route (OSRM -- never Apple
                            Maps) with its shape and turn-by-turn steps.
  GET  /api/car/route/last  the route JARVIS planned last ("take me to ...").
  GET  /api/car/places?q=   destination suggestions for the car's search.

Voice rides the phone app's /ws/phone-audio + /ws/phone-speaker and live
status the /ws event stream: a paired car gets nothing a paired phone hasn't.
"""
import asyncio
import sys
import time
from collections import deque

DRIVING = ("(Spoken from the car while driving: answer in one or two short spoken sentences, "
           "and don't use the screen, camera or gestures.) ")
ASK_TIMEOUT, SETTLE = 30.0, 2.5            # first words / quiet after them that ends the answer


class CarLink:
    """Watches the dashboard's broadcasts for what the car shows and says."""

    def __init__(self):
        self.state = "idle"
        self.said: deque = deque(maxlen=6)
        self._ears: list[asyncio.Queue] = []

    def observe(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "status" and msg.get("state"):
            self.state = str(msg["state"])
        elif kind == "log" and msg.get("text"):
            who = str(msg.get("speaker") or "")
            self.said.append({"who": who, "text": str(msg["text"])[:400]})
            if who == "jarvis":
                for q in self._ears:
                    q.put_nowait(str(msg["text"]))

    async def answer(self, timeout: float = ASK_TIMEOUT, settle: float = SETTLE) -> str | None:
        """Everything JARVIS says next, until it goes quiet (a tool turn can say
        "one moment" first and the answer after)."""
        q: asyncio.Queue = asyncio.Queue()
        self._ears.append(q)
        parts: list[str] = []
        try:
            parts.append(await asyncio.wait_for(q.get(), timeout))
            while True:
                parts.append(await asyncio.wait_for(q.get(), settle))
        except asyncio.TimeoutError:
            return " ".join(parts) or None
        finally:
            self._ears.remove(q)


def timers() -> list[dict]:
    """JARVIS's timers, alarms and focus sessions (shared with /api/glance)."""
    out = []
    try:
        from core import scheduler as sch
        s_ = sch.get()
        now = s_.clock()
        for it in s_.items()[:6]:
            out.append({"kind": it.kind, "label": it.label, "due": it.due, "remaining": round(it.remaining(now)),
                        "repeat": it.repeat, "paused": it.paused_left is not None, "phase": it.data.get("phase", "")})
    except Exception:
        pass
    return out


def mission() -> dict | None:
    """The agent team's current / last mission, as the car's list shows it."""
    at = sys.modules.get("plugins.agent_team")
    m = getattr(at, "M", None) or {}
    if not m.get("agents"):
        return None
    return {"title": m.get("title", ""), "phase": m.get("phase", ""), "started": m.get("started"),
            "agents": [{"name": a.get("name", ""), "role": a.get("role", ""), "status": a.get("status", ""),
                        "step": a.get("step", "")} for a in m["agents"]]}


def skin() -> str:
    sk = sys.modules.get("plugins.orb_skins")
    try:
        return sk.current(sk._CTX) if sk and sk._CTX else "mark1"
    except Exception:
        return "mark1"


def slim_route(r: dict, max_pts: int = 500, max_steps: int = 60) -> dict:
    """A route small enough for the car: the shape thinned, the steps capped."""
    line = r.get("line") or []
    if len(line) > max_pts:
        k = len(line) / (max_pts - 1)
        line = [line[int(i * k)] for i in range(max_pts - 1)] + [line[-1]]
    return {"to": r.get("to"), "mode": r.get("mode", "car"), "distance_m": r.get("distance_m"),
            "duration_s": r.get("duration_s"), "line": line, "steps": (r.get("steps") or [])[:max_steps]}


def mount(app, server, authed) -> None:
    """Add the car's endpoints to the dashboard app. `authed(req)` checks the token."""
    from fastapi import Request  # pyright: ignore[reportMissingImports]
    from fastapi.responses import JSONResponse  # pyright: ignore[reportMissingImports]
    from actions import maps_core as mc
    deny = lambda: JSONResponse({"error": "Unauthorized"}, status_code=401)
    run = lambda fn, *a: asyncio.get_running_loop().run_in_executor(None, fn, *a)

    def _fix(lat, lon) -> dict | None:
        try:
            lat, lon = float(lat), float(lon)
        except (TypeError, ValueError):
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return {"lat": lat, "lon": lon, "name": "You", "label": "Where you are"}

    @app.get("/api/car/state")
    async def car_state(req: Request, lat: str = "", lon: str = ""):
        if not authed(req):
            return deny()
        fix = _fix(lat, lon)
        if fix:
            mc.set_fix(fix["lat"], fix["lon"])
        last = mc.LAST.get("route")
        return JSONResponse({"ok": True, "state": server.car.state, "skin": skin(), "timers": timers(),
                             "mission": mission(), "said": list(server.car.said)[-4:],
                             "route_id": last[0] if last else None, "ts": time.time()})

    @app.post("/api/car/ask")
    async def car_ask(req: Request):
        if not authed(req):
            return deny()
        try:
            text = str((await req.json()).get("text") or "").strip()
        except Exception:
            text = ""
        if not text:
            return JSONResponse({"error": "Say something to ask."}, status_code=400)
        heard = asyncio.ensure_future(server.car.answer())
        await asyncio.sleep(0)                                   # listening before the question goes in
        if not server._queue_command(DRIVING + text[:2000]):
            heard.cancel()
            return JSONResponse({"error": "JARVIS is busy -- try again in a moment."}, status_code=429)
        if server._wake_callback:
            server._wake_callback()
        reply = await heard
        if reply is None:
            return JSONResponse({"ok": False, "reply": "JARVIS didn't answer in time -- is it awake on the Mac?"})
        return JSONResponse({"ok": True, "reply": reply})

    @app.post("/api/car/route")
    async def car_route(req: Request):
        if not authed(req):
            return deny()
        try:
            body = await req.json()
        except Exception:
            body = {}
        to = str(body.get("to") or "").strip()
        if not to:
            return JSONResponse({"error": "Where to?"}, status_code=400)
        dest = _fix(body.get("to_lat"), body.get("to_lon"))
        if dest:
            dest["name"] = to
        r = await run(lambda: mc.route(dest or to, "car", _fix(body.get("lat"), body.get("lon"))))
        if "error" in r:
            return JSONResponse({"ok": False, "error": r["error"]})
        return JSONResponse({"ok": True, "route": slim_route(r), "said": mc.describe_route(r)})

    @app.get("/api/car/route/last")
    async def car_route_last(req: Request):
        if not authed(req):
            return deny()
        last = mc.LAST.get("route")
        if not last:
            return JSONResponse({"ok": False})
        return JSONResponse({"ok": True, "id": last[0], "route": slim_route(last[1])})

    @app.get("/api/car/places")
    async def car_places(req: Request, q: str = "", lat: str = "", lon: str = ""):
        if not authed(req):
            return deny()
        if not q.strip():
            return JSONResponse({"ok": True, "places": []})
        rows = await run(lambda: mc.suggest(q.strip()[:120], _fix(lat, lon), 8))
        return JSONResponse({"ok": True, "places": [{k: p.get(k) for k in ("name", "label", "address", "lat", "lon")}
                                                    for p in rows]})
