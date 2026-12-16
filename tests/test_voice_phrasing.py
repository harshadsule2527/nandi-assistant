"""Spoken phrasing: polite wrappers reach the fast path, and speech-to-text
slips ("Note pad ...") don't trigger the wrong tool. Cases come from a real
voice session."""

from __future__ import annotations

import asyncio
import datetime as dt
import threading

import pytest

from nandi.tools.memory_tools import RememberTool
from nandi.tools.registry import ToolRegistry, strip_politeness
from nandi.tools.reminders import parse_when


@pytest.mark.parametrize("said, bare", [
    ("Can you please open notepad for me?", "open notepad"),
    ("could you open notepad", "open notepad"),
    ("Hey, would you kindly open the calculator, please?", "open the calculator"),
    ("I want you to open Spotify right now.", "open Spotify"),
    ("I'd like you to remind me to call mom at 5", "remind me to call mom at 5"),
    ("please open notepad", "open notepad"),
    ("open notepad", "open notepad"),
])
def test_strip_politeness(said, bare):
    assert strip_politeness(said) == bare


def test_politeness_does_not_eat_questions():
    assert strip_politeness("Can you explain black holes?") == "explain black holes"
    assert strip_politeness("What can you do for me?") == "What can you do"
    assert strip_politeness("thank you") == "thank you"


class _Echo:
    name = "echo"

    def match(self, text):
        return {"text": text} if text.lower().startswith("open ") else None


def test_dispatch_tries_the_bare_command():
    registry = ToolRegistry([_Echo()])
    tool, args = registry.dispatch("Can you please open notepad for me?")
    assert args == {"text": "open notepad"}
    assert registry.dispatch("What can you do for me?") is None


@pytest.mark.parametrize("said, bare", [
    ("uh do one thing now open uh youtube", "open youtube"),
    ("Now open Gmail.", "open Gmail."),
    ("No, I said open chrome.", "open chrome."),
    ("okay, now open notepad", "open notepad"),
    ("Nandi, um, open notepad", "open notepad"),
    ("open notepad", "open notepad"),
    ("now that you mention it", "that you mention it"),   # only whole leading words go
    ("I said it was fine", "it was fine"),
])
def test_strip_fillers(said, bare):
    from nandi.tools.registry import strip_fillers

    assert strip_fillers(said) == bare


def test_dispatch_tries_the_command_without_fillers():
    # Spoken commands start with fillers; they took the model's slower path (2026-12-16).
    registry = ToolRegistry([_Echo()])
    assert registry.dispatch("uh do one thing now open uh youtube")[1] == {"text": "open youtube"}
    assert registry.dispatch("No, I said can you open chrome for me")[1] == {"text": "open chrome"}
    assert registry.dispatch("now tell me a joke") is None


def test_note_pad_is_not_a_memory():
    tool = RememberTool(ltm=None)
    assert tool.match("Note pad is not open yet.") is None
    assert tool.match("note the time") is None
    assert tool.match("note that my car is red")["fact"] == "my car is red"
    assert tool.match("make a note that I park on level 2")["fact"] == "I park on level 2"
    assert tool.match("remember my car is red")["fact"] == "my car is red"


def test_future_reference_and_keep_in_mind_are_memories():
    tool = RememberTool(ltm=None)
    assert tool.match("for future reference, I'm vegetarian")["fact"] == "I'm vegetarian"
    assert tool.match("Just for future reference: my flat number is 402.")["fact"] == "my flat number is 402"
    assert tool.match("I'm vegetarian, for future reference")["fact"] == "I'm vegetarian"
    assert tool.match("my favourite colour is green, keep that in mind for later")["fact"] == \
        "my favourite colour is green"
    assert tool.match("keep that in mind") is None
    assert tool.match("for future reference") is None


def test_set_reminder_without_article():
    from nandi.tools.reminders import _CREATE_RE

    m = _CREATE_RE.match("Set reminder in two minutes to drink water.")
    assert m is not None
    now = dt.datetime(2026, 11, 14, 11, 0)
    when = parse_when(m.group("body"), now)
    assert when is not None and when.text == "drink water"
    assert when.due == now + dt.timedelta(minutes=2)


def test_announcer_is_silent_until_bound_then_queues_speech():
    pytest.importorskip("pipecat")
    from pipecat.frames.frames import TTSSpeakFrame

    from nandi.voice_pipecat import VoiceAnnouncer

    announcer = VoiceAnnouncer()
    assert announcer.speak("Reminder: drink water") is False  # pipeline not up

    queued = []

    class _Worker:
        async def queue_frame(self, frame):
            queued.append(frame)

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        announcer.bind(loop, _Worker())
        assert announcer.speak("Reminder: drink water") is True
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.05), loop).result(timeout=2)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=2)
        loop.close()
    assert len(queued) == 1 and isinstance(queued[0], TTSSpeakFrame)
    assert queued[0].text == "Reminder: drink water"
    announcer.unbind()
    assert announcer.speak("again") is False
