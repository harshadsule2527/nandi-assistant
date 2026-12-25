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
    ("Abhi kaun se apps chal rahe hain?", "command_runner", {"command": "tasklist"}),
    ("कौन से ऐप्स चल रहे हैं?", "command_runner", {"command": "tasklist"}),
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
    "kal subah seven Riya ko call karna yaad dilana", "kal shaam 6 bje taxi book karna yaad dilana",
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


@pytest.mark.parametrize("words,expected", [
    ("पच्चीस मिनट के बाद", "in 25 minutes"),
    ("dedh ghante mein", "in 90 minutes"),
    ("ढाई घंटे बाद", "in 150 minutes"),
    ("forty five minutes baad", "in 45 minutes"),
    ("twenty-five minutes baad", "in 25 minutes"),
    ("saadhe teen ghante baad", "in 210 minutes"),
    ("ek ghanta bees minute baad", "in 80 minutes"),
    ("कल शाम पाँच बजकर बयालीस मिनट", "tomorrow at 5:42pm"),
    ("kal subah saat bajkar bees minute", "tomorrow at 7:20am"),
    ("kal shaam 6 45 baje", "tomorrow at 6:45pm"),
    ("कल शाम सवा पाँच बजे", "tomorrow at 5:15pm"),
    ("raat 7 pm baje", "at 7pm"),
    ("kal subah 7:05", "tomorrow at 7:05am"),
    ("kal 5:30pm", "tomorrow at 5:30pm"),
    ("kal 18:35 baje", "tomorrow at 6:35pm"),
    ("kal 00:15", "tomorrow at 12:15am"),
    ("roz subah saade saat baje", "every day at 7:30am"),
    ("har pandrah minute", "every 15 minutes"),
    ("kal subah 7 pm baje", None),
    ("kal 7:61pm", None),
    ("raat saat bajkar 65 minute", None),
    ("zero minutes baad", None),
    ("kitne baje", None),
    ("shaam ko koi meeting hai", None),
])
def test_spoken_schedule(words, expected):
    assert hinglish.time_only(words) == expected


@pytest.mark.parametrize("words,level", [
    ("volume forty five percent pe set karo", 45),
    ("volume ko pachaas pe karo", 50),
    ("वॉल्यूम पैंतालीस प्रतिशत पर सेट करो", 45),
    ("brightness 35% kar do", 35),
])
def test_spoken_control_levels(orch, words, level):
    choice = orch.preview(words)
    assert choice.tool == "system_control"
    assert choice.args["level"] == level


@pytest.mark.parametrize("said,task,when", [
    ("dus minute baad report 2026 bhejna yaad dilana", "report 2026 bhejna", "in 10 minutes"),
    ("Friday ko call karna pandrah minute baad yaad dilana", "Friday ko call karna", "in 15 minutes"),
    ("kal subah 8:55 baje mujhe yaad dilana ki Neha ko 1,500 dene hain",
     "Neha ko 1,500 dene hain", "tomorrow at 8:55am"),
    ("saade chhe baje Ravi ko 5 files bhejna yaad dilana", "Ravi ko 5 files bhejna", "at 6:30"),
    ("कल शाम सवा छह बजे आरोही को फोन करना याद दिलाना", "आरोही को फोन करना", "tomorrow at 6:15pm"),
    ("Asha Singh ko phone karna kal shaam 6 baje yaad dila do", "Asha Singh ko phone karna", "tomorrow at 6pm"),
    ("May ko report 2026 bhejna yaad dilana", "May ko report 2026 bhejna", ""),
])
def test_voice_saves_the_confirmed_task_and_only_its_schedule(orch, said, task, when):
    from nandi.tools.reminders import parse_schedule
    pytest.importorskip("dateparser")
    store = next(t.store for t in orch.registry.tools if t.name == "reminders")
    prompt = voice(orch, said)
    assert "Should I" in prompt and not store.open_reminders()
    if "आरोही" in task:
        assert "aarohee" in prompt and "18:15" in prompt
    else:
        assert task in prompt
    voice(orch, "yes")
    row, = store.open_reminders()
    assert row["text"] == task
    if when:
        assert abs(row["due_ts"] - parse_schedule(when).due.timestamp()) < 5
    else:
        assert row["due_ts"] is None


def test_clock_cannot_roll_forward_during_a_confirmation(orch, monkeypatch):
    tool = next(t for t in orch.registry.tools if t.name == "reminders")
    args = dict(orch.preview("kal subah saat baje Ravi ko call karna yaad dilana").args)
    assert tool.validate(args) is None
    monkeypatch.setattr("nandi.tools.reminders.time.time", lambda: args["confirmed_clock"] + 1)
    assert not tool.run(args).ok
    assert not tool.store.open_reminders()


def test_name_spelling_is_exact_and_only_for_the_recipient():
    from nandi.voice.mixed_speech import apply_names
    names = {"आरव": "Aarav", "arav": "Aarav", "Aru": "Aruna"}
    assert apply_names("कल आरव को कॉल करना याद दिलाना", names) == "कल Aarav को कॉल करना याद दिलाना"
    request = "kal subah Arav ko call karna yaad dilana"
    assert apply_names(request, names) == request.replace("Arav", "Aarav")
    for text in ("kal subah Aravi ko call karna yaad dilana", "Arav khol do",
                 "kal Arav ko paani dena yaad dilana", "Arav ko call mat karna"):
        assert apply_names(text, names) == text
    assert apply_names(request, {"Arav": "Aarav", "arav": "Arvind"}) == request


def test_number_repair_needs_agreement_and_never_overrides_a_negative():
    from nandi.voice.mixed_speech import choose_transcript, needs_number_check
    unclear = "Tusk minute baad bill barna yaad dila dena"
    swift = "Das minute baad bill bharna yaar dila dena"
    hindi = "दस मिनट बाद बिल भरना याद दिला देना"
    assert needs_number_check(unclear)
    assert not needs_number_check("remind me to call Sam in five minutes")
    assert choose_transcript(unclear, swift, hindi) == hindi
    assert choose_transcript(unclear, swift, "") == ""
    assert choose_transcript(unclear, "Spotify chalu karo", hindi) == ""
    assert choose_transcript(unclear, swift, hindi.replace("दस", "बीस")) == ""
    assert choose_transcript("yaad mat dilana", swift, hindi) == ""
    assert choose_transcript("", swift, "नहीं करना") == ""
    assert choose_transcript("", "", "हाँ कर दो") == ""


def test_recipient_and_amount_disagreement_prevent_actions():
    from nandi.voice.mixed_speech import choose_transcript
    roman = "kal subah Ravi ko 500 ka message bhejna yaad dilana"
    hindi = "कल सुबह रवि को ५०० का मैसेज भेजना याद दिलाना"
    assert choose_transcript("", roman, hindi) == roman
    assert choose_transcript("", roman, hindi.replace("रवि", "रानी")) == ""
    assert choose_transcript("", roman, hindi.replace("५००", "५०")) == ""
    assert choose_transcript("", roman, hindi.replace("रवि को ", "")) == ""
    assert choose_transcript("", roman, hindi.replace("रवि ", "")) == ""
    assert choose_transcript("", roman, hindi.replace("सुबह", "शाम")) == ""
    assert choose_transcript(roman, roman.replace("Ravi", "Rani"), "") == ""
    assert choose_transcript(roman, roman.replace("subah", "shaam"), "") == ""
    assert choose_transcript("", roman.replace("500", "pachaas"), hindi.replace("५००", "पंद्रह")) == ""


@pytest.mark.parametrize("text", [
    "Leo", "Leo ko call karna yaad dilana", "Leo suno Spotify chalu karo",
    "suno mat", "Leo suno Nandi", "kal uth jao", "please call Leo",
])
def test_attention_never_swallows_a_task_or_activates_on_a_name(text):
    assert hinglish.attention_phrase(text) is None


def test_water_task_and_addressee_are_distinct():
    request = hinglish.reminder("पानी पिलाने के लिए याद दिला देना भाई")
    assert request == hinglish.Reminder("पानी पिलाने")
    assert hinglish.reminder("har do ghante paani peene ki yaad dilate rehna bhai") == (
        hinglish.Reminder("paani peene", "every 2 hours"))
    assert hinglish.reminder("Bhai ko call karna yaad dila dena yaar").task == "Bhai ko call karna"
    assert hinglish.reminder("paani peene ki yaad dilate rehna bhai").question
    assert not hinglish.command("paani pilane ke liye yaad mat dilana bhai")


def test_water_conflict_only_clarifies_an_agreed_topic(tmp_path):
    from nandi.voice.hindi_recovery import Clarification
    mixed = MixedSpeech(tmp_path, verifier=tmp_path, ctc=tmp_path)
    mixed._swift = True
    mixed._decode_swift = Mock(return_value="Paani pilaane ki nahin yaad dila dena bhai.")
    mixed._hindi = Mock()
    mixed._hindi.transcribe.return_value = "पानी फिलाने के लिए याद दिला देना भाई"
    mixed._ctc = Mock()
    mixed._ctc.transcribe.side_effect = ["पानी पिलाने के लिए याद दिला देना भाई",
                                         "पानी पीने की याद दिलाना", ValueError("bad model")]
    for expected in ("Paani pilane ka", "Paani ka", "Paani ka", "Paani ka"):
        result = mixed.transcribe(b"\x10\x01" * 32000)
        assert isinstance(result, Clarification) and result.message.startswith(expected)
    assert mixed.ctc is None and mixed.available


def test_uncertain_family_call_is_only_a_proposal(orch):
    from nandi.voice.hindi_recovery import family_call

    proposal = family_call("कॉल करना है या", "मम्मी को कॉल करना है या",
                           "मेरे कोो कैल करना है याद दिला देना")
    assert proposal == "Mummy ko call karna hai yaad dila dena"
    store = next(t.store for t in orch.registry.tools if t.name == "reminders")
    for answer in ("nahi", "haan"):
        prompt = voice(orch, proposal)
        assert "Should I" in prompt and "Mummy ko call karna hai" in prompt
        assert not store.open_reminders()
        voice(orch, answer)
        if answer == "nahi":
            assert not store.open_reminders()
    row, = store.open_reminders()
    assert row["text"] == "Mummy ko call karna hai" and row["due_ts"] is None


@pytest.mark.parametrize("independent", [
    "रवि को कॉल करना है याद दिला देना", "पापा को कॉल करना है याद दिलाना",
    "मेरे को कॉल करना है याद दिला देना", "मम्मी को कॉल करना है",
    "मम्मी को कॉल नहीं करना है याद दिलाना", "कल मम्मी को कॉल करना है याद दिलाना",
    "मम्मी को कॉल करना है याद दिलाना 5 बजे", "मम्मी को मैसेज करना है याद दिलाना", "",
])
def test_family_recovery_refuses_conflicting_or_incomplete_speech(independent):
    from nandi.voice.hindi_recovery import family_call
    assert not family_call("कॉल करना है या", "मम्मी को कॉल करना है या", independent)


def test_focused_retry_needs_independent_support(tmp_path):
    from nandi.voice.hindi_recovery import family_call
    complete = "पापा को फोन करना है याद दिलाना"
    assert family_call("फोन करना है या", "पापा को फोन करना है या", complete).startswith("पापा ko phone")
    assert not family_call("रवि को फोन करना है या", "पापा को फोन करना है या", complete)
    assert not family_call("फोन करना है", "पापा को फोन करना है या", complete)
    mixed = MixedSpeech(tmp_path, verifier=tmp_path)
    mixed._swift = True
    mixed._decode_swift = Mock(side_effect=["", "Nandi suno", "", "Leo suno"])
    mixed._hindi = Mock()
    mixed._hindi.transcribe.side_effect = ["", "लियो सुनो", "", "लियो सुनो"]
    audio = b"\x10\x01" * 32000
    assert not mixed.transcribe(audio)
    assert mixed.transcribe(audio) == "Leo suno"
    assert not mixed.transcribe(audio, "yaad mat dilana")
    assert not mixed.transcribe(bytes(len(audio)))
    assert mixed._hindi.transcribe.call_count == 4


def test_ctc_collapses_runs_but_keeps_repeats_separated_by_blank():
    np = pytest.importorskip("numpy")
    from nandi.voice.hindi_recovery import HindiCTC
    check = HindiCTC.__new__(HindiCTC)
    check.pieces = ["▁म", "ी"]
    check.session = Mock()
    check.session.run.return_value = [np.eye(3)[[2, 0, 0, 1, 1, 2, 1, 2]]]
    assert check.transcribe(b"\0\0" * 16000) == "मीी"
    check.session.run.return_value = [np.eye(4)]
    with pytest.raises(ValueError):
        check.transcribe(b"\0\0" * 16000)


def test_running_apps_request_preserves_command_scope_and_confirmation(orch):
    tool = next(t for t in orch.registry.tools if t.name == "command_runner")
    tool.run = Mock(side_effect=AssertionError("executed command"))
    assert orch.preview("which applications are currently running?").route == "fast"
    assert "tasklist" in voice(orch, "Abhi kaun se apps chal rahe hain?")
    assert orch.awaiting_answer("voice")
    assert "cancelled" in voice(orch, "nahi")
    assert tool.match("list running apps and close Chrome") is None
    assert tool.match("don't list running programs") is None
    from nandi.tools.permissions import Permissions
    tool.permissions = Permissions({"commands": {"allow": []}}, orch.config.root)
    assert tool.match("list running apps") is None
    tool.run.assert_not_called()
