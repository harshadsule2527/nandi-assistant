"""Recognising your voice, so Nandi can wake when you talk to it without a wake phrase.

You record a few sentences once (``python -m nandi voice-enroll``). Each recording is
turned into a speaker embedding, a vector describing how the voice sounds (not what is
said), and the set is saved as your voice profile. Later, each thing the mic hears is
embedded the same way and compared with the profile: a cosine score near 1 is the same
voice, near 0 a different one. Language doesn't matter, so English, Hindi or a mix all
work.

The embedding model is CAM++ trained on VoxCeleb (thousands of speakers, many accents),
run with sherpa-onnx on the CPU: about 29 MB, downloaded once into ``models/speaker``,
and roughly 50 ms per check. Nothing leaves the machine.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import numpy as np

from ..logging_setup import get_logger

log = get_logger("nandi.voice.speaker")

MODEL_REPO = "csukuangfj/speaker-embedding-models"     # sherpa-onnx's model mirror
MODEL_REVISION = "a8055d6daef723a6a4ecf4de233708575bf4994f"
MODEL_FILE = "wespeaker_en_voxceleb_CAM++.onnx"
MODEL_DIR = "models/speaker"
RATE = 16000
OWNER = "owner"
MIN_SPEECH_SECS = 0.25          # shorter than this can't be told apart; scored 0
# Default [voice] voice_wake_threshold. Real use showed the TV and other background speech
# scoring 0.50-0.65 against an enrolled voice, while its owner scored 0.71-0.88 when heard
# clearly; between the two, a missed wake costs a "Hey Nandi", a false one a reply to the TV.
DEFAULT_THRESHOLD = 0.68


def voice_id_available() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
        return True
    except Exception:  # noqa: BLE001 - ImportError, or a native library that won't load
        return False


def ensure_model(model_dir: Path) -> Path:
    """The embedding model's path, downloading it the first time."""
    path = Path(model_dir) / MODEL_FILE
    if path.exists():
        return path
    from .. import privacy
    if privacy.active():
        raise FileNotFoundError(f"Local-only mode needs the speaker model at {path}")
    from huggingface_hub import hf_hub_download

    log.info("downloading the speaker model", extra={"file": MODEL_FILE})
    return Path(hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION,
                                local_dir=str(model_dir)))


def to_float(pcm: bytes | np.ndarray) -> np.ndarray:
    """16-bit PCM (bytes or int16 array) or float audio -> float32 in [-1, 1]."""
    if isinstance(pcm, (bytes, bytearray, memoryview)):
        n = len(pcm) // 2 * 2
        return np.frombuffer(pcm[:n], dtype=np.int16).astype(np.float32) / 32768.0
    a = np.asarray(pcm)
    if a.dtype == np.int16:
        return a.astype(np.float32) / 32768.0
    return a.astype(np.float32)


def speech_only(audio: np.ndarray, rate: int = RATE, frame_ms: int = 30,
                floor_db: float = 35.0, min_db: float = -55.0) -> np.ndarray:
    """Drop the quiet frames (pauses, silence before and after) from a recording, so an
    enrollment sample describes the voice rather than the room. Uses the 95th-percentile
    frame level as the reference (resistant to single clicks) and an absolute ``min_db``
    floor so pure silence never passes."""
    n = rate * frame_ms // 1000
    frames = len(audio) // n
    if frames == 0:
        return audio[:0]
    blocks = audio[:frames * n].reshape(frames, n)
    level = 20 * np.log10(np.sqrt(np.mean(blocks ** 2, axis=1)) + 1e-9)
    ref = float(np.percentile(level, 95))
    cutoff = max(ref - floor_db, min_db)
    return blocks[level > cutoff].reshape(-1)


class VoiceProfile:
    """Your enrolled embeddings, kept as JSON (``[voice] voice_profile``)."""

    def __init__(self, embeddings: list[list[float]], model: str = MODEL_FILE,
                 created: float | None = None):
        self.embeddings = [list(map(float, e)) for e in embeddings]
        self.model = model
        self.created = time.time() if created is None else created

    def save(self, path: Path) -> None:
        import os

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps({"model": self.model, "created": self.created,
                                       "embeddings": self.embeddings}), encoding="utf-8")
            tmp.replace(path)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    @classmethod
    def load(cls, path: Path) -> "VoiceProfile | None":
        """The saved profile, or None when there isn't one (or it is unreadable)."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return cls(data["embeddings"], data.get("model", MODEL_FILE), data.get("created"))
        except FileNotFoundError:
            return None
        except (ValueError, KeyError, TypeError) as exc:
            log.warning("voice profile unreadable; enroll again (%s)", exc)
            return None


class SpeakerVerifier:
    """Embeds audio and scores it against your voice profile."""

    def __init__(self, model_path: Path, num_threads: int = 1):
        import sherpa_onnx

        self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(model_path), num_threads=num_threads, provider="cpu"))
        self._manager = sherpa_onnx.SpeakerEmbeddingManager(self._extractor.dim)
        self._lock = threading.Lock()
        self.model = Path(model_path).name
        self.enrolled = False

    def embed(self, audio: bytes | np.ndarray, rate: int = RATE) -> np.ndarray | None:
        """The voice embedding of ``audio``, or None if it is too short to judge."""
        samples = to_float(audio)
        if len(samples) < MIN_SPEECH_SECS * rate:
            return None
        with self._lock:
            stream = self._extractor.create_stream()
            stream.accept_waveform(rate, samples)
            stream.input_finished()
            return np.asarray(self._extractor.compute(stream), dtype=np.float32)

    def use_profile(self, profile: VoiceProfile) -> None:
        if profile.model != self.model:
            raise ValueError(f"the voice profile was made with {profile.model}, not "
                             f"{self.model}; run `nandi voice-enroll` again")
        with self._lock:
            if OWNER in self._manager:
                self._manager.remove(OWNER)
            self._manager.add(OWNER, profile.embeddings)
        self.enrolled = True

    def score(self, audio: bytes | np.ndarray, rate: int = RATE) -> float:
        """How much ``audio`` sounds like you: about 1 for your voice, about 0 for
        someone else's (cosine similarity). 0 when it is too short to judge.

        Only the speech is scored: a segment from voice detection carries silence before
        and after, and the model averages over every frame, so (near-)silent frames,
        which noise suppression makes truly silent, would pull a real match far down."""
        if not self.enrolled:
            return 0.0
        embedding = self.embed(speech_only(to_float(audio), rate), rate)
        return 0.0 if embedding is None else self.score_embedding(embedding)

    def score_embedding(self, embedding) -> float:
        with self._lock:
            return float(self._manager.score(OWNER, list(map(float, embedding))))


def profile_path(config) -> Path:
    return config.resolve_path(str(config.get("voice", "voice_profile",
                                              default="data/voice_profile.json")))


def setup_voice_wake(config) -> tuple[SpeakerVerifier | None, float]:
    """The verifier for wake-on-your-voice and its threshold, or (None, 0) when it is off.

    ``[voice] voice_wake``: "auto" turns it on once you have enrolled (and sherpa-onnx is
    installed), "on" requires both, "off" never uses it.
    """
    verifier, threshold, _wakes = setup_voice_check(config, owner_only=False)
    return verifier, threshold


def setup_voice_check(config, owner_only: bool) -> tuple[SpeakerVerifier | None, float, bool]:
    """(verifier, threshold, wake_on_voice): the voice check, needed to wake on your voice
    (``[voice] voice_wake``) or to answer only you once awake (``owner_only``, from
    ``[voice] voice_follow_ups = "yours"``). ``wake_on_voice``: whether your voice alone, in
    any words, wakes Nandi.

    The two are separate (2026-12-18): ``voice_wake = "off"`` used to turn the owner-only
    check off too, and Nandi then answered the TV and other people. Waking on your voice
    goes wrong more easily (on 2026-12-14 talk not meant for Nandi scored 0.69-0.82 and woke
    it) than dropping other voices once you have woken it with "Hey Nandi" (measured
    2026-12-18 on the 12-03 profile: your sentences 0.67-0.92, 69/70 kept at 0.68; 12 other
    voices 0.38-0.64, none kept).
    """
    mode = str(config.get("voice", "voice_wake", default="auto")).lower()
    threshold = float(config.get("voice", "voice_wake_threshold", default=DEFAULT_THRESHOLD))
    wake_on_voice = mode not in ("off", "false", "no")
    if not (wake_on_voice or owner_only):
        return None, 0.0, False
    required = mode in ("on", "true", "yes")

    def unavailable(msg: str):
        if required:
            raise RuntimeError(msg)
        log.info("%s; only the wake phrases wake Nandi, and anyone heard while it is awake "
                 "is answered", msg)
        return None, 0.0, False

    if not voice_id_available():
        return unavailable('waking on your voice needs sherpa-onnx (pip install -e ".[pipecat]")')
    profile = VoiceProfile.load(profile_path(config))
    if profile is None:
        return unavailable("no voice profile yet (python -m nandi voice-enroll)")
    try:
        verifier = SpeakerVerifier(ensure_model(config.resolve_path(MODEL_DIR)))
        verifier.use_profile(profile)
    except Exception as exc:  # noqa: BLE001 - offline/download/corrupt model degrades cleanly
        return unavailable(str(exc))
    return verifier, threshold, wake_on_voice
