"""Morning brief: when it's asked for, what it says, and the daily job."""

from __future__ import annotations

import datetime as dt

import pytest

from nandi.tools.morning_brief import BriefSettings, MorningBriefTool, say_time, schedule_brief
from nandi.tools.reminders import ReminderStore
from nandi.usage.tracker import UsageStore

MORNING = dt.datetime(2026, 12, 15, 8, 30)   # a Tuesday
ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
SUMMARY:Standup
DTSTART:20261215T100000
END:VEVENT
BEGIN:VEVENT
SUMMARY:Mom's birthday
DTSTART;VALUE=DATE:20261215
END:VEVENT
BEGIN:VEVENT
SUMMARY:Tomorrow's thing
DTSTART:20261216T090000
END:VEVENT
END:VCALENDAR
"""


class Headline:
    def __init__(self, title):
        self.title = title


class FakeWeb:
    def __init__(self, enabled=True, fail=False):
        self.settings = type("S", (), {"enabled": enabled})()
        self.fail = fail

    def _news_items(self, topic):
        if self.fail:
            raise OSError("offline")
        return [Headline(f"Story {i}") for i in range(1, 6)]


@pytest.fixture
def stores(tmp_path):
    rem = ReminderStore(tmp_path / "r.db")
    use = UsageStore(tmp_path / "u.db")
    yield rem, use, tmp_path
    rem.close()
    use.close()


def _tool(stores, now=MORNING, web=None, sections=None, ics=True):
    rem, use, tmp = stores
    path = tmp / "cal.ics"
    path.write_text(ICS, encoding="utf-8")
    settings = BriefSettings(sections=sections or ["calendar", "reminders", "usage", "news"])
    return MorningBriefTool(settings, reminders=rem, ics_path=str(path) if ics else "",
                            web=web if web is not None else FakeWeb(), usage=use, now=lambda: now)


@pytest.mark.parametrize("said", [
    "good morning", "Good morning Nandi!", "hey nandi, good morning", "morning",
    "brief me", "give me my morning brief", "morning briefing", "what does my day look like?",
    "what's my day look like", "how is my day looking", "what's the plan for today",
    "can you give me my daily briefing please",
])
def test_asked_for(stores, said):
    assert _tool(stores).match(said) is not None


@pytest.mark.parametrize("said", ["good night", "what's on my calendar", "good morning, open chrome",
                                  "brief history of rome"])
def test_not_asked_for(stores, said):
    assert _tool(stores).match(said) is None


def test_good_morning_after_noon_is_just_a_greeting(stores):
    tool = _tool(stores, now=MORNING.replace(hour=15))
    assert tool.match("good morning") is None
    assert tool.match("brief me") == {}


def test_next_item_combines_local_sources_without_firing(stores):
    reminders = stores[0]
    reminders.add("Email the plan", MORNING.replace(hour=10, minute=0).timestamp())
    reminders.add("Untimed", None)
    tool = _tool(stores)
    answer = tool.run(tool.match("What's next?")).message
    assert "Standup at 10 am, in 90 minutes" in answer
    assert "Also at that time, Email the plan" in answer
    assert "Untimed" not in answer and "Story" not in answer
    assert len(reminders.pending()) == 2
    reminders.add("Call home", (MORNING + dt.timedelta(minutes=5)).timestamp())
    assert "Call home at 8:35 am, in 5 minutes" in tool.run(tool.match("ab kya hai")).message


def test_next_item_handles_missing_calendar_and_old_reminders(stores):
    tool = _tool(stores, ics=False)
    stores[0].add("Old", (MORNING - dt.timedelta(minutes=2)).timestamp())
    stores[0].add("Review", (MORNING + dt.timedelta(days=1)).timestamp())
    message = tool.run({"next": True}).message
    assert "Review tomorrow" in message and "Overdue reminder: Old" in message
    assert "isn't connected" in message
    tool.ics_path = str(stores[2] / "not-here.ics")
    assert "couldn't read" in tool.run({"next": True}).message


def test_the_whole_brief(stores):
    rem, use, _ = stores
    rem.add("pay rent", MORNING.replace(hour=18, minute=0).timestamp())
    rem.add("call mom", MORNING.replace(hour=20, minute=30).timestamp())
    rem.add("next week thing", (MORNING + dt.timedelta(days=7)).timestamp())
    rem.add("buy a lamp", None)
    use.add(dt.datetime(2026, 12, 14, 10), "Google Chrome", "chrome", 3 * 3600)
    use.add(dt.datetime(2026, 12, 14, 15), "Visual Studio Code", "code", 3600)
    r = _tool(stores).run({})
    assert r.ok and r.data["sections"] == ["calendar", "reminders", "usage", "news"]
    assert r.message == (
        "Good morning. It's Tuesday, 15 December. "
        "You have 2 things on your calendar: Mom's birthday and Standup at 10 am. "
        "Reminders today: pay rent at 6 pm and call mom at 8:30 pm. 1 reminder has no time set. "
        "Yesterday you were on the PC for 4 hours, mostly Google Chrome and Visual Studio Code. "
        "In the news: Story 1. Story 2. Story 3.")


def test_brief_includes_recurring_instances_and_reports_unreadable_calendar(stores):
    from nandi.tools.calendar_read import CalendarReadTool

    brief = _tool(stores, sections=["calendar"])
    file = stores[2] / "cal.ics"
    file.write_text("BEGIN:VEVENT\nDTSTART:20261208T100000\nRRULE:FREQ=WEEKLY;COUNT=2\n"
                    "SUMMARY:Weekly review\nEND:VEVENT\n", encoding="utf-8")
    cal = CalendarReadTool(str(file))
    cal._window_bounds = lambda window: (MORNING.date(), MORNING.date())
    assert "Weekly review" in cal.run({}).message
    assert "Weekly review" in brief.run({}).message
    brief.ics_path = str(stores[2] / "missing.ics")
    assert "couldn't read" in brief.run({}).message


def test_parts_with_nothing_to_say_are_left_out(stores):
    r = _tool(stores, web=FakeWeb(enabled=False), ics=False).run({})
    assert r.message == "Good morning. It's Tuesday, 15 December. No reminders today."


def test_offline_news_and_section_choice(stores):
    r = _tool(stores, web=FakeWeb(fail=True), sections=["news"]).run({})
    assert r.message.endswith("I couldn't get the news just now.")
    assert _tool(stores, sections=["reminders"]).run({}).data["sections"] == ["reminders"]


@pytest.mark.parametrize("hour,minute,said", [(18, 0, "6 pm"), (8, 30, "8:30 am"), (0, 5, "12:05 am"),
                                              (12, 0, "12 pm")])
def test_say_time(hour, minute, said):
    assert say_time(dt.datetime(2026, 1, 1, hour, minute)) == said


def test_settings_and_daily_job(tmp_path):
    class Cfg:
        def __init__(self, brief):
            self.brief = brief

        def get(self, *keys, default=None):
            return self.brief if keys == ("brief",) else default

    s = BriefSettings.from_config(Cfg({"sections": ["news", "bogus", "calendar"], "at": "08:30"}))
    assert s.sections == ["news", "calendar"] and s.at == "08:30"

    class Sched:
        jobs = {}

        def cron(self, name, expr, fn):
            self.jobs[name] = expr

    sched = Sched()
    assert schedule_brief(Cfg({"at": "7:05"}), sched, lambda f: f, None)
    assert sched.jobs == {"morning-brief": "5 7 * * *"}
    assert not schedule_brief(Cfg({"at": ""}), Sched(), lambda f: f, None)
    assert not schedule_brief(Cfg({"at": "25:00"}), Sched(), lambda f: f, None)
