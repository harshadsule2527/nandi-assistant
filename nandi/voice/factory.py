"""Build the voice loop from config, with automatic console fallback.

Modes:
    "sim"   -> always console engines (no mic/models needed)
    "real"  -> real engines (errors at runtime if a dependency/model is missing)
    "auto"  -> real engine per stage when available, else console for that stage
"""

from __future__ import annotations

from ..logging_setup import get_logger
from .audio import MicRecorder
from .loop import VoiceLoop
from .textsim import ConsoleListener, ConsoleTTS, ConsoleWakeWord

log = get_logger("nandi.voice.factory")


def _real_engines(config):
    sr = int(config.get("voice", "sample_rate", default=16000))
    wake_name = config.get("voice", "wake_word", default="hey_jarvis")
    wake_threshold = float(config.get("voice", "wake_threshold", default=0.5))

    from .wakeword_oww import OpenWakeWordDetector
    from .asr import ASRConfig
    from .stt_listener import RecognizerListener
    from .tts_piper import PiperTTS

    rec = config.get("voice", "record", default={})
    recorder = MicRecorder(
        sample_rate=sr,
        silence_ms=int(rec.get("silence_ms", 1500)),
        max_ms=int(rec.get("max_ms", 15000)),
        rms_threshold=float(rec.get("rms_threshold", 500)),
    )
    wake = OpenWakeWordDetector(model_name=wake_name, threshold=wake_threshold, sample_rate=sr)
    listener = RecognizerListener(recorder, ASRConfig.from_config(config))
    tts = PiperTTS(voice_path=config.get("voice", "tts", "voice_path", default=""))
    return wake, listener, tts


def voice_status(config) -> dict:
    """Report which real engines are ready (for `nandi voice --check`)."""
    try:
        wake, listener, tts = _real_engines(config)
        return {"wake": wake.available(), "stt": listener.available(), "tts": tts.available()}
    except Exception as exc:  # noqa: BLE001
        log.debug("voice_status probe failed: %s", exc)
        return {"wake": False, "stt": False, "tts": False}


def build_voice(config, orchestrator, mode: str = "auto") -> VoiceLoop:
    session = config.get("app", "default_session", default="default")
    # Label reflects the ACTUAL wake model phrase (e.g. hey_jarvis -> "hey jarvis"),
    # so the user is told the phrase that really triggers it.
    wake_label = config.get("voice", "wake_word", default="hey_jarvis").replace("_", " ")

    if mode == "sim":
        return VoiceLoop(ConsoleWakeWord(), ConsoleListener(), ConsoleTTS(),
                         orchestrator, session, wake_label="press Enter")

    try:
        wake, listener, tts = _real_engines(config)
    except ImportError as exc:
        if mode == "real":
            raise
        log.warning("Voice dependencies missing (%s); falling back to console voice.", exc)
        return VoiceLoop(ConsoleWakeWord(), ConsoleListener(), ConsoleTTS(),
                         orchestrator, session, wake_label="press Enter")

    if mode == "real":
        return VoiceLoop(wake, listener, tts, orchestrator, session, wake_label=wake_label)

    # auto: downgrade each unavailable stage to its console equivalent
    use_wake = wake if wake.available() else ConsoleWakeWord()
    use_listen = listener if listener.available() else ConsoleListener()
    use_tts = tts if tts.available() else ConsoleTTS()
    label = wake_label if use_wake.name != "console" else "press Enter"
    if "console" in (use_wake.name, use_listen.name, use_tts.name):
        log.warning("Some voice engines unavailable; using console fallback for those "
                    "(wake=%s stt=%s tts=%s).", use_wake.name, use_listen.name, use_tts.name)
    return VoiceLoop(use_wake, use_listen, use_tts, orchestrator, session, wake_label=label)
