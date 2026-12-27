"""Wake-word detection via openWakeWord (local, offline).

openWakeWord ships pretrained phrases (e.g. "hey_jarvis", "alexa",
"hey_mycroft"). A custom "hey nandi" phrase requires training a small model;
until then the default wake phrase is "hey_jarvis". Deps are imported lazily.
"""

from __future__ import annotations

import threading

from ..logging_setup import get_logger
from .base import VoiceError, WakeWord

log = get_logger("nandi.voice.wakeword")


class OpenWakeWordDetector(WakeWord):
    name = "openwakeword"

    def __init__(self, model_name: str = "hey_jarvis", threshold: float = 0.5,
                 sample_rate: int = 16000):
        self.model_name = model_name
        self.threshold = threshold
        self.sample_rate = sample_rate
        self._model = None

    def available(self) -> bool:
        try:
            import numpy  # noqa: F401
            import openwakeword  # noqa: F401
            import sounddevice  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def _ensure(self):
        if self._model is None:
            try:
                import openwakeword
                from openwakeword.model import Model
            except Exception as exc:  # noqa: BLE001
                raise VoiceError(
                    "Wake word needs 'openwakeword'. Install: pip install -e \".[voice]\""
                ) from exc
            try:
                from .. import privacy
                if not privacy.active():
                    openwakeword.utils.download_models()
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not pre-download openWakeWord models: %s", exc)
            # Force ONNX: tflite_runtime has no Windows wheel, so the default path
            # logs a noisy warning before falling back to ONNX anyway.
            self._model = Model(wakeword_models=[self.model_name], inference_framework="onnx")

    def wait(self, stop: threading.Event | None = None) -> bool:
        import sounddevice as sd

        self._ensure()
        frame = int(self.sample_rate * 0.08)  # 80ms frames
        with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="int16") as stream:
            while stop is None or not stop.is_set():
                data, _ = stream.read(frame)
                scores = self._model.predict(data[:, 0])
                if scores.get(self.model_name, 0.0) >= self.threshold:
                    if hasattr(self._model, "reset"):
                        self._model.reset()
                    log.info("wake word detected", extra={"phrase": self.model_name})
                    return True
        return False
