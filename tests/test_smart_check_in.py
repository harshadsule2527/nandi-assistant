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


def job(assistant, telemetry=None, idle=None):
    o, brief, notify = assistant
    sched = Mock()
    guard = Mock(side_effect=lambda fn: fn)
    assert schedule_smart_check_in(o.config, sched, guard, notify, now=brief.now, telemetry=telemetry, idle=idle)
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


def test_work_check_in_is_private_opt_in_and_details_are_fresh(assistant):
    o, brief, notify = assistant
    idle = Mock(side_effect=[901, 20])
    run = job(assistant, idle=idle)
    project(o)
    confirm(o, "I got interrupted, find invoice")
    assert "off" in o.handle("Show my work check-ins", "mine")
    assert "default session" in o.handle("Enable work check-ins", "guest")
    assert "cancelled" in confirm(o, "Enable work check-ins", "no")
    assert "clear yes" in confirm(o, "Enable work check-ins", "yes and open Chrome")
    run()
    idle.assert_not_called()
    preview = o.handle("Enable work check-ins", "mine")
    assert "idle duration" in preview and "text-only" in preview and "daily limit" in preview
    assert "on" in o.handle("yes", "mine")
    assert "Text only" in o.handle("Show my work check-ins", "mine")
    run()
    notify.assert_not_called()
    brief.now.return_value += timedelta(minutes=5)
    run()
    run()
    notify.assert_called_once()
    assert notify.call_args.kwargs["spoken"] == ""
    assert "Show my work window" in notify.call_args.args[1]
    assert "break" in o.handle("Why did you check in?", "mine")
    for word in ["Indigo", "financial", "invoice"]:
        assert word not in str(notify.call_args) + str(o.memory.smart_check_in("mine"))
    confirm(o, "Edit project task one to check playback")
    result = o.handle("Show my work window", "mine")
    assert "playback" in result and "invoice" in result and "financial" not in result
    assert "verify" in result and "focus block" not in result
    assert o.memory.work_snapshot("mine").state["phase"] == "paused"
    confirm(o, "Complete project task one")
    assert "No saved" in o.handle("What can I work on now?", "mine")
    assert not o.memory.recent("mine", 100)
    assert all(row["args"] == "{}" and not row["message"] for row in o.audit.recent())
    assert not o.memory.claim_check_in("mine", NOW.date().isoformat())
    confirm(o, "Disable work check-ins")
    assert o.memory.smart_check_in("mine")[1] == {}


def calendar(assistant, tmp_path, *events):
    o, brief, _ = assistant
    path = tmp_path / "local.ics"
    body = "".join("BEGIN:VEVENT\nSUMMARY:Private meeting\n"
                   f"DTSTART:20261229T{start}00\nDTEND:20261229T{end}00\nEND:VEVENT\n" for start, end in events)
    path.write_text("BEGIN:VCALENDAR\n" + body + "END:VCALENDAR\n")
    brief.ics_path = o.config.data["calendar"]["ics_path"] = str(path)
    return path


@pytest.mark.parametrize("end,next_start,expected", [
    ("0959", "1115", False), ("1000", "1035", True), ("1015", "1045", True),
    ("1016", "1115", False), ("1014", "1034", False), ("1010", "1018", False),
])
def test_work_prompt_respects_event_boundary_and_transition_buffer(assistant, tmp_path, end, next_start, expected):
    o, _, notify = assistant
    project(o)
    confirm(o, "Turn on work check-ins")
    calendar(assistant, tmp_path, ("0900", end), (next_start, "1200"))
    job(assistant, idle=lambda: 30)()
    assert notify.call_count == int(expected)
    if expected:
        assert "scheduled event" in o.handle("Why did you check in?", "mine")
        assert "Private meeting" not in str(notify.call_args)
        reply = o.handle("What's my work window?", "mine")
        assert "financial notes" in reply and "focus block" in reply
        assert ("15-minute" if next_start == "1035" else "25-minute") in reply


def test_work_stays_quiet_without_evidence_or_a_clear_schedule(assistant, tmp_path):
    o, brief, notify = assistant
    project(o)
    confirm(o, "Enable work check-ins")
    for idle in [0, None, 305, 960]:
        job(assistant, idle=lambda: idle)()
    path = calendar(assistant, tmp_path, ("0900", "1010"))
    for idle in [None, 300]:
        job(assistant, idle=lambda: idle)()
    run = job(assistant, idle=lambda: 10)
    path.write_text("broken export")
    run()
    calendar(assistant, tmp_path, ("0900", "1010"))
    rid = brief.reminders.add("due soon", (NOW + timedelta(minutes=19)).timestamp())
    run()
    brief.reminders.complete(rid)
    o.memory.set_reply_preference("mine", "suggestions", "requested")
    run()
    o.memory.reset_reply_preferences("mine")
    confirm(o, "Start a focus session")
    run()
    confirm(o, "Pause my work")
    confirm(o, "Snooze work check-ins for 30 minutes")
    run()
    notify.assert_not_called()
    confirm(o, "Resume work check-ins")
    run()
    notify.assert_called_once()


def test_work_notification_is_generic_text_only_and_voice_review_is_private(assistant, tmp_path, monkeypatch):
    from nandi.health.runtime import _notify
    from nandi.scheduler import notify as delivery

    o, brief, _ = assistant
    for name in ("_console", "_toast", "_beep", "_speaker"):
        monkeypatch.setattr(delivery, name, Mock())
    project(o)
    calendar(assistant, tmp_path, ("0900", "1010"), ("1050", "1100"))
    o.memory.set_reply_preference("mine", "language", "hinglish")
    confirm(o, "Work check in shuru karo", "haan")
    assert "text only" in o.handle("Turn on spoken check-ins", "mine")
    assert not o.awaiting_answer("mine")
    job((o, brief, _notify), idle=lambda: 10)()
    delivery._speaker.assert_not_called()
    delivery._beep.assert_not_called()
    for channel in (delivery._toast, delivery._console):
        channel.assert_called_once()
        message = str(channel.call_args)
        assert "Abhi kya kaam karun?" in message
        assert all(word not in message for word in ("Indigo", "financial", "Private meeting"))
    turn = VoiceTurn()
    reply = "".join(turn.stream(lambda: o.handle_stream("Abhi kya kaam karun?", "mine")))
    assert turn.private_reply and "financial notes" in reply
    assert not o.memory.recent("mine", 100)


def test_voice_console_hides_work_topics_notes_and_confirmation(assistant, capsys):
    from nandi.voice.loop import VoiceLoop

    o, _, _ = assistant
    listener, tts = Mock(), Mock()
    listener.listen.side_effect = ["Start a focus   session on private drawing", "yes",
                                   "Pause my work, finish engraving", "yes", "Show my work window"]
    loop = VoiceLoop(Mock(), listener, tts, o, "mine")
    for _ in range(5):
        assert loop.run_once()
    assert "engraving" in str(tts.speak.call_args_list)
    output = capsys.readouterr().out
    assert "engraving" not in output and "drawing" not in output
    assert not o.memory.recent("mine", 100)


def test_work_window_without_opt_in_is_session_scoped_and_discards_stale_details(assistant, tmp_path):
    from nandi.tools.work_window import review_window

    o, _, notify = assistant
    project(o)
    calendar(assistant, tmp_path, ("0900", "1045"))
    assert "No saved" in o.handle("Show my work window", "guest")
    reply = o.handle("Show my work window", "mine")
    assert "in progress" in reply and "financial notes" in reply and "focus block" not in reply

    def edit_during_read(*args):
        old = review_window(*args)
        confirm(o, "Edit project task one to prepare slides")
        return old

    with patch("nandi.tools.work_window.review_window", side_effect=edit_during_read):
        reply = o.handle("Show my work window", "mine")
    assert "changed" in reply and "financial" not in reply
    assert "prepare slides" in o.handle("Show my work window", "mine")
    assert not o.memory.smart_check_in("mine")[1]
    notify.assert_not_called()


def test_return_needs_consecutive_samples_same_consent_and_work(assistant):
    o, brief, notify = assistant
    project(o)
    confirm(o, "Enable work check-ins")
    run = job(assistant, idle=Mock(side_effect=[1000, 10] * 3))
    run()
    brief.now.return_value += timedelta(minutes=20)
    run()
    run()
    confirm(o, "Edit project task one to new text")
    brief.now.return_value += timedelta(minutes=5)
    run()
    run()
    confirm(o, "Disable work check-ins")
    confirm(o, "Enable work check-ins")
    brief.now.return_value += timedelta(minutes=5)
    run()
    notify.assert_not_called()


def test_work_routine_deduplicates_and_respects_other_modes(assistant):
    o, brief, notify = assistant
    project(o)
    confirm(o, "Enable smart check-ins")
    confirm(o, "Enable work check-ins")
    confirm(o, "Enable routine learning")
    for day in [1, 2]:
        o.memory.observe_routine("mine", "progress", NOW - timedelta(days=day))
    job(assistant, idle=lambda: 3)()
    notify.assert_not_called()
    o.memory.observe_routine("mine", "progress", NOW - timedelta(days=3))
    job(assistant, idle=lambda: 3)()
    assert "usual" in o.handle("Why did you check in?", "mine")
    brief.now.return_value += timedelta(days=6)
    job(assistant, idle=lambda: 3)()
    notify.assert_called_once()
    brief.now.return_value += timedelta(days=1)
    job(assistant, idle=lambda: 3)()
    assert notify.call_count == 2
    assert "still on" in confirm(o, "Disable work check-ins")
    assert o.memory.smart_check_in("mine")[1] == {"enabled": True, "feedback": {}}
    assert not o.memory.claim_check_in("mine", brief.now().date().isoformat())


def test_routine_revocation_during_work_check_cancels_prompt(assistant, monkeypatch):
    o, _, notify = assistant
    project(o)
    confirm(o, "Enable work check-ins")
    confirm(o, "Enable routine learning")

    def revoke(*args):
        confirm(o, "Forget my routines")
        return "previously matched"

    monkeypatch.setattr("nandi.tools.work_window.project_hint", revoke)
    job(assistant, idle=lambda: 3)()
    notify.assert_not_called()
    assert o.memory.claim_check_in("mine", NOW.date().isoformat())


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


def test_personal_permissions_are_independent_and_prompt_is_discreet(assistant):
    o, _, notify = assistant
    run = job(assistant)
    confirm(o, "Remember Avni as my sister")
    confirm(o, "Add commitment for Avni to collect a parcel")
    confirm(o, "Save personal preference quiet mornings")
    assert "off" in o.handle("Show my personal check-ins", "mine")
    assert "default session" in o.handle("Enable personal check-ins", "other")
    assert "cancelled" in confirm(o, "Enable proactive assistance", "no")
    confirm(o, "Enable smart check-ins")
    with patch.object(MemoryStore, "open_personal_kinds", side_effect=AssertionError("no consent")):
        run()
    notify.assert_not_called()
    assert "clear yes" in confirm(o, "Enable personal check-ins", "yes and call Avni")
    prompt = o.handle("Enable personal check-ins", "mine")
    assert "commitments" in prompt and "spoken" in prompt and "Avni" not in prompt
    assert "on" in o.handle("haan", "mine")
    assert "share one" in o.handle("Show my personal check-ins", "mine")
    with patch.object(MemoryStore, "personal_state", side_effect=AssertionError("no background text")):
        run()
        job(assistant)()
    notify.assert_called_once()
    assert "open commitment" in notify.call_args.kwargs["spoken"]
    assert "personal commitment" in o.handle("Why did you check in?", "mine")
    assert "collect a parcel" in o.handle("What's my personal next step?", "mine")
    assert not o.memory.recent("mine", 100)
    assert all(r["args"] == "{}" and not r["message"] for r in o.audit.recent())
    for word in ("Avni", "sister", "parcel", "mornings"):
        assert word not in str(notify.call_args) + str(o.memory.smart_check_in("mine"))
    assert "still on" in confirm(o, "Disable personal check-ins")
    assert "reason" not in o.memory.smart_check_in("mine")[1]
    assert "off" in o.handle("Personal check-ins status", "mine")
    assert "are on" in o.handle("Smart check-ins status", "mine")
    assert not o.memory.claim_check_in("mine", NOW.date().isoformat())
    assert "Avni" in o.handle("Show my personal memory", "mine")


def test_rotate_categories_and_read_only_current_details(assistant):
    o, brief, notify = assistant
    project(o)
    confirm(o, "Add personal goal learn piano")
    confirm(o, "Add commitment write the letter")
    confirm(o, "Enable smart check-ins")
    confirm(o, "Enable personal check-ins")
    run = job(assistant)
    for offset, expected in enumerate(("commitment", "goal", "task", "commitment")):
        brief.now.return_value = NOW + timedelta(days=offset)
        run()
        run()
        assert notify.call_count == offset + 1
        assert o.memory.smart_check_in("mine")[1]["reason"] == expected
        if expected == "goal":
            assert "ten minutes" in notify.call_args.kwargs["spoken"]
            assert "piano" in o.handle("What's my personal next step?", "mine")
    confirm(o, "Edit personal memory 2 to send the card")
    assert "send the card" in o.handle("Show my personal next step", "mine")
    confirm(o, "Complete commitment 2")
    assert "piano" in o.handle("What's my personal next step?", "mine")
    confirm(o, "Complete personal goal 1")
    assert "no open" in o.handle("What's my personal next step?", "mine")
    assert "still on" in confirm(o, "Disable smart check-ins")
    brief.now.return_value += timedelta(days=1)
    run()
    assert notify.call_count == 4  # Personal check-ins alone do not announce project tasks.
    assert o.memory.open_personal_kinds("mine")[1] == set()


@pytest.mark.parametrize("minutes,reason", [(4, None), (5, "soon"), (15, "soon"), (16, "prepare"),
                                             (30, "prepare"), (31, "goal"), (-1, "overdue")])
def test_preparation_window_precedes_personal_goal(assistant, minutes, reason):
    o, brief, notify = assistant
    confirm(o, "Enable proactive assistance")
    confirm(o, "Add personal goal secret practice")
    brief.reminders.add("Private rehearsal", (NOW + timedelta(minutes=minutes)).timestamp())
    job(assistant)()
    assert o.memory.smart_check_in("mine")[1].get("reason") == reason
    assert notify.call_count == int(reason is not None)
    assert "rehearsal" not in str(notify.call_args) and "practice" not in str(notify.call_args)
    if reason == "prepare":
        assert "What's next?" in notify.call_args.kwargs["spoken"]
        assert "Private rehearsal" in o.handle("What's next?", "mine")


def test_personal_snooze_resume_skip_and_delivery_across_restarts(assistant):
    o, brief, notify = assistant
    confirm(o, "Enable personal check-ins")
    confirm(o, "Add commitment return book")
    for text in ("Snooze check-ins for 4 minutes", "Snooze check-ins for 25 hours"):
        assert "24 hours" in o.handle(text, "mine")
        assert not o.awaiting_answer("mine")
    confirm(o, "Make check-ins text only")
    confirm(o, "Snooze check-ins for an hour")
    assert "11:15 am" in o.handle("Show my personal check-ins", "mine")
    brief.now.return_value = NOW + timedelta(minutes=59)
    job(assistant)()
    notify.assert_not_called()
    brief.now.return_value += timedelta(minutes=1)
    job(assistant)()
    assert notify.call_args.kwargs["spoken"] == ""
    brief.now.return_value += timedelta(days=1)
    confirm(o, "Turn on spoken check-ins")
    confirm(o, "Skip personal check-ins today")
    job(assistant)()
    assert notify.call_count == 1
    confirm(o, "Resume check-ins")
    job(assistant)()
    assert notify.call_count == 2 and notify.call_args.kwargs["spoken"]
    confirm(o, "Stop all check-ins")
    assert o.memory.smart_check_in("mine")[1] == {}
    assert "return book" in o.handle("Show my commitments", "mine")


def test_personal_revision_race_does_not_use_up_daily_prompt(assistant, monkeypatch):
    o, _, notify = assistant
    confirm(o, "Enable personal check-ins")
    confirm(o, "Add personal goal learn drums")
    run = job(assistant)
    original = MemoryStore.open_personal_kinds

    def finish_during_check(store, session):
        result = original(store, session)
        confirm(o, "Complete personal goal 1")
        return result

    with monkeypatch.context() as m:
        m.setattr(MemoryStore, "open_personal_kinds", finish_during_check)
        run()
    run()
    notify.assert_not_called()
    assert "day" not in o.memory.smart_check_in("mine")[1]
    confirm(o, "Reopen personal goal 1")
    run()
    notify.assert_called_once()


def test_voice_personal_check_in_suppression_and_hinglish(assistant):
    o, brief, notify = assistant
    confirm(o, "Personal check in shuru karo", "haan")
    confirm(o, "Add personal goal paint mountains")
    run = job(assistant)
    o.memory.set_reply_preference("mine", "suggestions", "requested")
    run()
    o.memory.reset_reply_preferences("mine")
    confirm(o, "Start a focus session on revision")
    run()
    confirm(o, "End focus session")
    brief.now.return_value = NOW.replace(hour=20)
    run()
    notify.assert_not_called()
    brief.now.return_value = NOW
    o.memory.set_reply_preference("mine", "language", "hinglish")
    run()
    assert "Mera agla personal step kya hai?" in notify.call_args.kwargs["spoken"]
    turn = VoiceTurn()
    reply = "".join(turn.stream(lambda: o.handle_stream("Mera agla personal step kya hai?", "mine")))
    assert turn.private_reply and "mountains" in reply and "das minute" in reply
    assert not o.memory.recent("mine", 50)
