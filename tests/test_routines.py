"""Opt-in routines use synthetic commands, isolated databases and a controlled clock."""

from contextlib import ExitStack, closing
from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools import routines
from nandi.tools.morning_brief import schedule_brief

TODAY = datetime.combine(date.today(), datetime.min.time()).replace(hour=9, minute=17)


@pytest.fixture
def start(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["memory"]["ltm"]["enabled"] = False
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]\n")
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("model used")))
    clock = Mock(wraps=datetime)
    clock.now.return_value = TODAY
    monkeypatch.setattr(routines, "datetime", clock)
    with ExitStack() as stack:
        def build():
            orch = stack.enter_context(closing(app.build_orchestrator(config)))
            brief = next(t for t in orch.registry.tools if t.name == "morning_brief")
            brief.now = clock.now
            return orch
        yield build


def confirm(o, command, session="a", answer="yes"):
    msg = o.handle(command, session)
    assert "Say yes or no" in msg, msg
    return o.handle(answer, session)


def samples(o, session="a"):
    return [tuple(r) for r in o.memory.routine_counts(session, TODAY.date(), review=True)]


def test_opt_in_private_control_and_session_boundaries(start):
    o = start()
    assert "off" in o.handle("Show my routines", "a")
    o.handle("Brief me", "a")
    assert not samples(o)
    assert "cancelled" in confirm(o, "Enable routine learning", answer="no")
    assert "unchanged" in confirm(o, "Learn my routine", answer="okay")
    assert not o.memory.routine_settings("a")[0]
    assert "is on" in confirm(o, "Please enable routine learning")
    assert "off" in o.handle("Routine learning status", "b")
    assert not samples(o)
    assert o.registry.resolve_call("routines", {"op": "enable"}) is None
    assert o.registry.dispatch("Don't enable routine learning") is None
    assert o.registry.dispatch("What should my morning routine include?") is None
    assert not o.memory.recent("a", 100)
    assert all(r["args"] == "{}" and not r["message"] for r in o.audit.recent() if r["tool"] == "routines")


def test_only_explicit_successful_activities_count(start):
    o = start()
    confirm(o, "enable routine learning")
    o.preview("brief me")
    o.handle("What's unfinished?", "a")
    confirm(o, "Start project SecretName")
    confirm(o, "Add project task PrivateText")
    confirm(o, "Project update, PrivateNote", answer="no")
    assert "No such task" in o.handle("complete project task 3", "a")
    tool, args = o.registry.resolve_call("morning_brief", {"session": "a"})
    o._run_tool(tool, args, "a")
    o.handle("What's next?", "b")
    assert not samples(o) and not samples(o, "b")
    for text in ("brief me", "What needs my attention?", "What's next?"):
        o.handle(text, "a")
    confirm(o, "Project update, PrivateNote")
    confirm(o, "complete project task one")
    assert samples(o) == [(name, 4, 1) for name in ("brief", "focus", "next", "progress")]
    rows = [tuple(r) for r in o.memory._conn.execute("SELECT * FROM routine_days")]
    assert len(rows) == 4 and all(len(row) == 4 for row in rows)
    assert "SecretName" not in str(rows) and "Private" not in str(rows)
    assert "Private" not in o.handle("Show my routines", "a")


def test_majority_first_use_and_current_window(start):
    o = start()
    confirm(o, "enable routine learning")
    for i in range(3):
        stamp = TODAY - timedelta(days=i)
        o.memory.observe_routine("a", "brief", stamp)
        o.memory.observe_routine("a", "brief", stamp.replace(hour=18))
        if i < 2:
            assert "No clear pattern" in o.handle("Show my routines", "a")
    assert "8 am to 10 am on 3 of 3" in o.handle("What do I usually do now?", "a")
    for i in range(3, 6):
        o.memory.observe_routine("a", "brief", (TODAY - timedelta(days=i)).replace(hour=18))
    assert "No clear pattern" in o.handle("Show my routines", "a")
    assert "haven't seen" in o.handle("What do I usually do around this time?", "a")
    o.memory.observe_routine("a", "brief", (TODAY - timedelta(days=6)).replace(hour=18))
    assert "6 pm to 8 pm on 4 of 7" in o.handle("Show my routines", "a")
    assert "haven't seen" in o.handle("What do I usually do now?", "a")


def test_project_hint_respects_preferences_and_urgency(start):
    o = start()
    confirm(o, "Enable routine learning")
    confirm(o, "Start project Indigo")
    confirm(o, "Add project task check the printer")
    for i in (3, 2, 1):
        routines.datetime.now.return_value = TODAY - timedelta(days=i)
        confirm(o, f"Project update, step {i}")
    routines.datetime.now.return_value = TODAY
    assert "8 am to 10 am" in o.handle("When do I usually work?", "a")
    for phrase in ("Brief me", "What should I focus on?"):
        reply = o.handle(phrase, "a")
        assert "check the printer" in reply and "3 of 3 days" in reply
    assert "3 din" in o.handle("Aaj pehle kya karun?", "a")
    routines.datetime.now.return_value = TODAY.replace(hour=10)
    assert "logged project" not in o.handle("Brief me", "a")
    routines.datetime.now.return_value = TODAY
    o.memory.set_reply_preference("a", "suggestions", "requested")
    assert "logged project" not in o.handle("What needs my attention?", "a")
    o.memory.reset_reply_preferences("a")
    brief = next(t for t in o.registry.tools if t.name == "morning_brief")
    brief.reminders.add("Meeting", (TODAY + timedelta(minutes=2)).timestamp())
    text = o.handle("What needs my attention?", "a")
    assert "Meeting" in text and "logged project" not in text


def test_pause_restart_resume_and_erasure(start):
    o = start()
    for session in ("a", "b"):
        confirm(o, "Enable routine learning", session)
        o.handle("Brief me", session)
    confirm(o, "Pause routine learning")
    fresh = start()
    fresh.handle("What's next?", "a")
    assert samples(fresh) == [("brief", 4, 1)]
    assert not fresh.memory.routine_counts("a", TODAY.date())
    assert "paused" in fresh.handle("Show my routines", "a")
    confirm(fresh, "Resume routine learning")
    fresh.handle("What's next?", "a")
    assert len(samples(o)) == 2
    confirm(o, "Forget my routines")
    assert not samples(fresh) and samples(fresh, "b")
    assert not fresh.memory.routine_settings("a")[0]
    confirm(fresh, "Enable routine learning")
    assert not samples(fresh)


def test_stale_confirmation_cannot_restart_after_forget(start):
    a, b = start(), start()
    assert "Say yes or no" in a.handle("Enable routine learning", "a")
    confirm(b, "Forget my routines")
    assert "changed" in a.handle("yes", "a")
    assert not a.memory.routine_settings("a")[0]
    assert not a.memory.change_routines("a", 0, "enable")


def test_expired_and_future_rows_excluded_and_old_days_pruned(tmp_path):
    path = tmp_path / "routines.db"
    with closing(MemoryStore(path)) as memory:
        memory.change_routines("x", 0, "enable")
        for offset in (-1, 27, 28):
            memory.observe_routine("x", "focus", TODAY - timedelta(days=offset))
        assert memory.routine_counts("x", TODAY.date())[0]["days"] == 1
    with closing(MemoryStore(path)) as memory:
        assert memory._conn.execute("SELECT MIN(day) FROM routine_days").fetchone()[0] == (
            TODAY.date() - timedelta(days=27)).isoformat()


def test_voice_and_scheduled_briefs(start):
    o = start()

    def say(text):
        return "".join(VoiceTurn().stream(lambda: o.handle_stream(text, "default")))

    assert "Say yes or no" in say("routine learning shuru karo")
    assert "shuru" in say("haan")
    sched, notify = Mock(), Mock()
    o.config.data["brief"]["at"] = "09:00"
    assert schedule_brief(o.config, sched, lambda f: f, notify)
    sched.cron.call_args.args[2]()
    assert not samples(o, "default")
    say("Aaj pehle kya karun?")
    assert "Priority check" in say("Meri routine dikhao")
    assert "Say yes or no" in say("Meri routine bhool jao")
    assert "delete" in say("haan")
    assert not samples(o, "default")
