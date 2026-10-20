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

log = get_logger("leo.voice.tts")


class PiperTTS(TextToSpeech):
    name = "piper"

    def __init__(self, voice_path: str = "", sample_rate: int = 22050):
        self.voice_path = voice_path
        self.sample_rate = sample_rate
        self._voice = None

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
                    "[voice.tts] voice_path in config/leo.toml."
                )
            self._voice = PiperVoice.load(self.voice_path)

    def speak(self, text: str, stop: threading.Event | None = None) -> None:
        import numpy as np
        import sounddevice as sd

        self._ensure()
        text = text.strip()
        if not text:
            return
        sr = getattr(getattr(self._voice, "config", None), "sample_rate", self.sample_rate)

        stream = sd.OutputStream(samplerate=sr, channels=1, dtype="int16")
        stream.start()
        try:
            # piper-tts exposes streaming raw PCM; fall back to one-shot if absent.
            if hasattr(self._voice, "synthesize_stream_raw"):
                for chunk in self._voice.synthesize_stream_raw(text):
                    if stop is not None and stop.is_set():
                        break
                    stream.write(np.frombuffer(chunk, dtype=np.int16))
            else:  # pragma: no cover - depends on installed piper version
                import io
                import wave

                buf = io.BytesIO()
                with wave.open(buf, "wb") as wav:
                    self._voice.synthesize(text, wav)
                buf.seek(0)
                with wave.open(buf, "rb") as wav:
                    pcm = wav.readframes(wav.getnframes())
                stream.write(np.frombuffer(pcm, dtype=np.int16))
        finally:
            stream.stop()
            stream.close()
