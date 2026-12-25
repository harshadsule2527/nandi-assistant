"""Nandi's speech-to-text services for the Pipecat pipeline (``[voice.stt] engine``; the
recognisers themselves are in ``asr.py``).

* ``NandiWhisperSTT``: Pipecat's Whisper service, plus dropping segments Whisper itself
  rates as a failed decode (very low confidence, or text repeating itself).
* ``SherpaSegmentedSTT``: an offline sherpa-onnx model (Parakeet) transcribing each
  stretch of speech once voice detection says it ended.
* ``SherpaStreamingSTT``: a streaming sherpa-onnx model (Nemotron) transcribing while
  you talk: partial text as you go, which also lets you interrupt Nandi mid-sentence, and
  the final text a moment after you stop.

All three drop a transcript that is only a stock subtitle line or one phrase looped
(``transcript_filter``), logged as ``dropped transcript``. All three can also check whether
the speech is your voice (``OwnerCheck``): to wake on it, and, once you have woken Nandi, to
drop speech in other voices (the TV, other people) so that only you are answered. And all
three can keep your turns (``stt.turns.TurnKeeper``, ``[stt] keep_turns``): the audio as the
recogniser got it and what it heard, saved after the turn is passed on, for
``nandi stt review``.

Importing this module needs pipecat (the Python 3.12 venv).
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncGenerator, Callable

import numpy as np
from pipecat.frames.frames import (
    ErrorFrame,
    Frame,
    InterimTranscriptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    StartFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import SegmentedSTTService, STTService
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.utils.time import time_now_iso8601
from pipecat.utils.tracing.service_decorators import traced_stt
from pipecat.utils.types import assert_given

from ..logging_setup import get_logger
from ..stt.turns import TurnKeeper
from .asr import RATE, ASRConfig, LanguageGuard, SherpaOfflineRecognizer, SherpaStreamingRecognizer
from .diagnostics import (
    audio_stats,
    emit_empty_outcome,
    emit_voice_outcome,
    frame_detail,
    tag_frame,
)
from .speaker import OWNER
from .hindi_recovery import Clarification, ctc_path
from .mixed_speech import MixedSpeech, apply_names, model_path, needs_number_check, verifier_path
from .transcript_filter import phantom_reason, weak_segment

log = get_logger("nandi.voice.stt")


def _discard_check(check: asyncio.Future | None) -> None:
    """Cancel or consume any exception on an abandoned OwnerCheck future."""
    if check is None:
        return
    if not check.done():
        check.cancel()

        def _swallow(f: asyncio.Future) -> None:
            try:
                if not f.cancelled():
                    f.exception()
            except Exception:  # noqa: BLE001
                pass

        check.add_done_callback(_swallow)
    elif not check.cancelled():
        try:
            check.exception()
        except Exception:  # noqa: BLE001
            pass


class OwnerCheck:
    """Scores a stretch of speech against your voice profile (in a thread, alongside the
    transcription) and marks its transcript ``user_id = "owner"`` when it is you.

    ``wanted()``: whether to score at all (Nandi asleep, or awake for you; not while a guest
    has woken it). ``only_owner()``: whether a transcript that isn't you is dropped (Nandi
    awake for you); ``apply`` then says not to pass it on."""

    def __init__(self, verifier, threshold: float, wanted: Callable[[], bool] = lambda: True,
                 only_owner: Callable[[], bool] = lambda: False):
        self.verifier = verifier
        self.threshold = threshold
        self.wanted = wanted
        self.only_owner = only_owner

    def start(self, audio: bytes) -> asyncio.Future | None:
        if not self.wanted():
            return None
        return asyncio.ensure_future(asyncio.to_thread(self.verifier.score, audio))

    async def apply(self, frame: TranscriptionFrame, check: asyncio.Future | None) -> bool:
        """Mark ``frame`` as yours if it is; False when it must be dropped instead."""
        mine = False
        if check is not None:
            try:
                score = await check
            except Exception:  # noqa: BLE001 - speaker check failure must never crash STT
                log.exception("voice check failed; treating speech as unverified")
                score = 0.0
            else:
                mine = score >= self.threshold
                tag_frame(frame, score=score)   # the wake gate reports it (voice/diagnostics.py)
                log.info("voice check", extra={"score": round(score, 3), "yours": mine,
                                               "heard": frame.text.strip()[:80]})
        if mine:
            frame.user_id = OWNER
            return True
        if self.only_owner():
            # Unscored speech (it began while a guest had Nandi awake) can't be shown to be
            # yours either, so it is dropped too.
            log.info("ignored speech that isn't your voice",
                     extra={"heard": frame.text.strip()[:80]})
            try:
                emit_voice_outcome("speaker_below_threshold",
                                   {**frame_detail(frame), "transcript_len": len(frame.text)})
            except Exception:  # noqa: BLE001
                log.debug("could not report the voice outcome", exc_info=True)
            return False
        return True


def _keeping(keeper: TurnKeeper | None, frame: TranscriptionFrame) -> bool:
    """Whether to keep this turn: asked when it's passed on (who Nandi was listening to
    then), saved after."""
    return keeper is not None and keeper.wanted(frame.user_id)


async def _keep(keeper: TurnKeeper, audio: bytes, text: str) -> None:
    await asyncio.to_thread(keeper.save, audio, text)


def _drop(text: str) -> bool:
    reason = phantom_reason(text)
    if reason:
        log.info("dropped transcript", extra={"reason": reason, "heard": text[:80]})
    return bool(reason)


# -- Whisper ------------------------------------------------------------------------------

class NandiWhisperSTT(WhisperSTTService):
    def __init__(self, *, owner: OwnerCheck | None = None, keeper: TurnKeeper | None = None,
                 **kwargs):
        super().__init__(**kwargs)
        self._owner = owner
        self._keeper = keeper

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        if not self._model:
            yield ErrorFrame("Whisper model not available")
            return

        check = self._owner.start(audio) if self._owner else None
        try:
            await self.start_processing_metrics()
            samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
            language = assert_given(self._settings.language)
            hotwords = assert_given(self._settings.hotwords)
            initial_prompt = assert_given(self._settings.initial_prompt)
            no_speech_max = assert_given(self._settings.no_speech_prob)
            model = self._model

            def transcribe():
                # A lazy generator that decodes as it is consumed: consume it in this thread.
                segments, _ = model.transcribe(samples, language=language, hotwords=hotwords,
                                               initial_prompt=initial_prompt)
                return list(segments)

            segments = await asyncio.to_thread(transcribe)
            kept: list[str] = []
            for seg in segments:
                if no_speech_max is not None and seg.no_speech_prob >= no_speech_max:
                    continue
                if weak_segment(seg.avg_logprob, seg.compression_ratio):
                    log.info("dropped transcript", extra={
                        "reason": "low confidence", "heard": seg.text.strip()[:80],
                        "avg_logprob": round(seg.avg_logprob, 2),
                        "compression_ratio": round(seg.compression_ratio, 2)})
                    continue
                kept.append(seg.text.strip())
            text = " ".join(t for t in kept if t)
            await self.stop_processing_metrics()

            if not text or _drop(text):
                emit_empty_outcome(audio)
                return
            frame = TranscriptionFrame(text, self._user_id, time_now_iso8601(), language)
            tag_frame(frame, transcript_len=len(text), **audio_stats(audio))
            keep = await self._owner.apply(frame, check) if self._owner else True
            check = None
            if not keep:
                return
            keep_turn = _keeping(self._keeper, frame)
            await self._handle_transcription(text, True, language)
            yield frame
            if keep_turn:
                await _keep(self._keeper, audio, text)
        finally:
            _discard_check(check)


# -- sherpa-onnx, offline (Parakeet) ------------------------------------------------------

class SherpaSegmentedSTT(SegmentedSTTService):
    def __init__(self, *, recognizer: SherpaOfflineRecognizer, owner: OwnerCheck | None = None,
                 keeper: TurnKeeper | None = None, guard: LanguageGuard | None = None,
                 addressed: Callable[[bool], bool] | None = None, wake_retry: bool = False,
                 mixed: MixedSpeech | None = None, names: dict[str, str] | None = None, **kwargs):
        super().__init__(settings=STTSettings(model=recognizer.cfg.model,
                                              language=recognizer.cfg.language or "en"),
                         **kwargs)
        self._rec = recognizer
        self._guard = guard
        self._addressed = addressed
        self._wake_retry = wake_retry
        self._mixed = mixed
        self._names = names or {}
        self._owner = owner
        self._keeper = keeper

    @property
    def wants_wav_segments(self) -> bool:
        return False   # raw 16-bit PCM, read directly

    def can_generate_metrics(self) -> bool:
        return True

    @traced_stt
    async def _handle_transcription(self, transcript: str, is_final: bool, language=None):
        pass

    def _retry_wake(self, audio: bytes, text: str, confidence: float | None) -> str:
        try:
            return self._guard.recover_wake(self._rec, audio, text, confidence)
        except Exception:
            log.warning("Wake retry unavailable", exc_info=True)
            self._wake_retry = False
            return ""

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        check = self._owner.start(audio) if self._owner else None
        try:
            await self.start_processing_metrics()
            if self._guard:
                text, confidence = await asyncio.to_thread(self._rec.transcribe_scored, audio)
            else:
                text, confidence = await asyncio.to_thread(self._rec.transcribe, audio), None
            await self.stop_processing_metrics()
            if text and _drop(text):
                emit_empty_outcome(audio)
                return
            frame = TranscriptionFrame(text, self._user_id, time_now_iso8601())
            tag_frame(frame, transcript_len=len(text), **audio_stats(audio))
            keep = await self._owner.apply(frame, check) if self._owner else True
            check = None
            if not keep:
                return
            if (self._wake_retry and self._guard and self._addressed
                    and not self._addressed(frame.user_id == OWNER)):
                wake = await asyncio.to_thread(self._retry_wake, audio, text, confidence)
                if wake and not self._addressed(frame.user_id == OWNER):
                    frame.text = text = wake
                    tag_frame(frame, transcript_len=len(text))
            def listening():
                return self._addressed is None or self._addressed(frame.user_id == OWNER)

            if self._guard and (listening() or self._guard.has_wake_phrase(text)):
                doubtful = await asyncio.to_thread(self._guard.uncertain, text, confidence, audio)
                repair = self._mixed and needs_number_check(text)
                if doubtful or repair:
                    # An uncertain wake + command must not start a session while asleep.
                    if not listening():
                        emit_voice_outcome("unsupported_language", audio_stats(audio))
                        return
                    alternate = await asyncio.to_thread(self._mixed.transcribe, audio, text) if self._mixed else ""
                    if not listening() or (self._owner and self._owner.only_owner() and frame.user_id != OWNER):
                        return
                    if isinstance(alternate, Clarification):
                        yield LLMFullResponseStartFrame()
                        yield LLMTextFrame(alternate.message)
                        yield LLMFullResponseEndFrame()
                        return
                    if repair and not alternate:
                        alternate = text  # preserve the targeted clarification, never an action
                    if not alternate:
                        emit_voice_outcome("unsupported_language", audio_stats(audio))
                        yield LLMFullResponseStartFrame()
                        languages = "Hindi or English" if self._mixed and self._mixed.available else "English"
                        yield LLMTextFrame(f"I couldn't understand that clearly. Please repeat it in {languages}.")
                        yield LLMFullResponseEndFrame()
                        return
                    frame.text = text = alternate
                    tag_frame(frame, transcript_len=len(text))
                if self._names and self._mixed:
                    frame.text = text = apply_names(text, self._names)
                    tag_frame(frame, transcript_len=len(text))
            if not text:
                emit_empty_outcome(audio)
                return
            keep_turn = _keeping(self._keeper, frame)
            await self._handle_transcription(text, True)
            yield frame
            if keep_turn:
                await _keep(self._keeper, audio, text)
        finally:
            _discard_check(check)


# -- sherpa-onnx, streaming (Nemotron) ------------------------------------------------------

_MAX_SEGMENT_BYTES = 60 * RATE * 2     # cap single-turn buffer at 60 s (~1.9 MB)


class SherpaStreamingSTT(STTService):
    """A session opens when voice detection hears speech (fed the last ``preroll_secs`` of
    audio, so the first syllable isn't lost) and is fed every mic frame until voice
    detection says the speech ended; then it is flushed for the final text. Between
    stretches of speech nothing is decoded."""

    def __init__(self, *, recognizer: SherpaStreamingRecognizer, owner: OwnerCheck | None = None,
                 keeper: TurnKeeper | None = None, preroll_secs: float = 0.5, **kwargs):
        super().__init__(settings=STTSettings(model=recognizer.cfg.model,
                                              language=recognizer.cfg.language or None),
                         ttfs_p99_latency=0.5, **kwargs)
        self._rec = recognizer
        self._owner = owner
        self._keeper = keeper
        self._preroll: deque[bytes] = deque()
        self._preroll_bytes = 0
        self._preroll_max = int(preroll_secs * RATE) * 2
        self._session = None
        self._segment = bytearray()
        self._pending = bytearray()           # audio not fed yet (fed in ~80 ms batches)
        self._batch_bytes = int(0.08 * RATE) * 2

    def can_generate_metrics(self) -> bool:
        return True

    @traced_stt
    async def _handle_transcription(self, transcript: str, is_final: bool, language=None):
        pass

    async def start(self, frame: StartFrame):
        await super().start(frame)
        if self.sample_rate != RATE:
            raise ValueError(f"the streaming recogniser needs {RATE} Hz audio, "
                             f"the pipeline gives {self.sample_rate}")

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        if self._session is None:
            self._preroll.append(audio)
            self._preroll_bytes += len(audio)
            while self._preroll_bytes > self._preroll_max and len(self._preroll) > 1:
                self._preroll_bytes -= len(self._preroll.popleft())
            return
        if len(self._segment) < _MAX_SEGMENT_BYTES:
            room = _MAX_SEGMENT_BYTES - len(self._segment)
            self._segment += audio[:room]
        self._pending += audio
        if len(self._pending) < self._batch_bytes:
            return
        chunk, self._pending = bytes(self._pending), bytearray()
        session = self._session
        changed = await asyncio.to_thread(session.feed, chunk)
        if changed and session.text and session is self._session:
            yield InterimTranscriptionFrame(session.text, self._user_id, time_now_iso8601())

    async def _handle_vad_user_started_speaking(self, frame: VADUserStartedSpeakingFrame):
        await super()._handle_vad_user_started_speaking(frame)
        if self._session is not None:      # a stop went missing: finish the old one first
            await self._finish()
        self._session = self._rec.session()
        self._segment = bytearray(b"".join(self._preroll))
        self._pending = bytearray(self._segment)
        self._preroll.clear()
        self._preroll_bytes = 0

    async def _handle_vad_user_stopped_speaking(self, frame: VADUserStoppedSpeakingFrame):
        await super()._handle_vad_user_stopped_speaking(frame)
        await self._finish()

    async def _finish(self) -> None:
        session, self._session = self._session, None
        if session is None:
            return
        segment, self._segment = bytes(self._segment), bytearray()
        pending, self._pending = bytes(self._pending), bytearray()
        check = self._owner.start(segment) if self._owner else None
        try:
            started = time.perf_counter()
            if pending:
                await asyncio.to_thread(session.feed, pending)
            text = await asyncio.to_thread(session.finish)
            log.debug("streaming transcript finished",
                      extra={"ms": round(1000 * (time.perf_counter() - started))})
            if not text or _drop(text):
                emit_empty_outcome(segment)
                return
            out = TranscriptionFrame(text, self._user_id, time_now_iso8601(), finalized=True)
            tag_frame(out, transcript_len=len(text), **audio_stats(segment))
            keep = await self._owner.apply(out, check) if self._owner else True
            check = None
            if not keep:
                return
            keep_turn = _keeping(self._keeper, out)
            await self._handle_transcription(text, True)
            await self.push_frame(out)
            if keep_turn:
                await _keep(self._keeper, segment, text)
        except Exception as exc:  # noqa: BLE001 - one bad stretch mustn't stop the pipeline
            log.exception("streaming transcription failed")
            await self.push_error(f"{self}: transcription failed: {exc}", exception=exc)
        finally:
            _discard_check(check)


# -- choosing one ----------------------------------------------------------------------------

def build_stt(config, owner: OwnerCheck | None = None,
              app_names: Callable[[], list[str]] | None = None,
              keeper: TurnKeeper | None = None, addressed: Callable[[bool], bool] | None = None):
    """The speech-to-text service ``[voice.stt]`` asks for. ``app_names`` (Nandi's app index)
    is listened for harder when ``[voice.stt] hotwords_apps`` is on. ``keeper`` keeps your
    turns for ``nandi stt review``."""
    cfg = ASRConfig.from_config(config)
    if cfg.engine == "whisper":
        return NandiWhisperSTT(
            owner=owner, keeper=keeper, device="cpu", compute_type=cfg.compute_type,
            settings=WhisperSTTService.Settings(
                model=cfg.model, language=cfg.language or None, hotwords=cfg.hotwords or None))
    from .asr import make_recognizer

    log.info("loading speech recogniser", extra={"engine": cfg.engine, "model": cfg.model})
    recognizer = make_recognizer(cfg, extra_hotwords=app_names)
    if cfg.streaming:
        return SherpaStreamingSTT(recognizer=recognizer, owner=owner, keeper=keeper)
    guard = None
    if cfg.language == "en" and config.get("voice", "stt", "language_guard", default=True):
        from ..stt.wake import wake_phrases
        guard = LanguageGuard(config.resolve_path("models/whisper/tiny"), wake_phrases(config))
    mixed = None
    names = config.get("voice", "stt", "hinglish_names", default={})
    if guard and config.get("voice", "stt", "hinglish", default=True):
        mixed = MixedSpeech(model_path(config), cfg.threads, verifier_path(config), names, ctc_path(config))
    return SherpaSegmentedSTT(recognizer=recognizer, owner=owner, keeper=keeper, guard=guard,
                              addressed=addressed, mixed=mixed,
                              names=names,
                              wake_retry=config.get("voice", "stt", "wake_retry", default=True))
