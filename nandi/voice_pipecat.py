"""Pipecat-based voice pipeline (the Phase 1b rebuild).

Runs ONLY in the Python 3.12 virtualenv where pipecat + local audio are
installed (pyaudio has no 3.14 wheel):

    .venv\\Scripts\\python -m nandi voice --engine pipecat

It keeps Nandi's brain intact: a small FrameProcessor sits in the LLM slot and
streams ``orchestrator.handle_stream()`` (tools + memory + routing) into
Pipecat's TTS. Pipecat provides the hard parts — Silero VAD/turn-taking,
barge-in, streaming audio — following the official local voice-agent example.

Pipeline: mic -> STT -> user aggregator (VAD) -> Nandi orchestrator
          -> TTS -> speakers -> assistant aggregator

All heavy imports are deferred into functions so this module still imports on
Python 3.14 (without pipecat) without breaking the rest of Nandi.
"""

from __future__ import annotations

import asyncio
import threading

from . import app as nandi_app
from . import hinglish
from .config import load_config
from .logging_setup import get_logger
from .orchestrator.orchestrator import VoiceTurn
from .voice.transcript_filter import is_filler

log = get_logger("nandi.voice_pipecat")

# Appended to the system prompt so replies are plain and spoken-friendly.
VOICE_STYLE = (
    "Your reply will be spoken aloud by text-to-speech. Answer in one or two "
    "short sentences by default; only go longer if the user explicitly asks for "
    "detail. Do not use markdown, asterisks, bullet points, numbered lists, "
    "headings, code blocks, or emoji. Be brief and conversational. If the user is "
    "only calling you or checking that you are there (for example 'are you there', "
    "'listen', or Hindi like 'suno' or 'kidhar ho', which speech recognition may "
    "spell oddly), just say you're here and ask what they need."
)

# Said alone, these only call Nandi ("are you there?"): it answers at once, without the model.
CALL_REPLY = "I'm here."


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


async def relay_stream(make_stream, push, stop: threading.Event | None = None) -> None:
    """Run a blocking generator (``orchestrator.handle_stream``, which waits on Ollama)
    in a thread and ``await push(chunk)`` for each chunk on the event loop.

    If the awaiting task is cancelled (the user barged in), ``stop`` is set and the
    generator is closed as soon as it yields its next chunk. That ends the model
    request, so the next turn doesn't queue behind the rest of an answer nobody will
    hear, and the conversation history keeps only what was produced. Pass the same
    ``stop`` to the generator (``handle_stream(cancelled=stop.is_set)``) so it also
    stops between chunks: before an action runs, which happens with nothing yielded.
    Errors come back as a spoken apology rather than an exception.
    """
    from .orchestrator import TurnInterrupted

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    sentinel = object()
    stop = stop if stop is not None else threading.Event()

    def put(item) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:  # the event loop is gone (shutting down)
            stop.set()

    def produce() -> None:
        stream = None
        try:
            stream = make_stream()
            for chunk in stream:
                if stop.is_set():
                    break
                put(chunk)
        except TurnInterrupted:
            pass  # interrupted before an action ran: nothing more to say
        except Exception as exc:  # noqa: BLE001
            log.exception("orchestrator failed in voice turn")
            put(f"Sorry, something went wrong. {exc}")
        finally:
            if stream is not None and hasattr(stream, "close"):
                stream.close()  # ends the model request if we stopped early
            put(sentinel)

    threading.Thread(target=produce, name="nandi-llm", daemon=True).start()
    try:
        while True:
            chunk = await queue.get()
            if chunk is sentinel:
                return
            if chunk:
                await push(chunk)
    except asyncio.CancelledError:
        stop.set()
        raise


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
    """Drop leading wake phrase(s) ("Hey Nandi, hey Nandi, open notepad" -> "open notepad")."""
    import re

    valid = sorted((p.strip() for p in phrases if p and p.strip()), key=len, reverse=True)
    patterns = [
        re.compile(r"^\W*" + r"\W*\s*".join(re.escape(w) for w in p.split()) + r"\b[\s,.!?:;-]*",
                   re.IGNORECASE)
        for p in valid
    ]
    current = text.strip()
    while current:
        changed = False
        for pat in patterns:
            stripped = pat.sub("", current, count=1).strip()
            if stripped != current:
                current = stripped
                changed = True
                break
        if not changed:
            break
    return current


def normalize_phrase(text: str) -> str:
    """Lower case, punctuation dropped, single spaces: "Suno!" -> "suno"."""
    import re

    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def _report_wake(phrase: str) -> None:
    """Tell the dashboard Nandi heard its name (the hologram's "heard its name" burst). While
    "Yes?" is being said its speech span has no text yet, so the dashboard can't tell it from a
    reply without this. Monitoring never breaks a turn: any failure is logged and dropped."""
    try:
        from . import observability

        observability.emit_event("voice.wake", phrase, summary="heard its name")
    except Exception:  # noqa: BLE001
        log.debug("could not report the wake event", exc_info=True)


def _cause_suffix(prefix: str) -> str:
    """The latest voice outcome in words ("" when none yet), for the [listening]/[asleep] line.
    Monitoring never breaks a turn."""
    try:
        from .voice.diagnostics import terminal_cause

        cause = terminal_cause()
        return f"{prefix}{cause}" if cause else ""
    except Exception:  # noqa: BLE001
        return ""


def _count_user_messages(context) -> int:
    try:
        return sum(1 for m in context.get_messages()
                   if (m.get("role") if isinstance(m, dict) else getattr(m, "role", None)) == "user")
    except Exception:  # noqa: BLE001
        return 0


_MAX_CONTEXT_MESSAGES = 80
_UNSPOKEN_MERGE_SECS = 15.0


def _prev_role_before_last_user(context) -> str | None:
    """Role of the message immediately preceding the latest user message, if any."""
    try:
        msgs = list(context.get_messages())
    except Exception:  # noqa: BLE001
        return None
    for idx in range(len(msgs) - 1, -1, -1):
        m = msgs[idx]
        role = m.get("role") if isinstance(m, dict) else getattr(m, "role", None)
        if role == "user":
            if idx == 0:
                return None
            prev = msgs[idx - 1]
            return prev.get("role") if isinstance(prev, dict) else getattr(prev, "role", None)
    return None


def _trim_context(context, max_messages: int = _MAX_CONTEXT_MESSAGES) -> int:
    """Keep Pipecat's LLMContext bounded in long sessions; return the new user-message count."""
    try:
        msgs = context.get_messages()
        if isinstance(msgs, list) and len(msgs) > max_messages:
            del msgs[:-max_messages]
    except Exception:  # noqa: BLE001
        pass
    return _count_user_messages(context)


def _build_nandi_llm_processor(orchestrator, session: str, wake_phrases: list[str] | None = None,
                             call_phrases: list[str] | None = None,
                             sleep_phrases: list[str] | None = None,
                             on_sleep=None, sleep_reply: str = "Okay."):
    """A FrameProcessor that answers with Nandi's orchestrator, streaming to TTS.

    A call phrase on its own ("are you there") gets ``CALL_REPLY`` straight away. A sleep
    phrase on its own ("go to sleep") gets ``sleep_reply`` and calls ``on_sleep`` (only
    when there is a wake gate to put to sleep).
    """
    import time

    calls = {normalize_phrase(p) for p in call_phrases or []}
    sleeps = {normalize_phrase(p) for p in sleep_phrases or []} if on_sleep else set()
    from pipecat.frames.frames import (
        BotSpeakingFrame,
        BotStartedSpeakingFrame,
        Frame,
        LLMContextFrame,
        LLMFullResponseEndFrame,
        LLMFullResponseStartFrame,
        LLMTextFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class NandiLLMProcessor(FrameProcessor):
        def __init__(self):
            super().__init__()
            self._orch = orchestrator
            self._session = session
            self._answered = 0  # user messages already answered (never answer one twice)
            self._asked = False  # Nandi's last reply asked something: filler may answer it
            # Pause-split recovery: if a continuation arrives before the previous reply ever
            # started playing on the speakers, roll back the unspoken turn and answer once.
            self._unspoken: tuple[str, int | None, float, bool, VoiceTurn] | None = None
            self._speech_started = False
            self._reply_timing: tuple[float, float] | None = None

        async def process_frame(self, frame: "Frame", direction: "FrameDirection"):
            await super().process_frame(frame, direction)
            if isinstance(frame, (BotStartedSpeakingFrame, BotSpeakingFrame)):
                if self._reply_timing is not None:
                    began, first_text = self._reply_timing
                    self._reply_timing = None
                    log.info("voice latency: first text %.0f ms, speech start %.0f ms",
                             (first_text - began) * 1000, (time.monotonic() - began) * 1000)
                self._speech_started = True
                self._unspoken = None
            if isinstance(frame, LLMContextFrame):
                await self._answer(frame)
            else:
                await self.push_frame(frame, direction)

        def _memory_mark(self) -> int | None:
            memory = getattr(self._orch, "memory", None)
            if memory is not None and hasattr(memory, "last_id"):
                try:
                    return int(memory.last_id(self._session))
                except Exception:  # noqa: BLE001
                    return None
            return None

        def _rollback_memory(self, mark: int | None) -> None:
            if mark is None:
                return
            memory = getattr(self._orch, "memory", None)
            if memory is not None and hasattr(memory, "delete_after"):
                try:
                    memory.delete_after(self._session, mark)
                except Exception:  # noqa: BLE001
                    log.debug("could not roll back unspoken turn from memory", exc_info=True)

        async def _answer(self, frame):
            context = getattr(frame, "context", None)
            if context is None:
                return
            count = _count_user_messages(context)
            if count <= self._answered:
                return  # no new user speech (e.g. an empty or filtered turn)
            self._answered = count
            began = time.monotonic()
            raw = _last_user_text(context)
            text = strip_wake_phrase(raw, wake_phrases or [])
            if not raw:
                return
            log.info("voice turn", extra={"session": self._session, "heard": raw})
            print(f"you> {raw}", flush=True)
            asked, self._asked = self._asked, False
            if text and is_filler(text) and not (asked or self._awaiting_answer()):
                # "Yeah.", "Okay.", "Um": thinking aloud or agreeing, not a request. Still
                # an answer when Nandi has just asked something.
                if text != raw.strip():
                    text = ""            # "Hey Nandi, um": only its name, so "Yes?"
                else:
                    log.info("ignored filler", extra={"session": self._session, "heard": raw})
                    print("[ignored: only a filler word]\n", flush=True)
                    return

            self._reply_timing = None
            await self.push_frame(LLMFullResponseStartFrame())
            said_alone = normalize_phrase(text)
            if hinglish.is_hinglish(text):
                phrase = hinglish.attention_phrase(text) or hinglish.normalized(text)
                if phrase in calls or phrase in sleeps:
                    said_alone = phrase
            quick = ("Yes?" if not text                      # just "Hey Nandi"
                     else sleep_reply if said_alone in sleeps
                     else CALL_REPLY if said_alone in calls
                     else None)
            if quick is not None:
                self._unspoken = None
                if not text:
                    _report_wake(raw)
                print(f"nandi> {quick}\n", flush=True)
                await self.push_frame(LLMTextFrame(quick))
                await self.push_frame(LLMFullResponseEndFrame())
                if said_alone in sleeps:
                    log.info("going to sleep on request", extra={"session": self._session})
                    on_sleep()
                return

            # If the previous reply never started speaking (no BotStartedSpeakingFrame) and a
            # continuation fragment arrived right after, combine them into one request and
            # drop the unspoken first turn from memory so history keeps only what was spoken.
            unspoken, self._unspoken = self._unspoken, None
            turn = VoiceTurn()
            self._speech_started = False
            if (unspoken is not None
                    and text == raw.strip()
                    and time.monotonic() - unspoken[2] <= _UNSPOKEN_MERGE_SECS
                    and (unspoken[3] or _prev_role_before_last_user(context) == "assistant")):
                prev_text, prev_mark, _ts, _interrupted, previous = unspoken
                if previous.touched_tool:
                    turn.continuation = previous.untimed
                else:
                    self._rollback_memory(prev_mark)
                    # A new, complete control request can replace a misheard one.
                    classify = getattr(self._orch, "classify_intent", None)
                    if not classify or classify(text) not in {"browser_session", "desktop_click"}:
                        text = f"{prev_text} {text}".strip()
                        log.info("merged pause-split voice turn",
                                 extra={"session": self._session, "merged_chars": len(text)})

            mem_mark = self._memory_mark()
            said: list[str] = []

            async def speak(chunk: str) -> None:
                if not said and not self._speech_started:
                    self._reply_timing = (began, time.monotonic())
                said.append(chunk)
                await self.push_frame(LLMTextFrame(chunk))

            stop = threading.Event()
            try:
                await relay_stream(
                    lambda: turn.stream(lambda: self._orch.handle_stream(
                        text, self._session, extra_system=VOICE_STYLE, cancelled=stop.is_set)),
                    speak, stop=stop)
            except asyncio.CancelledError:
                # Barge-in: Pipecat cancels this task when you start talking over Nandi.
                self._reply_timing = None
                # relay_stream has set ``stop``: the model stops, and an action it chose
                # but hasn't run yet is skipped.
                if not self._speech_started:
                    self._unspoken = (text, mem_mark, time.monotonic(), True, turn)
                log.info("voice turn interrupted", extra={"session": self._session})
                print(f"nandi> {''.join(said).strip()} [interrupted]\n", flush=True)
                raise
            reply = "".join(said).strip()
            if not self._speech_started:
                self._unspoken = (text, mem_mark, time.monotonic(), False, turn)
            self._asked = "?" in reply
            print(f"nandi> {reply}\n", flush=True)
            await self.push_frame(LLMFullResponseEndFrame())
            self._answered = _trim_context(context)

        def _awaiting_answer(self) -> bool:
            try:
                return bool(self._orch.awaiting_answer(self._session))
            except Exception:  # noqa: BLE001 - an orchestrator without it, or failing: pass it on
                return True

    return NandiLLMProcessor()


def setup_echo_cancellation(config):
    """The echo canceller for this run (at the sound card rate, for
    ``EchoCancellingAudioTransport``), or None (then the half-duplex mic mute is used).

    ``[voice] echo_cancellation``: "auto" uses it when the library is installed, "on"
    requires it, "off" never uses it.
    """
    from .voice.echo import DEVICE_RATE, EchoCanceller, echo_cancellation_available

    mode = str(config.get("voice", "echo_cancellation", default="auto")).lower()
    if mode in ("off", "false", "no"):
        return None
    if not echo_cancellation_available():
        msg = ('echo cancellation needs the livekit and sounddevice packages '
               '(pip install -e ".[pipecat]")')
        if mode in ("on", "true", "yes"):
            raise RuntimeError(msg)
        log.info("%s; muting the mic while Nandi speaks instead", msg)
        return None
    return EchoCanceller(
        rate=DEVICE_RATE,
        noise_suppression=bool(config.get("voice", "noise_suppression", default=True)),
        auto_gain_control=bool(config.get("voice", "auto_gain_control", default=True)),
    )


def _build_half_duplex_gate(tail_secs: float = 0.5):
    """Mute the mic while Nandi is speaking (and briefly after), so it never hears itself.

    On speakers (no acoustic echo cancellation) the mic picks up Nandi's own
    voice, which otherwise triggers self-interruptions and "phantom" turns where
    Nandi answers its own words. Dropping input audio during bot speech makes it
    half-duplex; ``tail_secs`` keeps it muted a little longer for the room echo
    and audio still in the output buffer. The output transport pushes
    BotStarted/StoppedSpeaking frames upstream, so this gate (placed right after
    the mic) sees them. Trade-off: no barge-in on speakers. Used only when echo
    cancellation isn't available or is turned off (see ``setup_echo_cancellation``).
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
            # Swallow mic audio flowing downstream while Nandi is talking (+ tail).
            if (direction == FrameDirection.DOWNSTREAM
                    and isinstance(frame, InputAudioRawFrame)
                    and (self._bot_speaking or time.monotonic() < self._muted_until)):
                return
            await self.push_frame(frame, direction)

    return HalfDuplexGate()


def _build_mic_gate(meter):
    """Measure the mic for the dashboard, and make the mute real.

    Placed last among the mic stages (after echo cancellation and the half-duplex gate), so
    the level is what Nandi actually hears. While ``meter.muted``, every mic frame is replaced
    with silence of the same length: wake-word detection and speech recognition get nothing,
    while the pipeline keeps its timing (VAD and turn detection still see audio arrive).
    """
    from pipecat.frames.frames import Frame, InputAudioRawFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    from .voice.control import level_of

    class MicGate(FrameProcessor):
        async def process_frame(self, frame: "Frame", direction: "FrameDirection"):
            await super().process_frame(frame, direction)
            if direction == FrameDirection.DOWNSTREAM and isinstance(frame, InputAudioRawFrame):
                if meter.muted:
                    frame = InputAudioRawFrame(audio=bytes(len(frame.audio)),
                                               sample_rate=frame.sample_rate,
                                               num_channels=frame.num_channels)
                else:
                    meter.mic(level_of(frame.audio))
            await self.push_frame(frame, direction)

    return MicGate()


def _meter_speaker(output, meter) -> None:
    """Measure Nandi's voice as it goes to the speakers, for the dashboard.

    Pipecat hands each audio frame to the output transport's ``write_audio_frame`` when it is
    about to play (the echo-cancelling transport keeps at most ``PLAY_AHEAD_SECS`` queued; the
    local one writes blocking), so measuring there keeps the level in step with what you
    hear. Frames queued earlier in the pipeline would run ahead of the sound.
    """
    from .voice.control import level_of

    write = output.write_audio_frame

    async def write_audio_frame(frame):
        meter.speaker(level_of(frame.audio))
        return await write(frame)

    output.write_audio_frame = write_audio_frame


def _audio_io(config, meter=None):
    """The mic/speaker transport and the stages that start the pipeline: its input, then
    (without echo cancellation) a gate that mutes the mic while Nandi speaks, then (with a
    ``meter``) the level meter and the dashboard's mute."""
    from pipecat.transports.local.audio import LocalAudioTransport, LocalAudioTransportParams

    echo = setup_echo_cancellation(config)
    if echo is not None:
        # Mic and speakers driven together so Nandi's voice is removed in step with playback.
        from .voice.aec_transport import EchoCancellingAudioTransport
        recovery = None
        if config.get("voice", "mic_recovery", default=True):
            from .scheduler.notify import deliver
            recovery = {"stall_secs": float(config.get("voice", "mic_stall_secs", default=3)),
                        "notify": lambda title, text, spoken: deliver(title, text, spoken=spoken)}
        transport = EchoCancellingAudioTransport(
            echo, fixed_delay_ms=int(config.get("voice", "echo_delay_ms", default=0)),
            recovery=recovery)
    else:
        transport = LocalAudioTransport(
            LocalAudioTransportParams(audio_in_enabled=True, audio_out_enabled=True))
    stages = [transport.input()]
    if echo is not None:
        print("[echo cancellation on: you can talk over Nandi to interrupt it]", flush=True)
    elif config.get("voice", "half_duplex", default=True):
        # No echo cancellation: mute the mic while Nandi speaks so it can't hear itself.
        print("[mic muted while Nandi speaks (no echo cancellation); use headphones to interrupt]",
              flush=True)
        stages.append(_build_half_duplex_gate(
            float(config.get("voice", "half_duplex_tail_secs", default=0.5))))
    if meter is not None:
        stages.append(_build_mic_gate(meter))
        _meter_speaker(transport.output(), meter)
    return transport, stages


def _quiet_pipecat_logs(config) -> None:
    import sys

    from loguru import logger as pipecat_logger

    # Pipecat logs every frame at DEBUG; keep the terminal to Nandi's own lines.
    pipecat_logger.remove()
    pipecat_logger.add(sys.stderr, level=str(config.get("voice", "pipecat_log_level", default="WARNING")))


async def _run_workers(worker, announcer) -> None:
    from pipecat.workers.runner import WorkerRunner

    if announcer is not None:
        announcer.bind(asyncio.get_running_loop(), worker)
    try:
        runner = WorkerRunner()
        await runner.add_workers(worker)
        await runner.run()
    finally:
        if announcer is not None:
            announcer.unbind()


def _app_names(orchestrator):
    """The spoken app names of the app index Nandi opens apps from (for the speech
    recogniser's hotwords), or None when there is no app tool."""
    registry = getattr(orchestrator, "registry", None)
    for tool in (registry.tools if registry is not None else []):
        index = getattr(tool, "index", None)
        if index is not None and hasattr(index, "spoken_names"):
            return index.spoken_names
    return None


def _owner_follow_ups(config) -> bool:
    """``[voice] voice_follow_ups``: "yours" (default) = once your voice woke Nandi, only your
    voice is answered until it sleeps; "anyone" = everyone heard while it is awake."""
    mode = str(config.get("voice", "voice_follow_ups", default="yours")).strip().lower()
    if mode not in ("yours", "anyone"):
        log.warning('[voice] voice_follow_ups should be "yours" or "anyone", not %r; '
                    'using "yours"', mode)
    return mode != "anyone"


def _turn_keeper(config, wake, verifier, force: bool = False):
    """Keeps your turns for ``nandi stt review`` when ``[stt] keep_turns`` (or ``force``,
    ``nandi voice --keep-turns``) is on; else None. Kept: turns Nandi takes as you talking to
    it (see ``stt/turns.py``): with a voice profile, yours while it's awake or your voice is
    waking it. With keep_turns_owner_only, a missing verifier disables collection."""
    from .stt.turns import TurnKeeper, conversations_dir, keep_turns_on
    from .voice.asr import ASRConfig
    from .voice.speaker import OWNER

    if not (force or keep_turns_on(config)):
        return None
    if config.get("stt", "keep_turns_owner_only", default=False) and (
            verifier is None or wake is None):
        print("[conversation recording disabled because owner verification is unavailable]",
              flush=True)
        return None

    def wanted(user_id: str) -> bool:
        mine = user_id == OWNER
        if verifier is not None and not mine:
            return False
        return wake is None or wake.addressed(mine)

    root = conversations_dir(config)
    print(f"[keeping your turns in {root} for review: nandi stt review]", flush=True)
    return TurnKeeper(root, model=ASRConfig.from_config(config).model, wanted=wanted)


def _build_transcript_observer(on_transcript):
    """Observe every final TranscriptionFrame passing downstream (used by ``echo-check``)."""
    from pipecat.frames.frames import Frame, TranscriptionFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class TranscriptObserver(FrameProcessor):
        async def process_frame(self, frame: "Frame", direction: "FrameDirection"):
            await super().process_frame(frame, direction)
            if direction == FrameDirection.DOWNSTREAM and isinstance(frame, TranscriptionFrame):
                try:
                    on_transcript(frame.text)
                except Exception:  # noqa: BLE001
                    log.debug("transcript observer failed", exc_info=True)
            await self.push_frame(frame, direction)

    return TranscriptObserver()


async def _run(config, announcer: VoiceAnnouncer | None = None, keep_turns: bool = False, *,
               on_transcript=None) -> None:
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair,
        LLMUserAggregatorParams,
    )

    _quiet_pipecat_logs(config)

    session = config.get("app", "default_session", default="default")
    orchestrator = nandi_app.build_orchestrator(config)
    control = None
    try:
        print("[loading the local model in the background]")
        orchestrator.start_warmup(extra_system=VOICE_STYLE)

        # Live levels and the mic mute, served to the dashboard (nandi/voice/control.py).
        from .voice.control import MuteStore, VoiceMeter, mute_file, start_control
        meter = VoiceMeter(MuteStore(mute_file(config)))
        transport, mic_stages = _audio_io(config, meter)
        if meter.muted:
            print("[microphone muted: Nandi hears nothing. Unmute from the dashboard or with "
                  "python -m nandi mic on]", flush=True)

        wake_phrases = [str(p) for p in config.get("voice", "wake_phrases", default=[]) or []]
        # Your voice, once you've enrolled: to wake on it in any words ([voice] voice_wake) and to
        # answer only you once awake ([voice] voice_follow_ups). Both need a wake gate.
        from .voice.speaker import profile_path, setup_voice_check
        owner_only = _owner_follow_ups(config)
        verifier, voice_threshold, wake_on_voice = (setup_voice_check(config, owner_only)
                                                    if wake_phrases else (None, 0.0, False))
        local_only = config.get("privacy", "local_only", default=False)
        if local_only and owner_only and profile_path(config).exists() and verifier is None:
            raise RuntimeError("Owner verification unavailable. Check your wake phrases, voice "
                               "profile and local speaker model before using the microphone.")
        wake = None
        if wake_phrases:
            from .voice.voice_wake import VoiceWakeStrategy
            wake = VoiceWakeStrategy(
                phrases=wake_phrases,
                timeout=float(config.get("voice", "wake_timeout_secs", default=30)),
                voice=wake_on_voice,
                verify=verifier is not None,
                owner_follow_ups=owner_only,
                guests_can_wake=bool(config.get("voice", "guests_can_wake", default=False)),
                protect_first_command=local_only,
            )

        # Speech-to-text: [voice.stt] engine (Parakeet by default; see voice/asr.py). It also
        # checks whether the speech is your voice: to wake on it, and once you have woken Nandi,
        # to drop other voices (TV, other people) until it sleeps (voice/voice_wake.py).
        from .voice.stt_pipecat import OwnerCheck, build_stt
        owner = (OwnerCheck(verifier, voice_threshold, wanted=lambda: wake.needs_voice_check,
                            only_owner=lambda: wake.only_owner)
                 if verifier is not None else None)
        stt = build_stt(config, owner=owner, app_names=_app_names(orchestrator),
                        addressed=wake.addressed if wake is not None else None,
                        keeper=_turn_keeper(config, wake, verifier, keep_turns))

        # Text-to-speech: [voice.tts] engine (Pocket TTS by default; see voice/tts_pipecat.py).
        from .voice.tts_pipecat import build_tts
        tts = build_tts(config)

        wake_name = wake_phrases[0].title() if wake_phrases else ""
        nandi_llm = _build_nandi_llm_processor(
            orchestrator, session, wake_phrases,
            call_phrases=[str(p) for p in config.get("voice", "call_phrases", default=[]) or []],
            sleep_phrases=[str(p) for p in config.get("voice", "sleep_phrases", default=[]) or []],
            on_sleep=wake.sleep if wake is not None else None,
            sleep_reply=f'Okay. Say "{wake_name}" when you need me.')

        from pipecat.audio.vad.vad_analyzer import VADParams
        from pipecat.turns.user_turn_strategies import UserTurnStrategies

        from .voice.barge_in import BargeInStartStrategy

        # Silence before voice detection calls your speech finished. Pipecat's Smart Turn model
        # (its default end-of-turn check) then decides whether the sentence is complete, and
        # waits up to 3 s more if it isn't, so this needn't cover mid-sentence pauses. Parakeet and
        # Whisper transcribe each piece of speech separately, though, so shorter means more and
        # smaller pieces, each slower and less accurate; see [voice] vad_stop_secs.
        vad = SileroVADAnalyzer(params=VADParams(
            start_secs=float(config.get("voice", "vad_start_secs", default=0.1)),
            stop_secs=float(config.get("voice", "vad_stop_secs", default=0.4)),
            min_volume=float(config.get("voice", "vad_min_volume", default=0.25)),
        ))

        # Wake gate: ignore speech (TV, other people) until "Hey Nandi" or, once enrolled, until
        # you talk to Nandi in any words; then stay awake for follow-ups until
        # wake_timeout_secs of inactivity.
        # Your turn starts as soon as you speak, but while Nandi is talking only real words
        # interrupt it (not a cough, an "mm" or the TV).
        start_strategies = [BargeInStartStrategy(
            min_words=int(config.get("voice", "interrupt_min_words", default=2)),
            phrases=[str(p) for p in config.get("voice", "interrupt_phrases", default=[]) or []],
        )]
        if wake is not None:
            # Say in the terminal when Nandi starts and stops listening, so silence
            # after the window closes doesn't look like a hang.
            @wake.event_handler("on_wake_phrase_detected")
            async def _on_wake(_strategy, phrase):
                log.info("woke up", extra={"by": phrase})
                _report_wake(str(phrase))
                print(f"[listening{_cause_suffix(' - ')}]", flush=True)

            @wake.event_handler("on_wake_phrase_timeout")
            async def _on_sleep(strategy):
                log.info("wake window closed")
                cause = _cause_suffix("; last: ")
                if strategy.listening_for_voice:
                    print(f'[asleep - just talk to me, or say "{wake_name}"{cause}]', flush=True)
                else:
                    print(f'[asleep - say "{wake_name}" to wake me{cause}]', flush=True)

            start_strategies = [wake, *start_strategies]

        context = LLMContext()
        user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
            context,
            user_params=LLMUserAggregatorParams(
                vad_analyzer=vad,
                user_turn_strategies=UserTurnStrategies(start=start_strategies),
            ),
        )

        stt_stages = [stt, _build_transcript_observer(on_transcript)] if on_transcript else [stt]
        stages = [*mic_stages, *stt_stages, user_aggregator, nandi_llm, tts, transport.output(),
                  assistant_aggregator]
        pipeline = Pipeline(stages)

        from .observability import tracing_enabled

        worker = PipelineWorker(
            pipeline,
            params=PipelineParams(enable_metrics=True),
            processor_unusable_policy=ProcessorUnusablePolicy.END,
            # Pipecat's own spans (conversation, turn, STT, TTS) go to Nandi's telemetry store.
            enable_tracing=tracing_enabled(),
            conversation_id=session,
        )

        if verifier is not None:
            followers = ("only you, until I sleep" if owner_only
                         else "anyone, for follow-ups")
            start = (f'Just talk to me (I know your voice), or say "{wake_name}"' if wake_on_voice
                     else f'Say "{wake_name}" to start')
            pause = ' "Go to sleep" pauses that.' if wake_on_voice else ""
            print(f'Nandi (Pipecat) ready. {start}; once you wake me I listen to {followers}.'
                  f'{pause} Ctrl+C to stop.')
        elif wake_phrases:
            print(f'Nandi (Pipecat) ready. Say "{wake_name}" to start; it stays awake for '
                  'follow-ups. Ctrl+C to stop.')
        else:
            print('Nandi (Pipecat) ready. Just start talking. Ctrl+C to stop.')
        control = start_control(config, meter)
        await _run_workers(worker, announcer)
    finally:
        if control is not None:
            control.stop()
        orchestrator.close()


def run_pipecat_voice(config=None, announcer: VoiceAnnouncer | None = None,
                      keep_turns: bool = False) -> None:
    """Entry point: run the Pipecat voice pipeline (blocking).

    ``announcer`` lets other threads speak through the pipeline (reminders). ``keep_turns``
    keeps your turns for review this run, whatever ``[stt] keep_turns`` says.
    """
    config = config or load_config()
    try:
        asyncio.run(_run(config, announcer, keep_turns))
    except KeyboardInterrupt:
        print("\nNandi (Pipecat) stopped.")
