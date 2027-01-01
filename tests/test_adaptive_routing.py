"""Synthetic local turns only, including busy GPUs and unavailable model servers."""

from contextlib import closing
from unittest.mock import Mock

import pytest

from nandi import app, privacy
from nandi.config import load_config
from nandi.models.ollama_backend import OllamaBackend
from nandi.orchestrator import routing
from nandi.orchestrator.orchestrator import TurnInterrupted, VoiceTurn


PRIMARY = "qwen2.5:7b-instruct"
SMALL = "qwen3:4b-instruct"


@pytest.fixture
def assistant(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["models"]["ollama"]["host"] = "http://127.0.0.1:1"
    config.data["memory"]["ltm"]["enabled"] = False
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]\n")
    with closing(app.build_orchestrator(config)) as o:
        monkeypatch.setattr(privacy, "active", lambda: True)
        b = o.backend = OllamaBackend("http://127.0.0.1:1", PRIMARY, num_ctx=8192)
        b._get_json = Mock(return_value={"models": [{"name": SMALL, "context_length": 8192}]})
        b.has_model = Mock(side_effect=AssertionError("unexpected model discovery"))
        b.generate = Mock(side_effect=lambda *a, **kw: iter(["Plants use light to make sugar."]))
        b.generate_with_tools = Mock(side_effect=AssertionError("unexpected agent"))
        yield o


@pytest.mark.parametrize("q,expected", [
    ("What’s 17 times 23?", "391"),
    ("what is 20 plus 22", "42"),
    ("could you please calculate 5 minus 7?", "-2"),
    ("0.1 + 0.2", "0.3"),
    ("Calculate 1 divided by 3", "About 0.33333333"),
    ("5 / 0", "Division by zero is undefined."),
    ("15.5 percent of 200", "31"),
    ("18% of 1,250", "225"),
    ("1,00,000 ka 15 percent kitna hai?", "15000"),
    ("25 plus 30 kitna hoga", "55"),
    ("how much is 20% off 800?", "640"),
    ("what percentage is 3 out of 4?", "75%"),
    ("convert 1.5 hours to minutes", "90 minutes"),
    ("convert 60 minutes to hours", "1 hour"),
    ("1 mile in meters", "1609.344 m"),
    ("convert 2.5 kg to grams", "2500 g"),
    ("12 inches in feet", "1 ft"),
    ("what is 3 × -2?", "-6"),
    ("-12.5 - -2.5", "-10"),
    ("what is 0.00000001 times 0.00000001", "The result is too small to show to eight decimal places."),
])
def test_exact_turns(q, expected):
    assert routing.decide(q) == routing.Route("calculation", expected)


@pytest.mark.parametrize("q", [
    "what's 15 percent of my budget?", "2 + 3 and set a timer", "save 200 + 20",
    "20/12", "2025-2026", "50 km to minutes", "import os", "1e1000000 * 1", "8,20 + 3",
    "10 ** 200", "1 + 2 * 3", "calculate 3 + 5\nopen notes", "3.4.5 + 2",
    "Explain this in one sentence", "Explain my project in simple terms", "Who wrote my report?",
    "tell me a joke and open Chrome", "I feel sad", "Thanks, set a reminder", "warm up vision",
    "Think hard about 1 + 3", "what is a current price", "1" * 200 + " + 1",
])
def test_ambiguous_personal_or_compound_requests_stay_on_normal_path(q):
    assert routing.decide(q) is None


def test_voice_and_text_work_during_warmup_and_leave_vision_alone(assistant):
    o = assistant
    o.gpu_busy = lambda: "Busy"
    o.vision.release_for_chat = Mock(side_effect=AssertionError("evicted vision"))
    o._warm_done.clear()
    try:
        assert o.preview("Calculate 3 plus 5").text == "8"
        assert not o.memory.recent("s", 4)
        assert o.handle("Calculate 3 plus 5", "s") == "8"
        voice = VoiceTurn().stream(lambda: o.handle_stream("convert 90 minutes to hours", "v"))
        assert "".join(voice).strip() == "1.5 hours"
        assert o.handle("repeat that", "s") == "8"
        assert o.handle("tell me a joke", "v") == "Busy"
        assert len(o.memory.recent("v", 4)) == 2
        with pytest.raises(TurnInterrupted):
            list(o.handle_stream("12 + 3", "new", cancelled=lambda: True))
        assert not o.memory.recent("new", 4)
    finally:
        o._warm_done.set()
    o.backend._get_json.assert_not_called()
    o.backend.generate.assert_not_called()


@pytest.mark.parametrize("loaded,expected", [
    ({PRIMARY}, PRIMARY), ({PRIMARY, SMALL}, PRIMARY), ({SMALL}, SMALL),
    (set(), PRIMARY), ({"qwen3-coder:30b"}, PRIMARY),
])
def test_warm_choice_avoids_tool_specs_recall_history_and_model_swap(assistant, loaded, expected):
    o = assistant
    o.backend._get_json.return_value = {"models": [{"name": name, "context_length": 8192} for name in loaded]}
    o.memory.add_exchange("s", "private prior prompt", "private prior reply")
    o._recall = Mock(side_effect=AssertionError("unexpected recall"))
    q = "Explain photosynthesis in one sentence"
    assert o.preview(q).route == "chat"
    o.backend._get_json.assert_not_called()
    assert "light" in o.handle(q, "s")
    o.backend._get_json.assert_called_once_with("/api/ps", timeout=0.25)
    call = o.backend.generate.call_args
    assert len(call.args[0]) == 2 and "private prior" not in str(call.args)
    assert call.kwargs.get("model", PRIMARY) == expected
    assert o.memory.recent("s", 2)[0].content == q
    o.backend.generate_with_tools.assert_not_called()


def test_custom_models_and_opt_out_do_not_probe_or_switch(assistant):
    o = assistant
    o.backend.model = "local-custom"
    assert o.handle("Tell me a joke", "s")
    assert "model" not in o.backend.generate.call_args.kwargs
    o.backend.model = PRIMARY
    o.config.data["routing"]["reuse_warm_small"] = False
    assert o.handle("define gravity", "s")
    assert "model" not in o.backend.generate.call_args.kwargs
    o.backend._get_json.assert_not_called()


def test_unknown_or_incompatible_context_and_slow_probe_keep_primary(assistant):
    o = assistant
    o.backend._get_json.side_effect = [
        {"models": [{"name": SMALL, "context_length": 4096}]},
        {"models": [{"name": SMALL}]}, TimeoutError(), {"models": None}]
    for _ in range(4):
        assert o.handle("define gravity", "s")
        assert "model" not in o.backend.generate.call_args.kwargs


def test_alternate_can_retry_once_only_before_output(assistant):
    o = assistant
    o.backend.generate.side_effect = [RuntimeError("unloaded"), iter(["Paris."])]
    assert o.handle("What's the capital of France?", "s") == "Paris."
    assert [c.kwargs.get("model", PRIMARY) for c in o.backend.generate.call_args_list] == [SMALL, PRIMARY]
    assert len(o.memory.recent("s", 4)) == 2

    def partial(*args, **kwargs):
        yield "I opened"
        raise OSError("stopped")

    o.backend.generate.side_effect = partial
    assert "couldn't" in o.handle("tell me a joke", "s")
    assert o.backend.generate.call_count == 3


def test_existing_privacy_and_deliberate_model_requests_take_precedence(assistant):
    o = assistant
    assert "Say yes" in o.handle("Add personal goal reach 50 deliveries", "s")
    assert "cancelled" in o.handle("no", "s")
    assert not o.memory.recent("s", 10)
    assert "local-only" in o.handle("open Chrome", "s")
    assert o.classify_intent("what time is it?") == "clock"
    assert o.handle("what time is it?", "s")
    o.backend.generate.assert_not_called()
    o.backend._get_json.assert_not_called()
    o.agent_enabled = False
    o.heavy = Mock()
    o.heavy.opts.return_value = {"model": "heavy-test"}
    o.handle("use the big model to explain photosynthesis in one sentence", "s")
    assert o.backend.generate.call_args.kwargs["model"] == "heavy-test"


def test_preferences_and_turn_cancellation(assistant):
    o = assistant
    o.config.data["personality"]["language"] = "hinglish"
    assert "Haan" in o.handle("Hello Nandi", "s")
    assert "Koi baat" in o.handle("Thank you", "s")
    assert o.handle("Are you there?", "s")
    o.backend.generate.assert_not_called()


def test_disable_routing_restores_the_existing_model_path(assistant):
    config = assistant.config
    config.data["routing"]["enabled"] = False
    with closing(app.build_orchestrator(config)) as o:
        o.agent_enabled = False
        o.backend = assistant.backend
        o.backend.generate.side_effect = lambda *a, **kw: iter(["Two plus two is four."])
        assert o.handle("2 + 2", "s") == "Two plus two is four."
        o.backend.generate.assert_called_once()
        o.backend._get_json.assert_not_called()
