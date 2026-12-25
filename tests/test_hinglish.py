"""Mixed-language routing with no external requests or desktop actions."""
from __future__ import annotations

from datetime import datetime
from unittest.mock import Mock

import pytest

from nandi import hinglish
from nandi.config import load_config
from nandi.evals.tool_calls import sandbox_orchestrator
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn, _yes_no
from nandi.tools.reminders import parse_when
from nandi.voice.mixed_speech import MixedSpeech, usable


@pytest.fixture
def orch(tmp_path):
    agent = sandbox_orchestrator(load_config(), MockBackend(), tmp_path)
    try:
        yield agent
    finally:
        agent.close()


@pytest.mark.parametrize("said,name,args", [
    ("Nandi, zara Microsoft Edge kholna.", "app_launch", {"app": "Microsoft Edge"}),
    ("गूगल क्रोम खोल दो।", "app_launch", {"app": "Google Chrome"}),
    ("Spotify chalu karo", "app_launch", {"app": "Spotify"}),
    ("mera downloads folder khol do", "open_file", {"query": "downloads"}),
    ("Budget.xlsx file dhundo", "file_lookup", {"query": "Budget.xlsx"}),
    ("Aaj ki news sunao", "web", {"op": "news"}),
    ("मेरे सारे रिमाइंडर दिखाओ", "reminders", {"op": "list"}),
    ("kal ka plan kya hai?", "calendar_read", {"window": "tomorrow"}),
    ("आज की मीटिंग दिखाओ", "calendar_read", {"window": "today"}),
    ("kya time ho raha hai?", "clock", {"what": "time"}),
    ("अभी कितने बजे हैं?", "clock", {"what": "time"}),
    ("आज की तारीख क्या है?", "clock", {"what": "date"}),
    ("thoda volume kam karo", "system_control", {"kind": "volume", "action": "down"}),
    ("आवाज़ बढ़ाओ", "system_control", {"kind": "volume", "action": "up"}),
    ("brightness ४० pe set karo", "system_control", {"kind": "brightness", "level": 40}),
    ("gaana band karo", "system_control", {"kind": "media", "action": "pause"}),
    ("music chala do", "system_control", {"kind": "media", "action": "play"}),
    ("Screen pe kya hai?", "screen_read", {}),
])
def test_hinglish_commands_use_existing_permissions_and_tools(orch, said, name, args):
    choice = orch.preview(said)
    assert choice.route == "fast" and choice.tool == name
    assert args.items() <= choice.args.items()


@pytest.mark.parametrize("said,task,due", [
    ("Mujhe dus minute baad bill bharna yaad dila dena.", "bill bharna", datetime(2026, 4, 2, 10, 10)),
    ("कल सुबह सात बजे दवाई लेना याद दिला देना", "दवाई लेना", datetime(2026, 4, 3, 7)),
    ("shaam paanch baje Papa ko call karna yaad dilana", "Papa ko call karna", datetime(2026, 4, 2, 17)),
    ("aadhe ghante mein report bhejna yaad dila do", "report bhejna", datetime(2026, 4, 2, 10, 30)),
    ("कल सुबह साढ़े सात बजे दवाई लेना याद दिलाना", "दवाई लेना", datetime(2026, 4, 3, 7, 30)),
    ("kal shaam ko 6:15 baje milk lana yaad dilana", "milk lana", datetime(2026, 4, 3, 18, 15)),
    ("shaam paune saat baje call karna yaad dilana", "call karna", datetime(2026, 4, 2, 18, 45)),
    ("raat ek baje bill bharna yaad dilana", "bill bharna", datetime(2026, 4, 3, 1)),
    ("Mummy ko call karna hai, yaad dila dena", "Mummy ko call karna hai", None),
])
def test_reminder_keeps_task_and_time(orch, said, task, due):
    pytest.importorskip("dateparser")
    choice = orch.preview(said)
    assert choice.tool == "reminders"
    parsed = parse_when(choice.args["body"], datetime(2026, 4, 2, 10))
    assert parsed.text == task and parsed.due == due


@pytest.mark.parametrize("said,task,due", [
    ("har do ghante paani peene ki yaad dilate rehna", "paani peene", datetime(2026, 4, 2, 12)),
    ("रोज़ सुबह आठ बजे दवाई लेना याद दिलाना", "दवाई लेना", datetime(2026, 4, 3, 8)),
    ("har din shaam chhe baje walk karna yaad dila do", "walk karna", datetime(2026, 4, 2, 18)),
])
def test_recurring_reminder_keeps_its_interval(orch, said, task, due):
    pytest.importorskip("dateparser")
    pytest.importorskip("recurrent")
    choice = orch.preview(said)
    assert choice.tool == "reminders"
    parsed = parse_when(choice.args["body"], datetime(2026, 4, 2, 10))
    assert parsed.text == task and parsed.due == due and parsed.rrule


@pytest.mark.parametrize("said", [
    "ye file delete mat karna", "Spotify mat kholo", "delete report.pdf मत करना",
    "क्रोम मत खोलो", "send mat karo", "Nahi, chalu mat karo", "फ़ाइल नहीं हटाना",
    "don't Chrome khol do", "do not open क्रोम खोलो",
])
def test_prohibitions_never_reach_a_tool_or_agent(orch, said):
    orch._run_tool = Mock(side_effect=AssertionError("ran tool"))
    orch._model_turn = Mock(side_effect=AssertionError("asked agent"))
    assert orch.preview(said).tool is None
    assert "nahi" in orch.handle(said, "one")


def voice(orch, request):
    return "".join(VoiceTurn().stream(lambda: orch.handle_stream(request, "voice")))


def test_mixed_voice_reads_back_target_before_acting(orch):
    app = next(t for t in orch.registry.tools if t.name == "app_launch")
    app.launcher = Mock()
    assert "Microsoft Edge" in voice(orch, "Microsoft Edge khol do")
    assert orch.awaiting_answer("voice")
    assert "cancelled" in voice(orch, "nahi mat karo")
    app.launcher.assert_not_called()
    assert "Should I" in voice(orch, "माइक्रोसॉफ्ट एज खोल दो")
    voice(orch, "haan ji")
    app.launcher.assert_called_once()
    assert _yes_no("na karo") == "no"
    assert _yes_no("kar do na") == "yes"


def test_mixed_voice_reminder_is_saved_once_only_after_confirmation(orch):
    store = next(t.store for t in orch.registry.tools if t.name == "reminders")
    reply = voice(orch, "dus minute baad bill bharna yaad dila dena")
    assert "bill bharna" in reply and "10 minutes" in reply and not store.open_reminders()
    voice(orch, "हाँ जी")
    assert [(r["text"], bool(r["due_ts"])) for r in store.open_reminders()] == [("bill bharna", True)]


@pytest.mark.parametrize("text", ["Nandi, kya haal hai?", "आप कैसे हैं?", "kaise ho tum", "Namaste Nandi"])
def test_standalone_greeting_needs_no_model_or_action(orch, text):
    orch._model_turn = Mock(side_effect=AssertionError("asked agent"))
    reply = orch.preview(text)
    assert reply.route == "chat" and reply.tool is None
    # The streaming transport includes a space after the last word.
    assert reply.text == voice(orch, text).rstrip()
    assert "theek" in reply.text or "Namaste" in reply.text
    assert not orch.awaiting_answer("voice")


def test_hinglish_chat_and_web_routing(orch):
    assert "Hinglish" in orch._system_text("Samjhao ki baarish kaise hoti hai", None)
    assert "Hinglish" not in orch._system_text("Explain the rain", None)
    assert orch.registry.lookup_first("Aaj ka weather kaisa hai?")[0] == "web_search"
    assert hinglish.time_only("दस मिनट बाद") == "in 10 minutes"
    assert hinglish.time_only("कल सुबह सात बजे किसी को कॉल") is None
    assert not hinglish.negated_action("open yoga mat.pdf")


def test_chat_model_selection_preserves_english_fast_path_and_user_overrides(orch):
    backend = orch.backend
    backend.model = "qwen2.5:7b-instruct"
    backend.has_model = Mock(return_value=True)
    backend.generate = Mock(side_effect=lambda *a, **opts: iter([opts.get("model", "resident")]))
    orch.agent_enabled = False
    assert orch.handle("Explain the internet", "chat") == "resident"
    assert orch.preview("Chrome khol do").route == "fast"
    backend.has_model.assert_not_called()
    question = "Mujhe internet samjhao"
    assert orch.handle(question, "chat") == "qwen3:4b-instruct"
    backend.has_model.assert_called_once_with("qwen3:4b-instruct")
    backend.has_model.return_value = False
    assert orch.handle(question, "chat") == "resident"
    backend.has_model.return_value = True
    backend.model = "chosen-model"
    assert orch.handle(question, "chat") == "resident"
    backend.model = "qwen2.5:7b-instruct"
    orch.config.data["models"]["ollama"]["hinglish_chat"] = False
    assert orch.handle(question, "chat") == "resident"


def test_hinglish_model_failure_retries_only_before_output(orch):
    orch.backend.model = "qwen2.5:7b-instruct"
    orch.backend.has_model = Mock(return_value=True)
    orch.backend.supports_tools = True
    generate = Mock(side_effect=[RuntimeError("load failed"), iter(["resident"])])
    orch.backend.generate_with_tools = generate
    assert orch.preview("Barish kaise hoti hai?").text == "resident"
    assert generate.call_args_list[0].kwargs["model"] == "qwen3:4b-instruct"
    assert "model" not in generate.call_args_list[1].kwargs

    def partial(**kwargs):
        yield "answer"
        raise RuntimeError("disconnect")

    generate = Mock(side_effect=partial)
    with pytest.raises(RuntimeError, match="disconnect"):
        list(orch._model_stream("Barish kaise hoti hai?", generate, None))
    generate.assert_called_once()


@pytest.mark.parametrize("text", [
    "some minute baad bill bharna yaad dila dena", "kal subah saat baje yaad dilana",
    "kal subah bees baje chai banana yaad dilana",
    "shaam ko walk karna yaad dilana", "roz doodh lana yaad dilana",
    "pani peene ki yaad dilate rehna", "kal subah 8:72 baje dawai lena yaad dilana",
    "kal subah saat baje mujhe yaad dilana", "kal subah 7 baje ki yaad dila do",
])
def test_incomplete_reminder_never_creates_a_row(orch, text):
    store = next(t.store for t in orch.registry.tools if t.name == "reminders")
    assert orch.preview(text).tool is None
    assert "Please repeat" in voice(orch, text)
    assert not store.open_reminders()


def test_local_decoder_refuses_bad_or_ambiguous_transcripts(tmp_path):
    assert usable("Kya haal hai?", -0.4)
    assert usable("Notepad khol do", -0.18)
    assert usable("aaj ka weather kaisa hai", -0.2)
    for text in ["haan kar do", "yes", "open calculator", "kar do", "aaj aaj aaj", ""]:
        assert not usable(text, -0.1)
    assert not usable("Chrome khol do", -1.1)
    assert not MixedSpeech(tmp_path).transcribe(b"\x10\x01" * 32000)


def test_no_drop_of_unclear_negation_before_second_segment(tmp_path):
    from types import SimpleNamespace
    model = MixedSpeech(tmp_path)
    model.available = True
    model._model = Mock()
    bad = SimpleNamespace(text="mat", avg_logprob=-1.4, compression_ratio=1, no_speech_prob=0.1)
    good = SimpleNamespace(text="Notepad khol do", avg_logprob=-0.1, compression_ratio=1, no_speech_prob=0.1)
    model._model.transcribe.return_value = ([bad, good], None)
    assert not model.transcribe(b"\x10\x01" * 32000)
