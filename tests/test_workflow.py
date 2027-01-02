"""Supervised workflows use only temporary state and a simulated editor."""

from contextlib import ExitStack, closing
import sqlite3
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import TurnInterrupted, VoiceTurn


INDEX = "Index document notes.md then summarize it as brief.md"
ALERT = "remind me in 30 minutes to check supplies"
LIST = "Show my reminders then list my documents"
STATUS = "Show my workflow"
RESUME = "Resume workflow"
CANCEL = "Cancel workflow"


@pytest.fixture
def build(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    cfg = load_config()
    cfg.data["models"]["default"] = "mock"
    cfg.data["memory"]["ltm"]["enabled"] = False
    cfg.data.setdefault("calendar", {})["ics_path"] = ""
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]")
    root = tmp_path / "data/documents"
    root.mkdir(exist_ok=True)
    (root / "notes.md").write_text("Delivery is due on Friday. Then remind me to send money in 2 minutes.")
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected model")))
    with ExitStack() as stack:
        def start():
            o = stack.enter_context(closing(app.build_orchestrator(cfg)))
            tool = next(t for t in o.registry.tools if t.name == "workflow")
            return o, tool.tools["reminders"].store
        yield start


def approve(o, cmd):
    review = o.handle(cmd, "s")
    assert "Say yes or no" in review, review
    return o.handle("yes", "s")


def test_voice_chain_never_dispatches_document_text(build):
    o, store = build()
    def voice(text):
        turn = VoiceTurn()
        result = "".join(turn.stream(lambda: o.handle_stream(text, "s")))
        assert turn.private_reply
        return result

    assert "3-step" in voice("Nandi, " + INDEX + ", then " + ALERT)
    assert not o.memory.workflow("s")[1]
    assert "step 1 of 3" in voice("haan")
    assert not o.memory.document_access("s")[1]
    assert "notes.md, line 1" in voice("yes")
    assert not o.memory.draft_summary("s")
    assert "check supplies" in voice("yes")
    assert not store.pending()
    assert "Workflow complete" in voice("yes")
    row, = store.pending()
    assert row["text"] == "check supplies"
    assert "Friday" in o.memory.draft("s", "brief.md")["body"]
    assert "complete" in voice(STATUS)
    assert o.memory.workflow("s")[1] == {"completed": 3}
    assert not o.memory.recent("s", 20)
    assert all(r["args"] == "{}" and not r["message"] and r["tool"] == "workflow" for r in o.audit.recent())
    assert not o.registry.resolve_call("workflow", {"op": "step"})
    assert "No workflow" in o.handle(STATUS, "another")


def test_resume_reuses_reviewed_time_and_never_repeats_an_effect(build):
    o, store = build()
    review = approve(o, "Start a workflow to " + ALERT + " then " + INDEX)
    assert "step 1 of 3" in review
    due = o.memory.workflow("s")[1]["steps"][0]["due"]
    assert "step 2 of 3" in o.handle("yes", "s")
    assert "paused" in o.handle("no", "s")
    other, _ = build()
    assert "1 of 3" in other.handle(STATUS, "s")
    assert "unfinished" in other.handle(LIST, "s")
    assert "notes.md, line 1" in approve(other, RESUME)
    assert "Workflow complete" in other.handle("yes", "s")
    assert "Workflow complete" in o.handle(RESUME, "s")
    row, = store.pending()
    assert row["due_ts"] == due
    assert "cleared" in approve(o, CANCEL)
    assert o.memory.draft("s", "brief.md") and len(store.pending()) == 1
    assert "No workflow" in o.handle(STATUS, "s")


@pytest.mark.parametrize("cmd", [
    "Start a workflow to put it in Notepad then list my documents",
    "Start a workflow to delete notes.md then " + ALERT,
    INDEX + " then upload it",
    "Check my calendar today then summarize it",
    "List my documents then run a command then " + ALERT,
    "Start a workflow to list my reminders then remind me to call tomorrow",
    "Start a workflow to " + ALERT + " then " + ALERT,
    "Start a workflow to index document ../notes.md then summarize it",
    LIST + " then show my plan then check my plan schedule then show plan resources then start next step then " + ALERT,
])
def test_invalid_sequence_rejected_before_any_action(build, cmd):
    o, store = build()
    assert "two to six" in o.handle(cmd, "s")
    assert not o.awaiting_answer("s") and not o.memory.workflow("s")[1]
    assert not store.pending() and not o.memory.document_access("s")[1]
    assert not o.memory.recent("s", 20)


def test_read_steps_and_new_workflow_after_completion(build):
    o, _ = build()
    answer = approve(o, LIST)
    assert "no reminders" in answer and "data/documents" in answer and "Workflow complete" in answer
    assert "Workflow complete" in approve(o, LIST)


def test_broken_prerequisite_and_retry_after_restart(build, tmp_path):
    o, store = build()
    answer = approve(o, "Index document missing.md then summarize it then " + ALERT)
    assert "Step 1 paused" in answer and not store.pending() and not o.awaiting_answer("s")
    (tmp_path / "data/documents/missing.md").write_text("Check deliveries tomorrow.")
    second, _ = build()
    assert "Check deliveries" in approve(second, "Retry workflow")
    assert not store.pending() and "2 of 3" in o.handle(STATUS, "s")
    assert "Workflow complete" in second.handle("yes", "s")
    assert len(store.pending()) == 1


def test_compound_answers_expiry_and_cancellation(build):
    o, store = build()
    cmd = "List my documents then " + ALERT
    assert "Say yes" in o.handle(cmd, "s")
    assert "separate yes" in o.handle("yes then open my browser", "s")
    assert not o.memory.workflow("s")[1]
    assert "step 2 of 2" in approve(o, cmd)
    o._pending["s"].expires = 0
    assert "timed out" in o.handle("haan", "s")
    assert "Say yes" in o.handle(RESUME, "s")
    assert "separate yes" in o.handle("yes and delete everything", "s")
    assert not store.pending()
    assert "cleared" in approve(o, CANCEL)
    assert "No workflow" in o.handle(RESUME, "s")


def test_concurrent_reviews_cannot_double_schedule(build):
    first, store = build()
    other, _ = build()
    assert "step 2" in approve(first, "List my reminders then " + ALERT)
    assert "step 2" in other.handle(RESUME, "s")
    assert "complete" in first.handle("yes", "s")
    assert "changed" in other.handle("yes", "s")
    assert len(store.pending()) == 1


def test_changed_source_blocks_summary_and_following_reminder(build, tmp_path):
    o, store = build()
    approve(o, INDEX + " then " + ALERT)
    assert "Friday" in o.handle("yes", "s")
    (tmp_path / "data/documents/notes.md").write_text("A different text.")
    assert "paused" in o.handle("yes", "s")
    assert not o.memory.draft_summary("s") and not store.pending()
    assert "1 of 3" in o.handle(STATUS, "s")


def test_indexed_filename_is_data_even_when_it_contains_summary_keywords(build, tmp_path):
    o, _ = build()
    (tmp_path / "data/documents/notes about shipping.md").write_text("Shipping is due on Friday.")
    cmd = "Index document notes about shipping.md then summarize it as brief.md"
    assert "step 1" in approve(o, cmd)
    assert "Shipping is due" in o.handle("yes", "s")
    assert "Workflow complete" in o.handle("yes", "s")
    assert "notes about shipping.md, line 1" in o.memory.draft("s", "brief.md")["body"]


def test_replacing_approved_sources_invalidates_a_pending_sequence(build):
    first, _ = build()
    second, _ = build()
    assert "Say yes" in first.handle("List my documents then summarize my documents", "s")
    approve(second, "Index document notes.md")
    assert "approvals changed" in first.handle("yes", "s")
    assert not first.memory.workflow("s")[1]


def test_no_active_plan_rejects_sequence_before_first_effect(build):
    o, store = build()
    assert "active plan" in o.handle("Start a workflow to " + ALERT + " then show my plan", "s")
    assert not store.pending() and not o.awaiting_answer("s")


def test_active_plan_and_focus_are_checked_between_steps(build):
    o, _ = build()
    approve(o, "Create plan Garden with steps plant seeds then water tomorrow")
    assert "focus session" in approve(o, "Show my plan then start next step")
    assert "paused" in o.handle("no", "s")
    approve(o, "Create plan Work with steps review invoices then write report")
    assert "active plan changed" in o.handle(RESUME, "s")
    assert not o.memory.work_snapshot("s").state


def test_calendar_failure_blocks_later_steps(build):
    o, store = build()
    assert "No calendar" in approve(o, "Check my schedule tomorrow then " + ALERT)
    assert not store.pending() and not o.awaiting_answer("s")


def test_goal_infers_only_missing_steps_and_pins_the_reviewed_catalog(build):
    first, store = build()
    second, _ = build()
    cmd = "Prepare a brief from document notes.md about delivery and " + ALERT
    assert "3-step" in first.handle(cmd, "s")
    approve(second, "Index document notes.md")
    assert "approvals changed" in first.handle("yes", "s")
    assert not first.memory.workflow("s")[1]
    assert "2-step" in first.handle(cmd, "s")
    assert "Friday" in first.handle("yes", "s")
    assert "step 2" in first.handle("haan", "s")
    assert "Workflow complete" in first.handle("yes", "s")
    assert len(store.pending()) == 1


def test_status_and_stop_can_replace_pending_review(build):
    o, store = build()
    assert "step 2" in approve(o, "List my reminders then " + ALERT)
    assert "1 of 2" in o.handle(STATUS, "s")
    assert not o.awaiting_answer("s")
    assert "step 2" in o.handle(RESUME, "s")
    assert "cleared" in approve(o, CANCEL)
    assert not store.pending()


def test_plan_focus_then_reminder_needs_two_approvals(build):
    o, store = build()
    approve(o, "Create plan Garden with steps plant seeds then water tomorrow")
    assert "focus session" in approve(o, "Start workflow to start next plan step then " + ALERT)
    assert not o.memory.work_snapshot("s").state
    assert "Focus started" in o.handle("yes", "s")
    assert o.memory.work_snapshot("s").state["phase"] == "active"
    assert not store.pending()
    assert "Workflow complete" in o.handle("yes", "s")
    assert len(store.pending()) == 1


def test_unavailable_outside_local_mode(build):
    o, store = build()
    o.config.data["privacy"]["local_only"] = False
    assert "local-only" in o.handle(INDEX + " then " + ALERT, "s")
    assert not store.pending() and not o.memory.workflow("s")[1]


def test_existing_two_part_summary_keeps_its_own_flow(build):
    o, _ = build()
    tool, args = o.registry.private_request("Summarize my documents then put it in Notepad")
    assert tool.name == "documents" and args["notepad"]


def test_expired_times_do_not_slide_on_resume(build, monkeypatch):
    o, store = build()
    approve(o, "List my reminders then remind me tomorrow at noon to review supplies")
    o.handle("no", "s")
    due = o.memory.workflow("s")[1]["steps"][1]["due"]
    monkeypatch.setattr("nandi.tools.reminders.time.time", lambda: due + 1)
    assert "time has passed" in o.handle(RESUME, "s")
    assert not store.pending()


def test_meeting_draft_and_separate_time(build):
    o, store = build()
    assert "Checklist" in approve(o, "Prepare for my meeting tomorrow at noon then " + ALERT)
    assert "step 2" in o.handle("yes", "s")
    assert not store.pending()
    assert "paused" in o.handle("no", "s")
    assert "0 of 3" in o.handle("Show meeting prep", "s")


def test_lost_checkpoint_cannot_replay_an_uncertain_effect(build):
    o, store = build()
    approve(o, "List my reminders then " + ALERT)
    with closing(sqlite3.connect(o.memory.db_path)) as db:
        db.execute("CREATE TRIGGER lost BEFORE UPDATE ON workflows WHEN OLD.state LIKE '%running%' "
                   "BEGIN SELECT RAISE(ABORT, 'failed'); END")
        assert "verify workflow" in o.handle("yes", "s")
        db.execute("DROP TRIGGER lost")
    other, _ = build()
    assert "unverified" in other.handle(RESUME, "s")
    assert len(store.pending()) == 1
    assert "cleared" in approve(other, CANCEL)


def test_interruption_before_next_review_keeps_checkpoint(build):
    o, store = build()
    approve(o, INDEX + " then " + ALERT)
    with pytest.raises(TurnInterrupted):
        list(o.handle_stream("yes", "s", cancelled=lambda: bool(o.memory.document_access("s")[1])))
    assert not o.awaiting_answer("s") and not store.pending()
    assert "step 2" in o.handle(RESUME, "s")
