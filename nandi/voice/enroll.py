"""``nandi voice-enroll``: teach Nandi your voice for follow-ups and optional voice wake.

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

from ..stt.common import SpeechTracker, problems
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
VALIDATION_LINES = [
    "What do I have planned for tomorrow morning?",
    "Can you tell me a little more about that?",
]
TAKE_SECS = 10.0
MIN_SPEECH_SECS = 1.5
CHECK_TAKES = 4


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

    def describe(self) -> None:
        if self._device is not None:
            name = self._device.device_names().get("mic")
        else:
            import sounddevice as sd
            name = sd.query_devices(self._stream.device, kind="input")["name"]
        print(f"Microphone: {name or 'system default'}")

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
    from ..voice_pipecat import _quiet_pipecat_logs

    _quiet_pipecat_logs(config)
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


def _sentence(mic: _Mic, prompt: str, minimum: float) -> np.ndarray | None:
    """Wait for a complete spoken sentence. Never enroll silence, noise or a cut-off take."""
    tracker = SpeechTracker()
    input(f"{prompt} Press Enter, then speak: ")
    audio = mic.record(lambda a: tracker.update(a).finished(min_speech_secs=minimum),
                       max_secs=TAKE_SECS)
    tracker.update(audio)
    issues = problems(audio, tracker=tracker, min_speech=minimum, max_secs=TAKE_SECS)
    print(f"   Detected {tracker.speech_secs:.1f} s of speech.")
    if issues:
        print("   " + " ".join(issues))
        return None
    return audio


def _read_line(mic: _Mic, prompt: str) -> np.ndarray | None:
    for _ in range(3):
        audio = _sentence(mic, prompt, MIN_SPEECH_SECS)
        if audio is not None and len(speech_only(audio)) >= MIN_SPEECH_SECS * RATE:
            return audio
        print("   Please read the full line clearly at your usual distance.")
    return None


def run_enroll(config, check: bool = False) -> int:
    threshold = float(config.get("voice", "voice_wake_threshold", default=DEFAULT_THRESHOLD))
    path = profile_path(config)
    if check:
        return _run_check(config, threshold)
    verifier = _ready(config)
    if verifier is None:
        return 1

    print(f"\nRead {len(LINES)} lines at your usual distance, then {len(VALIDATION_LINES)} "
          "separate test lines. Pause after each sentence. Turn off nearby speech or music.\n")
    embeddings = []
    with _Mic(config) as mic:
        mic.describe()
        for n, line in enumerate(LINES, 1):
            audio = _read_line(mic, f"[{n}/{len(LINES)}] {line}")
            if audio is None:
                print("No profile saved. Check the microphone and try again.")
                return 1
            embeddings.append(verifier.embed(speech_only(audio)).tolist())

        scores = _leave_one_out(verifier, embeddings)
        print(f"Each line compared with the others (minimum {threshold:.3f}): "
              + ", ".join(f"{s:.3f}" for s in scores))
        if not all(s >= threshold for s in scores):
            print("The takes were inconsistent. No profile changed. Try again in a quiet room.")
            return 1
        candidate = VoiceProfile(embeddings, verifier.model)
        verifier.use_profile(candidate)
        for n, line in enumerate(VALIDATION_LINES, 1):
            audio = _read_line(mic, f"[Test {n}/{len(VALIDATION_LINES)}] {line}")
            if audio is None:
                print("Could not verify the new profile. No profile changed.")
                return 1
            score = verifier.score(audio)
            print(f"   New profile score {score:.3f} (minimum {threshold:.3f})")
            if not score >= threshold:
                print("The new profile missed a follow-up. No profile changed.")
                return 1

    if path.exists():
        backup = path.with_name(f"{path.stem}.previous-{time.time_ns()}{path.suffix}")
        with backup.open("xb") as previous:
            previous.write(path.read_bytes())
        print(f"Previous profile backed up to {backup}.")
    candidate.save(path)
    print(f"\nSaved your voice profile to {path}.")
    print("Start or restart Nandi to use the new profile. Your wake settings are unchanged.")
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
    print(f"\nSay a full sentence at your usual distance, then pause. "
          f"Scores of {threshold:.3f} or more match your voice profile. "
          "This check leaves your profile and settings unchanged.\n")
    matched = 0
    scored = 0
    with _Mic(config) as mic:
        mic.describe()
        for n in range(1, CHECK_TAKES + 1):
            audio = _sentence(mic, f"[{n}/{CHECK_TAKES}]", minimum=0.4)
            if audio is None:
                continue
            # Pass the raw take just like live STT. score() trims silence itself.
            score = verifier.score(audio)
            scored += 1
            matched += int(score >= threshold)
            verdict = "match" if score >= threshold else "below threshold"
            print(f"   Score {score:.3f} ({verdict})")
    print(f"\n{matched} of {scored} scored takes matched. {CHECK_TAKES - scored} unusable.")
    if scored and matched < scored:
        print("If your own sentences repeatedly miss, try again in a quiet room at your "
              "usual distance. Run python -m nandi voice-enroll to replace the profile if needed.")
    return 0
