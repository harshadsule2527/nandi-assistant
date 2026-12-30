"""One start for everything: the background owner (one Nandi process runs the shared jobs),
steps that stop when you talk or Nandi exits, the idle review (what went wrong is worked on at
the next quiet moment), `nandi start`, chat getting the background features, one voice at a
time, and autostart at login."""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from nandi.config import Config
from nandi.health.diagnosis import Diagnosis
from nandi.health.idle import IdleReview, new_trouble
from nandi.health.owner import BackgroundOwner, hold_instance
from nandi.improve import proc

pytest.importorskip("filelock")

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


def _config(tmp_path, improve_enabled=False, **diagnosis) -> Config:
    return Config({"logging": {"dir": str(tmp_path / "logs")},
                   "diagnosis": {"idle_mins": 10, "idle_gap_mins": 60, **diagnosis},
                   "improve": {"enabled": improve_enabled, "db_path": str(tmp_path / "improve.db"),
                               "trial_dir": str(tmp_path / "trials")},
                   "snapshots": {"enabled": False},
                   "memory": {"db_path": str(tmp_path / "nandi.db")}}, tmp_path)


@pytest.fixture
def fresh_shutdown(monkeypatch):
    """Tests that stop children must not leave this test process 'exiting'."""
    monkeypatch.setattr(proc, "_SHUTDOWN", threading.Event())


# ---- the background owner -------------------------------------------------------------------

def test_only_one_nandi_process_runs_the_shared_jobs(tmp_path):
    voice = BackgroundOwner(tmp_path / "run" / "background.lock")
    chat = BackgroundOwner(tmp_path / "run" / "background.lock")
    ran = []
    voice_job, chat_job = voice.guard(lambda: ran.append("voice")), chat.guard(lambda: ran.append("chat"))
    voice_job()
    chat_job()
    assert ran == ["voice"]
    worker = threading.Thread(target=voice_job)    # jobs run on the scheduler's threads
    worker.start()
    worker.join()
    assert ran == ["voice", "voice"]
    voice.release()                                # voice exits: chat takes over
    chat_job()
    voice_job()
    assert ran == ["voice", "voice", "chat"]
    chat.release()


def test_a_second_voice_or_start_is_kept_out(tmp_path):
    cfg = Config({}, tmp_path)
    assert hold_instance(cfg, "test-only-voice")
    assert hold_instance(cfg, "test-only-voice")   # this process already holds it
    probe = ("import sys\nfrom filelock import FileLock, Timeout\n"
             "try:\n    FileLock(sys.argv[1], timeout=0).acquire()\n"
             "except Timeout:\n    sys.exit(3)\n")
    r = subprocess.run([sys.executable, "-c", probe,
                        str(tmp_path / "data" / "run" / "test-only-voice.lock")])
    assert r.returncode == 3


# ---- steps that stop -----------------------------------------------------------------------

def test_a_step_runs_and_stops_when_you_start_talking(tmp_path, fresh_shutdown):
    rc, out = proc.stoppable_runner(lambda: False, poll_secs=0.1)(
        [sys.executable, "-c", "print('hello')"], tmp_path, dict(os.environ), 60)
    assert rc == 0 and "hello" in out

    talking = threading.Event()
    run = proc.stoppable_runner(talking.is_set, poll_secs=0.1)
    threading.Timer(0.5, talking.set).start()
    start = time.monotonic()
    rc, out = run(SLEEP, tmp_path, dict(os.environ), 120)
    assert rc == proc.STOPPED_RC and "stopped" in out and time.monotonic() - start < 20
    assert not proc._active

    rc, out = proc.stoppable_runner(lambda: False, poll_secs=0.1)(SLEEP, tmp_path, dict(os.environ), 1)
    assert rc == 124 and "timed out" in out


def test_nandi_exiting_stops_running_steps_and_starts_no_more(tmp_path, fresh_shutdown):
    run = proc.stoppable_runner(lambda: False, poll_secs=0.2)
    result = {}
    worker = threading.Thread(target=lambda: result.update(r=run(SLEEP, tmp_path, dict(os.environ), 120)))
    worker.start()
    deadline = time.monotonic() + 20
    while not proc._active and time.monotonic() < deadline:
        time.sleep(0.05)
    proc.stop_children()
    worker.join(30)
    assert result["r"][0] == proc.STOPPED_RC and not proc._active
    assert run([sys.executable, "-c", "print(1)"], tmp_path, dict(os.environ), 60)[0] == proc.STOPPED_RC


# ---- the idle review -----------------------------------------------------------------------

class FakeTelemetry:
    def __init__(self, errors=(), diagnoses=(), talking=False):
        self.errors, self._diagnoses, self.talking = list(errors), list(diagnoses), talking

    def operation_stats(self, window_secs, now=None, prefix=None):
        return [SimpleNamespace(name="nandi.turn", count=1)] if self.talking else []

    def recent_errors(self, limit=20, since=None):
        return [e for e in self.errors if since is None or e.start_ts >= since][:limit]

    def diagnoses(self, limit=20):
        return self._diagnoses[:limit]


class FakeDiagnoser:
    def __init__(self):
        self.calls = []

    def diagnose(self, trigger, window_secs=None, use_model=True, **kw):
        self.calls.append((trigger, window_secs, use_model))
        return Diagnosis(trigger, "llm", "The reminders tool crashed on an empty time.",
                         code_change="guard the empty time in reminders.py", id=7)


def _healing():
    used = []
    return SimpleNamespace(diagnoser=FakeDiagnoser(), model_allowed=lambda: True,
                           model_used=lambda: used.append(1), used=used)


def _span(name, ago, now, error="boom"):
    return SimpleNamespace(name=name, error=error, start_ts=now - ago)


def test_what_went_wrong_is_diagnosed_once_you_go_quiet(tmp_path):
    now = time.time()
    tele = FakeTelemetry(errors=[_span("nandi.tool", 300, now), _span("nandi.turn", 290, now)], talking=True)
    healing, sent = _healing(), []
    review = IdleReview(_config(tmp_path), healing, telemetry=tele, clock=lambda: now,
                        notify=lambda title, text, spoken=None: sent.append((title, text, spoken)))
    assert review.tick() is None and not healing.diagnoser.calls     # still talking: only recorded

    tele.talking = False
    d = review.tick()
    assert d is not None and len(healing.diagnoser.calls) == 1 and healing.used == [1]
    trigger, window, _ = healing.diagnoser.calls[0]
    assert "while you talked" in trigger and "1 more" in trigger and window >= 300
    title, text, spoken = sent[0]
    assert title == "Nandi found a problem" and "2 thing(s) went wrong" in text
    assert "empty time" in spoken

    assert review.tick() is None and len(healing.diagnoser.calls) == 1   # gap between reviews


def test_idle_review_skips_what_was_diagnosed_and_its_own_failures(tmp_path):
    now = time.time()
    earlier = Diagnosis("health check failing", "playbook", "Ollama was down", ts=now - 100)
    tele = FakeTelemetry(errors=[_span("nandi.tool", 300, now), _span("nandi.diagnosis.model", 50, now)],
                         diagnoses=[earlier])
    healing = _healing()
    assert IdleReview(_config(tmp_path), healing, telemetry=tele, clock=lambda: now).tick() is None
    assert not healing.diagnoser.calls

    off = IdleReview(_config(tmp_path, review_when_idle=False), healing,
                     telemetry=FakeTelemetry(errors=[_span("nandi.tool", 10, now)]), clock=lambda: now)
    assert off.tick() is None and not healing.diagnoser.calls


def test_errors_in_the_logs_count_as_trouble(tmp_path):
    cfg = _config(tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    now = time.time()
    lines = [{"ts": datetime.fromtimestamp(now - 30).astimezone().isoformat(), "level": "ERROR",
              "logger": "nandi.voice", "msg": "STT crashed"},
             {"ts": datetime.fromtimestamp(now - 20).astimezone().isoformat(), "level": "ERROR",
              "logger": "nandi.health.idle", "msg": "idle review notification failed"},
             {"ts": datetime.fromtimestamp(now - 10).astimezone().isoformat(), "level": "WARNING",
              "logger": "nandi.voice", "msg": "slow"}]
    (logs / "nandi.log").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    assert new_trouble(cfg, FakeTelemetry(), now - 60) == ["nandi.voice: STT crashed"]


def test_idle_review_hands_mistakes_to_self_improvement(tmp_path, monkeypatch):
    from nandi.improve import cycle

    runs = []
    monkeypatch.setattr(cycle, "run_scheduled",
                        lambda config, notify=None, telemetry=None, mode="daily", **kw: runs.append(mode))
    now = time.time()
    review = IdleReview(_config(tmp_path, improve_enabled=True), _healing(),
                        telemetry=FakeTelemetry(errors=[_span("nandi.tool", 60, now)]), clock=lambda: now)
    assert review.tick() is not None and runs == [cycle.MISTAKES]
    review.tick()                       # quiet again, nothing new to diagnose: still checks fixes
    assert runs == [cycle.MISTAKES, cycle.MISTAKES]


def test_every_runtime_schedules_the_idle_review(tmp_path, fresh_shutdown):
    from nandi.health import start_self_healing
    from nandi.scheduler.jobs import scheduler_available

    if not scheduler_available():
        pytest.skip("needs APScheduler")
    healing = start_self_healing(_config(tmp_path))
    try:
        jobs = healing.scheduler.job_names()
        assert {"watchdog", "health", "idle-review", "improve-watch", "plan-jobs"} <= set(jobs)
        assert healing.owner.held()
    finally:
        healing.stop()
    assert not healing.owner._lock.is_locked      # released for the next Nandi process


# ---- one start, chat included, one voice ---------------------------------------------------

@pytest.fixture
def entry(tmp_path, monkeypatch):
    import nandi.__main__ as entry

    monkeypatch.setattr(entry, "load_config", lambda: _config(tmp_path))
    monkeypatch.setattr(entry, "_init_logging", lambda config, service="nandi", **kw: None)
    return entry


def test_nandi_start_keeps_voice_running_or_says_it_already_is(entry, monkeypatch, capsys):
    import nandi.health.owner as owner

    started = []
    monkeypatch.setattr(entry, "_supervise", lambda config, args: started.append(args) or 0)
    monkeypatch.setattr(owner, "hold_instance", lambda config, name: True)
    assert entry._main(["start"]) == 0 and started == [entry.START_VOICE]
    assert entry._main(["start", "--no-voice"]) == 0 and started[-1] == entry.START_NO_VOICE

    monkeypatch.setattr(owner, "hold_instance", lambda config, name: False)
    assert entry._main(["start"]) == 0 and len(started) == 2
    assert "already running" in capsys.readouterr().out
    assert entry._main(["supervise", "start"]) == 2


def test_chat_starts_the_background_features_too(entry, monkeypatch):
    import nandi.client
    import nandi.health
    import nandi.scheduler

    events = []

    class Stoppable:
        def __init__(self, name):
            self.name = name

        def stop(self):
            events.append(f"stop {self.name}")

    monkeypatch.setattr(nandi.scheduler, "start_reminder_notifier",
                        lambda config: events.append("reminders") or Stoppable("reminders"))
    monkeypatch.setattr(nandi.health, "start_self_healing",
                        lambda config, notifier=None: events.append("healing") or Stoppable("healing"))
    monkeypatch.setattr(nandi.client, "run_text_chat",
                        lambda session, remote=None: events.append(f"chat {remote}"))
    assert entry._main(["chat"]) == 0
    assert events == ["reminders", "healing", "chat None", "stop healing", "stop reminders"]

    events.clear()                     # a remote chat: the service runs them
    assert entry._main(["chat", "--remote", "http://127.0.0.1:8765"]) == 0
    assert events == ["chat http://127.0.0.1:8765"]


def test_a_second_voice_exits_cleanly(entry, monkeypatch, capsys):
    import nandi.health.owner as owner

    monkeypatch.setattr(owner, "hold_instance", lambda config, name: name != "voice")
    # Exit 0, so `nandi start`'s supervisor stops instead of retrying a crash.
    assert entry._main(["voice", "--engine", "pipecat"]) == 0
    assert "already running" in capsys.readouterr().out


# ---- autostart at login --------------------------------------------------------------------

@pytest.mark.skipif(os.name != "nt", reason="Windows Startup folder")
def test_autostart_shortcut_runs_nandi_start(tmp_path):
    from nandi.health import autostart

    link = autostart.enable(["start"], folder=tmp_path, python=sys.executable)
    assert link.exists() and link.name == "Nandi.lnk"
    found = autostart.status(folder=tmp_path)
    assert found is not None and sys.executable.lower() in found[1].lower()
    assert found[1].endswith("-m nandi start")
    assert autostart.disable(folder=tmp_path) and autostart.status(folder=tmp_path) is None
    assert not autostart.disable(folder=tmp_path)


def test_nandi_autostart_on_makes_the_shortcut_run_nandi_start(entry, monkeypatch, capsys):
    """Through the CLI: the shortcut must run `nandi start` (supervised), not `nandi voice`,
    which isn't restarted if it crashes and never switches over to adopted improvements."""
    from nandi.health import autostart

    monkeypatch.setattr(autostart.os, "name", "nt")
    made = []
    monkeypatch.setattr(autostart, "enable", lambda args: made.append(args) or Path("Nandi.lnk"))
    assert entry._main(["autostart", "on"]) == 0
    assert entry._main(["autostart", "on", "--no-voice"]) == 0
    assert made == [["start"], ["start", "--no-voice"]]


def test_autostart_status_flags_a_shortcut_that_skips_nandi_start(monkeypatch, capsys):
    from nandi.health import autostart

    monkeypatch.setattr(autostart.os, "name", "nt")
    old = r"C:\nandi\.venv\Scripts\python.exe -m nandi voice --engine pipecat"
    monkeypatch.setattr(autostart, "status", lambda folder=None: (Path("Nandi.lnk"), old))
    assert autostart.command("status", ["start"]) == 0
    assert "Fix it with: python -m nandi autostart on" in capsys.readouterr().out
    monkeypatch.setattr(autostart, "status",
                        lambda folder=None: (Path("Nandi.lnk"), r"C:\py.exe -m nandi start --no-voice"))
    assert autostart.command("status", ["start"]) == 0
    assert "Fix it" not in capsys.readouterr().out
    assert not autostart.runs_nandi_start(r"C:\py.exe -m nandi starter")
