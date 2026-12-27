"""Text-to-speech for the Pipecat voice engine: ``[voice.tts] engine`` picks Pipecat's own
service for Piper, Kokoro or Kyutai's Pocket TTS (all local, on the CPU).

Measured on an i7-10870H for a short first sentence ("Sure, I can help with that."):

- ``pocket``: first sound after ~0.1 s (it streams within a sentence), natural voice.
- ``kokoro``: first sound after ~0.6-1.3 s (a whole sentence at a time), the most natural.
- ``piper``: first sound after ~0.07 s, flat and robotic.

Everything runs on this PC. Models download once on first use; after that nothing goes online.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

from ..logging_setup import get_logger

log = get_logger("nandi.voice.tts")
_HF_OFFLINE_LOCK = threading.Lock()

ENGINES = ("pocket", "kokoro", "piper")
DEFAULT_VOICES = {"pocket": "alba", "kokoro": "af_heart", "piper": "en_US-lessac-medium"}
KOKORO_MODEL = "models/kokoro/kokoro-v1.0.onnx"     # downloaded on first use if missing
KOKORO_VOICES = "models/kokoro/voices-v1.0.bin"
PIPER_DIR = "models/piper"


@dataclass(frozen=True)
class TTSConfig:
    engine: str = "pocket"
    voice: str = "alba"
    speed: float = 1.0          # Kokoro only
    voice_path: str = ""        # Piper only: a .onnx voice file (else `voice` in models/piper)

    @classmethod
    def from_config(cls, config) -> "TTSConfig":
        def get(key, default):
            return config.get("voice", "tts", key, default=default)

        engine = str(get("engine", "pocket")).lower()
        if engine not in ENGINES:
            raise ValueError(f"[voice.tts] engine must be one of {', '.join(ENGINES)}, "
                             f"not {engine!r}")
        return cls(engine=engine,
                   voice=str(get("voice", "") or DEFAULT_VOICES[engine]),
                   speed=float(get("speed", 1.0)),
                   voice_path=str(get("voice_path", "") or ""))


def kokoro_language(voice: str):
    """Kokoro voice names start with their accent: ``a`` American, ``b`` British."""
    from pipecat.transcriptions.language import Language

    return Language.EN_GB if voice.startswith("b") else Language.EN_US


def offline_first(make):
    """``make()`` with Hugging Face's network access off, so a model already on disk loads
    without asking huggingface.co for updates on every start. Only a model that isn't
    downloaded yet (the first run) goes online once."""
    from huggingface_hub import constants
    from huggingface_hub.errors import LocalEntryNotFoundError

    with _HF_OFFLINE_LOCK:
        was = constants.HF_HUB_OFFLINE
        constants.HF_HUB_OFFLINE = True
        try:
            return make()
        except LocalEntryNotFoundError:
            from .. import privacy
            if privacy.active():
                raise
            constants.HF_HUB_OFFLINE = was
            log.info("downloading the voice model (first run only)")
            return make()
        finally:
            constants.HF_HUB_OFFLINE = was


def build_tts(config):
    """The Pipecat TTS service ``[voice.tts]`` asks for. Markdown the model writes
    (``**bold**``, bullets) is stripped before it is spoken."""
    from pipecat.utils.text.markdown_text_filter import MarkdownTextFilter

    cfg = TTSConfig.from_config(config)
    filters = [MarkdownTextFilter()]
    if cfg.engine == "pocket":
        from pipecat.services.pocket_tts.tts import PocketTTSService

        return offline_first(lambda: PocketTTSService(
            settings=PocketTTSService.Settings(voice=cfg.voice), text_filters=filters))
    if cfg.engine == "kokoro":
        from pipecat.services.kokoro.tts import KokoroTTSService

        return KokoroTTSService(
            model_path=str(config.resolve_path(KOKORO_MODEL)),
            voices_path=str(config.resolve_path(KOKORO_VOICES)),
            settings=KokoroTTSService.Settings(voice=cfg.voice, speed=cfg.speed,
                                               language=kokoro_language(cfg.voice)),
            text_filters=filters)

    from pipecat.services.piper.tts import PiperTTSService

    if cfg.voice_path:
        path = Path(cfg.voice_path)
        voice, folder = path.stem, path.parent
    else:
        voice, folder = cfg.voice, Path(config.resolve_path(PIPER_DIR))
    return PiperTTSService(download_dir=folder, settings=PiperTTSService.Settings(voice=voice),
                           text_filters=filters)
