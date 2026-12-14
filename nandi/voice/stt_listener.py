"""Speech-to-text for the legacy voice loop: record one utterance, then transcribe it
with the recogniser ``[voice.stt]`` configures (``asr.py``: Parakeet by default, or Whisper).

Combines mic capture (MicRecorder) with transcription. Deps are imported lazily; a sherpa
model downloads on first use.
"""

from __future__ import annotations

from ..logging_setup import get_logger
from .audio import MicRecorder
from .base import Listener, VoiceError

log = get_logger("nandi.voice.stt")


class RecognizerListener(Listener):
    name = "speech-recogniser"

    def __init__(self, recorder: MicRecorder, cfg):
        self.recorder = recorder
        self.cfg = cfg                      # asr.ASRConfig
        self._recognizer = None

    def available(self) -> bool:
        try:
            if self.cfg.engine == "whisper":
                import faster_whisper  # noqa: F401
            else:
                import sherpa_onnx  # noqa: F401
            return self.recorder.available()
        except Exception:  # noqa: BLE001
            return False

    def _ensure(self):
        if self._recognizer is None:
            from .asr import make_recognizer

            log.info("loading speech recogniser", extra={"engine": self.cfg.engine,
                                                          "model": self.cfg.model})
            try:
                self._recognizer = make_recognizer(self.cfg)
            except ImportError as exc:
                raise VoiceError(f"speech-to-text needs {exc.name}. Install: "
                                 'pip install -e ".[pipecat]"') from exc

    def warmup(self) -> None:
        """Load the model ahead of time (moves the load to startup)."""
        self._ensure()

    def listen(self) -> str:
        self._ensure()
        audio = self.recorder.record()
        if audio.size == 0:
            return ""
        return self._recognizer.transcribe(audio)
