"""Offline chat continuity with no live model, microphone or personal history."""

from contextlib import closing
from unittest.mock import Mock

import pytest

from nandi.config import Config
from nandi.evals.phase1 import sandbox
from nandi.memory import MemoryStore
from nandi.models.base import ModelBackend
from nandi.orchestrator import Orchestrator
from nandi.orchestrator.orchestrator import TurnInterrupted, VoiceTurn


class Chat(ModelBackend):
    name = "synthetic"
    supports_tools = True

    def __init__(self):
        self.calls = []
        self.answer = "That sounds really hard."

    def available(self):
        return True

    def generate_with_tools(self, *args, **kwargs):
        raise AssertionError("Tools offered on a conversation-only turn")

    def generate(self, messages, **opts):
        self.calls.append(messages)
        yield self.answer


@pytest.fixture
def chat():
    with sandbox("http://127.0.0.1:1") as o:
        o.backend = Chat()
        o.ltm = Mock()
        o.ltm.search.side_effect = AssertionError("unexpected semantic recall")
        yield o
        o.ltm.search.assert_not_called()


def exchange(o, user, assistant, session="a"):
    o.memory.add(session, "user", user)
    o.memory.add(session, "assistant", assistant)


def voice(o, text):
    return "".join(VoiceTurn().stream(lambda: o.handle_stream(text, "a"))).strip()


def test_session_recall_after_restart_without_copying_or_dispatching(tmp_path):
    path = tmp_path / "local.db"
    cfg = Config({"privacy": {"local_only": True}}, tmp_path)
    with closing(MemoryStore(path)) as db:
        db.add("a", "user", "Prototype Birch is our first choice.")
        db.add("a", "user", "For the prototype, remind me to call Jo at 5 pm.")
        db.add("a", "user", "My PIN is 4567.")
        for i in range(10):
            db.add("a", "user", f"Unrelated chat {i}")
        db.add("b", "user", "My prototype is Cedar.")
    with closing(Orchestrator(cfg, Chat(), MemoryStore(path))) as o:
        last = o.memory.last_id("a")
        result = o.handle("What did I say earlier about the prototype?", "a")
        assert "call Jo" in result and "Birch" not in result and "Cedar" not in result
        assert "call Jo" in voice(o, "Maine prototype ke baare mein kya kaha tha?")
        assert "4567" not in o.handle("What did I say about PIN?", "a")
        assert "couldn't find" in o.handle("What did I say about prototypes?", "a")
        assert o.memory.last_id("a") == last and not o.backend.calls
        o.memory.clear("a")
        assert "couldn't find" in o.handle("What did I say about prototype?", "a")


def test_recent_history_stays_bounded(chat):
    exchange(chat, "Earlier I mentioned Jupiter.", "Yes.")
    for _ in range(30):
        exchange(chat, "A new thought.", "Thanks.")
    assert "couldn't find" in chat.handle("What did I say about Jupiter?", "a")
    assert "A new thought" in chat.handle("What were we talking about?", "a")
    assert "Thanks." == voice(chat, "Phir se bolo")
    assert "context" in chat.handle("Make it shorter", "b")
    assert not chat.backend.calls


def test_exact_list_and_ambiguous_action_never_perform_saved_words(chat):
    exchange(chat, "List the examples.", "1. A harmless quote\n2. Remind me to call Jo at 5 pm")
    for query in ("What was the second option?", "Doosra wala batao", "Option 2"):
        assert "Remind me" in voice(chat, query)
    assert "Which list" in chat.handle("What was the third one?", "a")
    for query in ("Do it again", "Same as before", "Use the second one"):
        assert "full request" in chat.handle(query, "a")
    assert not chat.backend.calls and not chat.awaiting_answer("a")
    assert not next(t for t in chat.registry.tools if t.name == "reminders").store.open_reminders()


def test_explain_item_only_sends_selected_context(chat):
    exchange(chat, "Compare choices", "- First confidential topic\n- Read in short sessions")
    assert chat.preview("Explain the second one").route == "chat"
    chat.handle("Explain the second one", "a")
    messages = chat.backend.calls[-1]
    assert "short sessions" in messages[-1].content
    assert all("confidential" not in m.content for m in messages)
    exchange(chat, "Two choices", "Not a list. Two sentences.")
    assert "Which list" in chat.handle("Explain the second one", "a")
    assert len(chat.backend.calls) == 1


def test_private_list_references_revalidate_and_remain_private(chat):
    def confirm(text):
        assert "Say yes" in chat.handle(text, "a")
        chat.handle("yes", "a")

    exchange(chat, "Old prompt", "Unrelated answer")
    confirm("Start project Indigo")
    confirm("Add project task check sound")
    confirm("Add project task remind me to record at 5 pm")
    assert "Indigo" in chat.handle("List my project tasks", "a")
    before = chat.memory.last_id("a")
    assert "remind me" in voice(chat, "What about the second one?")
    assert "context" in chat.handle("Why?", "a")
    assert "context" in chat.handle("Say that again", "a")
    assert "context" in chat.handle("What was the second option?", "b")
    rev, active, projects = chat.memory.project_state("a")
    projects[active]["tasks"][1]["text"] = "Changed privately"
    assert chat.memory.save_projects("a", rev, active, projects)
    assert "refresh" in chat.handle("The second one", "a")
    assert not chat.backend.calls and chat.memory.last_id("a") == before
    exchange(chat, "Give me a list", "1. New answer\n2. Another point")
    assert chat.handle("Second one", "a") == "Another point"


@pytest.mark.parametrize("question", ["Why?", "Make it shorter", "Tell me more", "Aur batao", "Thoda aur samjhao"])
def test_text_followups_use_previous_chat_without_tools(chat, question):
    exchange(chat, "Why does the sky change colour?", "Sunlight scatters.")
    assert chat.preview(question).route == "chat"
    assert voice(chat, question) == chat.backend.answer
    messages = chat.backend.calls[-1]
    assert "Sunlight scatters." in messages[-2].content
    assert "conversation only" in messages[0].content
    assert chat.memory.recent("a", 2)[0].content == question


def test_language_switch_is_for_one_turn_only(chat):
    chat.memory.set_reply_preference("a", "language", "english")
    exchange(chat, "Where?", "Meet Riya at 4 pm at the library.")
    voice(chat, "Hinglish mein samjhao")
    messages = chat.backend.calls[-1]
    assert "Roman Hinglish" in messages[0].content
    assert "Riya at 4 pm" in messages[-1].content
    assert chat.memory.reply_preferences("a")["language"] == "english"
    chat.memory.set_reply_preference("a", "language", "hinglish")
    chat.handle("Can you explain that in English?", "a")
    assert "English by default" in chat.backend.calls[-1][0].content
    assert chat.memory.reply_preferences("a")["language"] == "hinglish"


def test_listening_carries_into_continuation_then_allows_requested_advice(chat):
    assert voice(chat, "I need to vent. My presentation went badly.") == chat.backend.answer
    assert "without advice" in chat.backend.calls[-1][0].content
    chat.backend.answer = "You should try a checklist. Why didn't you prepare?"
    assert "listening" in voice(chat, "And they laughed at me.")
    chat.backend.answer = "Practice just the opening with someone you trust."
    assert "Practice" in voice(chat, "What should I do now?")
    assert "now wants advice" in chat.backend.calls[-1][0].content
    assert "without advice" not in chat.backend.calls[-1][0].content
    assert chat.preview("What time is it?").tool == "clock"


def test_hinglish_listening_and_success_do_not_trigger_tools(chat):
    chat.backend.answer = "Kya hua? Try karo."
    reply = voice(chat, "Mera mood kharab hai. Bas suno, advice mat dena.")
    assert "sun raha" in reply and "?" not in reply
    chat.backend.answer = "Congratulations!"
    assert "Congratulations" in chat.handle("I got the job!", "a")
    assert "Celebrate" in chat.backend.calls[-1][0].content
    chat.handle("I feel overwhelmed.", "a")
    assert "Acknowledge the specific feeling" in chat.backend.calls[-1][0].content


def test_interrupted_turn_and_false_claims(chat):
    exchange(chat, "What should I do?", "Try a smaller step.")
    before = chat.memory.last_id("a")
    with pytest.raises(TurnInterrupted):
        list(chat.handle_stream("Why?", "a", cancelled=lambda: True))
    assert not chat.backend.calls and chat.memory.last_id("a") == before
    chat.backend.answer = "I've opened the app."
    assert "opened" not in chat.handle("Why?", "a")
    chat.backend.answer = '<tool_call>{"name":"set_volume"}</tool_call>'
    assert "tool_call" not in chat.handle("Tell me more", "a")
    assert not chat.awaiting_answer("a")


def test_listening_does_not_embellish_the_event(chat):
    chat.backend.answer = "It must have felt hard to carry that silence after you tried so hard."
    result = chat.handle("My demo failed and I feel embarrassed. Just listen.", "a")
    assert "silence" not in result and "embarrassed" in result
    chat.backend.answer = "Tumne ek aisi baat suni thi jo dard deta hai."
    result = chat.handle("Aaj mera interview tha aur mood kharab hai. Bas suno.", "a")
    assert "suni" not in result and "sun raha" in result


def test_language_guard_does_not_save_generated_prompt(chat):
    exchange(chat, "When?", "Meet at 4 pm.")
    chat.backend.answer = "\u091a\u093e\u0930 \u092c\u091c\u0947"
    reply = chat.handle("Hinglish mein samjhao", "a")
    assert chat.backend.answer not in reply
    assert chat.memory.recent("a", 2)[0].content == "Hinglish mein samjhao"
    assert "English letters" in chat.backend.calls[-1][-1].content
    exchange(chat, "When?", "Meet at 4 pm.")
    chat.backend.answer = "5 pm par milte hain."
    assert "5 pm" not in chat.handle("Hinglish mein samjhao", "a")
    exchange(chat, "When?", "Meet at 4 pm.")
    chat.backend.answer = "4 pm par milte hain."
    assert "4 pm" in chat.handle("Hinglish mein samjhao", "a")


def test_plain_chat_recall_does_not_supersede_saved_fact_tool(chat):
    assert chat.preview("What did I tell you about my camera?").tool == "recall"
    assert chat.preview("What did I say about my camera?").route == "chat"
    assert chat.preview("Remind me to call Jo at 5 pm").tool == "reminders"
