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


class VoiceAnnouncer:
    """Lets background threads (the reminder notifier) speak through the
    running voice pipeline. ``speak`` is safe to call from any thread and does
    nothing until the pipeline is up, so it can be handed out before start.
    """

    def __init__(self):
        self._loop = None
        self._worker = None

    def bind(self, loop, worker) -> None:
        self._loop, self._worker = loop, worker

    def unbind(self) -> None:
        self._loop = self._worker = None

    def speak(self, text: str) -> bool:
        loop, worker = self._loop, self._worker
        if loop is None or worker is None or not text:
            return False
        from pipecat.frames.frames import TTSSpeakFrame

        try:
            asyncio.run_coroutine_threadsafe(worker.queue_frame(TTSSpeakFrame(text)), loop)
        except RuntimeError:  # loop already closed
            return False
        return True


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


def strip_wake_phrase(text: str, phrases: list[str]) -> str:
    """Drop a leading wake phrase ("Hey Leo, open notepad" -> "open notepad")."""
    import re

    for phrase in sorted(phrases, key=len, reverse=True):  # longest first: "hey leo" before "leo"
        pattern = r"^\W*" + r"\W*\s*".join(re.escape(w) for w in phrase.split()) + r"\b[\s,.!?:;-]*"
        stripped = re.sub(pattern, "", text, count=1, flags=re.IGNORECASE)
        if stripped != text:
            return stripped.strip()
    return text.strip()


def _count_user_messages(context) -> int:
    try:
        return sum(1 for m in context.get_messages()
                   if (m.get("role") if isinstance(m, dict) else getattr(m, "role", None)) == "user")
    except Exception:  # noqa: BLE001
        return 0


def _build_leo_llm_processor(orchestrator, session: str, wake_phrases: list[str] | None = None):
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
            self._answered = 0  # user messages already answered (never answer one twice)

        async def process_frame(self, frame: "Frame", direction: "FrameDirection"):
            await super().process_frame(frame, direction)
            if isinstance(frame, LLMContextFrame):
                await self._answer(frame)
            else:
                await self.push_frame(frame, direction)

        async def _answer(self, frame):
            context = getattr(frame, "context", None)
            if context is None:
                return
            count = _count_user_messages(context)
            if count <= self._answered:
                return  # no new user speech (e.g. an empty or filtered turn)
            self._answered = count
            raw = _last_user_text(context)
            text = strip_wake_phrase(raw, wake_phrases or [])
            if not raw:
                return
            log.info("voice turn", extra={"session": self._session, "heard": raw})
            print(f"you> {raw}", flush=True)

            await self.push_frame(LLMFullResponseStartFrame())
            if not text:  # just "Hey Leo"
                await self.push_frame(LLMTextFrame("Yes?"))
                await self.push_frame(LLMFullResponseEndFrame())
                return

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

            said = []
            while True:
                chunk = await queue.get()
                if chunk is sentinel:
                    break
                if chunk:
                    said.append(chunk)
                    await self.push_frame(LLMTextFrame(chunk))

            print(f"leo> {''.join(said).strip()}\n", flush=True)
            await self.push_frame(LLMFullResponseEndFrame())

    return LeoLLMProcessor()


def _build_half_duplex_gate(tail_secs: float = 0.5):
    """Mute the mic while Leo is speaking (and briefly after), so it never hears itself.

    On speakers (no acoustic echo cancellation) the mic picks up Leo's own
    voice, which otherwise triggers self-interruptions and "phantom" turns where
    Leo answers its own words. Dropping input audio during bot speech makes it
    half-duplex; ``tail_secs`` keeps it muted a little longer for the room echo
    and audio still in the output buffer. The output transport pushes
    BotStarted/StoppedSpeaking frames upstream, so this gate (placed right after
    the mic) sees them. Trade-off: no barge-in on speakers — use headphones and
    set [voice] half_duplex=false for full duplex.
    """
    import time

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
            self._muted_until = 0.0

        async def process_frame(self, frame: "Frame", direction: "FrameDirection"):
            await super().process_frame(frame, direction)
            if isinstance(frame, BotStartedSpeakingFrame):
                self._bot_speaking = True
            elif isinstance(frame, BotStoppedSpeakingFrame):
                self._bot_speaking = False
                self._muted_until = time.monotonic() + tail_secs
            # Swallow mic audio flowing downstream while Leo is talking (+ tail).
            if (direction == FrameDirection.DOWNSTREAM
                    and isinstance(frame, InputAudioRawFrame)
                    and (self._bot_speaking or time.monotonic() < self._muted_until)):
                return
            await self.push_frame(frame, direction)

    return HalfDuplexGate()


async def _run(config, announcer: VoiceAnnouncer | None = None) -> None:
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

    import sys

    from loguru import logger as pipecat_logger

    # Pipecat logs every frame at DEBUG; keep the terminal to Leo's own lines.
    pipecat_logger.remove()
    pipecat_logger.add(sys.stderr, level=str(config.get("voice", "pipecat_log_level", default="WARNING")))

    session = config.get("app", "default_session", default="default")
    orchestrator = leo_app.build_orchestrator(config)

    # Warm the model so the FIRST reply isn't a cold-load (first turn was ~13s).
    print("[warming up model... a moment on first start]")
    try:
        orchestrator.warmup(extra_system=VOICE_STYLE)
    except Exception as exc:  # noqa: BLE001
        log.debug("model warmup failed: %s", exc)

    transport = LocalAudioTransport(
        LocalAudioTransportParams(audio_in_enabled=True, audio_out_enabled=True)
    )

    wake_phrases = [str(p) for p in config.get("voice", "wake_phrases", default=[]) or []]

    stt = WhisperSTTService(
        device="cpu",
        compute_type=config.get("voice", "stt", "compute_type", default="int8"),
        settings=WhisperSTTService.Settings(
            model=config.get("voice", "stt", "model", default="base.en"),
            # Bias toward words Whisper otherwise mishears ("Leo" -> "Alice", "Lia"...).
            hotwords=str(config.get("voice", "stt", "hotwords", default="Leo")) or None,
        ),
    )

    voice_path = config.get("voice", "tts", "voice_path", default="")
    if voice_path:
        p = Path(voice_path)
        voice_id, download_dir = p.stem, str(p.parent)
    else:
        voice_id, download_dir = "en_US-lessac-medium", str(config.resolve_path("models/piper"))
    tts = PiperTTSService(download_dir=Path(download_dir),
                          settings=PiperTTSService.Settings(voice=voice_id))

    leo_llm = _build_leo_llm_processor(orchestrator, session, wake_phrases)

    from pipecat.audio.vad.vad_analyzer import VADParams
    from pipecat.turns.user_start import WakePhraseUserTurnStartStrategy
    from pipecat.turns.user_turn_strategies import (
        UserTurnStrategies,
        default_user_turn_start_strategies,
    )

    # Wait longer after speech stops before ending the turn, so natural pauses
    # don't chop a sentence into fragments (default stop_secs is only 0.2s).
    vad = SileroVADAnalyzer(params=VADParams(
        stop_secs=float(config.get("voice", "vad_stop_secs", default=0.6)),
    ))

    # Wake phrase gate: ignore speech (TV, other people) until "Hey Leo", then
    # stay awake for follow-ups until wake_timeout_secs of inactivity.
    start_strategies = default_user_turn_start_strategies()
    if wake_phrases:
        wake = WakePhraseUserTurnStartStrategy(
            phrases=wake_phrases,
            timeout=float(config.get("voice", "wake_timeout_secs", default=30)),
        )
        wake_name = wake_phrases[0].title()

        # Say in the terminal when Leo starts and stops listening, so silence
        # after the window closes doesn't look like a hang.
        @wake.event_handler("on_wake_phrase_detected")
        async def _on_wake(_strategy, phrase):
            log.info("wake phrase heard", extra={"phrase": phrase})
            print("[listening]", flush=True)

        @wake.event_handler("on_wake_phrase_timeout")
        async def _on_sleep(_strategy):
            log.info("wake window closed")
            print(f'[asleep - say "{wake_name}" to wake me]', flush=True)

        start_strategies = [wake, *start_strategies]

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=vad,
            user_turn_strategies=UserTurnStrategies(start=start_strategies),
        ),
    )

    stages = [transport.input()]
    if config.get("voice", "half_duplex", default=True):
        # mute mic while Leo speaks (echo fix)
        stages.append(_build_half_duplex_gate(
            float(config.get("voice", "half_duplex_tail_secs", default=0.5))))
    stages += [stt, user_aggregator, leo_llm, tts, transport.output(), assistant_aggregator]
    pipeline = Pipeline(stages)

    from .observability import tracing_enabled

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True),
        processor_unusable_policy=ProcessorUnusablePolicy.END,
        # Pipecat's own spans (conversation, turn, STT, TTS) go to Leo's telemetry store.
        enable_tracing=tracing_enabled(),
        conversation_id=session,
    )

    if wake_phrases:
        print(f'Leo (Pipecat) ready. Say "{wake_phrases[0].title()}" to start; it stays awake for '
              'follow-ups. Ctrl+C to stop.')
    else:
        print('Leo (Pipecat) ready. Just start talking. Ctrl+C to stop.')
    if announcer is not None:
        announcer.bind(asyncio.get_running_loop(), worker)
    try:
        if WorkerRunner is not None:
            runner = WorkerRunner()
            await runner.add_workers(worker)
            await runner.run()
        else:  # pragma: no cover
            await worker.run()
    finally:
        if announcer is not None:
            announcer.unbind()


def run_pipecat_voice(config=None, announcer: VoiceAnnouncer | None = None) -> None:
    """Entry point: run the Pipecat voice pipeline (blocking).

    ``announcer`` lets other threads speak through the pipeline (reminders).
    """
    config = config or load_config()
    try:
        asyncio.run(_run(config, announcer))
    except KeyboardInterrupt:
        print("\nLeo (Pipecat) stopped.")
