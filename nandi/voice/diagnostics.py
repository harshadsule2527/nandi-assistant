"""Why did Nandi (not) answer? One small event per voice turn outcome.

Before this, a missed wake phrase left no trace: the owner could not tell a muted mic from an empty
transcript or a speaker score just under the threshold, so the fix could not be chosen from evidence.
Each event carries only numbers (no audio, no transcript text) so it is safe to store and show on the
dashboard home page. Emitting must never break or slow a turn, so every failure is logged and dropped.
"""
from __future__ import annotations

import time
from typing import Any

from ..logging_setup import get_logger
from ..observability import emit_event
from ..redact import redact_value

log = get_logger("nandi.voice.diagnostics")

# Why a voice turn did or did not reach the assistant. Order is the order of the pipeline.
OUTCOME_KINDS: tuple[str, ...] = (
    "no_speech",                # VAD heard nothing usable
    "empty_transcript",         # speech segment, recogniser returned no text
    "no_wake_phrase",           # text present, no wake phrase while asleep
    "speaker_below_threshold",  # wake phrase heard, voice score under the threshold
    "muted",                    # mic mute on
    "device_stalled",           # mic stopped delivering audio
    "unsupported_language",     # low-confidence or non-English turn
    "woke",                     # accepted: Nandi woke / answered
)

EVENT_KIND = "voice.outcome"


def _number(value: Any, digits: int = 3) -> float | int | None:
    """Coerce to a plain number, or None. Bools and NaN are not measurements."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN
        return None
    return round(num, digits)


def build_payload(kind: str, detail: dict | None = None) -> dict:
    """The stored payload: {kind, ts, vad_ms, rms, transcript_len, score?}.

    Only whitelisted numeric fields are copied from `detail`, so a caller passing the transcript
    by mistake cannot leak it into the event.
    """
    detail = detail or {}
    payload: dict[str, Any] = {
        "kind": kind,
        "ts": time.time(),
        "vad_ms": _number(detail.get("vad_ms"), 0),
        "rms": _number(detail.get("rms"), 1),
        "transcript_len": _number(detail.get("transcript_len"), 0),
    }
    score = _number(detail.get("score"))
    if score is not None:
        payload["score"] = score
    return payload


SAMPLE_RATE = 16000
# Below this RMS (16-bit units) a stretch that gave no text counts as "no speech" rather than an
# "empty transcript". A first guess, not measured: task 3.4 (live session) will show where speech
# really starts, and it is the only thing deciding between those two labels.
NO_SPEECH_RMS = 30.0


def audio_stats(audio: bytes) -> dict:
    """{vad_ms, rms} of 16-bit mono PCM at 16 kHz. Never raises; {} when unreadable."""
    try:
        import numpy as np

        samples = np.frombuffer(audio, dtype=np.int16)
        if samples.size == 0:
            return {"vad_ms": 0, "rms": 0.0}
        rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
        return {"vad_ms": 1000.0 * samples.size / SAMPLE_RATE, "rms": rms}
    except Exception:  # noqa: BLE001
        return {}


def tag_frame(frame: Any, **detail: Any) -> None:
    """Attach numbers to a transcription frame so the wake gate can report them. Never raises."""
    try:
        old = getattr(frame, "nandi_voice", None) or {}
        frame.nandi_voice = {**old, **detail}
    except Exception:  # noqa: BLE001
        pass


def frame_detail(frame: Any) -> dict:
    try:
        return dict(getattr(frame, "nandi_voice", None) or {})
    except Exception:  # noqa: BLE001
        return {}


def emit_empty_outcome(audio: bytes) -> None:
    """The recogniser returned nothing (or only a filtered phantom line) for this stretch."""
    try:
        stats = audio_stats(audio)
        kind = "no_speech" if stats.get("rms", 0.0) < NO_SPEECH_RMS else "empty_transcript"
        emit_voice_outcome(kind, {**stats, "transcript_len": 0})
    except Exception:  # noqa: BLE001
        log.debug("voice outcome emit failed", exc_info=True)


LABELS: dict[str, str] = {
    "no_speech": "no speech heard",
    "empty_transcript": "speech heard, no words recognised",
    "no_wake_phrase": "heard words, no wake phrase",
    "speaker_below_threshold": "voice not recognised as yours",
    "muted": "microphone muted",
    "device_stalled": "microphone stopped sending sound",
    "unsupported_language": "language not understood",
    "woke": "woke up",
}

_latest: dict | None = None   # the newest outcome in this process, for the terminal line


def latest_outcome() -> dict | None:
    return _latest


def terminal_cause() -> str:
    """The newest cause in words for the [listening]/[asleep] line, or "" when none yet."""
    try:
        got = _latest
        return LABELS.get(got["kind"], "") if got else ""
    except Exception:  # noqa: BLE001
        return ""


def emit_voice_outcome(kind: str, detail: dict | None = None) -> None:
    """Record one voice outcome for the dashboard and logs. Never raises."""
    global _latest
    try:
        if kind not in OUTCOME_KINDS:
            log.warning("unknown voice outcome kind", extra={"kind": str(kind)[:40]})
            return
        payload = redact_value(build_payload(kind, detail))
        _latest = payload
        emit_event(EVENT_KIND, "voice", status="ok" if kind == "woke" else "info",
                   summary=kind, details=payload, trace_id="", span_id="")
        log.debug("voice outcome", extra=payload)
    except Exception:  # noqa: BLE001
        log.debug("voice outcome emit failed", exc_info=True)
