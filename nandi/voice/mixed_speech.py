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
from .asr import ASRConfig, RATE, SherpaStreamingRecognizer, model_files, to_float
from .diagnostics import NO_SPEECH_RMS, audio_stats
from .hindi_recovery import RETRY_HINTS, Clarification, HindiCTC, family_call, water_conflict
from .transcript_filter import phantom_reason, weak_segment

log = get_logger("nandi.voice.mixed")
DEFAULT_MODEL = "models/whisper/hinglish-swift"


def model_path(config) -> Path:
    return config.resolve_path(config.get("voice", "stt", "hinglish_model", default=DEFAULT_MODEL))


def installed(path: Path) -> bool:
    return all((path / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json"))


def verifier_path(config) -> Path | None:
    folder = config.get("voice", "stt", "hinglish_verifier", default="")
    if not folder:
        return None
    path = config.resolve_path(folder)
    try:
        model_files(path)
    except (OSError, ValueError):
        return None
    return path


def needs_number_check(text: str) -> bool:
    # An English decoder can be confident in a non-number before "minute baad".
    request = hinglish.reminder(text)
    if not request or not request.question:
        return False
    t = hinglish.normalized(text)
    return bool(re.match(r"^(?:(?:nandi|zara|please|mujhe) )*[a-z]+ (?:minutes?|ghant[ae]) (?:baad|mein) "
                         r".+ (?:yaad|yad|yaar) ", t))


def _recipient(task: str) -> str:
    name, sep, rest = hinglish.normalized(task).partition(" ko ")
    return name if sep and re.search(r"\b(?:call|phone|message|mail|email|text|whatsapp|bhej\w*)\b", rest) else ""


def apply_names(text: str, names: dict[str, str]) -> str:
    """Only an exact, user-specified spelling before 'ko' in a complete reminder."""
    if not isinstance(names, dict) or not names or not (request := hinglish.reminder(text)) or request.question:
        return text
    recipient = _recipient(request.task)
    if not recipient:
        return text
    matches = {v.strip() for k, v in names.items() if isinstance(v, str)
               and hinglish.normalized(k) == recipient}
    if len(matches) != 1:
        return text
    name = matches.pop()
    if not re.fullmatch(r"[A-Za-z]+(?:[ '-][A-Za-z]+)*", name) or hinglish.is_hinglish(name):
        return text
    head, sep, tail = text.partition(request.task)
    if not sep:
        return text
    changed = name + " " + " ".join(request.task.split()[len(recipient.split()):])
    proposed = head + changed + tail
    check = hinglish.reminder(proposed)
    return proposed if check and check.task == changed and check.when == request.when else text


def _details_match(task: str, other: str) -> bool:
    from .hindi_text import name_key

    if name_key(_recipient(task)) != name_key(_recipient(other)):
        return False

    def amounts(phrase):
        words = hinglish.normalized(phrase).split()
        values = []
        for word in words:
            if any(c.isdecimal() for c in word):
                values.append(word.replace(",", ""))
            elif word not in {"do", "to"} and (n := hinglish.number([word])):
                values.append(str(n))
        return values

    return amounts(task) == amounts(other)


def choose_transcript(primary: str, swift: str, hindi: str) -> str:
    """Recover a time only when the recognizers agree on names and explicit numbers."""
    if hinglish.negated_action(primary) or hinglish.negated_action(hindi):
        return ""
    repair = needs_number_check(primary)
    if hinglish.negated_action(swift):
        return swift if not hindi and not repair else ""
    if phantom_reason(hindi):
        hindi = ""
    original = hinglish.reminder(primary)
    other = hinglish.reminder(swift)
    candidate = hinglish.reminder(hindi)
    if candidate and candidate.question and other and not other.question:
        return ""  # the verifier heard a reminder but lost a required detail
    if original and original.question and not repair:
        return ""  # do not fill a missing recipient or task from one speculative pass
    if original and not original.question:
        for alternate in (other, candidate):
            if alternate and not alternate.question:
                if original.when != alternate.when or not _details_match(original.task, alternate.task):
                    return ""
        if not other and not candidate:
            return ""
    if repair:
        # The primary supplied a task but lost its duration. Require two independent
        # decodes of the interval and keep that loss away from ordinary tool routing.
        if not (other and candidate and other.when.startswith("in ") and other.when == candidate.when):
            return ""
        task = re.split(r"\b(?:baad|mein)\b", hinglish.normalized(primary), maxsplit=1)[-1].strip()
        if not _details_match(task, other.task):
            return ""
    if candidate and candidate.task:
        if not (original or other):
            return ""
        if other and not other.question:
            if other.when != candidate.when or not _details_match(other.task, candidate.task):
                return ""
        if candidate.when and (not other or other.question or other.when == candidate.when):
            # Keep the Roman spelling of a person when both decoders agree.
            if other and _recipient(other.task) and other.when == candidate.when:
                return swift
            return hindi
    if not swift and not original and hinglish.command(hindi) == "latest news":
        return hindi
    return swift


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
    if hinglish.command(text) or hinglish.time_only(text) or hinglish.attention_phrase(text):
        return True
    if re.fullmatch(r"(?:kya haal hai|kaise ho|kahaa?n ho(?: tum)?|kidhar ho|suno|so jao|uth jao)", words):
        return True
    return score >= -0.20 and len(words.split()) >= 3


class MixedSpeech:
    """Load on the first doubtful addressed turn and reuse the CPU recognizer."""

    def __init__(self, path: Path, threads: int = 4, verifier: Path | None = None,
                 names: dict[str, str] | None = None, ctc: Path | None = None):
        self.path = path
        self.threads = threads
        self.verifier = verifier
        self.ctc = ctc
        self._ctc = None
        # Only this optional Hindi pass gets personal vocabulary. The English and
        # wake recognizers must retain their existing vocabulary and scoring.
        self.names = names if isinstance(names, dict) else {}
        self._hindi = None
        self._model = None
        self._lock = threading.Lock()
        self._swift = installed(path)
        self.available = self._swift or verifier is not None

    def transcribe(self, audio: bytes, primary: str = "") -> str | Clarification:
        if (not self.available or not RATE <= len(audio) <= RATE * 60
                or audio_stats(audio).get("rms", 0) < NO_SPEECH_RMS):
            return ""
        if hinglish.negated_action(primary):
            return ""
        swift = self._decode_swift(audio) if self._swift else ""
        hindi = ""
        if self.verifier and (not swift or hinglish.reminder(swift) or hinglish.negated_action(swift)
                              or needs_number_check(primary)):
            with self._lock:
                try:
                    if self._hindi is None:
                        hints = [n for n in self.names if re.fullmatch(r"[A-Za-z\u0900-\u097f '-]{1,60}", n)]
                        cfg = ASRConfig("sherpa-streaming", str(self.verifier), threads=self.threads,
                                        language="hi-IN", hotwords=",".join(hints[:64]))
                        self._hindi = SherpaStreamingRecognizer(cfg, retry_hints=RETRY_HINTS, retry_score=2.3)
                    hindi = self._hindi.transcribe(audio)
                except Exception:
                    log.warning("Hindi verification unavailable", exc_info=True)
                    self.verifier = None
                    self.available = self._swift
        chosen = choose_transcript(primary, swift, hindi)
        if (chosen or not self.verifier or len(audio) > RATE * 12 or hinglish.reminder(primary)
                or hinglish.negated_action(hindi) or phantom_reason(hindi)):
            return chosen
        if swift:
            if hinglish.negated_action(swift) and "yaad" in hinglish.normalized(hindi).split():
                return water_conflict(swift, hindi, self._independent(audio)) or ""
            return ""
        if re.search(r"\b(?:call|phone) karna\b", hinglish.normalized(hindi)) and re.search(
                r"\d|\b(?:no|not|never|don['’]?t|remind|reminder|call|phone|today|tomorrow)\b", primary, re.I):
            return ""  # Never overwrite an explicit English task, number or negative.
        try:
            return self._recover_short(audio, hindi)
        except Exception:
            log.warning("Optional short Hindi retry unavailable", exc_info=True)
            return ""

    def _independent(self, audio: bytes) -> str:
        with self._lock:
            if not self.ctc:
                return ""
            try:
                if self._ctc is None:
                    self._ctc = HindiCTC(self.ctc, self.threads)
                return self._ctc.transcribe(audio)
            except Exception:
                log.warning("Local Hindi CTC check unavailable", exc_info=True)
                self.ctc = self._ctc = None
                return ""

    def _recover_short(self, audio: bytes, hindi: str) -> str:
        # The biased decode is never passed through to the general command parser.
        words = hinglish.normalized(hindi)
        if not words or hinglish.attention_phrase(hindi):
            with self._lock:
                retry = self._hindi.transcribe(audio, retry=True)
            if hinglish.attention_phrase(retry) and self._swift:
                heard = self._decode_swift(audio, hotwords="Mummy Papa Didi Bhai Nandi Leo call phone "
                                                          "yaad dilana uth jao suno")
                if hinglish.normalized(heard) == hinglish.normalized(retry):
                    return heard
        call = re.search(r"\b(?:call|phone) karna\b", words)
        if not self.ctc or (not call and len(words.split()) > 4):
            return ""
        independent = self._independent(audio)
        if hinglish.negated_action(independent) or phantom_reason(independent):
            return ""
        if call:
            with self._lock:
                retry = self._hindi.transcribe(audio, retry=True)
            return family_call(hindi, retry, independent)
        if self._swift and hinglish.normalized(independent).endswith(" kaam hai"):
            heard = self._decode_swift(audio, initial_prompt="Nandi, suno. Mummy, Papa, Didi, Bhai, Leo. "
                                                           "Uth jao. Kahan ho?")
            if re.fullmatch(r"(?:uth jao|utho) kaam hai", hinglish.normalized(heard)):
                return heard
        return ""

    def _decode_swift(self, audio: bytes, **context) -> str:
        with self._lock:
            try:
                if self._model is None:
                    from faster_whisper import WhisperModel
                    self._model = WhisperModel(str(self.path), device="cpu", compute_type="int8",
                                               cpu_threads=self.threads, local_files_only=True)
                result, _ = self._model.transcribe(
                    to_float(audio), language="en", task="transcribe", beam_size=4,
                    temperature=0.0, without_timestamps=True, condition_on_previous_text=False,
                    max_new_tokens=128, **context)
                segments = list(result)
            except Exception:
                log.warning("Local Hinglish recognition unavailable", exc_info=True)
                self._swift = False
                self.available = self.verifier is not None
                return ""
        # Dropping one segment could discard a negation or a name.
        if not segments or any(s.no_speech_prob >= 0.4 or weak_segment(s.avg_logprob, s.compression_ratio)
                               for s in segments):
            return ""
        text = " ".join(s.text.strip() for s in segments).strip()
        return text if usable(text, min(s.avg_logprob for s in segments)) else ""
