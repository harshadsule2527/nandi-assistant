"""Pipecat-based voice pipeline (the Phase 1b rebuild).

Runs ONLY in the Python 3.12 virtualenv where pipecat + local audio are
installed (pyaudio has no 3.14 wheel):

    .venv\\Scripts\\python -m leo voice --engine pipecat

It keeps Leo's brain intact: a small FrameProcessor sits in the LLM slot and
streams ``orchestrator.handle_stream()`` (tools + memory + routing) into
Pipecat's TTS. Pipecat provides the hard parts — Silero VAD/turn-taking,
barge-in, streaming audio — following the official local voice-agent example.

Pipeline: mic -> Whisper STT -> user aggregator (VAD) -> Leo orchestrator
          -> Piper TTS -> speakers -> assistant aggregator

All heavy imports are deferred into functions so this module still imports on
Python 3.14 (without pipecat) without breaking the rest of Leo.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from . import app as leo_app
from .config import load_config
from .logging_setup import get_logger

log = get_logger("leo.voice_pipecat")

# Appended to the system prompt so replies are plain and spoken-friendly.
VOICE_STYLE = (
    "Your reply will be spoken aloud by text-to-speech. Answer in one or two "
    "short sentences by default; only go longer if the user explicitly asks for "
    "detail. Do not use markdown, asterisks, bullet points, numbered lists, "
    "headings, code blocks, or emoji. Be brief and conversational."
)


def _last_user_text(context) -> str:
    """Extract the latest user message text from a pipecat LLMContext."""
    try:
        for msg in reversed(context.get_messages()):
            role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", None)
            if role != "user":
                continue
            content = msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", "")
            if isinstance(content, list):  # content parts -> join text pieces
                content = " ".join(
                    p.get("text", "") for p in content if isinstance(p, dict)
                )
            return (content or "").strip()
    except Exception:  # noqa: BLE001
        log.exception("could not read user text from context")
    return ""


def _build_leo_llm_processor(orchestrator, session: str):
    """A FrameProcessor that answers with Leo's orchestrator, streaming to TTS."""
    from pipecat.frames.frames import (
        Frame,
        LLMContextFrame,
        LLMFullResponseEndFrame,
        LLMFullResponseStartFrame,
        LLMTextFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class LeoLLMProcessor(FrameProcessor):
        def __init__(self):
            super().__init__()
            self._orch = orchestrator
            self._session = session

        async def process_frame(self, frame: "Frame", direction: "FrameDirection"):
            await super().process_frame(frame, direction)
            if isinstance(frame, LLMContextFrame):
                await self._answer(frame)
            else:
                await self.push_frame(frame, direction)

        async def _answer(self, frame):
            context = getattr(frame, "context", None)
            text = _last_user_text(context) if context is not None else ""
            if not text:
                return

            await self.push_frame(LLMFullResponseStartFrame())

            # orchestrator.handle_stream is a blocking generator (hits Ollama);
            # run it in a thread and forward chunks to the event loop as they arrive.
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue = asyncio.Queue()
            sentinel = object()

            def produce():
                try:
                    for chunk in self._orch.handle_stream(
                        text, self._session, extra_system=VOICE_STYLE
                    ):
                        loop.call_soon_threadsafe(queue.put_nowait, chunk)
                except Exception as exc:  # noqa: BLE001
                    log.exception("orchestrator failed in voice turn")
                    loop.call_soon_threadsafe(queue.put_nowait, f"Sorry, something went wrong. {exc}")
                finally:
                    loop.call_soon_threadsafe(queue.put_nowait, sentinel)

            threading.Thread(target=produce, name="leo-llm", daemon=True).start()

            while True:
                chunk = await queue.get()
                if chunk is sentinel:
                    break
                if chunk:
                    await self.push_frame(LLMTextFrame(chunk))

            await self.push_frame(LLMFullResponseEndFrame())

    return LeoLLMProcessor()


def _build_half_duplex_gate():
    """Mute the mic while Leo is speaking, so it never hears itself.

    On speakers (no acoustic echo cancellation) the mic picks up Leo's own
    voice, which otherwise triggers self-interruptions and garbled "phantom"
    turns. Dropping input audio during bot speech makes it half-duplex. The
    output transport pushes BotStarted/StoppedSpeaking frames upstream, so this
    gate (placed right after the mic) sees them. Trade-off: no barge-in while on
    speakers — use headphones and set [voice] half_duplex=false for full duplex.
    """
    from pipecat.frames.frames import (
        BotStartedSpeakingFrame,
        BotStoppedSpeakingFrame,
        Frame,
        InputAudioRawFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class HalfDuplexGate(FrameProcessor):
        def __init__(self):
            super().__init__()
            self._bot_speaking = False

        async def process_frame(self, frame: "Frame", direction: "FrameDirection"):
            await super().process_frame(frame, direction)
            if isinstance(frame, BotStartedSpeakingFrame):
                self._bot_speaking = True
            elif isinstance(frame, BotStoppedSpeakingFrame):
                self._bot_speaking = False
            # Swallow mic audio flowing downstream while Leo is talking.
            if (self._bot_speaking
                    and direction == FrameDirection.DOWNSTREAM
                    and isinstance(frame, InputAudioRawFrame)):
                return
            await self.push_frame(frame, direction)

    return HalfDuplexGate()


async def _run(config) -> None:
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair,
        LLMUserAggregatorParams,
    )
    from pipecat.services.piper.tts import PiperTTSService
    from pipecat.services.whisper.stt import WhisperSTTService
    from pipecat.transports.local.audio import LocalAudioTransport, LocalAudioTransportParams

    try:
        from pipecat.workers.runner import WorkerRunner
    except Exception:  # pragma: no cover - fall back if runner path differs
        WorkerRunner = None

    session = config.get("app", "default_session", default="default")
    orchestrator = leo_app.build_orchestrator(config)

    # Warm the model so the FIRST reply isn't a cold-load (first turn was ~13s).
    print("[warming up model... a moment on first start]")
    try:
        orchestrator.warmup()
    except Exception as exc:  # noqa: BLE001
        log.debug("model warmup failed: %s", exc)

    transport = LocalAudioTransport(
        LocalAudioTransportParams(audio_in_enabled=True, audio_out_enabled=True)
    )

    stt = WhisperSTTService(
        model=config.get("voice", "stt", "model", default="base.en"),
        device="cpu",
        compute_type=config.get("voice", "stt", "compute_type", default="int8"),
    )

    voice_path = config.get("voice", "tts", "voice_path", default="")
    if voice_path:
        p = Path(voice_path)
        voice_id, download_dir = p.stem, str(p.parent)
    else:
        voice_id, download_dir = "en_US-lessac-medium", str(config.resolve_path("models/piper"))
    tts = PiperTTSService(voice_id=voice_id, download_dir=Path(download_dir))

    leo_llm = _build_leo_llm_processor(orchestrator, session)

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    stages = [transport.input()]
    if config.get("voice", "half_duplex", default=True):
        stages.append(_build_half_duplex_gate())  # mute mic while Leo speaks (echo fix)
    stages += [stt, user_aggregator, leo_llm, tts, transport.output(), assistant_aggregator]
    pipeline = Pipeline(stages)

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True),
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )

    print('Leo (Pipecat) ready. Just start talking — Silero VAD detects your turn. Ctrl+C to stop.')
    if WorkerRunner is not None:
        runner = WorkerRunner()
        await runner.add_workers(worker)
        await runner.run()
    else:  # pragma: no cover
        await worker.run()


def run_pipecat_voice(config=None) -> None:
    """Entry point: run the Pipecat voice pipeline (blocking)."""
    config = config or load_config()
    try:
        asyncio.run(_run(config))
    except KeyboardInterrupt:
        print("\nLeo (Pipecat) stopped.")
