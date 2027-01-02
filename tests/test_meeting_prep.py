"""Meeting workflow regression tests. Synthetic calendar, documents and SQLite only."""

from contextlib import ExitStack, closing
from datetime import datetime, timedelta
import sqlite3
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools import meeting_prep


START = datetime(2027, 1, 1, 10)
WHEN = datetime(2027, 1, 2, 15)
NAME = "meeting-2027-01-02-1500.md"
LONG = ("I have a meeting tomorrow. Go through my relevant documents, prepare discussion points, "
        "create a checklist and remind me before the meeting.")
SHORT = "Prepare for my meeting tomorrow at 3 pm about delivery and remind me 20 minutes before"
STATUS = "Show meeting prep"
FINISH = "Finish meeting prep step"
RESUME = "Resume meeting prep"


@pytest.fixture
def build(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["memory"]["ltm"]["enabled"] = False
    config.data.setdefault("calendar", {})["ics_path"] = ""
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]")
    monkeypatch.setattr(meeting_prep, "now", lambda: START)
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected model")))
    with ExitStack() as stack:
        def start():
            o = stack.enter_context(closing(app.build_orchestrator(config)))
            return o, next(t.store for t in o.registry.tools if t.name == "reminders")
        yield start


def approve(o, cmd):
    review = o.handle(cmd, "s")
    assert "Say yes or no" in review, review
    return o.handle("haan", "s")


@pytest.fixture
def library(build, tmp_path):
    o, store = build()
    root = tmp_path / "data/documents"
    root.mkdir(exist_ok=True)
    (root / "order.md").write_text("Delivery needs three copies by Friday.\nCoffee is available.\nMy PIN is 5933.")
    (root / "unapproved.txt").write_text("Delivery cancelled.")
    assert "Indexed" in approve(o, "Index document order.md")
    return o, store, root


def calendar(o, tmp_path, *hours):
    path = tmp_path / "local.ics"
    events = "".join(f"BEGIN:VEVENT\nDTSTART:20270102T{h:02}0000\nSUMMARY:Delivery review\nEND:VEVENT\n"
                     for h in hours)
    path.write_text("BEGIN:VCALENDAR\n" + events + "END:VCALENDAR\n")
    o.config.data["calendar"]["ics_path"] = str(path)


def test_voice_missing_time_separate_approvals_and_local_reminder(library):
    o, store, _ = library
    def voice(text):
        turn = VoiceTurn()
        result = "".join(turn.stream(lambda: o.handle_stream(text, "s")))
        assert turn.private_reply
        return result
    assert "What time" in voice("Nandi, " + LONG)
    review = voice("3 pm")
    assert "order.md, line 1" in review and "5933" not in review and "cancelled" not in review
    assert "Checklist" in review and "15 minutes" in review and "Say yes" in review
    assert not store.pending() and not o.memory.draft_summary("s")
    next_review = voice("haan")
    assert "14:45" in next_review and "Say yes" in next_review and not store.pending()
    assert o.memory.draft("s", NAME)["body"] in review
    assert "scheduled" in voice("yes")
    reminder, = store.pending()
    assert reminder["due_ts"] == WHEN.timestamp() - 900
    assert "Delivery" not in reminder["text"] and "order.md" not in reminder["text"]
    assert "0 of 3" in voice(STATUS) and not o.memory.recent("s", 50)
    assert all(row["args"] == "{}" and not row["message"] for row in o.audit.recent())
    assert "No upcoming" in o.handle(STATUS, "another")
    assert not o.registry.resolve_call("documents", {"op": "meeting"})


def test_resume_after_restart_and_guarded_progress(library, build):
    o, store, _ = library
    assert "14:40" in approve(o, SHORT)
    assert "still saved" in o.handle("no", "s") and not store.pending()
    second, _ = build()
    assert "scheduled" in approve(second, RESUME)
    assert "scheduled" in o.handle(RESUME, "s") and not o.awaiting_answer("s")
    assert "already has" in o.handle(SHORT, "s")
    assert len(store.pending()) == 1
    assert "Say yes" in o.handle(FINISH, "s")
    assert "1 of 3" in approve(second, FINISH)
    assert "changed" in o.handle("yes", "s")
    assert "2 of 3" in approve(o, FINISH)
    assert "complete" in approve(o, FINISH)
    assert "checklist complete" in o.handle(FINISH, "s")
    assert not o.awaiting_answer("s")
    independent = store.add("Unrelated", WHEN.timestamp())
    assert "cancelled" in approve(o, "Cancel meeting reminder")
    assert [r["id"] for r in store.pending()] == [independent]
    assert "closed" in o.handle(STATUS, "s") and o.memory.draft("s", NAME)


def test_calendar_time_topic_and_changed_event(library, tmp_path):
    o, store, _ = library
    calendar(o, tmp_path, 15)
    preview = o.handle(LONG, "s")
    assert "15:00" in preview and "Delivery review" in preview
    assert "order.md" in preview and "Coffee" not in preview
    calendar(o, tmp_path, 16)
    assert "changed" in o.handle("yes", "s")
    assert not o.memory.draft_summary("s")
    assert "15:45" in approve(o, LONG)
    calendar(o, tmp_path, 17)
    assert "changed" in o.handle("yes", "s") and not store.pending()


def test_multiple_events_ask_once_and_reject_nonmatching_time(library, tmp_path):
    o, _, _ = library
    calendar(o, tmp_path, 10, 15)
    prompt = o.handle(LONG, "s")
    assert "Several" in prompt and "10:00" in prompt and "15:00" in prompt
    assert "doesn't identify" in o.handle("1 pm", "s")
    assert not o.awaiting_answer("s")
    assert "Several" in o.handle(LONG, "s")
    assert "Say yes" in o.handle("at 15:00", "s")
    assert "14:45" in o.handle("yes", "s")


@pytest.mark.parametrize("reply", ["yes", "3", "no", "3 pm and send email", "at 25:30"])
def test_time_reply_never_grants_permission(library, reply):
    o, store, _ = library
    assert "What time" in o.handle(LONG, "s")
    assert "Say yes" not in o.handle(reply, "s")
    assert not o.awaiting_answer("s") and not o.memory.draft_summary("s") and not store.pending()
    assert not o.memory.recent("s", 10)


@pytest.mark.parametrize("stage", ["brief", "reminder"])
@pytest.mark.parametrize("change", ["source", "compound", "revoked"])
def test_stale_or_compound_review_never_commits(library, stage, change):
    o, store, root = library
    assert "Say yes" in o.handle(SHORT, "s")
    if stage == "reminder":
        assert "Say yes" in o.handle("haan", "s")
    answer = "yes"
    if change == "source":
        (root / "order.md").write_text("Changed.")
    elif change == "compound":
        answer = "yes then send it"
    else:
        revision, _ = o.memory.document_access("s")
        assert o.memory.save_document_access("s", revision, {})
    o.handle(answer, "s")
    assert not o.awaiting_answer("s") and not store.pending()
    assert bool(o.memory.draft("s", NAME)) == (stage == "reminder")


def test_reminder_failed_verification_rolls_back_and_can_retry(library):
    o, store, _ = library
    assert "Say yes" in approve(o, SHORT)
    with closing(sqlite3.connect(o.memory.db_path)) as db:
        db.execute("CREATE TRIGGER damage AFTER INSERT ON reminders BEGIN "
                   "UPDATE reminders SET due_ts=0 WHERE id=NEW.id; END")
        assert "verify" in o.handle("yes", "s")
        assert not store.pending()
        db.execute("DROP TRIGGER damage")
    assert "scheduled" in approve(o, RESUME)
    assert len(store.pending()) == 1


def test_draft_and_workflow_rollback_together(library):
    o, _, _ = library
    with closing(sqlite3.connect(o.memory.db_path)) as db:
        db.execute("CREATE TRIGGER damage AFTER INSERT ON meeting_prep BEGIN "
                   "UPDATE meeting_prep SET draft_id=-1; END")
        assert "verify" in approve(o, SHORT)
    assert not o.memory.draft_summary("s") and not o.memory.meeting_preps("s", 0)


def test_no_documents_explicit_scope_or_generic_checklist(build):
    o, store = build()
    assert "What time" in o.handle(LONG, "s")
    assert "No approved" in o.handle("noon", "s")
    assert "What time" in o.handle("kal ki meeting ki taiyari karo", "s")
    assert "No approved documents used" in o.handle("noon", "s")
    assert "Saved" in o.handle("haan", "s")
    assert not o.awaiting_answer("s") and not store.pending()


def test_concurrent_reminder_approvals_create_only_one(library, build):
    o, store, _ = library
    other, _ = build()
    assert "Say yes" in approve(o, SHORT)
    assert "Say yes" in other.handle(RESUME, "s")
    assert "scheduled" in o.handle("yes", "s")
    assert "changed" in other.handle("haan", "s")
    assert len(store.pending()) == 1


def test_no_past_times_and_overdue_reminder(library, monkeypatch):
    o, store, _ = library
    assert "passed" in o.handle("Prepare for my meeting today at 9 am", "s")
    assert "Say yes" in approve(o, SHORT)
    monkeypatch.setattr(meeting_prep, "now", lambda: WHEN - timedelta(minutes=10))
    assert "passed" in o.handle("yes", "s")
    assert not store.pending() and o.memory.draft("s", NAME)


def test_unrelated_material_not_used_and_existing_plan_preserved(library):
    o, _, _ = library
    approve(o, "Create plan Garden with steps plant seeds then water daily")
    before = o.memory.project_state("s")
    cmd = "Prepare for my meeting tomorrow at noon about flights"
    preview = o.handle(cmd, "s")
    assert "No relevant passages" in preview and "Coffee" not in preview and "Checklist" in preview
    assert "Saved" in o.handle("yes", "s")
    assert "Topic" in o.handle("Read meeting brief", "s")
    assert o.memory.project_state("s") == before


def test_choose_time_for_multiple_briefs_and_only_fire_once(library):
    o, store, _ = library
    approve(o, "Prepare for my meeting tomorrow at noon")
    approve(o, SHORT)
    assert "scheduled" in o.handle("yes", "s")
    assert "Specify" in o.handle(FINISH, "s")
    assert "1 of 3" in approve(o, FINISH + " tomorrow at 3 pm")
    assert "0 of 3" in o.handle(STATUS + " at noon", "s")
    due = WHEN.timestamp() - 1200
    assert not store.due_now(due - 1)
    reminder, = store.due_now(due)
    assert store.mark_fired(reminder["id"], due)
    assert not store.mark_fired(reminder["id"], due)
    assert "fired" in o.handle(STATUS, "s")
    assert "No matching" in o.handle("Cancel meeting reminder at 3 pm", "s")


def test_edit_between_approvals_preserves_brief_but_stops_reminder(library):
    o, store, _ = library
    assert "Say yes" in approve(o, SHORT)
    row = o.memory.draft("s", NAME)
    assert o.memory.save_draft("s", NAME, row["id"], "rewrite", "Changed.")
    assert "changed" in o.handle("yes", "s") and not store.pending()


def test_clarification_and_review_expiration(library):
    o, store, _ = library
    o.confirm_timeout = 0
    assert "What time" in o.handle(LONG, "s")
    assert "expired" in o.handle("3 pm", "s")
    assert "timed out" in approve(o, SHORT)
    assert not store.pending() and not o.memory.draft_summary("s")


@pytest.mark.parametrize("suffix", ["at 26:00", "at 10", "at noon and send an email",
                                    "at noon and remind me 0 minutes before", "at noon then delete notes"])
def test_rejects_ambiguous_or_unrecognized_steps(library, suffix):
    o, store, _ = library
    result = o.handle("Prepare for my meeting tomorrow " + suffix, "s")
    assert "Say yes" not in result and not o.awaiting_answer("s") and not store.pending()


def test_workflow_does_not_reuse_a_changed_calendar_for_app_entry(library, tmp_path):
    o, _, _ = library
    calendar(o, tmp_path, 15)
    approve(o, "Prepare for tomorrow's meeting")
    workflow = next(t.workflow for t in o.registry.tools if t.name == "desktop_workspace")
    workflow.close()
    workflow.backend = Mock()
    from nandi.tools.app_controls import Screen, Control
    from nandi.tools.desktop_windows import View
    view = View("notepad", 1, (7,), (0, 0, 400, 500), (0, 0, 300, 200))
    workflow.backend.read.return_value = Screen(view, (Control("Document", (7,)),))
    assert "Say yes" in o.handle("Put meeting prep in Notepad", "s")
    calendar(o, tmp_path, 16)
    assert "changed" in o.handle("yes", "s")
    workflow.backend.apply.assert_not_called()


def test_calendar_recovery_keeps_original_brief_and_respects_pending_alert(library, tmp_path):
    o, store, _ = library
    calendar(o, tmp_path, 15)
    assert "Say yes" in approve(o, LONG)
    assert "scheduled" in o.handle("yes", "s")
    original = o.memory.draft("s", NAME)
    calendar(o, tmp_path, 16)
    assert "Calendar event changed" in o.handle(STATUS, "s")
    assert "reminder is pending" in o.handle("Reset meeting prep", "s")
    assert len(store.pending()) == 1
    assert "cancelled" in approve(o, "Cancel meeting reminder")
    assert "reset" in approve(o, "Reset meeting prep")
    assert "No upcoming" in o.handle(STATUS, "s")
    assert "Saved" in approve(o, "Prepare for tomorrow's meeting")
    assert o.memory.draft("s", NAME)["id"] == original["id"]
    assert "16:00" in o.handle(STATUS, "s")


def test_new_version_after_reset_cannot_reuse_old_approval(library, build):
    o, _, _ = library
    other, _ = build()
    assert "Saved" in approve(o, "Prepare for my meeting tomorrow at 3 pm")
    assert "Say yes" in o.handle(FINISH, "s")
    assert "reset" in approve(other, "Reset meeting prep")
    assert "-1500-2.md" in approve(other, "Prepare for my meeting tomorrow at 3 pm")
    assert "changed" in o.handle("yes", "s")
    assert "0 of 3" in o.handle(STATUS, "s")
    assert len(o.memory.draft_summary("s")) == 2


def test_source_revoked_during_commit_rolls_back_reminder(library, monkeypatch):
    o, store, _ = library
    assert "Say yes" in approve(o, SHORT)
    save = o.memory.update_meeting
    def revoke(*args, **kwargs):
        revision, _ = o.memory.document_access("s")
        assert o.memory.save_document_access("s", revision, {})
        return save(*args, **kwargs)
    monkeypatch.setattr(o.memory, "update_meeting", revoke)
    assert "changed" in o.handle("yes", "s")
    assert not store.pending()
