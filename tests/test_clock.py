"""The clock tool: time and date questions answered from the PC's clock, not the model."""

from datetime import datetime

import pytest

from nandi.config import load_config
from nandi.tools import build_registry
from nandi.tools.clock import ClockTool, spoken_date, spoken_time

NOW = datetime(2026, 12, 16, 17, 27)


@pytest.mark.parametrize("said, what", [
    ("what time is it", "time"), ("What's the time?", "time"), ("what is the time now", "time"),
    ("tell me the time", "time"), ("do you know what time it is?", "time"),
    ("time kya hua", "time"), ("kitne baje hai", "time"), ("kya time ho gaya hai", "time"),
    ("what's the date", "date"), ("what's today's date?", "date"), ("what day is it today", "date"),
    ("aaj kya date hai", "date"),
])
def test_time_and_date_questions(said, what):
    assert ClockTool().match(said) == {"what": what}


@pytest.mark.parametrize("said", [
    "what time is my meeting", "remind me at what time the bus leaves", "what's on my calendar today",
    "what time does the match start", "what date is Diwali this year", "set a timer",
])
def test_other_questions_are_left_alone(said):
    assert ClockTool().match(said) is None


def test_answers_from_the_clock():
    tool = ClockTool(now=lambda: NOW)
    assert tool.run({"what": "time"}).message == "It's 5:27 pm."
    assert tool.run({"what": "date"}).message == "It's Wednesday, 16 December 2026."
    assert spoken_time(datetime(2026, 1, 1, 0, 5)) == "12:05 am"
    assert spoken_time(datetime(2026, 1, 1, 12, 0)) == "12:00 pm"
    assert spoken_date(NOW) == "Wednesday, 16 December 2026"


def test_spoken_questions_reach_it_and_the_model_list_is_unchanged():
    registry = build_registry(load_config())
    tool, args = registry.dispatch("uh, can you tell me what time it is?")
    assert tool.name == "clock" and args == {"what": "time"}
    assert registry.dispatch("what's on my calendar today")[0].name == "calendar_read"
    assert "clock" not in {s["function"]["name"] for s in registry.function_specs()}
