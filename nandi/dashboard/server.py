"""The dashboard server (Phase 7, D3): FastAPI on 127.0.0.1, read-only but for two switches.

``python -m nandi dashboard`` runs it as its own process, so it keeps working (and can say so)
when Nandi, Ollama or a dependency is down.

Access, all local:

* It binds to ``127.0.0.1`` only, and the ``Host`` header must name this machine (blocks DNS
  rebinding, as ``nandi.service.server`` does).
* A request carrying an ``Origin`` header other than the dashboard's own is refused, so no
  other web page can read it.
* Everything is read-only except two routes: ``POST /api/chat`` sends what you type to Nandi's
  own service (``nandi.dashboard.service``), and ``POST /api/voice/mute`` mutes or unmutes the
  microphone of the running voice process (``nandi.dashboard.voice``). Both need the session
  cookie, a JSON body and the ``X-Nandi-Dashboard`` header, which a page on another origin
  can't send without the browser asking first (and that ask is refused by the Origin check).
* Sign-in: the command opens ``/?code=<one-time code>``; the server swaps the code for an
  ``HttpOnly``, ``SameSite=Strict`` session cookie and redirects to the bare URL, so the code
  doesn't stay in the address bar. The code works for this server's lifetime (like Jupyter's
  token) and is also kept in ``data/run/dashboard.json`` so running the command again opens
  the running dashboard instead of starting a second one.

Live updates: ``/api/stream`` is Server-Sent Events. The server tails new rows of the
telemetry store every ``poll`` seconds and sends them as one ``update`` message; the message
id is a cursor (``e:<event>,s:<span>,h:<health>,l:<log>``), so a browser that reconnects
with ``Last-Event-ID`` gets exactly what it missed. ``/api/voice/stream`` sends the voice
process's live levels and mute (about ten a second while voice runs); they are never stored.
"""

import asyncio
import hmac
import json
import math
import secrets
import time
from pathlib import Path

from ..redact import redact_value
from . import data
from .service import ServiceClient
from .voice import VoiceLink

_LOCAL_NAMES = {"127.0.0.1", "localhost", "[::1]"}
_COOKIE = "nandi_dashboard"
_MAX_SSE = 16
_MAX_POST_BYTES = 65_536
_SESSION_TTL = 86400
_MAX_SESSIONS = 64
STATIC_DIR = Path(__file__).parent / "static"


def _host_name(header: str) -> str:
    h = (header or "").strip().lower()
    if h.startswith("["):
        end = h.find("]")
        if end < 0:
            return ""
        rest = h[end + 1:]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return ""
        return h[:end + 1]
    if ":" in h:
        host, port = h.rsplit(":", 1)
        return host if port.isdigit() else ""
    return h


def _apply_security_headers(resp) -> None:
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Nandi-Dashboard-Server"] = "1"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def create_app(stores: data.Stores, code: str, *, port: int, poll: float = 0.5,
               interval_secs: float = 300, static_dir: Path | None = None,
               service: "ServiceClient | None" = None, voice: "VoiceLink | None" = None):
    from fastapi import FastAPI, HTTPException, Query, Request
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
    from fastapi.staticfiles import StaticFiles
    from sse_starlette.sse import EventSourceResponse
    from starlette.concurrency import run_in_threadpool

    # Per-browser session tokens with TTL, plus simple rate limiting on wrong sign-in codes.
    sessions: dict[str, float] = {}
    bad_codes: list[float] = []
    sse_slots = asyncio.Semaphore(_MAX_SSE)
    origins = {f"http://{name}:{port}" for name in _LOCAL_NAMES}
    static = Path(static_dir or STATIC_DIR)
    app = FastAPI(title="Nandi dashboard", docs_url=None, redoc_url=None, openapi_url=None)

    def _valid_session(token: str) -> bool:
        if not token:
            return False
        now = time.monotonic()
        expired = [k for k, exp in sessions.items() if exp <= now]
        for k in expired:
            sessions.pop(k, None)
        for k in list(sessions):
            if hmac.compare_digest(token, k):
                return True
        return False

    def _issue_session() -> str:
        now = time.monotonic()
        if len(sessions) >= _MAX_SESSIONS:
            oldest = min(sessions.items(), key=lambda kv: kv[1])[0]
            sessions.pop(oldest, None)
        tok = secrets.token_urlsafe(32)
        sessions[tok] = now + _SESSION_TTL
        return tok

    def _respond(resp):
        _apply_security_headers(resp)
        return resp

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if _host_name(request.headers.get("host", "")) not in _LOCAL_NAMES:
            return _respond(JSONResponse({"error": "unexpected Host header"}, status_code=403))
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return _respond(JSONResponse({"error": "cross-origin requests are refused"}, status_code=403))
        path = request.url.path
        writes = request.method == "POST" and path in ("/api/chat", "/api/voice/mute")
        if request.method not in ("GET", "HEAD") and not writes:
            return _respond(JSONResponse({"error": "the dashboard is read-only"}, status_code=405))
        if writes and (request.headers.get("x-nandi-dashboard") != "1" or not request.headers.get(
                "content-type", "").lower().startswith("application/json")):
            return _respond(JSONResponse({"error": "send JSON with the X-Nandi-Dashboard header"}, status_code=403))
        given = request.query_params.get("code")
        if path == "/" and given is not None:
            now = time.monotonic()
            bad_codes[:] = [t for t in bad_codes if now - t < 60]
            if len(bad_codes) >= 10:
                return _respond(HTMLResponse(_PAGE.format(body="Too many invalid sign-in attempts. Wait a minute and try again."), status_code=429))
            if not hmac.compare_digest(given, code):
                bad_codes.append(now)
                return _respond(HTMLResponse(_PAGE.format(body="That sign-in link is not valid. Run "
                                                               "<code>python -m nandi dashboard</code> again."),
                                             status_code=403))
            resp = RedirectResponse("/", status_code=303)
            resp.set_cookie(_COOKIE, _issue_session(), httponly=True, samesite="strict",
                            path="/", max_age=_SESSION_TTL)
            return _respond(resp)
        if not _valid_session(request.cookies.get(_COOKIE, "")):
            if path.startswith("/api/"):
                return _respond(JSONResponse({"error": "sign in first"}, status_code=401))
            return _respond(HTMLResponse(_PAGE.format(body="Open the dashboard with "
                                                           "<code>python -m nandi dashboard</code>: it signs "
                                                           "this browser in."), status_code=401))
        resp = await call_next(request)
        return _respond(resp)

    @app.get("/api/window")
    async def window(start: float | None = Query(None), end: float | None = Query(None),
                     minutes: float = Query(15, gt=0, le=60 * 24 * 31)):
        now = time.time()
        end = now if end is None else end
        start = end - minutes * 60 if start is None else start
        if not (math.isfinite(start) and math.isfinite(end) and math.isfinite(minutes)):
            raise HTTPException(400, "window bounds must be finite numbers")
        if end < start or end - start > 31 * 86400:
            raise HTTPException(400, "a window can be at most 31 days")
        payload = await run_in_threadpool(data.window, stores, start, end, now)
        payload["cursor"] = data.format_cursor(await run_in_threadpool(data.head_cursor, stores))
        payload["interval_secs"] = interval_secs
        return payload

    @app.get("/api/summary")
    async def summary():
        """Today's numbers and the latest resource samples, for the home page's readouts."""
        return await run_in_threadpool(data.summary, stores)

    @app.get("/api/trace/{trace_id}")
    async def trace(trace_id: str):
        if not trace_id.isalnum() or len(trace_id) > 64:
            raise HTTPException(400, "not a trace id")
        return await run_in_threadpool(data.trace, stores, trace_id)

    @app.get("/api/diagnosis/{diag_id}")
    async def diagnosis(diag_id: int):
        d = await run_in_threadpool(data.diagnosis, stores, diag_id)
        if d is None:
            raise HTTPException(404, "no such diagnosis")
        return d

    @app.get("/api/capabilities")
    async def capabilities(days: float = Query(7, gt=0, le=31)):
        return await run_in_threadpool(data.capabilities, stores, days * 86400)

    @app.get("/api/services")
    async def services():
        return await run_in_threadpool(data.services, stores, None, interval_secs)

    @app.get("/api/services/{name}")
    async def service_detail(name: str, hours: float = Query(24, gt=0, le=24 * 31)):
        if not name.replace("_", "").isalnum() or len(name) > 64:
            raise HTTPException(400, "not a service name")
        return await run_in_threadpool(data.service_history, stores, name, None, hours * 3600)

    @app.get("/api/logs")
    async def logs(since: float | None = None, until: float | None = None, level: int = 0,
                   logger: str | None = None, trace: str | None = None, q: str | None = None,
                   limit: int = Query(300, ge=1, le=2000)):
        return await run_in_threadpool(lambda: data.logs(stores, since=since, until=until, level=level,
                                                         logger=logger, trace_id=trace, text=q,
                                                         limit=limit))

    async def _read_json_dict(request: Request) -> dict:
        raw = await request.body()
        if len(raw) > _MAX_POST_BYTES:
            raise HTTPException(413, "request body is too large")
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise HTTPException(400, "the body isn't JSON") from None
        if not isinstance(body, dict):
            raise HTTPException(400, "the JSON body must be an object")
        return body

    @app.get("/api/system")
    async def system():
        """What the dashboard itself can check: whether Nandi's service answers."""
        if service is None:
            return {"service": None}
        return redact_value({"service": await run_in_threadpool(service.probe)})

    @app.post("/api/chat")
    async def chat(request: Request):
        if service is None:
            raise HTTPException(503, "this dashboard has no link to Nandi's service")
        body = await _read_json_dict(request)
        message = str(body.get("message", "")).strip()
        if not message:
            raise HTTPException(400, "type something first")
        if len(message) > 4000:
            raise HTTPException(413, "that message is too long (4000 characters at most)")
        status, reply = await run_in_threadpool(service.chat, message)
        return JSONResponse(redact_value(reply), status_code=status)

    @app.get("/api/voice")
    async def voice_state():
        """The voice process's levels and mute, as last heard (``available: false`` when not)."""
        if voice is None:
            return {"available": False, "reason": "this dashboard has no link to the voice process"}
        return redact_value(voice.start().snapshot())

    @app.get("/api/voice/stream")
    async def voice_stream(request: Request):
        if sse_slots.locked():
            raise HTTPException(503, "too many live dashboard streams open")

        async def levels():
            async with sse_slots:
                sent = -1
                while True:
                    if await request.is_disconnected():
                        break
                    state = voice.start().snapshot() if voice is not None else {
                        "available": False, "reason": "this dashboard has no link to the voice process", "seq": 0}
                    if state["seq"] != sent:
                        sent = state["seq"]
                        yield {"event": "voice", "data": json.dumps(redact_value(state))}
                    await asyncio.sleep(0.1)

        return EventSourceResponse(levels(), ping=15, headers={"Cache-Control": "no-store"})

    @app.post("/api/voice/mute")
    async def voice_mute(request: Request):
        if voice is None:
            raise HTTPException(503, "this dashboard has no link to the voice process")
        body = await _read_json_dict(request)
        muted = body.get("muted")
        if not isinstance(muted, bool):
            raise HTTPException(400, 'send {"muted": true} or {"muted": false}')
        status, state = await run_in_threadpool(voice.set_muted, muted)
        return JSONResponse(redact_value(state), status_code=status)

    @app.get("/api/stream")
    async def stream(request: Request, cursor: str | None = None):
        if sse_slots.locked():
            raise HTTPException(503, "too many live dashboard streams open")
        cur = data.parse_cursor(request.headers.get("last-event-id")) or data.parse_cursor(cursor) \
            or await run_in_threadpool(data.head_cursor, stores)

        async def updates():
            nonlocal cur
            async with sse_slots:
                while True:
                    if await request.is_disconnected():
                        return
                    batch, new = await run_in_threadpool(data.tail, stores, cur)
                    has_rows = any(batch.get(k) for k in ("spans", "starts", "events", "health", "logs"))
                    if has_rows or new != cur:
                        cur = new
                        yield {"event": "update", "id": data.format_cursor(cur),
                               "data": json.dumps(batch, ensure_ascii=False, default=str)}
                    else:   # nothing new: still say which processes are alive (heartbeats move)
                        yield {"event": "pulse", "data": json.dumps(
                            {"now": time.time(), "store": batch.get("store"),
                             "processes": batch.get("processes", [])}, default=str)}
                    # Every `poll` seconds even when quiet: a 2 s idle wait delayed the first step of
                    # a request by up to 2 s on the hologram (2026-12-16). One indexed query each.
                    await asyncio.sleep(poll)

        return EventSourceResponse(updates(), ping=15, headers={"Cache-Control": "no-store"})

    if static.joinpath("index.html").is_file():
        assets = static / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/")
        async def index():
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-store"})

        @app.get("/favicon.svg")
        async def favicon():
            path = static / "favicon.svg"
            if not path.is_file():
                raise HTTPException(404)
            return FileResponse(path)
    else:
        @app.get("/")
        async def index_missing():
            return HTMLResponse(_PAGE.format(body="The dashboard's page isn't built. In "
                                                  "<code>nandi/dashboard/ui</code> run <code>npm ci</code> "
                                                  "and <code>npm run build</code>. The API works meanwhile."))

    return app


_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Nandi dashboard</title>
<style>body{{background:#141B2D;color:#E6E9F5;font:16px "Segoe UI Variable Text","Segoe UI",sans-serif;
display:grid;place-items:center;min-height:100vh;margin:0}}main{{max-width:44ch}}
code{{background:#1C2540;padding:2px 6px;border-radius:5px}}</style></head>
<body><main><h1 style="font-family:Bahnschrift,sans-serif;font-weight:500">Nandi dashboard</h1>
<p>{body}</p></main></body></html>"""


def new_code() -> str:
    return secrets.token_urlsafe(24)
