"""``nandi voice-enroll``: teach Nandi your voice, so anything you say wakes it.

You read a few short lines (English, Hindi, or how you normally talk); each becomes a
voice embedding and the set is saved as your profile (``[voice] voice_profile``). The
mic goes through the same echo cancellation and noise suppression as a live session,
so the profile matches what Nandi hears later.

``--check`` records a few takes and prints how well each matches the profile, to test
it (or to see how someone else, or the TV, scores) before changing
``voice_wake_threshold``.
"""

from __future__ import annotations

import threading
import time

import numpy as np

from .speaker import (
    DEFAULT_THRESHOLD,
    MODEL_DIR,
    RATE,
    SpeakerVerifier,
    VoiceProfile,
    ensure_model,
    profile_path,
    speech_only,
    voice_id_available,
)

LINES = [
    "Nandi, are you there? I need a hand with something.",
    "Suno, kal subah saat baje mujhe yaad dila dena.",
    "Open my project folder and tell me what changed since yesterday.",
    "Kidhar ho? Uth jao, ek kaam hai.",
    "What's the weather like tomorrow, and should I carry an umbrella?",
    "Listen, remind me to call my mother this evening at seven.",
]
TAKE_SECS = 5.0
MIN_SPEECH_SECS = 1.5
CHECK_TAKES = 4
CHECK_SECS = 3.0


class _Mic:
    """Records takes from the mic: through echo cancellation like a live session when
    it is on, otherwise straight from the sound card."""

    def __init__(self, config):
        from ..voice_pipecat import setup_echo_cancellation

        self._chunks: list[bytes] = []
        self._recording = threading.Event()
        self._lock = threading.Lock()
        canceller = setup_echo_cancellation(config)
        if canceller is not None:
            from .echo import DeviceAudio
            self._device = DeviceAudio(canceller, self._collect, mic_rate=RATE)
            self._stream = None
        else:
            import sounddevice as sd
            self._device = None
            self._stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                             blocksize=RATE // 50,
                                             callback=lambda data, *_: self._collect(bytes(data)))

    def _collect(self, pcm: bytes) -> None:
        if self._recording.is_set():
            with self._lock:
                self._chunks.append(pcm)

    def __enter__(self):
        (self._device or self._stream).start()
        return self

    def __exit__(self, *exc):
        if self._device is not None:
            self._device.stop()
        else:
            self._stream.stop()
            self._stream.close()

    def take(self, secs: float) -> np.ndarray:
        return self.record(lambda _audio: False, max_secs=secs)

    def record(self, done, max_secs: float, poll_secs: float = 0.05) -> np.ndarray:
        """Record until ``done(audio_so_far)`` says so, or ``max_secs`` have passed."""
        with self._lock:
            self._chunks.clear()
        self._recording.set()
        start = time.monotonic()
        try:
            while time.monotonic() - start < max_secs:
                time.sleep(poll_secs)
                if done(self._audio()):
                    break
        finally:
            self._recording.clear()
        return self._audio()

    def _audio(self) -> np.ndarray:
        with self._lock:
            pcm = b"".join(self._chunks)
        return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def _ready(config) -> SpeakerVerifier | None:
    if not voice_id_available():
        print('Voice recognition needs sherpa-onnx: .venv\\Scripts\\python -m pip install -e ".[pipecat]"')
        return None
    print("Loading the speaker model (downloaded once, about 29 MB)...")
    return SpeakerVerifier(ensure_model(config.resolve_path(MODEL_DIR)))


def _leave_one_out(verifier: SpeakerVerifier, embeddings: list) -> list[float]:
    """How well each take matches a profile made from the others."""
    scores = []
    for i, e in enumerate(embeddings):
        verifier.use_profile(VoiceProfile([x for j, x in enumerate(embeddings) if j != i],
                                          verifier.model))
        scores.append(verifier.score_embedding(e))
    return scores


def run_enroll(config, check: bool = False) -> int:
    threshold = float(config.get("voice", "voice_wake_threshold", default=DEFAULT_THRESHOLD))
    path = profile_path(config)
    if check:
        return _run_check(config, threshold)
    verifier = _ready(config)
    if verifier is None:
        return 1

    print(f"\nRead each line in your normal voice, at your normal distance from the mic. "
          f"Press Enter, then speak; each take is {TAKE_SECS:.0f} s.\n")
    embeddings = []
    with _Mic(config) as mic:
        for n, line in enumerate(LINES, 1):
            while True:
                input(f"[{n}/{len(LINES)}] Press Enter, then say:  {line}")
                speech = speech_only(mic.take(TAKE_SECS))
                if len(speech) >= MIN_SPEECH_SECS * RATE:
                    embeddings.append(verifier.embed(speech).tolist())
                    break
                print("   I barely heard that. Check the mic and try once more.")

    scores = _leave_one_out(verifier, embeddings)
    VoiceProfile(embeddings, verifier.model).save(path)
    print(f"\nSaved your voice profile to {path}.")
    print("How well each take matched the others (1 = identical, your threshold is "
          f"{threshold:.2f}): " + ", ".join(f"{s:.2f}" for s in scores))
    if min(scores) < threshold:
        print("Some takes matched poorly (background noise, or a very different tone). If "
              "Nandi doesn't wake for you, run this again somewhere quieter.")
    print("\nNow anything you say wakes Nandi (in `nandi voice --engine pipecat`); other voices "
          "still need the wake phrase. Test it with: python -m nandi voice-enroll --check")
    return 0


def _run_check(config, threshold: float) -> int:
    profile = VoiceProfile.load(profile_path(config))
    if profile is None:
        print("No voice profile yet. Run: python -m nandi voice-enroll")
        return 1
    verifier = _ready(config)
    if verifier is None:
        return 1
    try:
        verifier.use_profile(profile)
    except ValueError as exc:
        print(exc)
        return 1
    print(f"\nSay anything for each take ({CHECK_SECS:.0f} s), or let someone else talk, or "
          f"play a video. Scores of {threshold:.2f} or more wake Nandi.\n")
    with _Mic(config) as mic:
        for n in range(1, CHECK_TAKES + 1):
            input(f"[{n}/{CHECK_TAKES}] Press Enter, then speak")
            speech = speech_only(mic.take(CHECK_SECS))
            if len(speech) < 0.3 * RATE:
                print("   (nothing heard)")
                continue
            score = verifier.score(speech)
            verdict = "wakes Nandi" if score >= threshold else "ignored"
            print(f"   score {score:.2f}: {verdict}")
    print("\nIf your own takes are ignored, lower [voice] voice_wake_threshold in "
          "config/nandi.toml (or enroll again); if other voices wake Nandi, raise it.")
    return 0
