"""Health checks, the health monitor, the watchdog, the process supervisor and scheduling."""

import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from nandi.config import load_config
from nandi.health.checks import (
    FAIL,
    OK,
    WARN,
    DatabaseCheck,
    DiskCheck,
    HealthCheck,
    LatencyCheck,
    OllamaCheck,
    TurnErrorsCheck,
    build_checks,
)
from nandi.health.monitor import HealthMonitor
from nandi.health.supervisor import supervise
from nandi.health.watchdog import Watchdog
from nandi.observability import TelemetryStore
from nandi.observability.store import SpanRecord
from nandi.scheduler import ReminderNotifier
from nandi.service.server import TOKEN_HEADER, _make_handler

# -- checks --------------------------------------------------------------------


def test_ollama_check():
    tags = {"models": [{"name": "qwen2.5:7b-instruct"}, {"name": "llama3:latest"}]}
    up = lambda url, timeout: tags  # noqa: E731

    def down(url, timeout):
        raise urllib.error.URLError("refused")

    assert OllamaCheck("http://127.0.0.1:1", "qwen2.5:7b-instruct", fetch=up).run()[0] == OK
    assert OllamaCheck("http://127.0.0.1:1", "llama3", fetch=up).run()[0] == OK  # implicit :latest
    status, detail = OllamaCheck("http://127.0.0.1:1", "mistral", fetch=up).run()
    assert status == FAIL and "ollama pull mistral" in detail
    status, detail = OllamaCheck("http://127.0.0.1:1", "qwen2.5:7b-instruct", fetch=down).run()
    assert status == FAIL and "not reachable" in detail


def test_vision_is_an_optional_model():
    tags = lambda *_: {"models": [{"name": "chat"}]}
    status, detail = OllamaCheck("http://localhost:11434", "chat", fetch=tags, vision_model="vl").run()
    assert status == WARN and "vision" in detail


def test_pipecat_check_does_not_enter_voice(monkeypatch, capsys):
    from nandi import __main__ as entry
    from nandi.voice import factory
    monkeypatch.setattr(factory, "pipecat_readiness", lambda cfg: (["probe"], ["missing test model"]))
    monkeypatch.setattr(entry, "_hold_voice", lambda cfg: pytest.fail("voice started"))
    assert entry.main(["voice", "--engine", "pipecat", "--check"]) == 1
    output = capsys.readouterr().out
    assert "missing test model" in output
    assert "Configured MCP servers" in output and "dashboard.keep_request_text" in output
    assert "Self-improvement enabled" in output
    with pytest.raises(SystemExit):
        entry.main(["voice", "--engine", "pipecat", "--sim"])


def test_database_check(tmp_path):
    assert DatabaseCheck(tmp_path / "missing.db").run()[0] == OK
    good = tmp_path / "good.db"
    conn = sqlite3.connect(good)
    conn.execute("CREATE TABLE t (x)")
    conn.commit()
    conn.close()
    assert DatabaseCheck(good).run() == (OK, "integrity ok, writable")
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a database" * 100)
    assert DatabaseCheck(bad).run()[0] == FAIL


def test_disk_check(tmp_path):
    assert DiskCheck(tmp_path, warn_gb=0, fail_gb=0).run()[0] == OK
    assert DiskCheck(tmp_path, warn_gb=1e9, fail_gb=0).run()[0] == WARN
    assert DiskCheck(tmp_path / "not" / "yet", warn_gb=1e9, fail_gb=1e9).run()[0] == FAIL


def _turns(store, n, failed, first_ms=100.0):
    now = time.time()
    store.add_spans([SpanRecord(trace_id=f"{i:032x}", span_id=f"{i:016x}", parent_id=None,
                                name="nandi.turn", service="nandi", start_ts=now - i, duration_ms=500,
                                ok=i >= failed, error=None if i >= failed else "x",
                                attributes={"nandi.first_chunk_ms": first_ms}) for i in range(n)])


def test_turn_error_and_latency_checks(tmp_path):
    store = TelemetryStore(tmp_path / "t.db")
    errors = TurnErrorsCheck(store, window_secs=600, warn_rate=0.2, fail_rate=0.5, min_samples=5)
    latency = LatencyCheck(store, window_secs=600, warn_ms=1000, min_samples=5)
    assert errors.run()[0] == OK and "too few" in errors.run()[1]
    _turns(store, 10, failed=3, first_ms=2000)
    assert errors.run() == (WARN, "3/10 turns failed in the last 10 min")
    assert latency.run()[0] == WARN
    _turns(store, 10, failed=6)  # same ids: replaces the rows
    assert errors.run()[0] == FAIL and latency.run()[0] == OK
    store.close()


def test_build_checks_follows_config(tmp_path):
    names = [c.name for c in build_checks(load_config())]
    # Optional checks (e.g. "mcp" when servers are configured) may sit in between.
    core = [n for n in names if n in ("ollama", "config", "database", "disk")]
    assert core == ["ollama", "config", "database", "disk"]
    store = TelemetryStore(tmp_path / "t.db")
    assert {"turn_errors", "latency"} <= {c.name for c in build_checks(load_config(), store=store)}
    store.close()


# -- monitor -------------------------------------------------------------------


class _Flip(HealthCheck):
    name = "flip"

    def __init__(self, statuses):
        self.statuses = list(statuses)

    def run(self):
        return self.statuses.pop(0), "detail"


class _Crash(HealthCheck):
    name = "crash"

    def run(self):
        raise ValueError("bug in check")


def test_monitor_announces_only_changes_and_records(tmp_path):
    store = TelemetryStore(tmp_path / "t.db")
    told = []
    mon = HealthMonitor([_Flip([OK, FAIL, FAIL, WARN, OK, FAIL])], store=store,
                        notify=lambda title, text: told.append(title))
    statuses = [mon.run().status for _ in range(6)]
    assert statuses == [OK, FAIL, FAIL, WARN, OK, FAIL]
    # fail (told), still failing (quiet), recovered to warn (told), ok (quiet), fail (told)
    assert told == ["Nandi health problem", "Nandi recovered", "Nandi health problem"]
    assert [r["status"] for r in store.latest_health()] == [FAIL]
    store.close()


def test_a_crashing_check_reports_fail():
    report = HealthMonitor([_Crash()]).run()
    assert report.status == FAIL and "bug in check" in report.results[0].detail


# -- watchdog ------------------------------------------------------------------


class _Comp:
    def __init__(self, name="thing"):
        self.name = name
        self.up = True
        self.restarts = 0
        self.heal_on_restart = False

    def alive(self):
        return self.up

    def restart(self):
        self.restarts += 1
        if self.heal_on_restart:
            self.up = True


def test_watchdog_restarts_with_backoff_then_gives_up():
    now = [0.0]
    told = []
    comp = _Comp()
    wd = Watchdog([comp], max_restarts=3, window_secs=1000, backoff_base=10, backoff_max=100,
                  notify=lambda title, text: told.append(text), clock=lambda: now[0])
    assert wd.tick() == [] and wd.status() == {"thing": "ok"}
    comp.up = False
    assert wd.tick() == ["thing"]           # first restart immediately
    assert wd.tick() == []                  # backing off (10 s)
    now[0] = 11
    assert wd.tick() == ["thing"]           # second; next wait is 20 s
    now[0] = 25
    assert wd.tick() == []
    now[0] = 32
    assert wd.tick() == ["thing"]           # third
    now[0] = 100
    assert wd.tick() == []                  # limit reached: gives up
    assert comp.restarts == 3 and wd.status() == {"thing": "gave_up"}
    assert len(told) == 1 and "thing" in told[0]


def test_watchdog_recovery_resets_status():
    comp = _Comp()
    comp.heal_on_restart = True
    wd = Watchdog([comp])
    comp.up = False
    assert wd.tick() == ["thing"]
    assert wd.status() == {"thing": "down"}
    assert wd.tick() == [] and wd.status() == {"thing": "ok"}


class _NoStore:
    def due_now(self, now):
        return []


def test_reminder_notifier_heartbeat_and_restart():
    n = ReminderNotifier(_NoStore(), poll_seconds=1)
    n.start()
    try:
        assert n.alive()
        n.last_beat -= 1000           # looks hung
        assert not n.alive()
        old = n._thread
        n.restart()
        assert n.alive() and n._thread is not old
        old.join(timeout=3)
        assert not old.is_alive()     # the replaced loop exited (no double firing)
    finally:
        n.stop()
    assert not n.alive()


# -- supervisor ----------------------------------------------------------------


class _Proc:
    def __init__(self, code):
        self.code = code

    def wait(self, timeout=None):
        return self.code


def _popen(codes, started):
    def popen(cmd, **kwargs):
        started.append(cmd)
        return _Proc(codes.pop(0))
    return popen


def test_supervisor_restarts_crashes_until_clean_exit():
    started, slept = [], []
    code = supervise(["serve"], popen=_popen([1, 3, 0], started), sleep=slept.append,
                     clock=lambda: 0.0)
    assert code == 0 and len(started) == 3 and slept == [1.0, 2.0]
    assert started[0][-2:] == ["nandi", "serve"]


def test_supervisor_stops_a_crash_loop_and_says_so():
    started, told = [], []
    code = supervise(["serve"], max_restarts=2, popen=_popen([1] * 10, started), sleep=lambda s: None,
                     clock=lambda: 0.0, notify=lambda title, text: told.append(text))
    assert code == 1 and len(started) == 3 and len(told) == 1


def test_supervisor_does_not_restart_a_usage_error():
    started = []
    assert supervise(["bogus"], popen=_popen([2], started), sleep=lambda s: None) == 2
    assert len(started) == 1


def test_nandi_runs_with_the_project_venv_even_from_another_python(tmp_path):
    # `nandi start` from the system Python started voice there, and it crash-looped on the
    # packages that only the venv has (2026-12-16).
    from nandi.health.supervisor import project_python

    other = str(tmp_path / "Python314" / "python.exe")
    assert project_python(tmp_path, current=other) == other          # no venv: keep this one
    venv_py = tmp_path / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("")
    assert project_python(tmp_path, current=other) == str(venv_py)    # the venv wins
    assert project_python(tmp_path, current=str(venv_py)) == str(venv_py)


def test_supervisor_starts_the_child_with_the_python_it_is_given():
    started = []
    supervise(["serve"], popen=_popen([0], started), sleep=lambda s: None, python="C:/venv/python.exe")
    assert started[0][:3] == ["C:/venv/python.exe", "-m", "nandi"]


# -- scheduling ----------------------------------------------------------------


def test_job_scheduler_runs_jobs_and_survives_failures():
    pytest.importorskip("apscheduler")
    from nandi.scheduler import JobScheduler

    ran = threading.Event()
    sched = JobScheduler()
    sched.every("boom", 1, lambda: 1 / 0, first_in=0)
    sched.once("work", 0.1, ran.set)
    with pytest.raises(ValueError):
        sched.cron("bad", "not a cron", lambda: None)
    sched.cron("nine", "0 9 * * *", lambda: None)
    sched.start()
    try:
        assert ran.wait(5)
        assert {"boom", "nine"} <= set(sched.job_names())
    finally:
        sched.shutdown()


def test_start_self_healing_schedules_jobs():
    pytest.importorskip("apscheduler")
    from nandi.health import start_self_healing

    n = ReminderNotifier(_NoStore(), poll_seconds=60)
    n.start()
    healing = start_self_healing(load_config(), n)
    try:
        assert healing.scheduler is not None
        assert {"watchdog", "health"} <= set(healing.scheduler.job_names())
        assert "reminder_notifier" in healing.watchdog.status()
    finally:
        healing.stop()
        n.stop()


# -- HTTP /status --------------------------------------------------------------


class _Orch:
    class backend:
        name = "fake"


def _get(port, headers):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/status", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, None


def test_status_endpoint_needs_the_token():
    monitor = HealthMonitor([_Flip([OK])])
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 _make_handler(_Orch(), "s3cret", {"127.0.0.1"}, monitor))
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert _get(port, {})[0] == 401
        assert _get(port, {TOKEN_HEADER: "s3cret", "Origin": "https://evil.example"})[0] == 403
        code, body = _get(port, {TOKEN_HEADER: "s3cret"})
        assert code == 200 and body["health"]["status"] == OK
        assert body["health"]["checks"][0]["name"] == "flip"
    finally:
        server.shutdown()
        server.server_close()
