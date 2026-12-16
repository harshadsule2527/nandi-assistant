"""The dashboard server (Phase 7, D3): access rules, read-only queries, the live tail.

It must start and answer with Nandi stopped and with the telemetry store missing, never let
another site read it, never write, and never send a secret out.
"""

import json
import sqlite3
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sse_starlette")

from fastapi.testclient import TestClient  # noqa: E402

from nandi.dashboard import data  # noqa: E402
from nandi.dashboard.server import create_app  # noqa: E402
from nandi.observability import TelemetryStore  # noqa: E402

CODE = "the-code"
SECRET = "sk-proj-" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6"
PORT = 8766


def _client(stores, **kw) -> TestClient:
    app = create_app(stores, CODE, port=PORT, poll=0.05, **kw)
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


def _signed_in(stores, **kw) -> TestClient:
    c = _client(stores, **kw)
    r = c.get(f"/?code={CODE}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    return c


@pytest.fixture
def store(tmp_path):
    st = TelemetryStore(tmp_path / "telemetry.db")
    yield st
    st.close()


@pytest.fixture
def stores(store, tmp_path):
    return data.Stores(store.path, tmp_path / "nandi.db")


def _span(store, name, start, dur_ms=100.0, ok=True, trace="t" * 32, span="s" * 16, parent=None,
          attrs=None, error=None):
    store._conn.execute(
        "INSERT INTO spans VALUES (?, ?, ?, ?, 'nandi-voice', ?, ?, ?, ?, ?)",
        (trace, span, parent, name, start, dur_ms, int(ok), error, json.dumps(attrs or {})))
    store._conn.commit()


def test_sign_in_swaps_the_code_for_a_cookie(stores):
    c = _client(stores)
    assert c.get("/api/window").status_code == 401
    assert c.get("/").status_code == 401
    assert c.get("/?code=wrong").status_code == 403
    r = c.get(f"/?code={CODE}", follow_redirects=False)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/window").status_code == 200


def test_other_hosts_and_origins_are_refused(stores):
    c = _signed_in(stores)
    assert c.get("/api/window", headers={"Host": "evil.example:8766"}).status_code == 403
    assert c.get("/api/window", headers={"Origin": "http://evil.example"}).status_code == 403
    assert c.get("/api/window", headers={"Origin": f"http://127.0.0.1:{PORT}"}).status_code == 200
    assert c.get("/api/window", headers={"Host": f"localhost:{PORT}"}).status_code == 200


def test_it_is_read_only(stores):
    c = _signed_in(stores)
    assert c.post("/api/window").status_code == 405
    assert c.delete("/api/trace/abc").status_code == 405


def test_it_answers_with_the_store_missing(tmp_path):
    c = _signed_in(data.Stores(tmp_path / "nope.db", tmp_path / "nope2.db"))
    body = c.get("/api/window").json()
    assert body["store"] == "missing" and body["spans"] == []
    assert c.get("/api/services").json()["store"] == "missing"
    assert c.get("/api/capabilities").json()["store"] == "missing"
    assert not (tmp_path / "nope.db").exists()          # never created by a reader


def test_window_has_spans_health_running_and_processes(store, stores):
    now = time.time()
    _span(store, "nandi.turn", now - 60, 2000, attrs={"nandi.intent": "chat", "secret.junk": 1})
    _span(store, "nandi.tool", now - 50, 300, ok=False, span="f" * 16, error="OSError: boom",
          attrs={"nandi.tool": "files"})
    _span(store, "conversation", now - 600, 600_000, span="c" * 16)
    store.add_health(now - 30, [type("R", (), dict(name="ollama", status="ok", detail="up",
                                                     duration_ms=4.0))()])
    pid = store.register_process(1, "nandi-voice", "voice", "h", "0", 10, now=now)
    store.write_batch(events=[(now - 5, "span.start", pid, "nandi-voice", "a" * 32, "b" * 16, None,
                               "nandi.model", None, None, json.dumps({"nandi.model": "qwen"}))])
    body = _signed_in(stores).get("/api/window?minutes=15").json()
    names = [s["name"] for s in body["spans"]]
    assert names == ["nandi.turn", "nandi.tool"]               # the session span stays out
    assert body["spans"][0]["attrs"] == {"nandi.intent": "chat"}
    assert [r["name"] for r in body["running"]] == ["nandi.model"]
    assert body["health"][0]["name"] == "ollama"
    assert body["processes"][0]["state"] == "running"
    assert data.parse_cursor(body["cursor"]) is not None


def test_a_dead_process_has_nothing_running(store, stores):
    now = time.time()
    pid = store.register_process(1, "nandi-voice", "voice", "h", "0", 10, now=now - 600)
    store.write_batch(events=[(now - 500, "span.start", pid, "nandi-voice", "a" * 32, "b" * 16, None,
                               "nandi.model", None, None, None)])
    body = _signed_in(stores).get("/api/window?minutes=15").json()
    assert body["processes"][0]["state"] == "not responding"
    assert body["running"] == []


def test_summary_counts_today_and_an_interruption_is_not_a_failure(store, stores):
    now = time.time()
    lt = time.localtime(now)
    day = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    _span(store, "nandi.turn", day - 60, span="0" * 16, attrs={"nandi.first_chunk_ms": 900})    # yesterday
    _span(store, "nandi.turn", now - 30, span="1" * 16, attrs={"nandi.first_chunk_ms": 1000})
    _span(store, "nandi.turn", now - 20, span="2" * 16, attrs={"nandi.first_chunk_ms": 3000})
    _span(store, "nandi.turn", now - 10, span="3" * 16, ok=False, error="RuntimeError: boom")
    _span(store, "nandi.turn", now - 5, span="4" * 16, ok=False, error="TurnInterrupted: ")      # before the fix
    _span(store, "nandi.turn", now - 4, span="5" * 16, attrs={"nandi.cancelled": True})
    store.write_batch(resources=[(now - 10, None, "ollama_loaded", "ollama", 1.0, None),
                                 (now - 10, None, "ollama_model_vram_mb", "qwen2.5:7b-instruct", 4763.1,
                                  json.dumps({"on_gpu_percent": 100.0}))])
    s = _signed_in(stores).get("/api/summary").json()
    assert (s["requests"], s["failed"], s["interrupted"]) == (5, 1, 2)
    assert sum(s["by_hour"]) == 5 and sum(s["failed_by_hour"]) == 1
    assert s["first_word_p50_ms"] == 3000 and s["first_word_p90_ms"] == 3000
    assert s["models"][0]["name"] == "qwen2.5:7b-instruct" and s["models"][0]["on_gpu_percent"] == 100.0


def test_summary_answers_with_the_store_missing(tmp_path):
    s = data.summary(data.Stores(tmp_path / "none.db", tmp_path / "nandi.db"))
    assert s["store"] == "missing" and s["requests"] == 0


def test_a_killed_process_on_this_pc_is_stopped_not_unresponsive(store, stores):
    # Killed or crashed, it never wrote its stop time; its stale heartbeat isn't "not responding".
    import socket

    now = time.time()
    store.register_process(1, "nandi-voice", "voice", socket.gethostname(), "0", 10, now=now - 600)
    conn = stores.telemetry()
    assert data.processes(conn, now, alive=lambda pid: False)[0]["state"] == "stopped"
    assert data.processes(conn, now, alive=lambda pid: True)[0]["state"] == "not responding"
    assert data.processes(conn, now, alive=lambda pid: None)[0]["state"] == "not responding"
    conn.close()


def test_secrets_are_redacted_on_the_way_out(store, stores):
    now = time.time()
    # Written straight to the file, bypassing Nandi's own redaction.
    _span(store, "nandi.turn", now - 20, attrs={"nandi.request": f"my key is {SECRET}"})
    store._conn.execute("INSERT INTO logs (ts, level, levelno, logger, message) VALUES (?, 'ERROR', 40, "
                        "'nandi.x', ?)", (now - 10, f"token {SECRET}"))
    store._conn.commit()
    c = _signed_in(stores)
    for url in ("/api/window", "/api/logs", f"/api/trace/{'t' * 32}"):
        assert SECRET not in c.get(url).text, url


def test_trace_has_every_attribute_and_its_logs(store, stores):
    now = time.time()
    _span(store, "nandi.turn", now - 20, attrs={"nandi.intent": "tool", "nandi.extra": "x"})
    store.write_batch(logs=[(now - 19, "WARNING", 30, "nandi.tools", 1, "v", "t" * 32, "s" * 16,
                             "slow tool", None, None)])
    body = _signed_in(stores).get(f"/api/trace/{'t' * 32}").json()
    assert body["spans"][0]["attrs"]["nandi.extra"] == "x"
    assert [l["msg"] for l in body["logs"]] == ["slow tool"]
    assert _signed_in(stores).get("/api/trace/not-hex!").status_code in (400, 404)


def test_services_say_unknown_when_checks_are_stale(store, stores):
    now = time.time()
    R = lambda n, s: type("R", (), dict(name=n, status=s, detail=f"{n} {s}", duration_ms=1.0))()  # noqa: E731
    store.add_health(now - 3600, [R("disk", "ok")])
    store.add_health(now - 60, [R("ollama", "fail"), R("mcp", "warn")])
    services = {s["name"]: s for s in _signed_in(stores).get("/api/services").json()["services"]}
    assert services["disk"]["state"] == "Unknown"
    assert services["ollama"]["state"] == "Offline" and services["ollama"]["last_fail"] is not None
    assert services["mcp"]["state"] == "Degraded"


def test_capability_status_rules(store, stores):
    now = time.time()
    store.replace_capabilities([
        {"name": "files", "functions": ["find_file"]}, {"name": "apps", "functions": ["open_app"]},
        {"name": "web", "functions": []}, {"name": "screen", "enabled": False, "reason": "vision off"}])
    _span(store, "nandi.tool", now - 100, 50, span="1" * 16, attrs={"nandi.tool": "files"})
    _span(store, "nandi.tool", now - 50, 80, ok=False, span="2" * 16, error="boom",
          attrs={"nandi.tool": "apps"})
    caps = {c["name"]: c for c in _signed_in(stores).get("/api/capabilities").json()["capabilities"]}
    assert caps["files"]["status"] == "Idle" and caps["files"]["success_rate"] == 1.0
    assert caps["apps"]["status"] == "Failed" and caps["apps"]["last_error"] == "boom"
    assert caps["web"]["status"] == "Never used"
    assert caps["screen"]["status"] == "Disabled"


def test_tail_sends_only_new_rows_and_resumes_from_its_cursor(store, stores):
    now = time.time()
    _span(store, "nandi.turn", now - 30, span="1" * 16)
    cur = data.head_cursor(stores)
    batch, cur2 = data.tail(stores, cur)
    assert batch["spans"] == [] and cur2 == cur
    _span(store, "nandi.model", now - 1, span="2" * 16)
    store.write_batch(events=[(now, "model.fallback", 1, "v", None, None, None, "ollama", "error",
                               "ollama stopped", None),
                              (now, "span.start", 1, "v", "x" * 32, "y" * 16, None, "nandi.tool", None,
                               None, None)],
                      logs=[(now, "ERROR", 40, "nandi.x", 1, "v", None, None, "it broke", None, None)])
    batch, cur3 = data.tail(stores, cur2)
    assert [s["name"] for s in batch["spans"]] == ["nandi.model"]
    assert [e["kind"] for e in batch["events"]] == ["model.fallback"]
    assert [s["name"] for s in batch["starts"]] == ["nandi.tool"]
    assert [l["msg"] for l in batch["logs"]] == ["it broke"]
    assert data.parse_cursor(data.format_cursor(cur3)) == cur3
    assert data.tail(stores, cur3)[0]["spans"] == []


def test_cursor_parsing_rejects_junk():
    assert data.parse_cursor(None) is None
    assert data.parse_cursor("garbage") is None
    assert data.parse_cursor("e:1,s:2") is None
    assert data.parse_cursor("e:1,s:2,h:3,l:4") == {"e": 1, "s": 2, "h": 3, "l": 4}


def test_the_connection_cannot_write(store, stores):
    conn = stores.telemetry()
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM spans")
    finally:
        conn.close()


def test_annotate_tells_replies_from_announcements():
    turn = {"name": "nandi.turn", "trace": "T", "start": 100.0, "dur": 2000.0, "attrs": {}, "id": "a",
            "parent": None}
    reply = {"name": "tts", "trace": "X", "start": 101.0, "attrs": {"text": "Sure."}, "id": "b",
             "parent": None}
    later = {"name": "tts", "trace": "Y", "start": 200.0, "attrs": {"text": "Research found..."},
             "id": "c", "parent": None}
    ack = {"name": "tts", "trace": "Z", "start": 100.5, "attrs": {"text": "Yes?"}, "id": "d",
           "parent": None}
    spans = [turn, ack, reply, later]
    data.annotate(spans)
    assert reply["reply_to"] == "T" and later["reply_to"] is None and ack.get("wake_ack")


def test_the_stream_takes_only_a_cursor():
    # FastAPI must see `request` as the Request object, not a required query parameter (a
    # string annotation it can't resolve made /api/stream answer 422 and the page never live).
    app = create_app(data.Stores("unused.db"), CODE, port=PORT)
    route = next(r for r in app.routes if getattr(r, "path", "") == "/api/stream")
    assert [p.name for p in route.dependant.query_params] == ["cursor"]


def test_service_history_lists_one_checks_results(store, stores):
    now = time.time()
    R = lambda name, status: type("R", (), dict(name=name, status=status, detail=status, duration_ms=1.0))()  # noqa: E731
    store.add_health(now - 600, [R("ollama", "fail")])
    store.add_health(now - 300, [R("ollama", "ok"), R("disk", "ok")])
    c = _signed_in(stores)
    body = c.get("/api/services/ollama?hours=1").json()
    assert [h["status"] for h in body["history"]] == ["fail", "ok"]
    assert c.get("/api/services/bad name!").status_code in (400, 404)


# ---------------------------------------------------------------- typing to Nandi from the page

class _FakeService:
    """Stands in for ``python -m nandi serve``: records what it was sent."""

    def __init__(self, token="svc-token", reply="Hello from Nandi"):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._send(200, {"status": "ok", "backend": "ollama"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.seen.append((dict(self.headers), body))
                if self.headers.get("X-Nandi-Token") != token:
                    return self._send(401, {"error": "missing or wrong token"})
                self._send(200, {"reply": reply, "session": body["session"]})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def service():
    s = _FakeService()
    yield s
    s.close()


def _chat(c, message="what time is it?", **headers):
    h = {"Content-Type": "application/json", "X-Nandi-Dashboard": "1", **headers}
    return c.post("/api/chat", content=json.dumps({"message": message}), headers=h)


def test_chat_is_sent_to_the_service_with_its_token(stores, service):
    from nandi.dashboard.service import ServiceClient
    c = _signed_in(stores, service=ServiceClient(service.url, lambda: "svc-token"))
    r = _chat(c, Origin=f"http://127.0.0.1:{PORT}")
    assert r.status_code == 200 and r.json()["reply"] == "Hello from Nandi"
    headers, body = service.seen[-1]
    assert body == {"message": "what time is it?", "session": "dashboard"}
    assert headers["X-Nandi-Token"] == "svc-token"
    assert "Origin" not in headers          # the service refuses web pages; the server calls it
    assert "svc-token" not in r.text        # the token never reaches the page


def test_chat_needs_sign_in_the_header_and_json(stores, service):
    from nandi.dashboard.service import ServiceClient
    svc = ServiceClient(service.url, lambda: "svc-token")
    assert _chat(_client(stores, service=svc)).status_code == 401
    c = _signed_in(stores, service=svc)
    assert c.post("/api/chat", content=json.dumps({"message": "hi"}),
                  headers={"Content-Type": "application/json"}).status_code == 403
    assert c.post("/api/chat", content="message=hi", headers={
        "Content-Type": "application/x-www-form-urlencoded", "X-Nandi-Dashboard": "1"}).status_code == 403
    assert _chat(c, Origin="http://evil.example").status_code == 403
    assert _chat(c, message="  ").status_code == 400
    assert _chat(c, message="x" * 4001).status_code == 413
    assert c.post("/api/window", headers={"X-Nandi-Dashboard": "1"}).status_code == 405
    assert not service.seen


def test_chat_explains_a_service_that_is_down_or_has_no_token(stores):
    from nandi.dashboard.service import ServiceClient
    c = _signed_in(stores, service=ServiceClient("http://127.0.0.1:9", lambda: "svc-token", chat_timeout=2))
    r = _chat(c)
    assert r.status_code == 503 and "python -m nandi serve" in r.json()["error"]
    c = _signed_in(stores, service=ServiceClient("http://127.0.0.1:9", lambda: ""))
    r = _chat(c)
    assert r.status_code == 503 and "token" in r.json()["error"]


def test_a_wrong_token_is_reported_not_hidden(stores, service):
    from nandi.dashboard.service import ServiceClient
    c = _signed_in(stores, service=ServiceClient(service.url, lambda: "stale"))
    r = _chat(c)
    assert r.status_code == 401 and "token" in r.json()["error"]


def test_system_says_whether_the_service_answers(stores, service):
    from nandi.dashboard.service import ServiceClient
    up = _signed_in(stores, service=ServiceClient(service.url, lambda: "svc-token")).get("/api/system").json()
    assert up["service"]["reachable"] is True and up["service"]["backend"] == "ollama"
    down = _signed_in(stores, service=ServiceClient("http://127.0.0.1:9", lambda: "")).get("/api/system").json()
    assert down["service"]["reachable"] is False and down["service"]["error"]
    assert _signed_in(stores).get("/api/system").json() == {"service": None}


# ---------------------------------------------------------------- the voice process's levels and mute

@pytest.fixture
def voice_server(tmp_path):
    np = pytest.importorskip("numpy")  # noqa: F841 - the meter measures with numpy
    from nandi.voice.control import ControlServer, MuteStore, VoiceMeter
    srv = ControlServer(VoiceMeter(MuteStore(tmp_path / "mic_muted.json")), tmp_path / "voice.json").start()
    yield srv
    srv.stop()


def _wait_for(link, pred, secs=3.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        state = link.snapshot()
        if pred(state):
            return state
        time.sleep(0.05)
    pytest.fail(f"never got there: {link.snapshot()}")


def _mute(c, muted, **headers):
    h = {"Content-Type": "application/json", "X-Nandi-Dashboard": "1", **headers}
    return c.post("/api/voice/mute", content=json.dumps({"muted": muted}), headers=h)


def test_the_link_follows_voice_and_says_when_it_is_gone(voice_server):
    from nandi.dashboard.voice import VoiceLink
    link = VoiceLink(voice_server.run_path).start()
    try:
        voice_server.meter.speaker(0.7)
        state = _wait_for(link, lambda s: s["available"] and s["speaker"] > 0.3)
        assert state["muted"] is False
        voice_server.stop()
        state = _wait_for(link, lambda s: not s["available"])
        assert state["reason"]                   # said plainly, never a made-up level
    finally:
        link.stop()


def test_mute_from_the_page_is_guarded_and_confirmed_by_voice(stores, voice_server):
    from nandi.dashboard.voice import VoiceLink
    link = VoiceLink(voice_server.run_path)
    try:
        assert _mute(_client(stores, voice=link), True).status_code == 401
        c = _signed_in(stores, voice=link)
        assert c.post("/api/voice/mute", content=json.dumps({"muted": True}),
                      headers={"Content-Type": "application/json"}).status_code == 403
        assert _mute(c, True, Origin="http://evil.example").status_code == 403
        assert _mute(c, "yes").status_code == 400
        assert not voice_server.meter.muted
        r = _mute(c, True, Origin=f"http://127.0.0.1:{PORT}")
        assert r.status_code == 200 and r.json()["muted"] is True and r.json()["muted_by"] == "dashboard"
        assert voice_server.meter.muted
        assert voice_server.token not in r.text and voice_server.token not in c.get("/api/voice").text
        assert _mute(c, False).json()["muted"] is False and not voice_server.meter.muted
    finally:
        link.stop()


def test_mute_with_voice_stopped_explains_instead_of_pretending(stores, tmp_path):
    from nandi.dashboard.voice import VoiceLink
    link = VoiceLink(tmp_path / "no-voice.json")
    try:
        c = _signed_in(stores, voice=link)
        r = _mute(c, True)
        assert r.status_code == 503 and "isn't running" in r.json()["error"]
        c.get("/api/voice")                      # starts the link
        state = _wait_for(link, lambda s: s["reason"] != "connecting")
        assert state["available"] is False and "isn't running" in state["reason"]
    finally:
        link.stop()
    assert _signed_in(stores).get("/api/voice").json()["available"] is False
