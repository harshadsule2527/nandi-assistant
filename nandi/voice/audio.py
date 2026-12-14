"""Microphone capture with a simple energy-based voice-activity detector (VAD).

Records a single utterance: waits for speech to begin, then stops after a short
run of silence (or a hard max duration). Returns 16-bit mono PCM as a numpy
array at the configured sample rate. sounddevice/numpy are imported lazily.
"""

from __future__ import annotations

from ..logging_setup import get_logger
from .base import VoiceError

log = get_logger("nandi.voice.audio")


class MicRecorder:
    def __init__(
        self,
        sample_rate: int = 16000,
        frame_ms: int = 30,
        silence_ms: int = 1500,
        max_ms: int = 15000,
        rms_threshold: float = 500.0,
    ):
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.silence_ms = silence_ms
        self.max_ms = max_ms
        self.rms_threshold = rms_threshold

    @staticmethod
    def _imports():
        try:
            import numpy as np
            import sounddevice as sd
        except Exception as exc:  # noqa: BLE001
            raise VoiceError(
                "Microphone capture needs 'sounddevice' and 'numpy'. "
                "Install with: pip install -e \".[voice]\""
            ) from exc
        return sd, np

    def available(self) -> bool:
        try:
            self._imports()
            return True
        except VoiceError:
            return False

    def record(self):
        """Capture one utterance. Returns an int16 numpy array (possibly empty)."""
        sd, np = self._imports()
        frame_len = int(self.sample_rate * self.frame_ms / 1000)
        silence_frames = max(1, int(self.silence_ms / self.frame_ms))
        max_frames = max(1, int(self.max_ms / self.frame_ms))

        collected: list = []
        started = False
        silent_run = 0

        with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="int16") as stream:
            for _ in range(max_frames):
                data, _overflow = stream.read(frame_len)
                frame = data[:, 0]
                rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)) + 1e-9)
                if rms >= self.rms_threshold:
                    started = True
                    silent_run = 0
                    collected.append(frame.copy())
                elif started:
                    silent_run += 1
                    collected.append(frame.copy())
                    if silent_run >= silence_frames:
                        break
                # leading silence before speech starts is ignored

        if not collected:
            return np.zeros(0, dtype="int16")
        return np.concatenate(collected)
