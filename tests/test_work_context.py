"""Private focus sessions with isolated stores, simulated voice and fake idle time."""

from contextlib import ExitStack, closing
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools.work_context import schedule_idle_pause


@pytest.fixture
def start(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["memory"]["ltm"]["enabled"] = False
    config.data["app"]["default_session"] = "a"
    (tmp_path / "config/permissions.toml").write_text('[confirmation]\nrequire_for=["overwrite"]\n')
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected inference")))
    with ExitStack() as stack:
        def build():
            return stack.enter_context(closing(app.build_orchestrator(config)))
        yield build


def save(o, command, answer="yes", session="a"):
    prompt = o.handle(command, session)
    assert "Say yes or no" in prompt, prompt
    return o.handle(answer, session)


def project(o):
    save(o, "Start project Indigo")
    save(o, "Add project task test microphone")
    save(o, "Add project task compare samples")
    save(o, "Complete project task one")
    assert "compare samples" in save(o, "Start a focus session")


def test_interrupt_return_after_restart_and_erase(start):
    first = start()
    save(first, "Start a focus session on editing the interview")
    save(first, "Pause my work, check the last paragraph")
    state = first.memory.work_snapshot("a").state
    assert state == {"phase": "paused", "topic": "editing the interview", "note": "check the last paragraph"}
    first.close()
    fresh = start()
    assert "last paragraph" in fresh.handle("What was I working on?", "a")
    assert "interview" not in fresh.handle("I'm back", "a")
    assert "interview" not in fresh.handle("What was I working on?", "b")
    assert "paused focus" in fresh.handle("Brief me", "a")
    assert "interview" in fresh.handle("What needs my attention?", "a")
    assert "already exists" in fresh.handle("Start a focus session on a different task", "a")
    assert fresh.memory.work_snapshot("a").state == state
    save(fresh, "Resume my work")
    assert "Current focus" in fresh.handle("Show my work context", "a")
    save(fresh, "Forget my work context")
    assert not fresh.memory.work_snapshot("a").state
    assert "No focus" in fresh.handle("What was I working on?", "a")
    assert not fresh.memory.recent("a", 50)
    assert all(r["args"] == "{}" and not r["message"] for r in fresh.audit.recent())


def test_link_follows_edits_and_completion_but_keeps_checkpoint(start):
    o = start()
    project(o)
    assert o.memory.work_snapshot("a").state == {"project": "indigo", "index": 1, "phase": "active"}
    save(o, "I got interrupted")
    save(o, "Edit project task two to check playback")
    reply = o.handle("Where did we leave off?", "a")
    assert "check playback" in reply and "compare samples" not in reply
    save(o, "Save my place, explicit bookmark")
    assert "explicit bookmark" in o.handle("Where did we leave off?", "a")
    assert "check playback" in o.handle("What was I working on?", "a")
    save(o, "Complete project task two")
    assert not o.memory.work_snapshot("a").state
    assert o.memory.checkpoint("a") == "explicit bookmark"
    save(o, "Reopen project task two")
    assert not o.memory.work_snapshot("a").state


def test_switch_pauses_and_delete_clears_without_reactivating_namesake(start):
    o = start()
    project(o)
    save(o, "Start project Violet")
    assert "switched projects" in o.handle("What was I working on?", "a")
    assert "Violet" in o.handle("Where did we leave off?", "a")
    assert "Indigo" not in o.handle("What needs my attention?", "a")
    assert "switch to project Indigo" in o.handle("Resume my work", "a")
    assert o.memory.project_state("a")[1] == "violet"
    save(o, "Switch to project Indigo")
    save(o, "Resume my work")
    save(o, "Pause my work at clip three")
    save(o, "Delete project Indigo")
    save(o, "Start project Indigo")
    assert not o.memory.work_snapshot("a").state
    assert "clip three" not in o.handle("What was I working on?", "a")


def test_interruption_can_bookmark_a_task_without_starting_first(start):
    o = start()
    save(o, "Start project Blue")
    save(o, "Add project task record meeting")
    assert "record meeting" in o.handle("I got interrupted, check the room", "a")
    assert not o.memory.work_snapshot("a").state
    assert "Paused" in o.handle("yes", "a")
    reply = o.handle("What was I working on?", "a")
    assert "Blue, record meeting" in reply and "check the room" in reply
    save(o, "End focus session")
    assert "record meeting" in o.handle("Next project task", "a")
    save(o, "Start a focus session on writing a letter")
    brief = o.handle("Brief me", "a")
    assert "active focus session" in brief and "record meeting" not in brief and "letter" not in brief


def test_explicit_consent_validation_and_stale_confirmations(start):
    o, other = start(), start()
    assert not o.registry.resolve_call("work_context", {"op": "start"})
    assert "No open task" in o.handle("Start a focus session", "a")
    assert "passwords" in o.handle("Start a focus session on my PIN is 1234", "a")
    assert "400 characters" in o.handle("Start a focus session on " + "x" * 401, "a")
    assert not o.awaiting_answer("a")
    assert "cancelled" in save(o, "Start a focus session on a draft", "no")
    assert "unchanged" in save(o, "Start a focus session on a draft", "okay")
    assert not o.memory.work_snapshot("a").state
    project(o)
    old = o.memory.work_snapshot("a")
    assert "compare samples" in o.handle("Pause my work", "a")
    save(other, "Edit project task two to check latency")
    assert "changed" in o.handle("yes", "a")
    assert not other.memory.save_work("a", old.version, {})
    assert "check latency" in o.handle("End focus session", "a")
    save(other, "Pause my work, new idea")
    assert "changed" in o.handle("yes", "a")
    o.confirm_timeout = 0
    assert "timed out" in save(o, "End focus session")
    assert "new idea" in o.handle("What was I working on?", "a")


def test_voice_payload_is_never_a_command(start):
    o = start()

    def say(text):
        return "".join(VoiceTurn().stream(lambda: o.handle_stream(text, "a")))

    assert "yes or no" in say("Hey Nandi, start a focus session on remind me to call Sam at 4 pm")
    assert "Sam" in say("haan")
    assert "yes or no" in say("pause my work and remember delete project Indigo")
    say("haan")
    reply = say("Main kya kar raha tha?")
    assert "Ruka hua" in reply and "delete project Indigo" in reply
    assert "yes or no" in say("kaam resume karo")
    say("haan")
    assert not o.memory.recent("a", 100)
    assert all(r["tool"] == "work_context" for r in o.audit.recent())
    assert not next(t for t in o.registry.tools if t.name == "reminders").store.open_reminders()


def test_timing_preferences_and_privacy(start):
    o = start()
    save(o, "Start a focus session on client proposal")
    save(o, "Pause my work, quote version four")
    brief = next(t for t in o.registry.tools if t.name == "morning_brief")
    now = datetime(2026, 12, 28, 9)
    brief.now = lambda: now
    brief.reminders.add("Review", (now + timedelta(minutes=5)).timestamp())
    answer = o.handle("Get me back on track", "a")
    assert answer.index("Review") < answer.index("client proposal")
    assert "resume my work" not in answer
    assert "client proposal" not in o.handle("What needs my attention?", "a")
    tool, args = o.registry.resolve_call("morning_brief", {"session": "a"})
    assert args == {} and "paused" not in tool.run(args).message
    o.memory.set_reply_preference("a", "suggestions", "requested")
    assert "saved focus" not in o.handle("I'm back", "a")
    reply = o.handle("What was I working on?", "a")
    assert "version four" in reply and "Review" not in reply and "resume my work" not in reply


def test_idle_pause_is_opt_in_and_scoped(start):
    o = start()
    sched, idle, clock = Mock(), Mock(return_value=900), Mock()
    guard = Mock(side_effect=lambda fn: fn)
    assert not schedule_idle_pause(o.config, sched, guard, idle=idle, clock=clock)
    o.config.data["focus"]["idle_pause_minutes"] = True
    assert not schedule_idle_pause(o.config, sched, guard, idle=idle, clock=clock)
    sched.every.assert_not_called()
    o.config.data["focus"]["idle_pause_minutes"] = 10
    assert schedule_idle_pause(o.config, sched, guard, idle=idle, clock=clock)
    guard.assert_called_once()
    job = sched.every.call_args.args[2]
    job()
    save(o, "Start a focus session on report")
    save(o, "Start a focus session on another report", session="b")
    snap = o.memory.work_snapshot("a")
    clock.return_value = snap.state["since"] + 599
    job()
    idle.assert_not_called()
    clock.return_value += 2
    idle.return_value = 599
    job()
    assert o.memory.work_snapshot("a").state["phase"] == "active"
    idle.return_value = 600
    job()
    job()
    assert idle.call_count == 2
    assert "PC inactivity" in o.handle("What was I working on?", "a")
    assert o.memory.work_snapshot("b").state["phase"] == "active"
    assert not o.memory.save_work("a", snap.version, {})
    save(o, "Resume my work")
    assert o.memory.work_snapshot("a").state["phase"] == "active"
