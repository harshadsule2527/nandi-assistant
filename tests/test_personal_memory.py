"""Personal records use synthetic names, temporary databases and no inference."""

from contextlib import ExitStack, closing
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn


@pytest.fixture
def start(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["memory"]["ltm"]["enabled"] = False
    config.data["app"]["default_session"] = "a"
    (tmp_path / "config/permissions.toml").write_text('[confirmation]\nrequire_for=[]\n')
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected inference")))
    with ExitStack() as stack:
        def build():
            return stack.enter_context(closing(app.build_orchestrator(config)))
        yield build


def save(o, command, answer="yes", session="a"):
    prompt = o.handle(command, session)
    assert "Say yes or no" in prompt, prompt
    return o.handle(answer, session)


def test_relationship_and_promises_survive_restart_and_rename(start):
    o = start()
    save(o, "Remember Riya Sharma as my sister", "haan")
    save(o, "Add commitment for riya sharma to send photos")
    save(o, "Remember I promised Riya Sharma to call tomorrow")
    save(o, "Add personal goal finish the course")
    save(o, "Save personal preference morning walks")
    o.close()
    o = start()
    assert "No exact match" in o.handle("Show person Riya", "a")
    assert "No exact match" in o.handle("Show person Riya Sharma", "b")
    assert "already exists" in o.handle("Remember RIYA sharma as my friend", "a")
    assert "already exists" in o.handle("Add commitment for Riya Sharma to SEND photos", "a")
    assert "first" in o.handle("Add commitment for Ria Sharma to call", "a")
    save(o, "Rename personal memory one to Riya S")
    save(o, "Correct personal memory 1 to my older sister")
    prompt = o.handle("Edit personal memory two to print photos", "a")
    assert "send photos" in prompt and "print photos" in prompt and "Riya S" in prompt
    o.handle("yes", "a")
    answer = o.handle("What did I promise Riya S?", "a")
    assert "older sister" in answer and "print photos" in answer and "call tomorrow" in answer
    assert "older sister" in o.handle("Who is Riya S to me?", "a")
    assert "course" not in answer and "walks" not in answer
    assert "morning walks" in o.handle("Show my personal preferences", "a")
    assert "No exact match" in o.handle("Show person Riya Sharma", "a")
    assert "No matching" in o.handle("Complete personal goal 2", "a")
    save(o, "Complete commitment two")
    catch_up = o.handle("Help me catch up with Riya S", "a")
    assert "print photos" not in catch_up
    assert "your older sister" in catch_up and '"call tomorrow" (record 3)' in catch_up
    assert "print photos (done)" in o.handle("Show my commitments", "a")
    save(o, "Reopen commitment 2")
    assert "print photos" in o.handle("What have I promised Riya S?", "a")
    assert not o.memory.recent("a", 50)
    assert all(r["args"] == "{}" and not r["message"] for r in o.audit.recent())


def test_erase_discloses_scope_and_does_not_reuse_numbers(start):
    o = start()
    save(o, "Add person Mira as my friend")
    save(o, "Add commitment for Mira to return book")
    save(o, "Complete commitment 2")
    save(o, "Add commitment pay rent")
    save(o, "Add personal goal learn piano", session="b")
    prompt = o.handle("Forget person Mira", "a")
    assert "Mira" in prompt and "1 linked" in prompt and "completed" in prompt
    o.handle("no", "a")
    assert "return book" in o.handle("Show my personal memory", "a")
    save(o, "Forget personal memory 1")
    records = o.handle("Show my personal memory", "a")
    assert "Mira" not in records and "book" not in records and "pay rent" in records
    save(o, "Clear my personal memory")
    assert o.memory.personal_state("a")[1] == {}
    assert "piano" in o.handle("Show my personal goals", "b")
    save(o, "Remember my goal to learn drums")
    assert "No matching" in o.handle("Forget personal memory 1", "a")


def test_stale_confirmations_and_concurrent_first_create(start):
    a, b = start(), start()
    assert "yes or no" in a.handle("Remember Sam as my colleague", "a")
    save(b, "Add personal goal learn guitar")
    assert "changed" in a.handle("yes", "a")
    assert "yes or no" in a.handle("Clear my personal memory", "a")
    save(b, "Edit personal memory 1 to learn piano")
    assert "changed" in a.handle("haan", "a")
    assert not a.memory.save_personal("a", 0, {})
    assert not a.memory.save_personal("a", 1, {})
    assert "learn piano" in a.handle("Show my personal memory", "a")


def test_voice_and_private_payloads(start):
    o = start()

    def say(text):
        return "".join(VoiceTurn().stream(lambda: o.handle_stream(text, "a")))

    command = "Hey Nandi, save personal preference remind me to open Notepad at 4 pm"
    assert "yes or no" in say(command)
    assert "unchanged" in say("yes and delete it")
    assert "unchanged" in save(o, "Add personal goal go outside", "okay")
    assert not o.memory.personal_state("a")[1]
    assert "yes or no" in say(command)
    assert "Saved" in say("haan")
    assert "Notepad" in say("Meri personal memory dikhao")
    assert "secrets" in say("Edit personal memory 1 to my PIN is 1234")
    assert "300" in say("Add personal goal " + "x" * 301)
    assert "Try" in say("Add commitment for Mira")
    assert not o.awaiting_answer("a")
    assert not o.memory.recent("a", 100)
    assert {row["tool"] for row in o.audit.recent()} == {"personal_memory"}
    assert o.registry.resolve_call("personal_memory", {"op": "clear"}) is None


def test_direct_focus_only_and_priority_order(start):
    o = start()
    save(o, "Add personal goal learn guitar")
    save(o, "Remember Puneet as my cousin")
    save(o, "Add commitment for Puneet to return the suitcase")
    ask = "What needs my attention?"
    assert "Puneet" in o.handle(ask, "a")
    assert "Puneet" not in o.handle(ask, "b")
    assert "Puneet" not in o.handle("Brief me", "a")
    assert "suitcase" in o.handle("Aaj pehle kya karun?", "a")
    save(o, "Complete commitment 3")
    assert "learn guitar" in o.handle(ask, "a")
    save(o, "Complete personal goal 1")
    assert "guitar" not in o.handle(ask, "a")
    save(o, "Reopen personal goal 1")
    save(o, "Start project Indigo")
    save(o, "Add project task check mail")
    answer = o.handle(ask, "a")
    assert "check mail" in answer and "guitar" not in answer
    assert not o.memory.recent("a", 50)


def test_page_and_filter(start):
    o = start()
    for n in range(6):
        save(o, f"Add personal goal learn skill {n}")
    assert "page 2" in o.handle("Show my personal goals", "a")
    assert "skill 5" in o.handle("Show my personal goals page 2", "a")
    assert "no such page" in o.handle("Show my personal memory page 0", "a")
    save(o, "Complete personal goal 1")
    assert "skill 0" not in o.handle("Show my open personal goals", "a")


def test_private_routing_wins_over_general_memory_and_keeps_diagnostics_clean(start, monkeypatch):
    from nandi.orchestrator import orchestrator
    from nandi.tools.memory_tools import RememberTool

    o = start()
    ltm = Mock()
    o.registry.register(RememberTool(ltm))
    assert o.classify_intent("Remember that I am vegetarian") == "remember"
    assert o.classify_intent("Set my project goal to test playback") == "projects"
    assert o.classify_intent("Who is Ada Lovelace?") != "personal_memory"
    o.keep_request_text = True
    traces = []

    def capture(name, stream, **attrs):
        traces.append(attrs)
        return stream

    monkeypatch.setattr(orchestrator, "traced_iter", capture)
    save(o, "Uh, Nandi, please remember Anika as my coach")
    save(o, "Remember that I promised Anika to bring the sheet")
    assert "unchanged" in save(o, "Forget person Anika", "yes and call Anika")
    assert "Try" in o.handle("Remember I promised Anika", "a")
    assert not ltm.mock_calls
    for query in ("Show my personal memory", "What needs my attention?"):
        turn = VoiceTurn()
        assert "Anika" in "".join(turn.stream(lambda: o.handle_stream(query, "a")))
        assert turn.private_reply
    assert traces and "Anika" not in str(traces)


def test_expired_confirmation_and_interrupt_cannot_apply_changes(start):
    from nandi.orchestrator.orchestrator import TurnInterrupted

    o = start()
    o.confirm_timeout = -1
    assert "timed out" in save(o, "Remember Suraj as my neighbour")
    o.confirm_timeout = 60
    assert "yes or no" in o.handle("Add personal goal learn to swim", "a")
    with pytest.raises(TurnInterrupted):
        list(o.handle_stream("yes", "a", cancelled=lambda: True))
    assert o.memory.personal_state("a") == (0, {})
    assert not o.awaiting_answer("a")
    assert not o.memory.recent("a", 10)
