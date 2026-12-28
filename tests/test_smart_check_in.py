"""Run the actual job with a fake clock, isolated local stores and a notification spy."""

from contextlib import closing
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import pytest

from nandi import app
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools.smart_check_in import schedule_smart_check_in

NOW = datetime(2026, 12, 29, 10, 15)


@pytest.fixture
def assistant(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    cfg = load_config()
    cfg.data["models"]["default"] = "mock"
    cfg.data["memory"]["ltm"]["enabled"] = False
    cfg.data["app"]["default_session"] = "mine"
    (tmp_path / "config/permissions.toml").write_text("")
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected model call")))
    with closing(app.build_orchestrator(cfg)) as o:
        brief = next(t for t in o.registry.tools if t.name == "morning_brief")
        brief.now = Mock(return_value=NOW)
        yield o, brief, Mock()


def job(assistant, telemetry=None):
    o, brief, notify = assistant
    sched = Mock()
    guard = Mock(side_effect=lambda fn: fn)
    assert schedule_smart_check_in(o.config, sched, guard, notify, now=brief.now, telemetry=telemetry)
    guard.assert_called_once()
    assert sched.every.call_args.args[:2] == ("smart-check-in", 300)
    return sched.every.call_args.args[2]


def confirm(o, command, answer="yes"):
    prompt = o.handle(command, "mine")
    assert "Say yes or no" in prompt, prompt
    return o.handle(answer, "mine")


def project(o):
    confirm(o, "Start project Indigo")
    confirm(o, "Add project task review financial notes")


def test_default_off_confirmation_voice_scope_and_privacy(assistant):
    o, _, notify = assistant
    run = job(assistant)
    project(o)
    run()
    assert "off" in o.handle("Smart check-in status", "mine")
    assert "default session" in o.handle("Enable smart check-ins", "other")
    assert "cancelled" in confirm(o, "Enable smart check-ins", "no")
    assert "clear yes" in confirm(o, "Enable smart check-ins", "yes and delete it")
    run()
    notify.assert_not_called()
    assert not o.memory.smart_check_in("mine")[1]
    assert "Say yes" in "".join(VoiceTurn().stream(
        lambda: o.handle_stream("Smart check in shuru karo", "mine")))
    assert "on" in o.handle("haan", "mine")
    run()
    job(assistant)()
    notify.assert_called_once()
    assert "What needs my attention?" in str(notify.call_args)
    assert "open task" in o.handle("Why did you check in?", "mine")
    assert "financial notes" in o.handle("What needs my attention?", "mine")
    for secret in ("Indigo", "financial notes"):
        assert secret not in str(notify.call_args) + str(o.memory.smart_check_in("mine"))
    assert not o.memory.recent("mine", 30)
    assert all(r["args"] == "{}" and not r["message"] for r in o.audit.recent())
    assert not any("smart_check_in" in str(spec) for spec in o.registry.function_specs())
    with closing(MemoryStore(o.memory.db_path)) as other:
        assert not other.claim_check_in("mine", NOW.date().isoformat())


def test_paused_focus_and_silence_during_work_or_recent_chat(assistant):
    o, _, notify = assistant
    confirm(o, "Turn on proactive check-ins")
    run = job(assistant)
    run()  # no useful reason
    confirm(o, "Start a focus session on secret recording")
    run()
    confirm(o, "Pause my work, check the last paragraph")
    telemetry = Mock()
    telemetry.operation_stats.return_value = []
    telemetry.turn_started.return_value = True
    job(assistant, telemetry)()
    o.memory.set_reply_preference("mine", "suggestions", "requested")
    run()
    notify.assert_not_called()
    assert "silent" in o.handle("Show my smart check-ins", "mine")
    o.memory.reset_reply_preferences("mine")
    o.memory.set_reply_preference("mine", "language", "hinglish")
    run()
    assert "Main kya kar raha tha?" in str(notify.call_args)
    assert "secret" not in str(notify.call_args) and "paragraph" not in str(notify.call_args)
    assert "paused" in o.handle("Why did you check in?", "mine")
    assert o.memory.work_snapshot("mine").state["phase"] == "paused"


def test_user_feedback_learns_original_slot_and_expires(assistant):
    o, brief, notify = assistant
    project(o)
    confirm(o, "Enable smart check-ins")
    run = job(assistant)
    for delta in (0, 1):
        brief.now.return_value = NOW + timedelta(days=delta)
        run()
        brief.now.return_value += timedelta(hours=3)
        confirm(o, "Bad time for a check-in")
        assert "already" in o.handle("Bad time for a check-in", "mine")
    assert "10:00 to 12:00" in o.handle("Smart check-ins status", "mine")
    brief.now.return_value = NOW + timedelta(days=2)
    run()
    assert notify.call_count == 2
    brief.now.return_value += timedelta(hours=2)
    run()
    assert notify.call_count == 3
    brief.now.return_value = NOW + timedelta(days=28)
    run()
    assert notify.call_count == 4
    assert "mutes" not in o.handle("Smart check-ins status", "mine")
    confirm(o, "Disable smart check-ins")
    assert o.memory.smart_check_in("mine")[1] == {}
    brief.now.return_value += timedelta(days=1)
    run()
    assert notify.call_count == 4


def test_meeting_unreadable_file_and_imminent_commitment(assistant, tmp_path):
    o, _, notify = assistant
    confirm(o, "Enable smart check-ins")
    project(o)
    path = tmp_path / "agenda.ics"
    o.config.data["calendar"]["ics_path"] = str(path)
    run = job(assistant)
    run()
    for start in ("1000", "1018", "1025"):
        path.write_text("BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Private interview\n"
                        f"DTSTART:20261229T{start}00\nDTEND:20261229T110000\nEND:VEVENT\nEND:VCALENDAR\n")
        run()
        if start != "1025":
            notify.assert_not_called()
    notify.assert_called_once()
    assert "interview" not in str(notify.call_args)
    assert "commitment" in o.handle("Why did you check in?", "mine")


def test_follow_up_uses_only_recent_fired_unconfirmed_one_offs(assistant):
    o, brief, notify = assistant
    store = brief.reminders
    confirm(o, "Enable smart check-ins")
    for name, minutes in [("done", 50), ("stale", 1441), ("early", 29), ("snoozed", 45),
                          ("remind me to call Jo at 5 pm", 30)]:
        when = (NOW - timedelta(minutes=minutes)).timestamp()
        rid = store.add(name, when)
        assert store.mark_fired(rid, when)
        if name == "done":
            store.complete(rid)
        if name == "snoozed":
            store.snooze(rid, (NOW + timedelta(hours=2)).timestamp())
    before = store.open_reminders()
    job(assistant)()
    assert "Show my reminder follow-ups" in str(notify.call_args)
    assert "Jo" not in str(notify.call_args)
    assert "default session" in o.handle("Show my reminder follow-ups", "other")
    result = o.handle("What should I follow up on?", "mine")
    assert "call Jo" in result and "don't know" in result
    assert all(word not in result for word in ("stale", "early", "snoozed", "done"))
    assert "call Jo" in o.handle("Reminder follow ups dikhao", "mine")
    assert before == store.open_reminders()
    assert not o.memory.recent("mine", 30)
    assert "cleared" in o.handle(f"Mark reminder {rid} done", "mine")
    assert "call Jo" not in o.handle("Show my reminder follow-ups", "mine")


def test_quiet_hours_skip_and_fixed_only_once(assistant):
    o, brief, notify = assistant
    confirm(o, "Enable smart check-ins")
    project(o)
    o.config.data["brief"]["check_in_at"] = "10:30"
    run = job(assistant)
    run()
    brief.now.return_value = NOW.replace(hour=19)
    run()
    brief.now.return_value = NOW.replace(hour=11)
    confirm(o, "Skip smart check-ins today")
    run()
    brief.now.return_value += timedelta(days=1)
    assert o.memory.claim_check_in("mine", brief.now().date().isoformat())
    run()
    notify.assert_not_called()
    brief.now.return_value += timedelta(days=1)
    run()
    notify.assert_called_once()


@pytest.mark.parametrize("minutes,reason", [(10, "commitment"), (-20, "overdue")])
def test_time_sensitive_items_outrank_project_and_are_never_read_aloud(assistant, minutes, reason):
    o, brief, notify = assistant
    confirm(o, "Enable smart check-ins")
    project(o)
    brief.reminders.add("Confidential call", (NOW + timedelta(minutes=minutes)).timestamp())
    job(assistant)()
    notify.assert_called_once()
    assert "Confidential" not in str(notify.call_args)
    assert reason in o.handle("Why did you check in?", "mine")


def test_inaccessible_or_excluded_sources_and_late_job(assistant):
    o, brief, notify = assistant
    confirm(o, "Enable smart check-ins")
    when = NOW.timestamp() - 3600
    rid = brief.reminders.add("Confidential", when)
    assert brief.reminders.mark_fired(rid, when)
    o.config.data["brief"]["sections"] = ["focus"]
    job(assistant)()
    o.config.data["brief"]["sections"] = ["focus", "reminders"]
    brief.now.side_effect = [NOW, NOW + timedelta(minutes=10)]
    job(assistant)()
    notify.assert_not_called()
    brief.now.side_effect = None
    job(assistant)()
    notify.assert_called_once()


def test_recurring_reminders_and_outdated_confirmations(assistant):
    o, brief, notify = assistant
    confirm(o, "Enable smart check-ins")
    when = NOW.timestamp() - 3600
    rid = brief.reminders.add("Daily", when, rrule="FREQ=DAILY")
    assert brief.reminders.mark_fired(rid, when)
    job(assistant)()
    notify.assert_not_called()
    assert "Daily" not in o.handle("Show my reminder follow-ups", "mine")
    assert "Say yes" in o.handle("Skip smart check-ins today", "mine")
    brief.now.return_value += timedelta(days=1)
    assert "changed" in o.handle("yes", "mine")
    assert "skip" not in o.memory.smart_check_in("mine")[1]


def test_changed_consent_or_project_cancels_stale_decisions(assistant):
    o, _, notify = assistant
    project(o)
    confirm(o, "Enable smart check-ins")
    rev, state = o.memory.smart_check_in("mine")
    assert "Say yes" in o.handle("Skip smart check-ins today", "mine")
    with closing(MemoryStore(o.memory.db_path)) as other:
        assert other.save_smart_check_in("mine", rev, {})
    assert "changed" in o.handle("yes", "mine")
    assert not o.memory.save_smart_check_in("mine", rev, state)
    confirm(o, "Enable smart check-ins")
    run = job(assistant)
    with patch("nandi.tools.smart_check_in._reason") as reason:
        def start_focus(*args):
            confirm(o, "Start a focus session")
            return "task"
        reason.side_effect = start_focus
        run()
    notify.assert_not_called()
    assert o.memory.claim_check_in("mine", NOW.date().isoformat())


@pytest.mark.parametrize("value", [-1, True, 19, "9"])
def test_invalid_hours_fail_closed(assistant, value):
    o, _, notify = assistant
    o.config.data["brief"]["smart_start_hour"] = value
    assert not schedule_smart_check_in(o.config, Mock(), lambda fn: fn, notify)
    assert "hours" in o.handle("Enable smart check-ins", "mine")


def test_fixed_time_must_allow_smart_prompt_within_hours(assistant):
    o, brief, notify = assistant
    for value in ("broken", "19:30", "18:59"):
        brief.settings.check_in_at = o.config.data["brief"]["check_in_at"] = value
        assert not schedule_smart_check_in(o.config, Mock(), lambda fn: fn, notify)
        assert "fixed check-in time" in o.handle("Enable smart check-ins", "mine")
