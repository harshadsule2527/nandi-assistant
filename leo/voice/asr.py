"""Speech recognisers, shared by the Pipecat voice pipeline and ``leo bench``.

``[voice.stt] engine`` picks one:

* ``"whisper"``: faster-whisper (``model`` is a size like ``base.en`` or a model folder).
  Transcribes each stretch of speech once it ends.
* ``"sherpa-offline"``: an offline transducer run by sherpa-onnx, such as NVIDIA's
  Parakeet TDT. Also transcribes each stretch once it ends, but far faster and more
  accurately than a small Whisper on the CPU.
* ``"sherpa-streaming"``: a streaming transducer run by sherpa-onnx, such as NVIDIA's
  Nemotron speech streaming. Transcribes *while* you talk, so the text is ready a
  moment after you stop, and partial text can interrupt Leo mid-sentence.

A sherpa ``model`` is a folder holding ``encoder*.onnx``, ``decoder*.onnx``,
``joiner*.onnx`` and ``tokens.txt`` (the layout of the sherpa-onnx model releases).
Everything runs on the CPU, leaving the GPU to the language model. No Pipecat here.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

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
    hotwords: str = ""              # comma separated words to listen harder for ("Leo")
    hotwords_score: float = 2.0     # sherpa: how much harder (too high inserts them wrongly)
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
        if engine != "whisper":
            model = str(config.resolve_path(model))
        return cls(engine=engine, model=model, threads=int(get("threads", 4)),
                   language=str(get("language", "en") or ""), hotwords=str(get("hotwords", "") or ""),
                   hotwords_score=float(get("hotwords_score", 2.0)),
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
        return folder
    name = folder.name
    if not name.startswith("sherpa-onnx-") or "/" in name or "\\" in name:
        raise FileNotFoundError(f"speech model folder not found: {folder}")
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


def hotword_lines(hotwords: str, tokens_file: str | Path) -> list[str]:
    """``hotwords`` ("Leo, Notepad") spelled in the model's own tokens, one per line, as
    sherpa-onnx's hotwords file wants them when the model ships no BPE vocabulary: each word
    split by longest match against ``tokens.txt`` ("Leo" -> "\u2581L e o"). A word the
    tokens can't spell is left out."""
    vocab = set()
    for line in Path(tokens_file).read_text(encoding="utf-8").splitlines():
        token = line.rsplit(" ", 1)[0] if " " in line else line
        if token:
            vocab.add(token)
    longest = max((len(t) for t in vocab), default=1)
    lines = []
    for phrase in (h.strip() for h in hotwords.split(",")):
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


def _with_hotwords(cfg: "ASRConfig", files: dict[str, str], build):
    """Build a sherpa recogniser, listening harder for ``cfg.hotwords`` when set. sherpa-onnx
    reads hotwords from a file while it builds the recogniser, so a temporary one is used."""
    lines = hotword_lines(cfg.hotwords, files["tokens"]) if cfg.hotwords else []
    if not lines:
        return build({})
    import os
    import tempfile

    fd, path = tempfile.mkstemp(prefix="leo-hotwords-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return build({"decoding_method": "modified_beam_search", "hotwords_file": path,
                      "hotwords_score": cfg.hotwords_score})
    finally:
        os.unlink(path)


def to_float(pcm: bytes | np.ndarray) -> np.ndarray:
    """16-bit PCM (bytes or an int16 array) or float audio -> float32 in [-1, 1]."""
    if isinstance(pcm, (bytes, bytearray, memoryview)):
        return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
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
        self._model = WhisperModel(cfg.model, device="cpu", compute_type=cfg.compute_type)

    def transcribe_segments(self, audio) -> list:
        segments, _ = self._model.transcribe(to_float(audio), language=self.cfg.language or None,
                                             hotwords=self.cfg.hotwords or None)
        return list(segments)

    def transcribe(self, audio) -> str:
        return " ".join(s.text.strip() for s in self.transcribe_segments(audio)).strip()


class SherpaOfflineRecognizer:
    streaming = False

    def __init__(self, cfg: ASRConfig):
        import sherpa_onnx

        self.cfg = cfg
        files = model_files(cfg.model)
        self._rec = _with_hotwords(cfg, files, lambda extra: sherpa_onnx.OfflineRecognizer.from_transducer(
            **files, num_threads=cfg.threads, sample_rate=RATE, model_type="nemo_transducer",
            **extra))

    def transcribe(self, audio) -> str:
        stream = self._rec.create_stream()
        stream.accept_waveform(RATE, to_float(audio))
        self._rec.decode_stream(stream)
        return stream.result.text.strip()


# -- the streaming recogniser -------------------------------------------------------------

class SherpaStreamingRecognizer:
    """Feed audio as it arrives (``StreamingSession.feed``), read partial text as you go,
    and ``finish`` once the speech has ended."""

    streaming = True

    def __init__(self, cfg: ASRConfig):
        import sherpa_onnx

        self.cfg = cfg
        files = model_files(cfg.model)
        self._rec = _with_hotwords(cfg, files, lambda extra: sherpa_onnx.OnlineRecognizer.from_transducer(
            **files, num_threads=cfg.threads, sample_rate=RATE, **extra))
        self._lock = threading.Lock()   # one decode at a time (sessions may share threads)

    def session(self) -> "StreamingSession":
        stream = self._rec.create_stream()
        lang = self.cfg.language
        if lang and lang.lower() not in ("en",) and hasattr(stream, "set_option"):
            # Multilingual models take a locale ("hi-IN") or "auto"; English-only ones ignore it.
            stream.set_option("language", lang)
        return StreamingSession(self, stream)

    def transcribe(self, audio) -> str:
        session = self.session()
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
        if self.finished:
            raise RuntimeError("the session already finished")
        rec = self._owner._rec
        with self._owner._lock:
            self._stream.accept_waveform(RATE, to_float(audio))
            while rec.is_ready(self._stream):
                rec.decode_stream(self._stream)
            text = rec.get_result(self._stream).strip()
        changed, self.text = text != self.text, text
        return changed

    def finish(self) -> str:
        """The speech has ended: flush the last words and return the final text."""
        if self.finished:
            return self.text
        rec = self._owner._rec
        tail = np.zeros(int(self._owner.cfg.tail_secs * RATE), dtype=np.float32)
        with self._owner._lock:
            self._stream.accept_waveform(RATE, tail)
            self._stream.input_finished()
            while rec.is_ready(self._stream):
                rec.decode_stream(self._stream)
            self.text = rec.get_result(self._stream).strip()
        self.finished = True
        return self.text


def make_recognizer(cfg: ASRConfig):
    if cfg.engine == "whisper":
        return WhisperRecognizer(cfg)
    ensure_model(cfg.model)
    if cfg.engine == "sherpa-offline":
        return SherpaOfflineRecognizer(cfg)
    return SherpaStreamingRecognizer(cfg)
