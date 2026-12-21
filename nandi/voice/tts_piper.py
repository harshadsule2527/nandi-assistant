"""Text-to-speech via Piper (local, offline, CPU).

Needs a Piper voice model (.onnx + .onnx.json), downloaded separately and set
in config ([voice.tts] voice_path). Streams audio so playback starts quickly
and can be cut off when ``stop`` is set (basic barge-in). Deps are lazy.
"""

from __future__ import annotations

import threading
from pathlib import Path

from ..logging_setup import get_logger
from .base import TextToSpeech, VoiceError

log = get_logger("nandi.voice.tts")


class PiperTTS(TextToSpeech):
    name = "piper"

    def __init__(self, voice_path: str = "", sample_rate: int = 22050):
        self.voice_path = voice_path
        self.sample_rate = sample_rate
        self._voice = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        if not self.voice_path or not Path(self.voice_path).exists():
            return False
        try:
            import numpy  # noqa: F401
            import piper  # noqa: F401
            import sounddevice  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def _ensure(self):
        if self._voice is None:
            try:
                from piper import PiperVoice
            except Exception as exc:  # noqa: BLE001
                raise VoiceError(
                    "TTS needs 'piper-tts'. Install: pip install -e \".[voice]\""
                ) from exc
            if not self.voice_path or not Path(self.voice_path).exists():
                raise VoiceError(
                    "No Piper voice model found. Download a voice (.onnx + .onnx.json) "
                    "from https://github.com/rhasspy/piper/releases and set "
                    "[voice.tts] voice_path in config/nandi.toml."
                )
            self._voice = PiperVoice.load(self.voice_path)

    def speak(self, text: str, stop: threading.Event | None = None) -> None:
        import sounddevice as sd

        text = text.strip()
        if not text:
            return
        with self._lock:
            self._ensure()
            # Sample rate comes from the voice config (AudioChunk carries no rate).
            sr = getattr(getattr(self._voice, "config", None), "sample_rate", self.sample_rate)

            stream = sd.OutputStream(samplerate=sr, channels=1, dtype="int16")
            try:
                stream.start()
                # piper-tts >=1.3: synthesize() yields AudioChunk objects with int16 audio.
                for chunk in self._voice.synthesize(text):
                    if stop is not None and stop.is_set():
                        break
                    stream.write(chunk.audio_int16_array)
            finally:
                try:
                    stream.stop()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
