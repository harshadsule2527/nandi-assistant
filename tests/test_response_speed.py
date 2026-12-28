"""Exercise latency paths with isolated memory and a controlled local model stand-in."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, Mock

import pytest

from nandi.evals.phase1 import sandbox
from nandi.models.factory import build_live_backend
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import TurnInterrupted, VoiceTurn


@pytest.fixture
def orch():
    with sandbox("http://127.0.0.1:1") as o:
        o.backend = Mock(model="qwen2.5:7b-instruct", supports_tools=False)
        o.backend.name = "local"
        o.memory.add("s", "user", "How should I study?")
        o.memory.add("s", "assistant", "1. Skim the text.\n2. Teach it to someone.")
        yield o


def test_one_load_allows_local_commands_and_cancellable_inference(orch):
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()

    def generate(messages, **opts):
        if opts.get("num_predict") == 1:
            entered.set()
            assert release.wait(5)
            yield "hi"
        else:
            yield "Practice explaining a concept."

    orch.backend.generate.side_effect = generate
    orch.start_warmup("Speak briefly.")
    with ThreadPoolExecutor(3) as pool:
        try:
            assert entered.wait(2)
            orch.rewarm()
            assert pool.submit(orch.handle, "What time is it?", "clock").result(2)
            assert "Teach" in pool.submit(orch.handle, "Repeat that", "s").result(2)
            assert orch.backend.generate.call_count == 1
            answer = pool.submit(orch.handle, "Explain the second one.", "s")

            def cancelled():
                if waiting.is_set():
                    return True
                waiting.set()
                return False

            with pytest.raises(TurnInterrupted):
                list(orch.handle_stream("Why?", "s", cancelled=cancelled))
            assert not answer.done() and orch.backend.generate.call_count == 1
        finally:
            release.set()
        assert answer.result(2) == "Practice explaining a concept."
        assert orch.backend.generate.call_count == 2


def test_failed_warmup_does_not_block_chat(orch):
    orch.backend.generate.side_effect = [OSError("cold start failed"), iter(["Here goes."])]
    orch.start_warmup()
    assert orch._warm_done.wait(2)
    assert orch.handle("Why?", "s") == "Here goes."


def test_background_server_launch_and_voice_notice(orch, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    primary = orch.backend
    primary.host = "http://127.0.0.1:1"
    primary.available.return_value = False
    primary.generate.side_effect = [iter(["hi"]), iter(["A short explanation."])]

    def launch(config, backend, stop):
        assert backend is primary
        entered.set()
        return release.wait(5)

    monkeypatch.setattr("nandi.models.factory._make",
                        lambda name, config: primary if name == "ollama" else MockBackend())
    monkeypatch.setattr("nandi.models.factory.start_local_ollama", launch)
    monkeypatch.setattr("nandi.orchestrator.orchestrator._WARMUP_NOTICE_SECS", 0)
    orch.config.data["models"]["ollama"]["start_if_down"] = True
    orch.backend = build_live_backend(orch.config)
    try:
        assert entered.wait(2) and not orch.backend.wait_for_startup(0)
        orch.start_warmup()
        assert orch.handle("What time is it?", "clock")
        stream = VoiceTurn().stream(lambda: orch.handle_stream("Why?", "s"))
        assert "loading" in next(stream)
        primary.generate.assert_not_called()
    finally:
        release.set()
    assert "".join(stream) == "A short explanation."
    assert primary.generate.call_count == 2
    assert orch.memory.recent("s", 1)[-1].content == "A short explanation."


def test_shutdown_stops_server_poll_and_skips_generation(orch, monkeypatch):
    entered = threading.Event()
    primary = orch.backend
    primary.host = "http://127.0.0.1:1"
    primary.available.return_value = False

    def launch(config, backend, stop):
        entered.set()
        stop.wait(5)
        return False

    monkeypatch.setattr("nandi.models.factory._make",
                        lambda name, config: primary if name == "ollama" else MockBackend())
    monkeypatch.setattr("nandi.models.factory.start_local_ollama", launch)
    orch.config.data["models"]["ollama"]["start_if_down"] = True
    orch.backend = build_live_backend(orch.config)
    orch.start_warmup()
    assert entered.wait(2)
    orch.close()
    assert orch._warm_done.wait(1)
    primary.generate.assert_not_called()


def test_stream_before_next_token_and_cancel_without_saving_tail(orch):
    stopped = threading.Event()

    def generate(*args, **opts):
        yield "It makes"
        yield " gaps obvious. More"
        pytest.fail("Requested another token after cancellation")

    orch.backend.generate.side_effect = generate
    stream = orch.handle_stream("Why?", "s", cancelled=stopped.is_set)
    assert next(stream) == "It makes gaps obvious. "
    stopped.set()
    with pytest.raises(TurnInterrupted):
        next(stream)
    assert orch.memory.recent("s", 1)[-1].content == "It makes gaps obvious."


@pytest.mark.parametrize("tail", [
    ["I've opened the app."],
    ["<tool_", "call>bad</tool_call>"],
    ['{ "name": "bad" }'],
    ["{\n", '"name": "bad"\n}'],
    ["Opening Chrome. ", "What next?"],
])
def test_suppress_unsafe_tail_without_repeating_answer(orch, tail):
    orch.backend.generate.return_value = iter(["Try this. ", *tail])
    assert orch.handle("Explain the second one.", "s") == "Try this."
    assert orch.memory.recent("s", 1)[-1].content == "Try this."


def test_listening_checks_entire_reply_before_speaking(orch):
    orch.backend.generate.return_value = iter(["That sounds really hard. ", "Try harder."])
    reply = orch.handle("I need to vent. My presentation went badly.", "s")
    assert "really hard" not in reply and "Try harder" not in reply


def test_warm_voice_route_leaves_text_and_user_choices_alone(orch):
    options = orch.config.data["models"]["ollama"]
    options["hinglish_chat"] = True
    primary, alternate = orch.backend.model, "qwen3:4b-instruct"
    orch.backend.loaded_models.return_value = {primary}
    orch.backend.has_model.return_value = True
    orch.backend.generate.side_effect = lambda *a, **opts: iter([opts.get("model", "resident")])

    def turn():
        return orch.handle_stream("Mujhe internet samjhao", "s")

    assert "".join(VoiceTurn().stream(turn)) == "resident"
    orch.backend.has_model.assert_not_called()
    assert "".join(turn()) == alternate
    orch.backend.loaded_models.return_value = {primary, alternate}
    assert "".join(VoiceTurn().stream(turn)) == alternate
    orch.backend.loaded_models.return_value = {primary}
    options["prefer_resident_voice"] = False
    assert "".join(VoiceTurn().stream(turn)) == alternate
    orch.backend.model = "custom"
    assert "".join(VoiceTurn().stream(turn)) == "resident"


def test_playback_timing_records_only_durations_once(orch, monkeypatch):
    pytest.importorskip("pipecat")
    from pipecat.frames.frames import BotSpeakingFrame, BotStartedSpeakingFrame, LLMContextFrame
    from pipecat.processors.frame_processor import FrameDirection

    from nandi import voice_pipecat

    spy = Mock()
    monkeypatch.setattr(voice_pipecat.log, "info", spy)
    orch.backend.generate.return_value = iter(["Short answer. ", "More detail."])
    context = Mock()
    context.get_messages.return_value = [{"role": "user", "content": "Tell me more."}]
    proc = voice_pipecat._build_nandi_llm_processor(orch, "s")
    proc.push_frame = AsyncMock()

    async def simulate():
        await proc.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
        await proc.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
        await proc.process_frame(BotSpeakingFrame(), FrameDirection.UPSTREAM)

    asyncio.run(simulate())
    timings = [c for c in spy.call_args_list if c.args[0].startswith("voice latency")]
    assert len(timings) == 1 and not timings[0].kwargs
    _, first, speech = timings[0].args
    assert 0 <= first <= speech
