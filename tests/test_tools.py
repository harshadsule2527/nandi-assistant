"""Tests for the Phase 1 tools and orchestrator tool-routing."""

import os
import tempfile

from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator import Orchestrator
from nandi.tools import ToolRegistry
from nandi.tools.calendar_read import CalendarReadTool, _parse_ics
from nandi.tools.file_lookup import FileLookupTool
from nandi.tools.permissions import Permissions
from nandi.scheduler import ReminderNotifier
from nandi.tools.reminders import ReminderStore, RemindersTool, _parse_due

_SAMPLE_ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
SUMMARY:Dentist
DTSTART:20260110T090000
DTEND:20260110T093000
END:VEVENT
END:VCALENDAR
"""


def _orch_with_tools(tmp):
    config = load_config()
    store = ReminderStore(os.path.join(tmp, "r.db"))
    perms = Permissions({}, config.root)  # no dirs allowed
    registry = ToolRegistry([
        RemindersTool(store),
        FileLookupTool(perms),
        CalendarReadTool(ics_path=""),
    ])
    memory = MemoryStore(os.path.join(tmp, "m.db"))
    orch = Orchestrator(config, MockBackend(), memory, registry=registry, permissions=perms)
    return orch, store


def test_parse_due_relative():
    due, text = _parse_due("call mom in 10 minutes")
    assert due is not None
    assert "call mom" in text


def test_reminders_create_and_list():
    with tempfile.TemporaryDirectory() as d:
        store = ReminderStore(os.path.join(d, "r.db"))
        try:
            tool = RemindersTool(store)
            args = tool.match("remind me to water plants at 6pm")
            assert args and args["op"] == "create"
            res = tool.run(args)
            assert res.ok and "Reminder #" in res.message
            listed = tool.run(tool.match("list my reminders"))
            assert "water plants" in listed.message
        finally:
            store.close()


def test_orchestrator_routes_to_tool_not_model():
    with tempfile.TemporaryDirectory() as d:
        orch, store = _orch_with_tools(d)
        try:
            reply = orch.handle("remind me to ship nandi in 2 hours", "s")
            assert "Reminder #" in reply          # tool ran
            assert "[mock]" not in reply          # model did NOT run
            chat = orch.handle("tell me a joke", "s")
            assert "[mock]" in chat               # non-tool text falls back to model
        finally:
            store.close()
            orch.memory.close()


def test_file_lookup_denied_by_default():
    tool = FileLookupTool(Permissions({}, load_config().root))
    res = tool.run(tool.match("find file secret"))
    assert res.ok is False and "allowed to search" in res.message


def test_calendar_instances_and_overlap(tmp_path):
    from datetime import date, datetime
    from zoneinfo import ZoneInfo
    from nandi.tools.calendar_read import events_between

    path = tmp_path / "weekly.ics"
    path.write_text("""BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260302T100000
RRULE:FREQ=WEEKLY;COUNT=3
SUMMARY:Standup
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260301
DTEND;VALUE=DATE:20260303
SUMMARY:Trip
END:VEVENT
BEGIN:VEVENT
DTSTART:20260301T230000
DTEND:20260302T010000
SUMMARY:Late
END:VEVENT
END:VCALENDAR""")
    def month():
        return events_between(str(path), date(2026, 3, 1), date(2026, 3, 31))

    zone = ZoneInfo("America/New_York")
    assert [e["start"] for e in month() if e["summary"] == "Standup"] == [
        datetime(2026, 3, d, 10, tzinfo=zone).astimezone().replace(tzinfo=None) for d in (2, 9, 16)]
    path.write_text(path.read_text().replace("SUMMARY:Standup",
                    "EXDATE;TZID=America/New_York:20260309T100000\nSUMMARY:Standup"))
    assert sum(e["summary"] == "Standup" for e in month()) == 2
    def names(day):
        dt = date(2026, 3, day)
        return {e["summary"] for e in events_between(str(path), dt, dt)}
    assert {"Late", "Trip"} <= names(2)
    assert not {"Late", "Trip"} & names(3)


def test_calendar_ics_parse():
    events = _parse_ics(_SAMPLE_ICS)
    assert len(events) == 1
    assert events[0]["summary"] == "Dentist"
    assert events[0]["start"].year == 2026


def test_notifier_fires_due_reminder_once():
    import time
    with tempfile.TemporaryDirectory() as d:
        store = ReminderStore(os.path.join(d, "r.db"))
        try:
            store.add("past task", time.time() - 5)      # already due
            store.add("future task", time.time() + 9999)  # not due
            got: list[str] = []
            notifier = ReminderNotifier(store, poll_seconds=1, sink=lambda t, x: got.append(x))
            assert notifier.tick() == 1       # the due one fires
            assert got == ["past task"]
            assert notifier.tick() == 0       # does not fire again
        finally:
            store.close()
