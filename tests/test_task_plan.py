"""Offline plan review, action gating and restart tests with synthetic projects only."""

import json
from contextlib import ExitStack, closing
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from nandi import app, privacy
from nandi.config import load_config
from nandi.models.failover import FailoverBackend
from nandi.models.mock_backend import MockBackend
from nandi.models.ollama_backend import OllamaBackend
from nandi.orchestrator import orchestrator
from nandi.orchestrator.orchestrator import TurnInterrupted, VoiceTurn


TODAY = datetime(2026, 12, 31, 15)
INTERVIEW = "Nandi, help me prepare for tomorrow's interview."
GARDEN = "Create plan Garden with steps choose seeds then prepare pots then plant seeds"


@pytest.fixture
def build(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["memory"]["ltm"]["enabled"] = False
    config.data["models"]["default"] = "mock"
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]\n")
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected inference")))
    with ExitStack() as stack:
        def start():
            o = stack.enter_context(closing(app.build_orchestrator(config)))
            brief = next(t for t in o.registry.tools if t.name == "morning_brief")
            brief.now = lambda: TODAY
            return o, brief
        yield start


def confirm(o, text):
    reply = o.handle(text, "s")
    assert "Say yes or no" in reply, reply
    return o.handle("yes", "s")


def test_interview_walkthrough_and_restart(build, tmp_path):
    o, brief = build()
    calendar = tmp_path / "sample.ics"
    raw = """BEGIN:VCALENDAR
BEGIN:VEVENT
SUMMARY:Private early call
DTSTART:20270101T070000
DTEND:20270101T073000
END:VEVENT
BEGIN:VEVENT
SUMMARY:Unrelated event
DTSTART:20270101T071000
DTEND:20270101T080000
END:VEVENT
BEGIN:VEVENT
SUMMARY:Private interview
DTSTART:20270101T090000
DTEND:20270101T100000
END:VEVENT
BEGIN:VEVENT
SUMMARY:Private appointment
DTSTART:20270101T094500
DTEND:20270101T103000
END:VEVENT
END:VCALENDAR"""
    calendar.write_text(raw)
    brief.ics_path = str(calendar)
    brief.reminders.add("Private reminder", (TODAY + timedelta(days=1)).timestamp())
    preview = o.handle(INTERVIEW, "s")
    assert "01 January 2027" in preview and "5." in preview and "Say yes" in preview
    assert o.memory.project_state("s") == (0, None, {})
    assert "Saved" in o.handle("yes", "s")
    assert "No active plan" in o.handle("show my plan", "guest")
    assert "earlier" in o.handle("complete project task two", "s")
    reply = confirm(o, "start next step")
    for label in ["9 am", "15 minutes", "3 pm", "Focus started"]:
        assert label in reply
    assert "Private" not in reply
    assert calendar.read_text() == raw and len(brief.reminders.pending()) == 1
    assert "Already focused" in o.handle("run next step", "s")
    assert "resume" in confirm(o, "finish plan step")
    assert not o.memory.work_snapshot("s").state
    o.close()
    o, brief = build()
    brief.now = lambda: TODAY + timedelta(days=1)
    assert "01 January 2027" in o.handle("check my plan schedule", "s")
    assert "2. Next" in o.handle("show my plan", "s")
    assert "job description" in confirm(o, "start next step")
    for word in ["Tell me about yourself", "difficult problem", "three months"]:
        confirm(o, "complete plan step")
        assert word in confirm(o, "start next step")
    assert "verify the goal" in o.handle("finish plan step", "s")
    assert "All steps complete" in o.handle("yes", "s")
    assert "All steps complete" in o.handle("run next step", "s")
    assert not o.memory.recent("s", 100)
    assert all(row["args"] == "{}" and not row["message"] for row in o.audit.recent())


def test_resources_scoped_and_missing_calendar(build):
    o, brief = build()
    confirm(o, "start project Resume review")
    confirm(o, "set project goal to Confidential")
    confirm(o, "start project Travel")
    confirm(o, INTERVIEW)
    reply = o.handle("find plan resources", "s")
    assert "Resume review" in reply and "Confidential" not in reply and "Travel" not in reply
    assert "Calendar unavailable" in confirm(o, "run next step")
    brief.now = lambda: TODAY + timedelta(days=2)
    assert "has passed" in o.handle("check plan schedule", "s")


@pytest.mark.parametrize("answer", ["no", "yes and read my screen", "sure", "haan and delete project Garden"])
def test_no_ambiguous_consent(build, answer):
    o, _ = build()
    assert "Say yes" in o.handle(GARDEN, "s")
    assert "cancelled" in o.handle(answer, "s")
    assert not o.awaiting_answer("s")
    assert not o.memory.project_state("s")[2]
    assert not o.memory.recent("s", 50)


def test_expired_and_interrupted_approval(build):
    o, _ = build()
    o.confirm_timeout = 0
    o.handle(GARDEN, "s")
    assert "timed out" in o.handle("yes", "s")
    o.confirm_timeout = 60
    o.handle(GARDEN, "s")
    with pytest.raises(TurnInterrupted):
        list(o.handle_stream("yes", "s", cancelled=lambda: True))
    assert not o.memory.project_state("s")[2]


def test_stale_step_and_focus_version(build):
    a, _ = build()
    b, _ = build()
    confirm(a, GARDEN)
    a.handle("start next step", "s")
    confirm(b, "edit project task one to compare pots")
    assert "changed" in a.handle("yes", "s")
    assert not a.memory.work_snapshot("s").state
    assert "compare pots" in confirm(a, "start next step")
    a.handle("finish plan step", "s")
    confirm(b, "pause my work, review the size")
    assert "changed" in a.handle("yes", "s")
    assert "1. Next" in a.handle("show my plan", "s")
    assert "Focus started" in confirm(a, "start next step")
    assert "pause your linked" in a.handle(INTERVIEW, "s")
    confirm(b, "finish plan step")
    assert "changed" in a.handle("yes", "s")
    assert "2. Next" in a.handle("show my plan", "s")
    assert "already exists" in a.handle(GARDEN, "s")


def test_inert_steps_and_voice(build):
    o, brief = build()
    def voice(text):
        turn = VoiceTurn()
        reply = "".join(turn.stream(lambda: o.handle_stream(text, "s")))
        assert turn.private_reply
        return reply
    assert "Say yes" in voice("uh, Nandi, create plan Test with steps remind me to read at noon then mute volume")
    assert "Saved" in voice("haan")
    assert "mute volume" in voice("mera plan dikhao")
    assert "Say yes" in voice("agla step shuru karo")
    assert "Focus started" in voice("haan")
    assert "Say yes" in voice("plan step ho gaya")
    assert "Step 1 complete" in voice("yes")
    assert "mute volume" in confirm(o, "start next step")
    assert not brief.reminders.pending()
    assert not o.registry.resolve_call("task_plan", {"op": "finish"})
    assert not o.memory.recent("s", 100)
    assert all(row["tool"] == "task_plan" for row in o.audit.recent())


@pytest.fixture
def local(build, monkeypatch):
    o, _ = build()
    backend = OllamaBackend("http://127.0.0.1:11434", "synthetic")
    monkeypatch.setattr(privacy, "active", lambda: True)
    backend.generate = Mock(return_value=['[{"task":"Choose seeds","check":"seeds match the climate"},',
                                          '{"task":"Plant seeds","check":"soil covers the seeds"}]'])
    backend.generate_with_tools = Mock(side_effect=AssertionError("tools exposed"))
    o.backend = FailoverBackend(backend, MockBackend(), up=True)
    return o, backend


def test_draft_is_reviewed_once_and_no_private_context(local):
    o, backend = local
    o.memory.add_exchange("s", "private chat", "private answer")
    confirm(o, "start project Private")
    review = o.handle("Make a plan to grow herbs", "s")
    assert "Choose seeds" in review and "seeds match the climate" in review
    assert "Saved" in o.handle("yes", "s")
    assert "Plant seeds" in o.handle("show my plan", "s")
    assert "seeds match the climate" in confirm(o, "start next step")
    backend.generate.assert_called_once()
    args, opts = backend.generate.call_args
    assert "private" not in str(args).lower()
    assert opts["format"]["type"] == "array"
    assert len(o.memory.recent("s", 50)) == 2


def test_local_goal_draft_and_schedule_share_one_explicit_review(local, monkeypatch):
    o, backend = local
    monkeypatch.setattr("nandi.tools.plan_jobs.scheduler_available", lambda: True)
    review = o.handle("Plan and run a balcony garden", "s")
    assert "Choose seeds" in review and "Plant seeds" in review and "15:02" in review
    assert not o.memory.project_state("s")[2] and not o.memory.plan_job("s")[1]
    assert "Plan saved" in o.handle("yes", "s")
    backend.generate.assert_called_once()
    assert o.memory.plan_job("s")[1]["status"] == "queued"
    assert "seeds match the climate" in o.handle("show my plan", "s")
    assert not o.memory.recent("s", 50)


def draft(first, second):
    return json.dumps([{"task": first, "check": "first check"}, {"task": second, "check": "second check"}])


@pytest.mark.parametrize("reply", ["broken", '["only one"]', draft("One", "one"),
                                   '[{"tool":"read_screen"},"Next"]', draft("my PIN is 4829", "Open"),
                                   draft("I sent the message", "Verify"), draft("Start", "<tool_call>"),
                                   '[{"task":"One"},{"task":"Two"}]'])
def test_untrusted_model_response(local, reply):
    o, backend = local
    backend.generate.return_value = [reply]
    assert "Nothing was saved" in o.handle("make a plan to test a printer", "s")
    assert not o.awaiting_answer("s")
    assert not o.memory.project_state("s")[2]


def test_no_remote_or_fallback_and_no_secret(local):
    o, backend = local
    assert "passwords" in o.handle("make a plan to change my password is 72951", "s")
    backend.model = "online:cloud"
    assert "verified local" in o.handle("break rehearsing a speech into steps", "s")
    o.backend._up = False
    assert "verified local" in o.handle("create a plan for morning walks", "s")
    backend.generate.assert_not_called()
    assert "Saved" in confirm(o, GARDEN)


def test_practice_review_is_one_shot_and_scoped(local, monkeypatch):
    o, backend = local
    o.keep_request_text = True
    traces = []

    def capture(name, stream, **attrs):
        traces.append(attrs)
        return stream

    monkeypatch.setattr(orchestrator, "traced_iter", capture)
    confirm(o, INTERVIEW)
    confirm(o, "finish plan step")
    confirm(o, "finish plan step")
    before = o.memory.project_state("s")
    backend.generate.return_value = ["Give a concrete example of the result."]
    query = "Review my practice answer, I made the prototype"
    prompt = o.handle(query, "s")
    assert "I made the prototype" in prompt and "introduction" in prompt and "Say yes" in prompt
    assert "cancelled" in o.handle("no", "s")
    backend.generate.assert_not_called()
    assert "concrete example" in confirm(o, query)
    backend.generate.assert_called_once()
    sent = str(backend.generate.call_args)
    assert "prototype" in sent and "introduction" in sent and "two questions" not in sent
    assert o.memory.project_state("s") == before
    assert not o.memory.recent("s", 60)
    assert traces and all("nandi.request" not in attrs for attrs in traces)
    assert all(r["args"] == "{}" and not r["message"] for r in o.audit.recent())


def test_coach_discards_stale_or_cancelled_advice(local, build):
    o, backend = local
    other, _ = build()
    confirm(o, GARDEN)
    assert "Say yes" in o.handle("help with this plan step", "s")
    assert "cancelled" in o.handle("yes then mute", "s")
    backend.generate.assert_not_called()

    def change(*args, **kwargs):
        confirm(other, "finish plan step")
        yield "Stale advice."

    backend.generate.side_effect = change
    reply = confirm(o, "help me with this plan step")
    assert "changed" in reply and "Stale" not in reply
    assert "2. Next" in o.handle("show my plan", "s")
