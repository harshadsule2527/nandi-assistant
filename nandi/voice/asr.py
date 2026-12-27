"""Speech recognisers, shared by the Pipecat voice pipeline and ``nandi bench``.

``[voice.stt] engine`` picks one:

* ``"whisper"``: faster-whisper (``model`` is a size like ``base.en`` or a model folder).
  Transcribes each stretch of speech once it ends.
* ``"sherpa-offline"``: an offline transducer run by sherpa-onnx, such as NVIDIA's
  Parakeet TDT. Also transcribes each stretch once it ends, but far faster and more
  accurately than a small Whisper on the CPU.
* ``"sherpa-streaming"``: a streaming transducer run by sherpa-onnx, such as NVIDIA's
  Nemotron speech streaming. Transcribes *while* you talk, so the text is ready a
  moment after you stop, and partial text can interrupt Nandi mid-sentence.

A sherpa ``model`` is a folder holding ``encoder*.onnx``, ``decoder*.onnx``,
``joiner*.onnx`` and ``tokens.txt`` (the layout of the sherpa-onnx model releases).
Everything runs on the CPU, leaving the GPU to the language model. No Pipecat here.

Hotwords (sherpa only): ``[voice.stt] hotwords`` ("Nandi"), plus, with ``hotwords_apps``, the
names of the apps Nandi can open, are listened for harder (``HotwordSource``). They are handed
to sherpa-onnx with each stretch of speech, so a newly installed app is listened for from
the next sentence on, without reloading the model.

Blank penalty (sherpa only, ``[voice.stt] blank_penalty``): a transducer writes a "blank"
(nothing) for each moment it doesn't hear a word, and on a short burst of speech alone in
silence ("Hey Nandi", "yes") Parakeet's blanks can win outright, so the whole turn comes back
empty. Subtracting a little from the blank's score lets the words through.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..logging_setup import get_logger

if TYPE_CHECKING:
    import numpy as np

log = get_logger("nandi.voice.asr")

RATE = 16000
ENGINES = ("whisper", "sherpa-offline", "sherpa-streaming")
# sherpa-onnx's official model releases: a missing ``models/asr/sherpa-onnx-...`` folder is
# downloaded from here (as <folder name>.tar.bz2) the first time it is used.
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"


@dataclass(frozen=True)
class ASRConfig:
    engine: str
    model: str
    threads: int = 4
    language: str = "en"
    hotwords: str = ""              # comma separated words to listen harder for ("Nandi")
    hotwords_score: float = 1.5     # sherpa: how much harder (too high inserts them wrongly)
    hotwords_apps: bool = False     # sherpa: also the names of the apps Nandi can open
    blank_penalty: float = 0.0      # sherpa: less "heard nothing" on short speech (0 = off)
    compute_type: str = "int8"
    tail_secs: float = 0.8          # streaming: silence fed after speech to flush the last words

    @classmethod
    def from_config(cls, config) -> "ASRConfig":
        get = lambda key, default: config.get("voice", "stt", key, default=default)  # noqa: E731
        engine = str(get("engine", "whisper")).lower()
        if engine not in ENGINES:
            raise ValueError(f"[voice.stt] engine must be one of {', '.join(ENGINES)}, "
                             f"not {engine!r}")
        model = str(get("model", "base.en"))
        if engine != "whisper" or config.resolve_path(model).is_dir():
            model = str(config.resolve_path(model))
        language = str(get("language", "en") or "")
        if engine == "whisper" and language.lower() == "auto":
            language = ""  # faster-whisper requests detection via language=None
        return cls(engine=engine, model=model, threads=int(get("threads", 4)),
                   language=language, hotwords=str(get("hotwords", "") or ""),
                   hotwords_score=float(get("hotwords_score", 1.5)),
                   hotwords_apps=bool(get("hotwords_apps", True)),
                   blank_penalty=float(get("blank_penalty", 0.0)),
                   compute_type=str(get("compute_type", "int8")),
                   tail_secs=float(get("tail_secs", 0.8)))

    @property
    def streaming(self) -> bool:
        return self.engine == "sherpa-streaming"


def model_files(folder: str | Path) -> dict[str, str]:
    """The encoder, decoder, joiner and tokens of a sherpa-onnx transducer folder. Prefers
    the int8 files when a folder ships both."""
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"speech model folder not found: {folder}")

    def pick(part: str) -> str:
        found = sorted(folder.glob(f"{part}*.onnx"), key=lambda p: ("int8" not in p.name, p.name))
        if not found:
            raise FileNotFoundError(f"no {part}*.onnx in {folder}")
        return str(found[0])

    tokens = folder / "tokens.txt"
    if not tokens.exists():
        raise FileNotFoundError(f"no tokens.txt in {folder}")
    return {"encoder": pick("encoder"), "decoder": pick("decoder"), "joiner": pick("joiner"),
            "tokens": str(tokens)}


def ensure_model(folder: str | Path, progress=print) -> Path:
    """The sherpa model folder, downloading and unpacking it the first time when it is one
    of sherpa-onnx's released models (its name starts with ``sherpa-onnx-``)."""
    folder = Path(folder)
    if folder.is_dir():
        try:
            model_files(folder)
            return folder
        except FileNotFoundError:
            if any(folder.iterdir()):
                raise
            # Empty leftover directory: remove and re-download if it is a known release.
            folder.rmdir()
    name = folder.name
    if not name.startswith("sherpa-onnx-") or "/" in name or "\\" in name:
        raise FileNotFoundError(f"speech model folder not found: {folder}")
    from .. import privacy
    if privacy.active():
        raise FileNotFoundError(f"Local-only mode needs speech weights already installed in {folder}")
    import shutil
    import tarfile
    import tempfile
    import urllib.request

    folder.parent.mkdir(parents=True, exist_ok=True)
    url = f"{RELEASES}{name}.tar.bz2"
    progress(f"[downloading the speech model {name} (about 500 MB, once)...]")
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".download-") as tmp:
        archive = Path(tmp) / f"{name}.tar.bz2"
        with urllib.request.urlopen(url, timeout=60) as resp, open(archive, "wb") as out:
            shutil.copyfileobj(resp, out, length=1 << 20)
        unpacked = Path(tmp) / "unpacked"
        with tarfile.open(archive, "r:bz2") as tar:
            tar.extractall(unpacked, filter="data")   # refuses paths outside the folder
        inner = unpacked / name
        if not inner.is_dir():
            raise RuntimeError(f"{url} did not contain the folder {name}")
        model_files(inner)                              # complete before it goes in place
        inner.replace(folder)
    return folder


def _vocab(tokens_file: str | Path) -> set[str]:
    vocab = set()
    for line in Path(tokens_file).read_text(encoding="utf-8").splitlines():
        token = line.rsplit(" ", 1)[0] if " " in line else line
        if token:
            vocab.add(token)
    return vocab


def spell_hotwords(phrases: Iterable[str], vocab: set[str]) -> list[str]:
    """Each phrase spelled in the model's own tokens, as sherpa-onnx wants hotwords when the
    model ships no BPE vocabulary: every word split by longest match against the tokens
    ("Nandi" -> "\u2581N and i"). A phrase the tokens can't spell is left out."""
    longest = max((len(t) for t in vocab), default=1)
    lines = []
    for phrase in phrases:
        pieces: list[str] = []
        for word in phrase.split():
            rest = "\u2581" + word
            while rest:
                for size in range(min(longest, len(rest)), 0, -1):
                    if rest[:size] in vocab:
                        pieces.append(rest[:size])
                        rest = rest[size:]
                        break
                else:
                    pieces = []
                    break
            if not pieces:
                break
        if pieces:
            lines.append(" ".join(pieces))
    return lines


def hotword_lines(hotwords: str, tokens_file: str | Path) -> list[str]:
    """``hotwords`` ("Nandi, Notepad"), comma separated, spelled in ``tokens.txt``'s tokens."""
    return spell_hotwords((h.strip() for h in hotwords.split(",")), _vocab(tokens_file))


class HotwordSource:
    """What a sherpa recogniser listens harder for, in the form sherpa-onnx takes with each
    stream: phrases spelled in the model's tokens, joined with "/" ("\u2581N and i/\u2581No te p ad").

    ``fixed`` is ``[voice.stt] hotwords``; ``extra()`` returns more phrases each time it is
    called (the app names, which change when apps are installed). It must not block: it is
    called for every stretch of speech. The spelling is redone only when the list changes."""

    def __init__(self, fixed: str, tokens_file: str | Path,
                 extra: Callable[[], Iterable[str]] | None = None):
        self._vocab = _vocab(tokens_file)
        self._fixed = [p.strip() for p in fixed.split(",") if p.strip()]
        self._extra = extra
        self._names: tuple[str, ...] | None = None
        self._joined = "/".join(spell_hotwords(self._fixed, self._vocab))
        self.fixed = self._joined  # wake retries must not be biased towards an installed app
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        """Whether there is (or may later be) anything to listen for: then the recogniser
        decodes with beam search, which hotwords need."""
        return bool(self._joined) or self._extra is not None

    def scored(self, phrases: Iterable[str], score: float) -> str:
        """Spell a separate vocabulary for one stream, without changing the defaults."""
        return "/".join(f"{line} :{score}" for line in spell_hotwords(phrases, self._vocab))

    def current(self) -> str:
        if self._extra is None:
            return self._joined
        try:
            names = tuple(sorted({n.strip() for n in self._extra() if n and n.strip()}))
        except Exception:  # noqa: BLE001 - a broken app list must not stop recognition
            log.exception("could not read the extra hotwords; using the fixed ones")
            names = ()
        with self._lock:
            if names != self._names:
                fixed = {f.lower() for f in self._fixed}
                phrases = self._fixed + [n for n in names if n.lower() not in fixed]
                self._joined = "/".join(spell_hotwords(phrases, self._vocab))
                self._names = names
                log.info("hotwords updated", extra={"phrases": len(phrases)})
            return self._joined


def _hotwords(cfg: "ASRConfig", tokens: str,
              extra: Callable[[], Iterable[str]] | None) -> tuple[HotwordSource, dict]:
    """The recogniser's hotword source, and the options to build it with (beam search and
    the boost when there are hotwords, sherpa's faster greedy search when there are none),
    with the blank penalty either way."""
    source = HotwordSource(cfg.hotwords, tokens, extra if cfg.hotwords_apps else None)
    options = ({"decoding_method": "modified_beam_search", "hotwords_score": cfg.hotwords_score}
               if source.active else {})
    return source, {**options, "blank_penalty": cfg.blank_penalty}


def _create_stream(rec, hotwords: HotwordSource):
    current = hotwords.current() if hotwords.active else ""
    return rec.create_stream(current) if current else rec.create_stream()


def to_float(pcm: bytes | "np.ndarray") -> "np.ndarray":
    """16-bit PCM (bytes or an int16 array) or float audio -> float32 in [-1, 1]."""
    import numpy as np

    if isinstance(pcm, (bytes, bytearray, memoryview)):
        n = len(pcm) // 2 * 2
        return np.frombuffer(pcm[:n], dtype=np.int16).astype(np.float32) / 32768.0
    a = np.asarray(pcm)
    if a.dtype == np.int16:
        return a.astype(np.float32) / 32768.0
    return a.astype(np.float32, copy=False)


# -- recognisers that transcribe a whole stretch of speech ------------------------------

class WhisperRecognizer:
    """faster-whisper. ``transcribe_segments`` keeps Whisper's per-segment confidence,
    which ``transcript_filter.weak_segment`` judges."""

    streaming = False

    def __init__(self, cfg: ASRConfig):
        from faster_whisper import WhisperModel

        self.cfg = cfg
        from .. import privacy
        self._model = WhisperModel(cfg.model, device="cpu", compute_type=cfg.compute_type,
                                   local_files_only=privacy.active())

    def transcribe_segments(self, audio) -> list:
        segments, _ = self._model.transcribe(to_float(audio), language=self.cfg.language or None,
                                             hotwords=self.cfg.hotwords or None)
        return list(segments)

    def transcribe(self, audio) -> str:
        return " ".join(s.text.strip() for s in self.transcribe_segments(audio)).strip()


class SherpaOfflineRecognizer:
    streaming = False

    def __init__(self, cfg: ASRConfig, extra_hotwords: Callable[[], Iterable[str]] | None = None):
        import sherpa_onnx

        self.cfg = cfg
        files = model_files(cfg.model)
        self.hotwords, options = _hotwords(cfg, files["tokens"], extra_hotwords)
        self._rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            **files, num_threads=cfg.threads, sample_rate=RATE, model_type="nemo_transducer",
            **options)

    def transcribe(self, audio) -> str:
        return self.transcribe_scored(audio)[0]

    def transcribe_scored(self, audio) -> tuple[str, float | None]:
        """Text and mean token log probability, if the installed decoder supplies it."""
        stream = _create_stream(self._rec, self.hotwords)
        stream.accept_waveform(RATE, to_float(audio))
        self._rec.decode_stream(stream)
        result = stream.result
        scores = getattr(result, "ys_log_probs", None)
        confidence = sum(scores) / len(scores) if scores is not None and len(scores) else None
        return result.text.strip(), confidence

    def wake_candidates(self, samples):
        """Rescore only a possible wake, without the dynamic app vocabulary."""
        from scipy.signal import resample_poly

        fixed = self.hotwords.fixed
        for waveform in (resample_poly(samples, 9, 10), samples):
            if waveform is samples and self.hotwords.current() == fixed:
                break  # already tried the same audio and vocabulary
            stream = self._rec.create_stream(fixed) if fixed else self._rec.create_stream()
            stream.accept_waveform(RATE, waveform)
            self._rec.decode_stream(stream)
            yield stream.result.text.strip()


class LanguageGuard:
    """Check doubtful English decodes locally. The detector never supplies command text."""

    def __init__(self, model_dir: Path, phrases: list[str]):
        from .transcript_filter import normalize
        self._folder = model_dir
        self._phrases = phrases
        self._wake_only = {normalize(p) for p in phrases if normalize(p)}
        self._detector = None
        self._available = (model_dir / "model.bin").is_file()
        self._lock = threading.Lock()

    def _english_probability(self, audio) -> float | None:
        if not self._available:
            return None
        with self._lock:
            try:
                if self._detector is None:
                    from faster_whisper import WhisperModel
                    self._detector = WhisperModel(str(self._folder), device="cpu", compute_type="int8",
                                                  cpu_threads=4, local_files_only=True)
                _, _, scores = self._detector.detect_language(audio=to_float(audio))
                return dict(scores).get("en")
            except Exception:  # optional local weights may be absent or incomplete
                self._available = False
                log.warning("Language detector unavailable, using recognizer confidence only")
                return None

    def has_wake_phrase(self, text: str) -> bool:
        from ..stt.wake import wakes
        return wakes(text, self._phrases)

    def wake_only(self, text: str) -> bool:
        from .transcript_filter import normalize
        return normalize(text) in self._wake_only

    def recover_wake(self, recognizer, audio, text: str, confidence: float | None) -> str:
        """Only while idle. A retry can recover the name, never a command."""
        from .diagnostics import NO_SPEECH_RMS
        from .transcript_filter import phantom_reason

        if (not self._wake_only or len(text.split()) > 4 or self.has_wake_phrase(text)
                or (text and (confidence is None or confidence > -0.2 or phantom_reason(text)))):
            return ""
        samples = to_float(audio)
        if not 0.25 * RATE <= len(samples) <= 3.5 * RATE:
            return ""
        if float((samples ** 2).mean()) < (NO_SPEECH_RMS / 32768) ** 2:
            return ""
        return next((t for t in recognizer.wake_candidates(samples) if self.wake_only(t)), "")

    def uncertain(self, text: str, confidence: float | None, audio: bytes) -> bool:
        from .diagnostics import NO_SPEECH_RMS, audio_stats

        seconds = len(audio) / (RATE * 2)
        if seconds < 1 or (text and (confidence is None or confidence > -0.15)):
            return False
        if self.wake_only(text):
            return False
        if not text and audio_stats(audio).get("rms", 0) < NO_SPEECH_RMS:
            return False
        # For an already doubtful decode, a long segment can contain several
        # languages or speakers. A single language score cannot clear all of it.
        if text and (confidence <= -0.35 or seconds >= 5
                     or (seconds >= 3 and len(text.split()) <= seconds)):
            return True
        probability = self._english_probability(audio)
        if probability is None:
            return not text or confidence <= -0.22
        return probability < 0.25


# -- the streaming recogniser -------------------------------------------------------------

class SherpaStreamingRecognizer:
    """Feed audio as it arrives (``StreamingSession.feed``), read partial text as you go,
    and ``finish`` once the speech has ended."""

    streaming = True

    def __init__(self, cfg: ASRConfig, extra_hotwords: Callable[[], Iterable[str]] | None = None,
                 *, retry_hints: tuple[str, ...] = (), retry_score: float = 1.5):
        import sherpa_onnx

        self.cfg = cfg
        files = model_files(cfg.model)
        self.hotwords, options = _hotwords(cfg, files["tokens"], extra_hotwords)
        self._retry = self.hotwords.scored(retry_hints, retry_score) if retry_hints else ""
        if self._retry:
            options["decoding_method"] = "modified_beam_search"
        self._rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            **files, num_threads=cfg.threads, sample_rate=RATE, **options)
        self._lock = threading.Lock()   # one decode at a time (sessions may share threads)

    def session(self, *, retry: bool = False) -> "StreamingSession":
        stream = (self._rec.create_stream(self._retry) if retry and self._retry
                  else _create_stream(self._rec, self.hotwords))
        lang = self.cfg.language
        if lang and lang.lower() not in ("en",) and hasattr(stream, "set_option"):
            # Multilingual models take a locale ("hi-IN") or "auto"; English-only ones ignore it.
            stream.set_option("language", lang)
        return StreamingSession(self, stream)

    def transcribe(self, audio, *, retry: bool = False) -> str:
        session = self.session(retry=retry)
        session.feed(audio)
        return session.finish()


class StreamingSession:
    def __init__(self, owner: SherpaStreamingRecognizer, stream):
        self._owner = owner
        self._stream = stream
        self.text = ""
        self.finished = False

    def feed(self, audio) -> bool:
        """Add audio; decode what is ready. True when the partial text changed."""
        rec = self._owner._rec
        with self._owner._lock:
            if self.finished:
                raise RuntimeError("the session already finished")
            self._stream.accept_waveform(RATE, to_float(audio))
            while rec.is_ready(self._stream):
                rec.decode_stream(self._stream)
            text = rec.get_result(self._stream).strip()
            changed, self.text = text != self.text, text
        return changed

    def finish(self) -> str:
        """The speech has ended: flush the last words and return the final text."""
        import numpy as np

        rec = self._owner._rec
        tail = np.zeros(int(self._owner.cfg.tail_secs * RATE), dtype=np.float32)
        with self._owner._lock:
            if self.finished:
                return self.text
            self._stream.accept_waveform(RATE, tail)
            self._stream.input_finished()
            while rec.is_ready(self._stream):
                rec.decode_stream(self._stream)
            self.text = rec.get_result(self._stream).strip()
            self.finished = True
            return self.text


def make_recognizer(cfg: ASRConfig, extra_hotwords: Callable[[], Iterable[str]] | None = None):
    """The recogniser ``cfg`` asks for. ``extra_hotwords`` returns more phrases to listen
    for (Nandi's app names), read for every stretch of speech; used when ``cfg.hotwords_apps``
    is on, by the sherpa engines (Whisper takes only ``cfg.hotwords``)."""
    if cfg.engine == "whisper":
        return WhisperRecognizer(cfg)
    ensure_model(cfg.model)
    if cfg.engine == "sherpa-offline":
        return SherpaOfflineRecognizer(cfg, extra_hotwords)
    return SherpaStreamingRecognizer(cfg, extra_hotwords)
