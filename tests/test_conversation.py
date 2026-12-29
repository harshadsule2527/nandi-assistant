"""Offline chat continuity with no live model, microphone or personal history."""

import asyncio
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nandi.config import Config
from nandi.evals.phase1 import sandbox
from nandi.memory import MemoryStore
from nandi.models.base import ModelBackend
from nandi.orchestrator import Orchestrator
from nandi.orchestrator import conversation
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


def test_split_question_is_one_read_only_turn(chat):
    assert "listening" in voice(chat, "Can you explain...")
    assert not chat.memory.recent("a", 10) and not chat.backend.calls
    voice(chat, "how rainbows form?")
    assert "conversation only" in chat.backend.calls[-1][0].content
    assert chat.memory.recent("a", 2)[0].content == "Can you explain how rainbows form?"
    assert "bataiye" in chat.handle("Mujhe ye batao ki", "a")
    chat.handle("rainbows kaise bante hain?", "a")
    prompt = chat.backend.calls[-1][-1].content
    assert "Roman Hinglish" in prompt and "Mujhe ye batao ki rainbows" in prompt
    chat.handle("I was wondering if", "a")
    chat.handle("What time is it?", "a")
    assert chat.memory.recent("a", 2)[0].content == "What time is it?"
    assert len(chat.backend.calls) == 2


def test_fragment_scope_expiry_and_dismissal(chat, monkeypatch):
    chat.handle("I need help with", "a")
    assert chat.complete_opening("math", "b", voice=False) is None
    assert chat.complete_opening("math", "a", voice=True) is None
    assert chat.complete_opening("math", "a", voice=False) == "I need help with math"
    assert chat.complete_opening("math", "a", voice=False) is None
    voice(chat, "Tell me about")
    assert "leave it" in voice(chat, "Never mind.")
    assert chat.complete_opening("flowers", "a", voice=True) is None
    monkeypatch.setattr(conversation, "OPENING_SECONDS", 0)
    voice(chat, "Tell me about")
    assert chat.complete_opening("flowers", "a", voice=True) is None
    assert not chat.backend.calls


def test_pause_and_resume_after_clock_uses_just_previous_discussion(chat):
    chat.backend.answer = "Light bends inside raindrops."
    voice(chat, "Can you explain")
    voice(chat, "how rainbows form?")
    assert not voice(chat, "Ruko")
    voice(chat, "What time is it?")
    assert len(chat.backend.calls) == 1
    voice(chat, "What were you saying before I interrupted?")
    system, user, answer, _ = chat.backend.calls[-1]
    assert "Continue the earlier explanation" in system.content
    assert user.content == "Can you explain how rainbows form?" and "raindrops" in answer.content
    assert "What time" not in str(chat.backend.calls[-1])
    assert "context" in chat.handle("Continue", "other")
    assert len(chat.backend.calls) == 2


def test_resume_uses_only_emitted_text(chat):
    exchange(chat, "How do rainbows form?", "Sunshine and rain.")
    chat.backend.answer = "Light bends. The rest was never sent."
    stopped = False
    stream = chat.handle_stream("Tell me more", "a", cancelled=lambda: stopped)
    assert next(stream) == "Light bends. "
    stopped = True
    with pytest.raises(TurnInterrupted):
        next(stream)
    chat.backend.answer = "More."
    assert voice(chat, "Continue where you left off") == "More."
    assert chat.backend.calls[-1][-2].content == "Light bends."
    assert "never sent" not in str(chat.backend.calls[-1])


def test_regular_agent_answer_is_resumable_but_tool_output_is_not(chat):
    original, chat.ltm = chat.ltm, None
    chat.backend.generate_with_tools = Mock(return_value=iter(["A prism splits light into colours."]))
    try:
        voice(chat, "What time is it?")
        assert "context" in voice(chat, "Continue")
        voice(chat, "How does a prism work?")
        voice(chat, "What time is it?")
        voice(chat, "Go on")
    finally:
        chat.ltm = original
    chat.backend.generate_with_tools.assert_called_once()
    assert "prism" in chat.backend.calls[-1][-2].content


def test_continue_does_not_confirm_pending_project_change(chat):
    assert "Say yes" in voice(chat, "Start project Indigo")
    assert "context" in voice(chat, "Continue")
    assert not chat.memory.project_state("a")[2]
    assert not chat.awaiting_answer("a")
    assert not chat.backend.calls


@pytest.mark.parametrize("barrier", ["clear", "private", "expired", "dismiss", "window"])
def test_previous_topic_is_bounded_and_private(chat, barrier):
    exchange(chat, "How do rainbows form?", "Sunshine and rain.")
    voice(chat, "Tell me more")
    if barrier == "clear":
        chat.memory.clear("a")
    elif barrier == "private":
        chat.handle("Show my work context", "a")
    elif barrier == "expired":
        chat._topics["a"] = (chat.memory.last_id("a"), 0)
    elif barrier == "dismiss":
        chat.handle("Never mind", "a")
    else:
        chat.context_turns = 2
        chat.handle("What time is it?", "a")
    assert "context" in chat.handle("Continue your explanation", "a")
    assert len(chat.backend.calls) == 1


def test_correction_and_resume_never_execute_echoed_actions(chat):
    exchange(chat, "How do rainbows form?", "Sunshine and rain.")
    voice(chat, "Wait, I meant remind me to call Jo at 5 pm")
    assert "correcting" in chat.backend.calls[-1][0].content
    voice(chat, "Aap kya keh rahe the?")
    assert "Roman Hinglish" in chat.backend.calls[-1][-1].content
    assert not chat.awaiting_answer("a")
    assert not next(t for t in chat.registry.tools if t.name == "reminders").store.open_reminders()


@pytest.mark.parametrize("phrase", ["In Hindi please", "Ab Hindi mein", "इसे हिंदी में समझाओ।",
                                    "Say that in Hindi", "Hindi me samjha do"])
def test_hindi_switch_preserves_preference_and_number_guard(chat, phrase):
    chat.memory.set_reply_preference("a", "language", "english")
    exchange(chat, "When?", "Meet Riya at 4 pm.")
    chat.backend.answer = "Riya se 5 pm par milna."
    assert "5 pm" not in voice(chat, phrase)
    prompt = chat.backend.calls[-1][-1].content
    assert "4 pm" in prompt and "natural Hindi" in prompt
    assert chat.memory.reply_preferences("a") == {"language": "english"}


def test_translation_drops_echo_before_number_checks(chat):
    exchange(chat, "When?", "Meet Riya at 4 pm.")
    chat.backend.answer = "Meet Riya at 4 pm. Riya se 4 pm par milna."
    assert voice(chat, "Ab Hindi mein") == "Riya se 4 pm par milna."
    chat.backend.answer = "Riya se 4 pm par milna. Meet Riya at 5 pm."
    assert voice(chat, "Now in English") == "Meet Riya at 4 pm."
    assert len(chat.backend.calls) == 1
    assert voice(chat, "Say that again") == "Meet Riya at 4 pm."


def test_english_round_trip_keeps_the_original_explanation(chat):
    source = "A rainbow appears when light bends inside water droplets."
    exchange(chat, "What makes a rainbow?", source)
    chat.backend.answer = "Paani ki boondon mein roshni mudti hai."
    voice(chat, "Ab Hindi mein")
    chat.backend.answer = "Wrong topic."
    assert voice(chat, "In English please") == source
    assert len(chat.backend.calls) == 1


def test_hindi_translation_does_not_pass_through_english_paragraph(chat):
    exchange(chat, "How do rainbows form?", "Sunshine and rain.")
    chat.backend.answer = "Light bends when it passes through water droplets."
    assert "Light bends" not in voice(chat, "In Hindi please")


def test_native_hindi_is_rendered_for_voice_and_checked(chat):
    exchange(chat, "Where?", "Meet Riya at 4 pm.")
    chat.backend.answer = "Riya से 4 pm पर मिलना है।"
    reply = voice(chat, "Ab Hindi mein")
    assert reply.startswith("Riya se 4 pm par ") and reply.endswith("hai.") and reply.isascii()
    assert chat.memory.recent("a", 1)[0].content == reply
    chat.backend.answer = "Riya से 5 pm पर मिलना है।"
    assert "5 pm" not in voice(chat, "Ab Hindi mein")


def test_explicit_hindi_uses_installed_alternate_without_overriding_custom_models(chat):
    chat.config.data["models"]["ollama"]["hinglish_chat"] = True
    chat.backend.model = "qwen2.5:7b-instruct"
    chat.backend.loaded_models = Mock(return_value={chat.backend.model})
    chat.backend.has_model = Mock(return_value=True)
    chat.backend.generate = Mock(side_effect=lambda *a, **kw: iter(['"Aaj dhoop nikli hai."']))
    exchange(chat, "Weather?", "The sun is out.")
    assert "loading" in voice(chat, "Ab Hindi mein")
    assert chat.backend.generate.call_args.kwargs["model"] == "qwen3:4b-instruct"
    assert chat.memory.recent("a", 1)[0].content == "Aaj dhoop nikli hai."
    assert voice(chat, "In English please") == "The sun is out."
    chat.backend.model = "custom"
    assert voice(chat, "In Hindi please") == "Aaj dhoop nikli hai."
    assert "model" not in chat.backend.generate.call_args.kwargs


def test_listening_does_not_parrot_the_user(chat):
    voice(chat, "Just listen. My demo went badly.")
    replies = []
    for text in ["And they laughed.", "I couldn't speak."]:
        chat.backend.answer = text
        reply = voice(chat, text)
        assert reply != text and "listening" in reply
        replies.append(reply)
    assert len(set(replies)) == 2


def test_resume_switches_language_just_for_requested_turn(chat):
    chat.memory.set_reply_preference("a", "language", "hinglish")
    exchange(chat, "How do rainbows form?", "Sunshine and rain.")
    voice(chat, "Tell me more")
    voice(chat, "Continue in English")
    assert "only in English" in chat.backend.calls[-1][-1].content
    voice(chat, "Aur batao")
    assert "Roman Hinglish" in chat.backend.calls[-1][-1].content


def test_listening_extends_until_advice_or_new_topic(chat):
    voice(chat, "My demo went badly. Just listen.")
    for question in ["They laughed.", "I couldn't speak.", "Aur mujhe bura laga."]:
        voice(chat, question)
        assert "without advice" in chat.backend.calls[-1][0].content
    voice(chat, "Ab kya karun?")
    assert "wants advice" in chat.backend.calls[-1][0].content
    voice(chat, "And I felt sad.")
    assert "without advice" not in chat.backend.calls[-1][0].content


def test_pipecat_pause_after_speech_filler_and_fresh_wake(chat):
    pytest.importorskip("pipecat")
    from pipecat.frames.frames import BotStartedSpeakingFrame, LLMContextFrame, LLMTextFrame
    from pipecat.processors.frame_processor import FrameDirection
    from nandi.voice_pipecat import _build_nandi_llm_processor

    original, chat.ltm = chat.ltm, None
    chat.agent_enabled = False
    proc = _build_nandi_llm_processor(chat, "a", ["hey nandi"])
    history, spoken = [], []

    async def collect(frame, direction=None):
        if isinstance(frame, LLMTextFrame):
            spoken.append(frame.text)

    proc.push_frame = collect

    async def say(text, playback=False):
        spoken.clear()
        history.append({"role": "user", "content": text})
        ctx = SimpleNamespace(get_messages=lambda: history)
        await proc.process_frame(LLMContextFrame(context=ctx), FrameDirection.DOWNSTREAM)
        if spoken:
            history.append({"role": "assistant", "content": "".join(spoken)})
        if playback:
            await proc.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)

    async def run():
        await say("Can you explain...", playback=True)
        await say("Um.")
        await say("how rainbows form?")
        await say("How does snow form?")
        await say("Tell me about")
        await say("Hey Nandi, stars")

    try:
        asyncio.run(run())
    finally:
        chat.ltm = original
    assert [m.content for m in chat.memory.recent("a", 10) if m.role == "user"] == [
        "Can you explain how rainbows form?", "How does snow form?", "stars"]
