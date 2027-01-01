"""Durable plan work with an isolated DB, simulated time and silent notification spy."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from datetime import datetime, timedelta
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools import plan_jobs


PLAN = "create plan Test with steps read my screen then delete project Test"
FOCUS = "Start next plan step in 10 minutes for 25 minutes"
CHECK = "Run plan checks in the background"


def confirm(o, question):
    response = o.handle(question, "s")
    assert "Say yes or no" in response, response
    return o.handle("yes", "s")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected model")))
    monkeypatch.setattr(plan_jobs, "scheduler_available", lambda: True)
    config = load_config()
    config.data["memory"]["ltm"]["enabled"] = False
    config.data["models"]["default"] = "mock"
    config.data["brief"] = {"sections": ["calendar", "reminders"]}
    config.data["calendar"] = {}
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]\n")
    e = SimpleNamespace(config=config, now=datetime(2027, 1, 1, 9), notify=Mock(), path=tmp_path / "test.ics")
    with ExitStack() as stack:
        def start():
            e.o = stack.enter_context(closing(app.build_orchestrator(config)))
            e.brief = next(t for t in e.o.registry.tools if t.name == "morning_brief")
            e.brief.now = lambda: e.now
            e.memory = e.o.memory
            sched = Mock()
            plan_jobs.schedule_plan_jobs(config, sched, lambda f: f, e.notify, clock=e.brief.now)
            e.tick = sched.every.call_args.args[2]
        e.start = start
        start()
        confirm(e.o, PLAN)
        yield e


def test_restart_private_voice_and_verified_pause(env):
    e = env
    def voice(text):
        turn = VoiceTurn()
        reply = "".join(turn.stream(lambda: e.o.handle_stream(text, "s")))
        assert turn.private_reply
        return reply
    assert "No calendar" in voice(FOCUS)
    assert not e.memory.plan_job("s")[1]
    assert "Queued" in voice("haan")
    assert "No plan job" in e.o.handle("show plan job", "guest")
    assert "already" in e.o.handle(CHECK, "s")
    e.tick()
    assert not e.notify.called
    e.o.close()
    e.start()
    e.now += timedelta(minutes=12)
    e.tick()
    assert "Verified focus" in voice("plan job dikhao")
    assert e.memory.work_snapshot("s").state["index"] == 0
    e.o.close()
    e.start()
    e.now += timedelta(minutes=23)
    e.tick()
    e.tick()
    assert "paused" in voice("verify my plan job")
    assert e.memory.work_snapshot("s").state["phase"] == "paused"
    assert "1. Next" in voice("show my plan")
    assert e.notify.call_count == 2
    assert all(c.kwargs == {"spoken": ""} for c in e.notify.call_args_list)
    assert "screen" not in str(e.notify.call_args_list) + json.dumps(e.memory.plan_job("s"))
    assert not e.memory.recent("s", 50)
    assert all(r["tool"] == "task_plan" and r["args"] == "{}" and not r["message"] for r in e.o.audit.recent())


def test_concurrent_workers_commit_one_start_and_one_pause(env):
    e = env
    confirm(e.o, "Focus on my plan for 10 minutes")
    for phase in ("active", "paused"):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: e.tick(), range(4)))
        snap = e.memory.work_snapshot("s")
        assert snap.state["phase"] == phase
        assert snap.revision == e.notify.call_count == (1 if phase == "active" else 2)
        e.now += timedelta(minutes=10)


def test_cancel_before_start_and_while_running(env):
    e = env
    confirm(e.o, FOCUS)
    assert "cancelled" in confirm(e.o, "cancel plan job")
    e.now += timedelta(minutes=11)
    e.tick()
    assert not e.memory.work_snapshot("s").state
    assert "cancelled" in e.o.handle("show my plan job", "s")
    confirm(e.o, "focus on my plan for 5 minutes")
    e.tick()
    assert "paused" in confirm(e.o, "cancel my plan timer")
    assert e.memory.work_snapshot("s").state["phase"] == "paused"
    assert "1. Next" in e.o.handle("show my plan", "s")


def test_no_mixed_or_expired_approval_or_malformed_duration(env):
    o = env.o
    assert "Say yes" in o.handle(FOCUS, "s")
    assert "cancelled" in o.handle("yes and delete project Test", "s")
    o.confirm_timeout = 0
    assert "Say yes" in o.handle(FOCUS, "s")
    assert "timed out" in o.handle("yes", "s")
    for duration in ("0 minutes", "181 minutes", "20 minutes then read my screen", "one hour"):
        o.handle("start next step for " + duration, "s")
        assert not o.awaiting_answer("s")
    assert o.memory.plan_job("s") == (0, {})
    assert not o.memory.recent("s", 50)


def test_dont_start_after_expiry_or_project_change(env):
    e = env
    confirm(e.o, FOCUS)
    e.now += timedelta(minutes=35)
    e.tick()
    assert "passed" in e.o.handle("show plan job", "s")
    confirm(e.o, FOCUS)
    confirm(e.o, "edit project task one to new work")
    e.now += timedelta(minutes=10)
    e.tick()
    assert "changed" in e.o.handle("show plan job", "s")
    assert not e.memory.work_snapshot("s").state


def test_replacement_focus_is_never_paused(env):
    e = env
    confirm(e.o, "focus on my plan for 5 minutes")
    e.tick()
    confirm(e.o, "finish plan step")
    confirm(e.o, "start next step")
    e.now += timedelta(minutes=5)
    e.tick()
    snap = e.memory.work_snapshot("s")
    assert snap.state["index"] == 1 and snap.state["phase"] == "active"
    assert "Stopped" in e.o.handle("show plan job", "s")


def test_calendar_failure_retry_survives_restart(env):
    e = env
    e.config.data["calendar"]["ics_path"] = str(e.path)
    confirm(e.o, "start next step for 5 minutes")
    e.tick()
    assert "Next attempt" in e.o.handle("show plan job", "s")
    assert not e.memory.work_snapshot("s").state
    e.start()
    e.path.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR")
    e.now += timedelta(seconds=29)
    e.tick()
    assert e.memory.plan_job("s")[1]["attempts"] == 1
    e.now += timedelta(seconds=1)
    e.tick()
    assert e.memory.plan_job("s")[1]["attempts"] == 2
    assert "Verified focus" in e.o.handle("verify plan job", "s")
    assert e.notify.call_count == 1


def test_failed_check_stops_after_three_and_can_be_replaced(env):
    e = env
    e.config.data["calendar"]["ics_path"] = str(e.path)
    e.path.write_text("partial export")
    confirm(e.o, CHECK)
    for seconds in (0, 30, 90, 120):
        e.now += timedelta(seconds=seconds)
        e.tick()
    assert "failed three" in e.o.handle("show plan job", "s")
    assert e.memory.plan_job("s")[1]["attempts"] == 3
    assert e.notify.call_count == 1
    e.path.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR")
    confirm(e.o, "retry plan job")
    e.tick()
    assert "Window checked" in e.o.handle("show plan job", "s")
    assert not e.memory.work_snapshot("s").state


RUN = "Run my plan for 15 minutes per step"
NEW = "Plan and run Garden with steps choose seeds then prepare pots then plant"


def test_reschedule_reuses_duration_and_preserves_completed_steps(env):
    e = env
    assert "No matching" in e.o.handle("reschedule my plan", "s")
    confirm(e.o, RUN)
    e.now += timedelta(minutes=2)
    e.tick()
    assert "active" in e.o.handle("reschedule my plan", "s")
    confirm(e.o, "finish plan step")
    e.now += timedelta(minutes=20)
    e.tick()
    e.now += timedelta(minutes=15)
    e.tick()
    previous = e.memory.plan_job("s")
    review = e.o.handle("reschedule my plan", "s")
    assert "replace" in review and "Step 2 from 09:39 to 09:54" in review
    assert "Step 1" not in review
    e.o.handle("no", "s")
    assert previous == e.memory.plan_job("s")
    assert "Queued 1 focus block." in confirm(e.o, "reschedule my plan for 10 minutes each")
    e.now += timedelta(minutes=2)
    e.tick()
    assert e.memory.work_snapshot("s").state["index"] == 1
    assert "1. Done" in e.o.handle("show my plan", "s")
    e.now += timedelta(minutes=10)
    e.tick()
    assert "Waiting" in e.o.handle("show my plan run", "s")
    confirm(e.o, "plan run band karo")
    assert "cancelled" in e.o.handle("show my plan run", "s")


def test_run_expires_without_unapproved_makeup_window(env):
    e = env
    confirm(e.o, RUN)
    e.now += timedelta(minutes=2)
    e.tick()
    e.now += timedelta(hours=1)
    e.tick()
    assert "has passed" in confirm(e.o, "finish plan step")
    assert "expired" == e.memory.plan_job("s")[1]["status"]
    e.tick()
    assert not e.memory.work_snapshot("s").state
    assert "Queued 1 focus block." in confirm(e.o, "reschedule my plan")
    assert "1. Done" in e.o.handle("show my plan", "s")


def test_interview_run_no_model_and_no_partial_plan_when_time_runs_out(env):
    e = env
    command = "Plan and run tomorrow's interview prep"
    e.now = e.now.replace(hour=23)
    assert "No room" in e.o.handle(command, "s")
    assert not e.o.awaiting_answer("s")
    assert len(e.memory.project_state("s")[2]) == 1
    e.now = e.now.replace(hour=9)
    assert "Plan saved" in confirm(e.o, command)
    assert len(e.memory.plan_job("s")[1]["blocks"]) == 5
    assert "02 January 2027" in e.o.handle("show my plan", "s")


@pytest.mark.parametrize("suffix", ["for 4 minutes each", "for 61 minutes per step", "and read my screen",
                                    "for 10 minutes per step then delete project Test"])
def test_bad_plan_run_not_dispatched_as_a_tool_or_chat(env, suffix):
    e = env
    assert "5 to 60" in e.o.handle("Run my plan " + suffix, "s")
    assert not e.o.awaiting_answer("s")
    assert not e.memory.plan_job("s")[1]
    assert not e.memory.recent("s", 50)


def test_plan_run_source_failure_and_transient_retry(env):
    e = env
    e.config.data["calendar"]["ics_path"] = str(e.path)
    assert "could not verify" in e.o.handle(RUN, "s")
    assert not e.o.awaiting_answer("s")
    e.path.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR")
    confirm(e.o, RUN)
    e.now += timedelta(minutes=2)
    e.path.write_text("partial")
    e.tick()
    assert "Next attempt" in e.o.handle("show my plan run", "s")
    assert not e.memory.work_snapshot("s").state
    e.o.close()
    e.start()
    e.path.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR")
    e.now += timedelta(seconds=30)
    e.tick()
    assert e.memory.work_snapshot("s").state["phase"] == "active"
    assert "Next block" in confirm(e.o, "finish plan step")


def test_reminder_arriving_in_later_window_at_commit_cancels_entire_run(env, monkeypatch):
    e = env
    original = e.memory.save_plan_job

    def insert_during_commit(*args, **kwargs):
        e.brief.reminders.add("private", e.now.timestamp() + 65 * 60)
        return original(*args, **kwargs)

    monkeypatch.setattr(e.memory, "save_plan_job", insert_during_commit)
    assert "changed" in confirm(e.o, NEW)
    assert "garden" not in e.memory.project_state("s")[2]
    assert not e.memory.plan_job("s")[1]


def test_plan_run_searches_all_sources_and_waits_for_verified_completion(env):
    e = env
    e.config.data["calendar"]["ics_path"] = str(e.path)
    e.path.write_text("BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Private meeting\nDTSTART:20270101T090500\n"
                      "DTEND:20270101T093000\nEND:VEVENT\nEND:VCALENDAR")
    e.brief.reminders.add("Private reminder", (e.now + timedelta(minutes=55)).timestamp())
    preview = e.o.handle(RUN, "s")
    assert "09:30 to 09:45" in preview and "09:56 to 10:11" in preview
    assert "read my screen" in preview and "delete project Test" in preview
    assert "Private" not in preview and not e.memory.plan_job("s")[1]
    assert "Queued" in e.o.handle("haan", "s")
    assert "already" in e.o.handle(RUN, "s")
    assert "scheduled" in e.o.handle("start next step", "s")
    assert not e.o.awaiting_answer("s")
    assert "No plan job" in e.o.handle("show my plan run", "other")
    e.now = e.now.replace(minute=30)
    e.tick()
    assert e.memory.work_snapshot("s").state["phase"] == "active"
    e.now += timedelta(minutes=15)
    e.tick()
    assert "Waiting" in e.o.handle("show my plan run", "s")
    assert "reschedule" in e.o.handle("show my plan", "s")
    assert "reschedule" in e.o.handle("start plan step", "s")
    assert not e.o.awaiting_answer("s")
    e.o.close()
    e.start()
    e.now += timedelta(minutes=12)
    e.tick()
    snap = e.memory.work_snapshot("s")
    assert snap.state["phase"] == "paused" and snap.state["index"] == 0
    assert not any(t["done"] for t in snap.projects[snap.active]["tasks"])
    assert "allow step 2" in e.o.handle("finish plan step", "s")
    assert "Next block" in e.o.handle("yes", "s")
    assert not e.memory.work_snapshot("s").state
    e.tick()
    assert e.memory.work_snapshot("s").state["index"] == 1
    assert "verify the goal" in e.o.handle("finish plan step", "s")
    assert "All steps complete" in e.o.handle("yes", "s")
    e.now += timedelta(hours=1)
    e.tick()
    assert "run complete" in e.o.handle("plan run dikhao", "s")
    assert not e.memory.work_snapshot("s").state
    assert "All steps complete" in e.o.handle("show my plan", "s")
    assert len(e.brief.reminders.pending()) == 1 and e.notify.call_count == 3
    assert all(c.kwargs == {"spoken": ""} for c in e.notify.call_args_list)
    assert "screen" not in str(e.notify.call_args_list)
    assert not e.memory.recent("s", 50)
    assert all(row["tool"] == "task_plan" and row["args"] == "{}" and not row["message"]
               for row in e.o.audit.recent())


def test_create_and_queue_one_review_private_voice(env):
    e = env
    def voice(text):
        turn = VoiceTurn()
        reply = "".join(turn.stream(lambda: e.o.handle_stream(text, "s")))
        assert turn.private_reply
        return reply
    preview = voice(NEW)
    assert "Garden" in preview and "prepare pots" in preview and "10:02" in preview
    assert "garden" not in e.memory.project_state("s")[2]
    assert "Plan saved" in voice("haan")
    assert "step 2" in voice("show my plan run")
    assert "choose seeds" in voice("show my plan")
    assert "seeds" not in json.dumps(e.memory.plan_job("s"))
    e.o.close()
    e.start()
    e.now += timedelta(minutes=2)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _: e.tick(), range(3)))
    snap = e.memory.work_snapshot("s")
    assert snap.active == "garden" and snap.state["project"] == "garden"
    e.notify.assert_called_once()
    assert "paused" in confirm(e.o, "cancel my plan run")
    assert "cancelled" in e.o.handle("show plan job", "s")
    e.now += timedelta(hours=1)
    e.tick()
    assert e.memory.work_snapshot("s").state["phase"] == "paused"
    assert "1. Next" in e.o.handle("show my plan", "s")


@pytest.mark.parametrize("answer", ["no", "yes and open chrome", "haan then mute"])
def test_new_sequence_requires_explicit_approval(env, answer):
    e = env
    before = e.memory.work_snapshot("s")
    assert "Say yes" in e.o.handle(NEW, "s")
    assert "cancelled" in e.o.handle(answer, "s")
    assert e.memory.work_snapshot("s") == before
    assert not e.memory.plan_job("s")[1]


def test_review_preserves_exact_times_and_rejects_new_conflict(env):
    e = env
    assert "09:02" in e.o.handle(NEW, "s")
    e.brief.reminders.add("secret", (e.now + timedelta(minutes=70)).timestamp())
    assert "no longer available" in e.o.handle("yes", "s")
    assert not e.memory.plan_job("s")[1] and "garden" not in e.memory.project_state("s")[2]
    assert "09:02" in e.o.handle(RUN, "s")
    e.now += timedelta(minutes=2)
    assert "no longer available" in e.o.handle("yes", "s")
    assert not e.memory.plan_job("s")[1]


def test_commit_failure_rolls_back_creation_finish_and_focus(env):
    e = env
    with closing(sqlite3.connect(e.memory.db_path)) as db:
        trigger = ("CREATE TRIGGER damage AFTER INSERT ON plan_jobs BEGIN "
                   "UPDATE plan_jobs SET state='{}' WHERE session=NEW.session; END")
        db.execute(trigger)
        before = e.memory.work_snapshot("s")
        assert "verification failed" in confirm(e.o, NEW)
        assert e.memory.work_snapshot("s") == before
        assert not e.memory.plan_job("s")[1]
        db.execute("DROP TRIGGER damage")
        confirm(e.o, NEW)
        e.now += timedelta(minutes=2)
        e.tick()
        before = e.memory.work_snapshot("s")
        db.execute(trigger)
        assert "verification failed" in confirm(e.o, "finish plan step")
        assert e.memory.work_snapshot("s") == before
        assert e.memory.plan_job("s")[1]["status"] == "active"
        db.execute("DROP TRIGGER damage")
        assert "Next block" in confirm(e.o, "finish plan step")


def test_cancel_between_finish_and_confirmation_never_releases_next_step(env):
    e = env
    confirm(e.o, RUN)
    assert "allow step 2" in e.o.handle("finish plan step", "s")
    first = e.o
    e.start()
    confirm(e.o, "cancel plan run")
    assert "changed" in first.handle("yes", "s")
    assert "1. Next" in e.o.handle("show my plan", "s")
    e.now += timedelta(minutes=23)
    e.tick()
    e.notify.assert_not_called()


def test_stale_or_conflicting_later_blocks_stop_the_sequence(env):
    e = env
    confirm(e.o, RUN)
    e.now += timedelta(minutes=2)
    e.tick()
    confirm(e.o, "finish plan step")
    e.brief.reminders.add("conflict", (e.now + timedelta(minutes=25)).timestamp())
    e.now += timedelta(minutes=20)
    e.tick()
    assert "overlaps" in e.o.handle("show my plan run", "s")
    assert not e.memory.work_snapshot("s").state
    assert "run my plan" in e.o.handle("retry plan job", "s")
    confirm(e.o, "mera plan chalao")
    confirm(e.o, "edit project task two to a new task")
    e.now += timedelta(minutes=6)
    e.tick()
    assert "Stopped" in e.o.handle("show my plan run", "s")
    assert not e.memory.work_snapshot("s").state


def test_calendar_and_reminder_window_edges(env):
    e = env
    e.now = datetime(2027, 1, 1, 23, 55)
    e.config.data["calendar"]["ics_path"] = str(e.path)
    e.path.write_text("BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Secret\nDTSTART:20270102T000000\n"
                      "DTEND:20270102T010000\nEND:VEVENT\nEND:VCALENDAR")
    confirm(e.o, "focus on my plan for 10 minutes")
    e.tick()
    assert "overlaps" in e.o.handle("show plan job", "s")
    assert not e.memory.work_snapshot("s").state
    e.brief.reminders.add("Another secret", (e.now + timedelta(minutes=4)).timestamp())
    confirm(e.o, "run plan checks for 5 minutes")
    e.tick()
    assert "overlaps" in e.o.handle("show plan job", "s")
    confirm(e.o, "run plan checks for 4 minutes")
    e.tick()
    assert "Window checked" in e.o.handle("show plan job", "s")
    assert "secret" not in str(e.memory.plan_job("s")).lower()


def test_no_write_after_cancel_during_read(env, monkeypatch):
    e = env
    confirm(e.o, "focus on my plan for 5 minutes")
    def cancel(*args):
        confirm(e.o, "cancel plan job")
        return False
    monkeypatch.setattr(plan_jobs, "_conflict", cancel)
    e.tick()
    assert "cancelled" in e.o.handle("show plan job", "s")
    assert not e.memory.work_snapshot("s").state and not e.notify.called


def test_late_reminder_prevents_a_stale_start(env, monkeypatch):
    e = env
    confirm(e.o, "focus on my plan for 5 minutes")
    original = plan_jobs._conflict

    def insert_late(*args):
        result = original(*args)
        e.brief.reminders.add("Private", e.now.timestamp() + 90)
        return result

    monkeypatch.setattr(plan_jobs, "_conflict", insert_late)
    e.tick()
    assert not e.memory.work_snapshot("s").state and not e.notify.called
    monkeypatch.setattr(plan_jobs, "_conflict", original)
    e.tick()
    assert "overlaps" in e.o.handle("show plan job", "s")
    assert not e.memory.work_snapshot("s").state


def test_failed_readback_rolls_back_effect_and_receipt(env):
    e = env
    confirm(e.o, "focus on my plan for 5 minutes")
    with closing(sqlite3.connect(e.memory.db_path)) as db:
        db.execute("CREATE TRIGGER damage AFTER INSERT ON work_context BEGIN "
                   "UPDATE work_context SET state='{}' WHERE session=NEW.session; END")
        e.tick()
        assert e.memory.work_snapshot("s").revision == 0
        assert e.memory.plan_job("s")[1]["status"] == "retrying"
        assert not e.notify.called
        db.execute("DROP TRIGGER damage")
    e.now += timedelta(seconds=30)
    e.tick()
    assert e.memory.work_snapshot("s").revision == 1
    assert e.notify.call_count == 1


@pytest.mark.parametrize("fail_pause", [False, True])
def test_persistent_verification_failure_stops_without_false_success(env, fail_pause):
    e = env
    confirm(e.o, "focus on my plan for 5 minutes")
    if fail_pause:
        e.tick()
        e.now += timedelta(minutes=5)
    with closing(sqlite3.connect(e.memory.db_path)) as db:
        db.execute("CREATE TRIGGER damage AFTER INSERT ON work_context BEGIN "
                   "UPDATE work_context SET state='{}' WHERE session=NEW.session; END")
        for seconds in (0, 30, 90, 180):
            e.now += timedelta(seconds=seconds)
            e.tick()
        job = e.memory.plan_job("s")[1]
        assert "due" not in job
        status = e.o.handle("show plan job", "s")
        if fail_pause:
            assert "could not verify the pause" in status
            assert e.memory.work_snapshot("s").state["phase"] == "active"
        else:
            assert "No start was saved" in status
            assert not e.memory.work_snapshot("s").state


def test_consent_for_sources_and_job_is_bound_to_review(env):
    e = env
    assert "Say yes" in e.o.handle(FOCUS, "s")
    e.config.data["calendar"]["ics_path"] = str(e.path)
    assert "changed" in e.o.handle("yes", "s")
    assert not e.memory.plan_job("s")[1]
    confirm(e.o, FOCUS)
    e.config.data["calendar"].clear()
    e.now += timedelta(minutes=10)
    e.tick()
    assert "Stopped" in e.o.handle("show plan job", "s")
    assert not e.memory.work_snapshot("s").state


def test_resume_preserves_user_note_and_avoids_stale_cancel(env):
    e = env
    confirm(e.o, "start next step")
    confirm(e.o, "pause my work, review the label")
    confirm(e.o, "start next step for 5 minutes")
    assert "Say yes" in e.o.handle("cancel plan job", "s")
    e.tick()
    assert "changed" in e.o.handle("yes", "s")
    assert e.memory.work_snapshot("s").state["phase"] == "active"
    e.now += timedelta(minutes=5)
    e.tick()
    saved = e.memory.work_snapshot("s").state
    assert saved["phase"] == "paused" and saved["note"] == "review the label"


def test_unavailable_scheduler_is_explicit(env, monkeypatch):
    monkeypatch.setattr(plan_jobs, "scheduler_available", lambda: False)
    assert "scheduler" in env.o.handle(FOCUS, "s")
    assert not env.o.awaiting_answer("s")
    assert not env.memory.plan_job("s")[1]


def test_corrupt_project_update_rolls_back_focus_clear(env):
    e = env
    confirm(e.o, "start next step")
    before = e.memory.work_snapshot("s")
    with closing(sqlite3.connect(e.memory.db_path)) as db:
        db.execute("CREATE TRIGGER damage AFTER UPDATE ON project_state BEGIN "
                   "UPDATE project_state SET active=NULL WHERE session=NEW.session; END")
        assert "verification failed" in confirm(e.o, "finish plan step")
        assert e.memory.work_snapshot("s") == before
        db.execute("DROP TRIGGER damage")
    assert "Step 1 complete" in confirm(e.o, "finish plan step")
    assert not e.memory.work_snapshot("s").state


def test_preexisting_profile_is_migrated_without_replacing_projects(env):
    e = env
    before = e.memory.work_snapshot("s")
    path = e.memory.db_path
    e.o.close()
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TABLE plan_jobs")
    e.tick()
    e.start()
    assert e.memory.work_snapshot("s") == before
    assert e.memory.plan_job("s") == (0, {})
    assert "Queued" in confirm(e.o, CHECK)
    e.tick()
    assert "Window checked" in e.o.handle("show plan job", "s")
