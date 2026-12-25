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


def pipecat_readiness(config) -> tuple[list[str], list[str]]:
    """Static checks only. Never open audio devices, start services or fetch weights."""
    from importlib.util import find_spec
    from pathlib import Path
    from .asr import ASRConfig, model_files
    from .tts_pipecat import KOKORO_MODEL, KOKORO_VOICES, PIPER_DIR, TTSConfig

    details, issues = [], []
    try:
        stt, tts = ASRConfig.from_config(config), TTSConfig.from_config(config)
    except ValueError as exc:
        return [], [str(exc)]
    modules = ["pipecat", "pyaudio", "faster_whisper" if stt.engine == "whisper" else "sherpa_onnx",
               {"piper": "piper", "kokoro": "kokoro_onnx", "pocket": "pocket_tts"}[tts.engine]]
    issues.extend(f"missing package {m}" for m in modules if find_spec(m) is None)
    if str(config.get("voice", "echo_cancellation", default="auto")).lower() in ("on", "true", "yes"):
        issues.extend(f"echo cancellation requires {m}" for m in ("livekit", "sounddevice", "soxr")
                      if find_spec(m) is None)
    details.append(f"recognizer {stt.engine}, speech output {tts.engine}")
    if (stt.engine == "sherpa-offline" and stt.language == "en"
            and config.get("voice", "stt", "language_guard", default=True)):
        detector = config.resolve_path("models/whisper/tiny/model.bin")
        details.append("English confidence check + local language detector"
                       if detector.is_file() and find_spec("faster_whisper") else "English confidence check only")
        if config.get("voice", "stt", "hinglish", default=True):
            from .mixed_speech import installed, model_path, verifier_path
            path = model_path(config)
            details.append("Local Hinglish fallback ready" if installed(path) and find_spec("faster_whisper")
                           else f"Optional Hinglish fallback unavailable. Check faster-whisper and {path}")
            if verifier_path(config):
                details.append("Local Hindi reminder verification ready")
                from .hindi_recovery import ctc_path
                if ctc_path(config) and find_spec("onnxruntime"):
                    details.append("Local Hindi CTC cross-check ready")
            elif config.get("voice", "stt", "hinglish_verifier", default=""):
                details.append("Optional Hindi reminder verifier unavailable")
        if config.get("voice", "stt", "wake_retry", default=True):
            if find_spec("scipy") is None:
                issues.append("wake retry requires scipy")
            else:
                details.append("wake retry enabled")
    if stt.engine != "whisper":
        try:
            model_files(stt.model)
        except OSError as exc:
            issues.append(str(exc))
    elif "/" in stt.model or "\\" in stt.model:
        if not (Path(stt.model) / "model.bin").is_file():
            issues.append("Whisper weights missing")
    else:
        details.append("Whisper cache checked on load")
    if tts.engine == "kokoro":
        if not all(config.resolve_path(p).is_file() for p in (KOKORO_MODEL, KOKORO_VOICES)):
            issues.append("Kokoro model or voices missing")
    elif tts.engine == "piper":
        path = Path(tts.voice_path) if tts.voice_path else config.resolve_path(PIPER_DIR) / (tts.voice + ".onnx")
        if not path.is_file() or not Path(str(path) + ".json").is_file():
            issues.append("Piper voice or metadata missing")
    else:
        details.append("Pocket model cache checked on load")
    return details, issues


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
