"""Local second-pass Hindi/English recognition for the English Parakeet pipeline.

The Swift checkpoint writes Roman Hindi under Whisper's English language token.
Only model assets already on disk are used. No enrollment, network or saved audio.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from .. import hinglish
from ..logging_setup import get_logger
from .asr import RATE, to_float
from .diagnostics import NO_SPEECH_RMS, audio_stats
from .transcript_filter import phantom_reason, weak_segment

log = get_logger("nandi.voice.mixed")
DEFAULT_MODEL = "models/whisper/hinglish-swift"


def model_path(config) -> Path:
    return config.resolve_path(config.get("voice", "stt", "hinglish_model", default=DEFAULT_MODEL))


def installed(path: Path) -> bool:
    return all((path / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json"))


def usable(text: str, score: float) -> bool:
    """Prefer clarification for uncertain conversation, repetitions and incomplete commands."""
    if not text or not hinglish.is_hinglish(text) or phantom_reason(text):
        return False
    words = hinglish.normalized(text)
    if re.search(r"\b(.+?\b)(?:\s+\1){2,}", words):
        return False
    if hinglish.negated_action(text):
        return True  # can only cancel or decline, never authorize
    # Don't let a speculative second pass answer an outstanding confirmation.
    from ..orchestrator.orchestrator import _yes_no
    if _yes_no(text) is not None:
        return False
    if not score >= -0.45:
        return False
    if hinglish.command(text) or hinglish.time_only(text):
        return True
    if re.fullmatch(r"(?:kya haal hai|kaise ho|kahaa?n ho(?: tum)?|kidhar ho|suno|so jao|uth jao)", words):
        return True
    return score >= -0.20 and len(words.split()) >= 3


class MixedSpeech:
    """Load on the first doubtful addressed turn and reuse the CPU recognizer."""

    def __init__(self, path: Path, threads: int = 4):
        self.path = path
        self.threads = threads
        self._model = None
        self._lock = threading.Lock()
        self.available = installed(path)

    def transcribe(self, audio: bytes) -> str:
        if (not self.available or not RATE <= len(audio) <= RATE * 60
                or audio_stats(audio).get("rms", 0) < NO_SPEECH_RMS):
            return ""
        with self._lock:
            try:
                if self._model is None:
                    from faster_whisper import WhisperModel
                    self._model = WhisperModel(str(self.path), device="cpu", compute_type="int8",
                                               cpu_threads=self.threads, local_files_only=True)
                result, _ = self._model.transcribe(
                    to_float(audio), language="en", task="transcribe", beam_size=4,
                    temperature=0.0, without_timestamps=True, condition_on_previous_text=False,
                    max_new_tokens=128)
                segments = list(result)
            except Exception:
                log.warning("Local Hinglish recognition unavailable", exc_info=True)
                self.available = False
                return ""
        # Dropping one segment could discard a negation or a name.
        if not segments or any(s.no_speech_prob >= 0.4 or weak_segment(s.avg_logprob, s.compression_ratio)
                               for s in segments):
            return ""
        text = " ".join(s.text.strip() for s in segments).strip()
        return text if usable(text, min(s.avg_logprob for s in segments)) else ""
