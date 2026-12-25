"""Reminders: natural time phrases, recurring reminders, snooze and done."""

import os
import tempfile
import time
from datetime import datetime

import pytest

pytest.importorskip("dateparser")
pytest.importorskip("recurrent")

from nandi.scheduler import ReminderNotifier  # noqa: E402
from nandi.tools.reminders import ReminderStore, RemindersTool, parse_duration, parse_when  # noqa: E402

NOW = datetime(2026, 11, 12, 16, 0)  # a Thursday afternoon


@pytest.mark.parametrize("phrase, due, text", [
    ("call mom in 10 minutes", datetime(2026, 11, 12, 16, 10), "call mom"),
    ("go to the gym in half an hour", datetime(2026, 11, 12, 16, 30), "go to the gym"),
    ("stretch in an hour and a half", datetime(2026, 11, 12, 17, 30), "stretch"),
    ("take a break at 3pm", datetime(2026, 11, 13, 15, 0), "take a break"),       # 3pm has passed
    ("water plants at 6pm", datetime(2026, 11, 12, 18, 0), "water plants"),
    ("wake me at 7", datetime(2026, 11, 12, 19, 0), "wake me"),                   # next 7 o'clock
    ("wake me tomorrow at 7", datetime(2026, 11, 13, 7, 0), "wake me"),
    ("pay rent tomorrow", datetime(2026, 11, 13, 9, 0), "pay rent"),              # bare date -> 9am
    ("call dentist next friday at 4", datetime(2026, 11, 13, 16, 0), "call dentist"),
    ("submit report on the 25th", datetime(2026, 11, 25, 9, 0), "submit report"),
    ("email sam on monday morning", datetime(2026, 11, 16, 9, 0), "email sam"),
])
def test_one_off_time_phrases(phrase, due, text):
    when = parse_when(phrase, NOW)
    assert (when.due, when.text, when.rrule) == (due, text, None)


@pytest.mark.parametrize("phrase", ["call mom", "buy 2 apples", "may need to call bob"])
def test_no_time_means_no_due_date(phrase):
    when = parse_when(phrase, NOW)
    assert when.due is None and when.text == phrase


@pytest.mark.parametrize("phrase, due, text, repeat", [
    ("take vitamins every day at 9am", datetime(2026, 11, 13, 9, 0), "take vitamins", "every day at 9am"),
    ("stand up every 2 hours", datetime(2026, 11, 12, 18, 0), "stand up", "every 2 hours"),
    ("take out trash every monday at 8am", datetime(2026, 11, 16, 8, 0), "take out trash", "every monday at 8am"),
    ("pay rent every month on the 1st", datetime(2026, 12, 1, 9, 0), "pay rent", "every month on the 1st"),
    ("every weekday at 8:30am check email", datetime(2026, 11, 13, 8, 30), "check email", "every weekday at 8:30am"),
])
def test_recurring_phrases(phrase, due, text, repeat):
    when = parse_when(phrase, NOW)
    assert (when.due, when.text, when.repeat) == (due, text, repeat)
    assert when.rrule and "RRULE" in when.rrule


def test_durations():
    assert parse_duration("30 minutes", NOW).total_seconds() == 1800
    assert parse_duration("an hour", NOW).total_seconds() == 3600
    assert parse_duration("banana", NOW) is None


@pytest.fixture
def tool():
    with tempfile.TemporaryDirectory() as d:
        store = ReminderStore(os.path.join(d, "r.db"))
        try:
            yield RemindersTool(store)
        finally:
            store.close()


def test_follow_up_never_overwrites_an_existing_time_or_completed_reminder(tool):
    rid = tool.run(tool.match("remind me to call Sam")).data["id"]
    assert tool.schedule_follow_up(rid, "tomorrow call Jane") is None
    args = tool.schedule_follow_up(rid, "in ten minutes")
    assert tool.run(args).ok
    assert not tool.run(tool.schedule_follow_up(rid, "in an hour")).ok
    assert tool.store.get(rid)["due_ts"] == args["due_ts"]
    rid = tool.run(tool.match("remind me to exercise")).data["id"]
    assert tool.store.complete(rid)
    assert not tool.run(tool.schedule_follow_up(rid, "in ten minutes")).ok


def test_recurring_reminder_fires_then_moves_to_next_occurrence(tool):
    res = tool.run(tool.match("remind me to stand up every 2 hours"))
    assert res.ok and "every 2 hours" in res.message
    rid = res.data["id"]
    fire_at = res.data["due_ts"] + 1
    got = []
    notifier = ReminderNotifier(tool.store, sink=lambda title, text: got.append(text))
    for row in tool.store.due_now(fire_at):
        assert tool.store.mark_fired(row["id"], now_ts=fire_at)
    row = tool.store.get(rid)
    assert row["due_ts"] > fire_at                       # rescheduled, not retired
    assert [r["id"] for r in tool.store.pending()] == [rid]
    assert notifier.tick() == 0 and got == []            # and not due again yet


def test_mark_done_by_number_and_by_description(tool):
    a = tool.run(tool.match("remind me to pay rent tomorrow")).data["id"]
    tool.run(tool.match("remind me to call the dentist in 3 hours"))
    assert tool.run(tool.match(f"mark reminder {a} done")).ok
    assert "pay rent" not in tool.run(tool.match("list my reminders")).message
    done = tool.run(tool.match("cancel the reminder about the dentist"))
    assert done.ok and "dentist" in done.message
    assert tool.run(tool.match("list my reminders")).message == "You have no reminders."
    assert tool.run(tool.match("delete reminder 99")).ok is False


def test_snooze_brings_back_the_reminder_that_just_went_off(tool):
    assert tool.run(tool.match("snooze")).ok is False     # nothing has gone off yet
    rid = tool.store.add("call mom", time.time() - 5)
    assert ReminderNotifier(tool.store, sink=lambda *a: None).tick() == 1
    assert tool.store.pending() == []
    res = tool.run(tool.match("snooze for 30 minutes"))
    assert res.ok and "call mom" in res.message
    row = tool.store.get(rid)
    assert 1700 < row["due_ts"] - time.time() <= 1800
    assert [r["id"] for r in tool.store.pending()] == [rid]


def test_phrases_route_to_the_right_operation(tool):
    assert tool.match("snooze reminder 3 for an hour") == {"op": "snooze", "id": 3, "duration": "an hour"}
    assert tool.match("snooze it") == {"op": "snooze"}
    assert tool.match("delete reminder 4") == {"op": "done", "id": 4}
    assert tool.match("delete old.txt") is None           # that's a file operation
    assert tool.match("snooze button is broken") is None


def test_model_calls_map_to_the_same_operations(tool):
    assert tool.args_for("reminders", {"action": "set", "text": "take vitamins", "when": "every day at 8am"}) == \
        {"op": "create", "body": "take vitamins every day at 8am"}
    assert tool.args_for("reminders", {"action": "done", "id": 2}) == {"op": "done", "id": 2}
    assert tool.args_for("reminders", {"action": "done", "text": "rent"}) == {"op": "done", "query": "rent"}
    assert tool.args_for("reminders", {"action": "snooze", "duration": "15 minutes"}) == \
        {"op": "snooze", "duration": "15 minutes"}


def test_old_database_is_migrated():
    import sqlite3
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "old.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, "
                     "due_ts REAL, created_ts REAL NOT NULL, done INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO reminders (text, due_ts, created_ts) VALUES ('old one', NULL, 0)")
        conn.commit()
        conn.close()
        store = ReminderStore(path)
        try:
            assert [r["text"] for r in store.pending()] == ["old one"]
            assert store.add("new", None, "DTSTART:20261112T160000\nRRULE:FREQ=DAILY", "daily") == 2
        finally:
            store.close()


@pytest.mark.parametrize("said,query", [
    ("I already paid the electricity bill, you can drop that reminder", "the electricity bill"),
    ("I've called mom so you can cancel that reminder", "mom"),
    ("I just finished the report. Please remove the reminder", "the report"),
    ("you can drop the reminder about the dentist", "the dentist"),
    ("get rid of the reminder about rent", "rent"),
])
def test_done_when_the_thing_is_named_first_or_dropped(tool, said, query):
    # The model used to reply "Reminder removed" for these without removing anything.
    assert tool.match(said) == {"op": "done", "query": query}


def test_saying_you_did_something_alone_is_not_clearing_a_reminder(tool):
    assert tool.match("I paid the bill") is None
