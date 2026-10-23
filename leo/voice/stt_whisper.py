"""Speech-to-text via faster-whisper (local, CPU).

Runs on CPU (int8) to leave the 6 GB GPU free for the LLM, per the plan.
Combines mic capture (MicRecorder) with transcription. Deps imported lazily;
the Whisper model downloads on first use.
"""

from __future__ import annotations

from ..logging_setup import get_logger
from .audio import MicRecorder
from .base import Listener, VoiceError

log = get_logger("leo.voice.stt")


class WhisperListener(Listener):
    name = "faster-whisper"

    def __init__(self, recorder: MicRecorder, model_size: str = "base.en",
                 compute_type: str = "int8", language: str = "en"):
        self.recorder = recorder
        self.model_size = model_size
        self.compute_type = compute_type
        self.language = language
        self._model = None

    def available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
            return self.recorder.available()
        except Exception:  # noqa: BLE001
            return False

    def _ensure(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except Exception as exc:  # noqa: BLE001
                raise VoiceError(
                    "STT needs 'faster-whisper'. Install: pip install -e \".[voice]\""
                ) from exc
            log.info("loading Whisper model", extra={"model": self.model_size})
            self._model = WhisperModel(self.model_size, device="cpu",
                                       compute_type=self.compute_type)

    def warmup(self) -> None:
        """Load the Whisper model ahead of time (moves the ~8s load to startup)."""
        self._ensure()

    def listen(self) -> str:
        import numpy as np

        self._ensure()
        audio = self.recorder.record()
        if audio.size == 0:
            return ""
        audio_f = audio.astype(np.float32) / 32768.0
        segments, _info = self._model.transcribe(audio_f, language=self.language)
        return "".join(seg.text for seg in segments).strip()
