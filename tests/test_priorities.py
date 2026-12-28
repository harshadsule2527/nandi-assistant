"""Synthetic projects, reminders and calendar. No model, microphone or real notifications."""

from contextlib import closing
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools.morning_brief import run_brief_cli, schedule_brief, schedule_check_in


NOW = datetime(2026, 12, 15, 9)


@pytest.fixture
def assistant(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["memory"]["ltm"]["enabled"] = False
    config.data["app"]["default_session"] = "mine"
    (tmp_path / "config/permissions.toml").write_text("")
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("model used")))
    with closing(app.build_orchestrator(config)) as orch:
        brief = next(t for t in orch.registry.tools if t.name == "morning_brief")
        brief.now = lambda: NOW
        yield orch, brief


def save(orch, command):
    assert "Say yes or no" in orch.handle(command, "mine")
    orch.handle("yes", "mine")


def project(orch):
    save(orch, "start project Indigo")
    save(orch, "add project task test the printer")
    save(orch, "add project task check the ink")
    save(orch, "complete project task one")


def calendar(orch, brief, *events):
    path = orch.config.root / "calendar.ics"
    raw = ["BEGIN:VCALENDAR"]
    for name, start, end in events:
        raw.extend(["BEGIN:VEVENT", "SUMMARY:" + name, "DTSTART:20261215T" + start + "00",
                    "DTEND:20261215T" + end + "00", "END:VEVENT"])
    path.write_text("\n".join([*raw, "END:VCALENDAR"]))
    brief.ics_path = str(path)
    orch.config.data["calendar"]["ics_path"] = str(path)


def test_private_rollup_voice_and_no_model_access(assistant):
    orch, brief = assistant
    save(orch, "start project Violet")
    save(orch, "add project task remind me to call Bob at 5 pm")
    project(orch)
    before = orch.memory.project_state("mine")
    reply = orch.handle("What's unfinished?", "mine")
    assert "2 open project tasks" in reply and "test the printer" not in reply
    assert reply.index("check the ink") < reply.index("remind me to call Bob")
    for phrase in ("Good morning", "Brief me", "What should I focus on?", "What needs my attention?",
                   "What are my priorities today?", "What should I do first?"):
        reply = orch.handle(phrase, "mine")
        assert "check the ink" in reply and "Bob" not in reply
        assert "Indigo" not in orch.handle(phrase, "other")
    voice = "".join(VoiceTurn().stream(lambda: orch.handle_stream("Aaj pehle kya karun?", "mine")))
    assert "agla task" in voice and "check the ink" in voice
    assert "baaki" in orch.handle("Kya baaki hai?", "mine")
    assert "Indigo" not in orch.handle("What's next?", "mine")
    tool, args = orch.registry.resolve_call("morning_brief", {"session": "mine", "focus": True})
    assert args == {} and "Indigo" not in tool.run(args).message
    assert not brief.reminders.open_reminders() and not orch.awaiting_answer("mine")
    assert orch.memory.project_state("mine") == before
    assert not orch.memory.recent("mine", 100)
    assert all(r["args"] == "{}" and not r["message"] for r in orch.audit.recent()
               if r["tool"] == "morning_brief")


def test_overdue_fired_untimed_and_ties(assistant):
    orch, brief = assistant
    project(orch)
    calendar(orch, brief, ("Call", "0910", "0930"))
    store = brief.reminders
    fired = store.add("Retired", (NOW - timedelta(hours=2)).timestamp())
    assert store.mark_fired(fired)
    store.add("Old bill", (NOW - timedelta(days=1)).timestamp())
    store.add("Later", None)
    store.add("Send notes", (NOW + timedelta(minutes=10)).timestamp())
    ids = [r["id"] for r in store.pending()]
    reply = orch.handle("What needs my attention?", "mine")
    assert "Call at 9:10 am" in reply and "Send notes" in reply and "Old bill" in reply
    assert "Retired" not in reply and "Later" not in reply and "Try" not in reply
    assert reply.index("Call") < reply.index("ink")
    assert [r["id"] for r in store.pending()] == ids
    assert "Overdue reminders: Old bill" in orch.handle("Brief me", "mine")
    brief.settings.sections = ["reminders"]
    brief.now = lambda: NOW + timedelta(minutes=20)
    assert "overdue reminder for Old bill" in orch.handle("What needs my attention?", "mine")
    assert "ink" not in orch.handle("Brief me", "mine")


def test_conflicts_active_meeting_and_limits(assistant):
    orch, brief = assistant
    project(orch)
    calendar(orch, brief, ("Demo", "0923", "1000"), ("Review", "1000", "1030"))
    assert "Try 18 minutes before Demo" in orch.handle("What needs my attention?", "mine")
    calendar(orch, brief, ("Demo", "1100", "1200"))
    assert "Try 25 minutes" in orch.handle("What needs my attention?", "mine")
    calendar(orch, brief, ("Demo", "1000", "1100"), ("Review", "1030", "1200"))
    reply = orch.handle("What needs my attention?", "mine")
    assert "overlap for 30 minutes" in reply and "Try" not in reply
    brief.now = lambda: NOW.replace(hour=10, minute=15)
    assert "Demo is in progress until 11 am" in orch.handle("What needs my attention?", "mine")
    brief.ics_path += ".missing"
    brief.reminders.add("Send notes", NOW.replace(hour=11).timestamp())
    reply = orch.handle("What needs my attention?", "mine")
    assert "couldn't read" in reply and "Try" not in reply and "ink" in reply


def test_no_assumed_deadlines_or_hidden_sources(assistant):
    orch, brief = assistant
    brief.reminders.add("Untimed lamp", None)
    brief.reminders.add("Future work", (NOW + timedelta(days=1)).timestamp())
    reply = orch.handle("What needs my attention?", "mine")
    assert "Untimed lamp" in reply and "Future work" not in reply and "isn't connected" in reply
    brief.settings.sections = ["focus"]
    assert "no clear priority" in orch.handle("What needs my attention?", "mine")
    assert "No unfinished" in orch.handle("List my unfinished tasks", "mine")
    assert brief.match("What should I focus on in algebra?") is None
    assert brief.match("Good morning, delete my tasks") is None


def test_suggestion_and_language_preferences(assistant):
    orch, brief = assistant
    project(orch)
    orch.memory.set_reply_preference("mine", "suggestions", "requested")
    assert "Indigo" not in orch.handle("Good morning", "mine")
    assert "Indigo" in orch.handle("What should I focus on?", "mine")
    orch.memory.set_reply_preference("mine", "language", "english")
    assert "Next on Indigo" in orch.handle("Aaj pehle kya karun?", "mine")
    orch.memory.set_reply_preference("mine", "language", "hinglish")
    assert "agla task" in orch.handle("What should I focus on?", "mine")


def test_cli_is_personal_but_scheduled_brief_is_not(assistant, capsys):
    orch, brief = assistant
    project(orch)
    assert run_brief_cli(orch.config) == 0
    assert "check the ink" in capsys.readouterr().out
    assert run_brief_cli(orch.config, focus=True) == 0
    assert "Next on Indigo" in capsys.readouterr().out
    assert run_brief_cli(orch.config, session="other", unfinished=True) == 0
    assert "No unfinished" in capsys.readouterr().out
    sched, notify = Mock(), Mock()
    orch.config.data["brief"]["at"] = "09:00"
    assert schedule_brief(orch.config, sched, lambda f: f, notify)
    sched.cron.call_args.args[2]()
    notify.assert_called_once()
    assert "Indigo" not in str(notify.call_args)


def test_check_in_opt_in_guard_suppression_and_persistent_dedup(assistant):
    orch, brief = assistant
    sched, notify = Mock(), Mock()
    guard = Mock(side_effect=lambda f: f)
    config = orch.config
    settings = config.data["brief"]
    assert not schedule_check_in(config, sched, guard, notify)
    settings["check_in_at"] = "25:00"
    assert not schedule_check_in(config, sched, guard, notify)
    sched.cron.assert_not_called()
    settings["check_in_at"] = "09:00"
    clock = Mock(return_value=NOW)
    assert schedule_check_in(config, sched, guard, notify, now=clock)
    guard.assert_called_once()
    assert sched.cron.call_args.args[:2] == ("daily-check-in", "0 9 * * *")
    run = sched.cron.call_args.args[2]
    run()  # no reason to interrupt
    project(orch)
    orch.memory.set_reply_preference("mine", "suggestions", "requested")
    run()
    orch.memory.reset_reply_preferences("mine")
    calendar(orch, brief, ("Sensitive call", "0845", "0930"))
    run()
    calendar(orch, brief, ("Sensitive call", "0910", "0930"))
    clock.return_value = NOW.replace(minute=3)
    run()
    notify.assert_not_called()
    clock.return_value = NOW
    run()
    run()
    notify.assert_called_once()
    assert "What needs my attention" in str(notify.call_args)
    assert all(secret not in str(notify.call_args) for secret in ("Sensitive", "Indigo", "ink"))
    with closing(MemoryStore(orch.memory.db_path)) as other:
        assert not other.claim_check_in("mine", NOW.date().isoformat())
    clock.return_value = NOW + timedelta(days=1)
    run()
    assert notify.call_count == 2


def test_busy_calendar_still_mentions_imminent_reminder(assistant):
    orch, brief = assistant
    calendar(orch, brief, ("Demo", "0900", "0915"))
    brief.reminders.add("Collect delivery", (NOW + timedelta(minutes=3)).timestamp())
    reply = orch.handle("What needs my attention?", "mine")
    assert reply.count("Demo") == 1 and "Collect delivery at 9:03 am" in reply


def test_upcoming_reminder_without_project_triggers_only_generic_prompt(assistant):
    orch, brief = assistant
    sched, notify = Mock(), Mock()
    orch.config.data["brief"]["check_in_at"] = "9:00"
    assert schedule_check_in(orch.config, sched, lambda f: f, notify, now=lambda: NOW)
    run = sched.cron.call_args.args[2]
    brief.reminders.add("Later", NOW.replace(hour=10).timestamp())
    run()
    notify.assert_not_called()
    brief.reminders.add("Private errand", NOW.replace(minute=15).timestamp())
    run()
    notify.assert_called_once()
    assert "Private errand" not in str(notify.call_args)
    assert len(brief.reminders.pending()) == 2
