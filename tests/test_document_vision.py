"""One-shot questions about synthetic files only. Never capture a real screen."""

import base64
from contextlib import closing
import io
import json
import sys
from unittest.mock import Mock

import pytest

from nandi import app, privacy
from nandi.config import load_config
from nandi.models import ollama_backend
from nandi.orchestrator.orchestrator import TurnInterrupted, VoiceTurn
from nandi.tools import document_vision
from nandi.tools.document_ocr import render_page

Image = pytest.importorskip("PIL.Image")
PngImagePlugin = pytest.importorskip("PIL.PngImagePlugin")

QUESTION = "Analyze chart Budget.png which bar is taller?"
RESULT = json.dumps({"answer": "The right bar is taller.", "evidence": "It reaches 55."})


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    cfg = load_config()
    cfg.data["models"]["default"] = "mock"
    cfg.data["models"]["ollama"]["host"] = "http://127.0.0.1:11434"  # no localhost discovery probes
    cfg.data["memory"]["ltm"]["enabled"] = False
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]\n")
    folder = tmp_path / "data/documents"
    folder.mkdir(parents=True, exist_ok=True)
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Comment", "not for inference")
    picture = Image.new("RGBA", (500, 120), (30, 10, 50, 0))
    picture.putpixel((0, 0), (200, 100, 0, 255))
    picture.save(folder / "Budget.png", pnginfo=metadata)
    with closing(app.build_orchestrator(cfg)) as o:
        monkeypatch.setattr(privacy, "active", lambda: True)
        doc = next(t for t in o.registry.tools if t.name == "documents")
        vision = next(t for t in o.registry.tools if t.name == "screen_read")
        assert doc.vision is vision
        vision.rewarm_hook = None
        vision.capture = Mock(side_effect=AssertionError("unexpected live screen capture"))
        vision.backend.has_model = Mock(return_value=True)
        vision.backend.loaded_models = Mock(return_value={vision.settings.model})
        vision.backend.chat = Mock(return_value=[RESULT])
        vision.backend.unload = Mock(return_value=False)
        o.backend.generate = Mock(side_effect=AssertionError("unexpected fallback"))
        yield o, vision, folder
        vision.capture.assert_not_called()
        o.backend.generate.assert_not_called()


def test_explicit_consent_each_time_even_without_indexing(scene, monkeypatch):
    o, v, folder = scene
    spy = Mock(wraps=document_vision.read_file)
    monkeypatch.setattr(document_vision, "read_file", spy)
    for reply in ("no", "yes and delete it", "sure"):
        preview = o.handle(QUESTION, "s")
        assert "Budget.png" in preview and "which bar" in preview and "Say yes" in preview
        assert "cancelled" in o.handle(reply, "s")
    o.confirm_timeout = 0
    o.handle(QUESTION, "s")
    assert "timed out" in o.handle("yes", "s")
    o.confirm_timeout = 60
    o.handle(QUESTION, "s")
    with pytest.raises(TurnInterrupted):
        list(o.handle_stream("yes", "s", cancelled=lambda: True))
    spy.assert_not_called()
    v.backend.has_model.assert_not_called()
    v.backend.chat.assert_not_called()
    for _ in range(2):
        assert "Say yes" in o.handle(QUESTION, "s")
        assert "Budget.png" in o.handle("yes", "s")
        assert not o.awaiting_answer("s")
    assert not o.memory.document_access("s")[1]
    assert not o.memory.recent("s", 50)
    assert all(row["args"] == "{}" and not row["message"] for row in o.audit.recent())
    assert v.backend.chat.call_count == 2
    assert list(folder.iterdir()) == [folder / "Budget.png"]


def test_voice_uses_only_clean_pixels_and_one_question(scene, capsys):
    from nandi.voice.loop import VoiceLoop

    o, v, folder = scene
    o.memory.add_exchange("s", "unrelated private fact", "unrelated reply")
    v.settings.max_side = 250
    listener, tts = Mock(), Mock()
    listener.listen.side_effect = ["please explain screenshot Budget dot png what is shown?", "haan"]
    loop = VoiceLoop(Mock(), listener, tts, o, "s")
    for _ in range(2):
        assert loop.run_once()
    assert "right bar" in str(tts.speak.call_args_list)
    console = capsys.readouterr().out
    assert "Budget" not in console and "right bar" not in console
    messages = v.backend.chat.call_args.args[0]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "unrelated" not in str(messages) and "Budget" not in str(messages)
    assert messages[1]["content"] == "what is shown"
    assert len(messages[1]["images"]) == 1
    data = base64.b64decode(messages[1]["images"][0])
    assert b"not for inference" not in data
    with Image.open(io.BytesIO(data)) as clean:
        assert clean.size == (250, 60) and clean.mode == "RGB"
        assert clean.getpixel((200, 50)) == (255, 255, 255)
    assert len(o.memory.recent("s", 20)) == 2


@pytest.mark.parametrize("command", [
    "Analyze image ../Budget.png", "Inspect screenshot C:\\Budget.png", "Explain diagram chart.gif",
    "Analyze image Budget.png page 2", "Explain document multiple.pdf",
    "Analyze PDF multiple.pdf page 101", "Explain screenshot Budget.png my PIN is 4821",
])
def test_invalid_selector_never_prompts(scene, command):
    o, v, _ = scene
    assert o.handle(command, "s")
    assert not o.awaiting_answer("s")
    v.backend.has_model.assert_not_called()
    v.backend.chat.assert_not_called()


def test_disabled_guard_cloud_and_changed_endpoint(scene, monkeypatch):
    o, v, _ = scene
    monkeypatch.setattr(privacy, "active", lambda: False)
    assert "local-only" in o.handle(QUESTION, "s")
    monkeypatch.setattr(privacy, "active", lambda: True)
    v.settings.enabled = False
    assert "local-only" in o.handle(QUESTION, "s")
    v.settings.enabled = True
    assert "Say yes" in o.handle(QUESTION, "s")
    v.settings.model = v.backend.model = "different-local-model"
    assert "changed" in o.handle("yes", "s")
    v.settings.model = v.backend.model = "external:cloud"
    assert "local-only" in o.handle(QUESTION, "s")
    v.backend.chat.assert_not_called()


def test_unverified_alias_never_receives_request_body(scene, monkeypatch):
    o, v, _ = scene
    v.backend.chat = ollama_backend.OllamaBackend.chat.__get__(v.backend)
    v.backend._urlopen = Mock(side_effect=AssertionError("no image upload"))
    monkeypatch.setattr(ollama_backend, "require_local_model", Mock(side_effect=RuntimeError("remote alias")))
    o.handle(QUESTION, "s")
    assert "couldn't" in o.handle("yes", "s")
    v.backend._urlopen.assert_not_called()
    ollama_backend.require_local_model.assert_called_once()


def test_file_replaced_before_and_during_analysis(scene):
    o, v, folder = scene
    path = folder / "Budget.png"
    o.handle(QUESTION, "s")
    Image.new("RGB", (50, 100), "red").save(path)
    assert "changed" in o.handle("yes", "s")
    v.backend.chat.assert_not_called()

    def replace(*args, **kwargs):
        path.write_bytes(b"replaced")
        yield RESULT

    v.backend.chat.side_effect = replace
    o.handle(QUESTION, "s")
    reply = o.handle("yes", "s")
    assert "changed" in reply and "right bar" not in reply
    assert not v.busy


def test_busy_and_missing_vision_do_not_trigger_capture_or_fallback(scene):
    o, v, _ = scene
    o.handle(QUESTION, "s")
    with v._looking:
        assert "busy" in o.handle("yes", "s")
    v.backend.has_model.return_value = False
    o.handle(QUESTION, "s")
    assert "unavailable" in o.handle("yes", "s")
    v.backend.chat.assert_not_called()


def test_interrupt_after_voice_notice_skips_file_and_model(scene, monkeypatch):
    o, v, folder = scene
    reader = Mock(wraps=document_vision.read_file)
    monkeypatch.setattr(document_vision, "read_file", reader)
    o.handle(QUESTION, "s")
    stop = False
    voice = VoiceTurn()
    stream = voice.stream(lambda: o.handle_stream("yes", "s", cancelled=lambda: stop))
    assert "saved image" in next(stream) and voice.private_reply
    stop = True
    with pytest.raises(TurnInterrupted):
        next(stream)
    reader.assert_not_called()
    v.backend.chat.assert_not_called()


def test_cancel_or_server_change_while_unloading_discards_image(scene):
    o, v, folder = scene
    v.backend.loaded_models.return_value = set()
    v.resident_model = "daily"
    stop = False

    def interrupt(*args, **kwargs):
        nonlocal stop
        stop = True

    v.backend.unload.side_effect = interrupt
    o.handle(QUESTION, "s")
    with pytest.raises(TurnInterrupted):
        list(o.handle_stream("yes", "s", cancelled=lambda: stop))
    v.backend.chat.assert_not_called()
    assert not v.busy
    stop = False
    v.backend.unload.side_effect = lambda *a, **kw: setattr(v.backend._endpoint, "_resolved", "https://remote.invalid")
    o.handle(QUESTION, "s")
    assert "changed" in o.handle("yes", "s")
    v.backend.chat.assert_not_called()


def test_indexed_file_still_requires_one_use_consent_and_can_be_revoked(scene, monkeypatch):
    from nandi.tools import document_ocr

    o, v, folder = scene
    monkeypatch.setattr(document_ocr, "recognize", lambda data: {0: ["Right bar"]})
    o.handle("index document Budget.png", "s")
    assert "Indexed" in o.handle("yes", "s")
    assert "Say yes" in o.handle(QUESTION, "s")
    v.backend.chat.assert_not_called()

    def revoke(*args, **kwargs):
        revision, _ = o.memory.document_access("s")
        assert o.memory.save_document_access("s", revision, {})
        yield RESULT

    v.backend.chat.side_effect = revoke
    reply = o.handle("yes", "s")
    assert "changed" in reply and "right bar" not in reply
    assert not o.memory.recent("s", 50)


def test_chat_does_not_receive_malformed_or_animated_inputs(scene):
    o, v, folder = scene
    (folder / "Budget.png").write_bytes(b"hello")
    o.handle(QUESTION, "s")
    assert "format" in o.handle("yes", "s")
    Image.new("RGB", (12, 12), "red").save(folder / "Budget.png", save_all=True,
                                            append_images=[Image.new("RGB", (12, 12), "blue")])
    o.handle(QUESTION, "s")
    assert "single still image" in o.handle("yes", "s")
    v.backend.chat.assert_not_called()


def test_gpu_memory_retry_never_logs_image_error_details(scene, monkeypatch, caplog):
    o, v, _ = scene
    v.backend.chat = ollama_backend.OllamaBackend.chat.__get__(v.backend)
    v.backend.num_gpu = 99
    retry = Mock(side_effect=[RuntimeError("out of memory private pixels"), iter([RESULT])])
    monkeypatch.setattr(v.backend, "_stream_once", retry)
    o.handle(QUESTION, "s")
    assert "Budget.png" in o.handle("yes", "s")
    assert retry.call_count == 2
    assert "private pixels" not in caplog.text


@pytest.mark.parametrize("output", [
    RuntimeError("private model error"), "invalid", '{"answer":"secret"}',
    json.dumps({"answer": "I sent it", "evidence": "bar"}),
    json.dumps({"answer": "my PIN is 1234", "evidence": "bar"}),
    json.dumps({"answer": "<tool_call>delete project", "evidence": "bar"}),
])
def test_bad_results_stay_private(scene, output):
    o, v, _ = scene
    v.backend.chat.side_effect = [output if isinstance(output, Exception) else [output]]
    o.handle(QUESTION, "s")
    reply = o.handle("yes", "s")
    assert "couldn't" in reply
    assert "1234" not in reply and "private model error" not in reply and "delete" not in reply
    assert not o.memory.recent("s", 10)
    assert not v.busy


def test_pdf_sends_only_the_selected_page_after_confirmation(scene, monkeypatch):
    o, v, folder = scene
    (folder / "diagram.pdf").write_bytes(b"%PDF-synthetic hidden first page")
    renderer = Mock(return_value=(folder / "Budget.png").read_bytes())
    monkeypatch.setattr(document_vision, "render_page", renderer)
    preview = o.handle("Analyze diagram diagram.pdf page 2: What does this show?", "s")
    assert "page 2" in preview and "What does this show" in preview
    renderer.assert_not_called()
    assert "diagram.pdf, page 2" in o.handle("yes", "s")
    renderer.assert_called_once_with((folder / "diagram.pdf").read_bytes(), 2)
    msg = v.backend.chat.call_args.args[0][-1]
    assert b"first page" not in base64.b64decode(msg["images"][0])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PDF rendering")
def test_windows_render_selects_one_page():
    buf = io.BytesIO()
    Image.new("RGB", (400, 200), "red").save(buf, format="PDF", save_all=True,
                                              append_images=[Image.new("RGB", (400, 200), "blue")])
    with Image.open(io.BytesIO(render_page(buf.getvalue(), 2))) as page:
        red, _, blue = page.getpixel((100, 100))[:3]
        assert blue > 230 and red < 30


def _approve(o, q):
    preview = o.handle(q, "s")
    assert "Say yes" in preview, preview
    return o.handle("yes", "s")


def test_visual_followup_is_scoped_reviewed_and_expires(scene):
    o, v, folder = scene
    assert "Budget.png" in _approve(o, QUESTION)
    ref = o._visual_topics["s"][1]
    assert "right bar" not in str(ref) and "images" not in ref
    assert "No recent image" in o.handle("On the same chart what about May?", "guest")
    preview = o.handle("What about the left bar?", "s")
    assert "Budget.png" in preview and "which bar" in preview and "left bar" in preview
    assert v.backend.chat.call_count == 1
    assert "Budget.png" in o.handle("haan", "s")
    body = json.loads(v.backend.chat.call_args.args[0][1]["content"])
    assert body["previous_question"] == "which bar is taller"
    assert "left bar" in body["question"]
    o._visual_topics["s"][1]["until"] = 0
    assert "No recent image" in o.handle("On the same chart what about June?", "s")
    assert not o.awaiting_answer("s") and not o.memory.recent("s", 20)


def test_followup_dropped_after_cancel_clear_change_or_intervening_turn(scene):
    o, v, folder = scene
    _approve(o, QUESTION)
    assert "Say yes" in o.handle("same image, what is red?", "s")
    assert "cancelled" in o.handle("no", "s")
    assert "No recent image" in o.handle("Same image, what is blue?", "s")
    _approve(o, QUESTION)
    assert "cleared" in o.handle("Forget the last image", "s")
    assert "No recent image" in o.handle("same image why", "s")
    _approve(o, QUESTION)
    o.handle("list my documents", "s")
    assert "No recent image" in o.handle("same image why", "s")
    _approve(o, QUESTION)
    Image.new("RGB", (100, 100)).save(folder / "Budget.png")
    assert "changed" in o.handle("same image why", "s")
    assert not o.awaiting_answer("s")


def test_context_is_previewed_minimal_and_never_inherited(scene):
    o, v, folder = scene
    _approve(o, "create plan Shipping with steps count boxes then confidential packing")
    _approve(o, "add personal goal ship before noon")
    _approve(o, "save personal preference private weekends")
    prompt = o.handle(QUESTION[:-1] + " using my current project and personal memory 1", "s")
    assert "Shipping" in prompt and "count boxes" in prompt and "ship before noon" in prompt
    assert "confidential packing" not in prompt and "private weekends" not in prompt
    v.backend.chat.assert_not_called()
    assert "Budget.png" in o.handle("yes", "s")
    payload = v.backend.chat.call_args.args[0][1]["content"]
    assert "ship before noon" in payload and "count boxes" in payload
    assert "confidential packing" not in payload and "private weekends" not in payload
    assert "ship before noon" not in str(o._visual_topics)
    assert "Budget.png" in _approve(o, "please on the same image, what is next?")
    assert v.backend.chat.call_args.args[0][1]["content"] == "what is next"
    assert "No" not in o.handle("show my personal memory", "s")
    assert not o.memory.recent("s", 20)


def test_context_changes_before_and_during_inference(scene):
    o, v, _ = scene
    _approve(o, "add personal goal write a book")
    q = "Analyze chart Budget.png using personal memory one, what should I do?"
    assert "write a book" in o.handle(q, "s")
    revision, entries = o.memory.personal_state("s")
    entries["1"]["text"] = "design a book"
    assert o.memory.save_personal("s", revision, entries)
    assert "changed" in o.handle("yes", "s")
    v.backend.chat.assert_not_called()

    def revoke(*args, **kwargs):
        assert o.memory.save_personal("s", revision + 1, {})
        yield RESULT

    v.backend.chat.side_effect = revoke
    reply = _approve(o, q)
    assert "changed" in reply and "right bar" not in reply
    assert not o._visual_topics


def test_visual_comparison_order_and_fresh_consent(scene):
    o, v, folder = scene
    Image.new("RGB", (50, 60), "red").save(folder / "After.png")
    q = "Compare charts Budget.png and After.png which is larger?"
    assert "A (Budget.png)" in o.handle(q, "s")
    v.backend.chat.assert_not_called()
    assert "B (After.png)" in o.handle("yes", "s")
    payload = v.backend.chat.call_args.args[0][1]
    assert len(payload["images"]) == 1
    with Image.open(io.BytesIO(base64.b64decode(payload["images"][0]))) as image:
        assert image.getpixel((3 * image.width // 4, 60)) == (255, 0, 0)
    assert "After.png" in o.handle("what about the second?", "s")
    (folder / "After.png").write_bytes(b"changed")
    assert "changed" in o.handle("yes", "s")
    v.backend.chat.assert_called_once()
    assert not o.memory.document_access("s")[1]


@pytest.mark.parametrize("q", ["Compare charts Budget.png and Budget.png",
                               "Compare images Budget.png and ../bad.png",
                               "Analyze image Budget.png using personal memory 999",
                               "Analyze image Budget.png using my current project",
                               "Analyze chart Budget.png using personal memories all"])
def test_bad_comparisons_and_scopes_do_not_prompt(scene, q):
    o, v, _ = scene
    assert o.handle(q, "s")
    assert not o.awaiting_answer("s")
    v.backend.chat.assert_not_called()



def test_numeric_goal_does_not_repeat_contradictory_polarity(scene):
    o, v, _ = scene
    _approve(o, "add personal goal reach 50 deliveries")
    v.backend.chat.return_value = [json.dumps({"answer": "No, 60 exceeds the goal.",
                                               "evidence": "East has 60 deliveries."})]
    result = _approve(o, "Analyze image Budget.png did we reach the goal using personal memory 1")
    assert "No," not in result and "50 deliveries" in result and "60 deliveries" in result


@pytest.mark.parametrize("rule,value,met", [
    ("reach", "60", True), ("reach", "50", True), ("at least", "49", False),
    ("at most", "60", False), ("no more than", "50", True), ("exactly", "60", False),
])
def test_named_count_is_measured_blind_and_compared_locally(scene, rule, value, met):
    o, v, _ = scene
    _approve(o, f"add personal goal {rule} 50 deliveries in East")
    v.backend.chat.return_value = [json.dumps({"label": "East", "unit": "deliveries", "value": value})]
    q = "Analyze chart Budget.png did we reach the goal using personal memory 1"
    assert "50 deliveries" in o.handle(q, "s")
    v.backend.chat.assert_not_called()
    result = o.handle("yes", "s")
    prompt = v.backend.chat.call_args.args[0][1]["content"]
    assert json.loads(prompt) == {"label": "East", "unit": "deliveries"}
    assert ("Goal met" if met else "Goal missed") in result
    assert f"{value} deliveries" in result and "Budget.png" in result
    assert "50 deliveries" not in str(o._visual_topics)
    assert not o.memory.recent("s", 20)


@pytest.mark.parametrize("change", [
    {"label": "West"}, {"unit": "boxes"}, {"value": "-6"}, {"value": "60%"},
    {"value": "60 to 90"}, {"value": 60}, {"answer": "No, 60 is above 50."}, {"value": ""},
])
def test_bad_count_never_gets_a_verdict(change):
    data = {"label": "East", "unit": "deliveries", "value": "60", **change}
    assert document_vision._check_count(data, ("reach", 50, "deliveries", "East")) is None


def test_ambiguous_count_has_no_automatic_decision():
    args = {"question": "did we meet the goal", "context": ["1. goal, reach 50 deliveries in East"]}
    assert document_vision._count_goal(args)
    assert not document_vision._count_goal(dict(args, second={}))
    assert not document_vision._count_goal(dict(args, question="why did we meet the goal"))
    args["context"].append("Goal reach 30 deliveries in West")
    assert not document_vision._count_goal(args)


def test_saved_image_slot_released_on_text_generation_and_stale_timer_ignored(scene):
    o, v, _ = scene
    v.rewarm_hook = Mock()
    v.slot._timer_factory = Mock(side_effect=lambda delay, run: Mock(delay=delay, run=run))
    _approve(o, QUESTION)
    assert v.backend.chat.call_args.kwargs["keep_alive"] == "5m"
    first = v.slot._timer
    assert first.delay == 303
    _approve(o, "What about June?")
    second = v.slot._timer
    first.cancel.assert_called_once()
    first.run()
    assert v.slot._timer is second
    v.backend.unload.assert_not_called()
    list(o._wait_for_model(lambda: False, "s"))
    second.cancel.assert_called_once()
    second.run()
    v.rewarm_hook.assert_not_called()
    list(o._wait_for_model(lambda: False, "s"))
    v.backend.unload.assert_called_once_with(v.settings.model, wait_secs=15)


def test_warmup_uses_only_blank_pixels_and_never_approves_a_file(scene, monkeypatch):
    o, v, _ = scene
    read = Mock(side_effect=AssertionError("warmup read a document"))
    monkeypatch.setattr(document_vision, "read_file", read)
    assert "blank test image" in o.handle("Warm up vision", "s")
    assert "cancelled" in o.handle("no", "s")
    v.backend.chat.assert_not_called()
    assert "Local vision is ready" in _approve(o, "Get ready for image questions")
    messages = v.backend.chat.call_args.args[0]
    with Image.open(io.BytesIO(base64.b64decode(messages[1]["images"][0]))) as image:
        assert image.getcolors() == [(image.width * image.height, (255, 255, 255))]
    assert not o._visual_topics and not o.memory.document_access("s")[1]
    assert not o.memory.recent("s", 20)
    assert "Say yes" in o.handle(QUESTION, "s")
    read.assert_not_called()
    v.backend.chat.assert_called_once()


def test_warmup_unavailable_or_reconfigured(scene):
    o, v, _ = scene
    assert "Say yes" in o.handle("prepare for image questions", "s")
    v.settings.enabled = False
    assert "local" in o.handle("yes", "s")
    v.backend.chat.assert_not_called()
    v.settings.enabled = True
    v.backend.loaded_models.return_value = set()
    assert "did not stay loaded" in _approve(o, "warm up vision")
    assert not o._visual_topics
