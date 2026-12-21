"""Shared recording, session-storage and speech-checking primitives for ``nandi.stt``.

Leaf module (imports no sibling ``record``, ``wake`` or ``turns`` modules) so the STT
package stays a clean acyclic DAG.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .prompts import Prompt

RATE = 16000
TEST_SHARE = 0.25        # fraction of reviewed turns / wake takes held in the test set
CONDITIONS = {
    "close": "where you usually sit, talking normally",
    "far": "across the room, two to four metres from the laptop",
    "noisy": "with background noise: a fan, music or the TV turned low",
    "other": "something else (a headset, another room, lying down...)",
}
MAX_SECS = 15.0        # a take stops here whatever happens
QUIET_SECS = 1.2       # this much quiet after speech ends a take
WAIT_SECS = 10.0       # nothing said for this long: stop and say so
MIN_SPEECH_SECS = 0.4  # a take with less speech than this is redone

ROOM_SECS = 3.0
ROOM_VOICE_SECS = 0.3
ROOM_LOUD_DB = -40.0
SECS_PER_LETTER = (0.035, 0.15)
MIN_MATCH = 35
WAKE_WORDS = frozenset({"hey", "hi", "hello", "okay", "ok", "nandi", "leo"})
UNCHECKED_KINDS = {"hinglish"}


def _record_attr(name: str, default):
    """Read an attribute from ``nandi.stt.record`` if already loaded (preserves test monkeypatches
    without creating a circular import)."""
    mod = sys.modules.get("nandi.stt.record")
    return getattr(mod, name, default) if mod is not None else default


def side(name: str) -> str:
    """"test" or "train": a hash of the take's name, so a take never changes sides."""
    bucket = int(hashlib.sha1(name.encode("utf-8")).hexdigest()[:8], 16) / 2**32
    return "test" if bucket < TEST_SHARE else "train"


class SpeechTracker:
    """Which parts of a take are speech, by Silero voice detection (the model Nandi's live
    voice uses, through Pipecat). Feed it the take so far as often as you like: only the new
    audio is looked at, so checking every 50 ms while recording stays cheap."""

    def __init__(self, rate: int = RATE):
        from pipecat.audio.vad.silero import SileroVADAnalyzer
        from pipecat.audio.vad.vad_analyzer import VADParams

        self.rate = rate
        self._vad = SileroVADAnalyzer()
        self._vad.set_sample_rate(rate)     # Pipecat applies a rate only here, not in __init__
        self._window = self._vad.num_frames_required()
        self._threshold = VADParams().confidence
        self._done = 0
        self.flags: list[bool] = []         # one per window: speech or not

    @property
    def window_secs(self) -> float:
        return self._window / self.rate

    def update(self, audio: np.ndarray) -> "SpeechTracker":
        while self._done + self._window <= len(audio):
            chunk = audio[self._done:self._done + self._window]
            pcm = (np.clip(chunk, -1.0, 1.0) * 32767).astype("<i2").tobytes()
            confidence = np.asarray(self._vad.voice_confidence(pcm), dtype=np.float32).reshape(-1)
            self.flags.append(bool(confidence.size) and float(confidence[0]) >= self._threshold)
            self._done += self._window
        return self

    @property
    def speech_secs(self) -> float:
        return sum(self.flags) * self.window_secs

    def quiet_for(self) -> float:
        """Seconds since speech last stopped (0 while speaking, or before any speech)."""
        if not any(self.flags):
            return 0.0
        tail = len(self.flags) - 1 - self.flags[::-1].index(True)
        return (len(self.flags) - 1 - tail) * self.window_secs

    def finished(self, quiet_secs: float = QUIET_SECS, min_speech_secs: float = 0.3) -> bool:
        """True once there has been speech and then ``quiet_secs`` of quiet."""
        return self.speech_secs >= min_speech_secs and self.quiet_for() >= quiet_secs

    def span(self) -> tuple[int, int] | None:
        """Sample range from the first speech to the end of the last, or None."""
        if not any(self.flags):
            return None
        first = self.flags.index(True)
        last = len(self.flags) - 1 - self.flags[::-1].index(True)
        return first * self._window, (last + 1) * self._window


def trim(audio: np.ndarray, rate: int = RATE, pad_secs: float = 1.0,
         tracker: SpeechTracker | None = None) -> np.ndarray:
    """The take from ``pad_secs`` before the first speech to ``pad_secs`` after the last."""
    tracker_cls = _record_attr("SpeechTracker", SpeechTracker)
    span = (tracker or tracker_cls(rate).update(audio)).span()
    if span is None:
        return audio
    pad = int(pad_secs * rate)
    return audio[max(0, span[0] - pad):min(len(audio), span[1] + pad)]


def problems(audio: np.ndarray, rate: int = RATE, max_secs: float = MAX_SECS,
             tracker: SpeechTracker | None = None,
             min_speech: float = MIN_SPEECH_SECS) -> list[str]:
    """What's wrong with a take, in words (empty if nothing)."""
    tracker_cls = _record_attr("SpeechTracker", SpeechTracker)
    out = []
    speech = (tracker or tracker_cls(rate).update(audio)).speech_secs
    if speech < min_speech:
        out.append("I didn't hear you (check the mic, or speak up)")
    elif len(audio) >= (max_secs - 0.1) * rate:
        out.append(f"it ran to the {max_secs:.0f} s limit; was the whole sentence in?")
    if len(audio) and np.mean(np.abs(audio) > 0.99) > 0.002:
        out.append("it was too loud and distorted (move back a little)")
    return out


def _dbfs(audio: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.mean(np.square(audio, dtype=np.float64))) + 1e-9))


def room_problems(audio: np.ndarray, rate: int = RATE,
                  tracker: SpeechTracker | None = None) -> list[str]:
    """What's wrong with the room, from a few seconds of it while you stay quiet."""
    tracker_cls = _record_attr("SpeechTracker", SpeechTracker)
    out = []
    if (tracker or tracker_cls(rate).update(audio)).speech_secs >= ROOM_VOICE_SECS:
        out.append("I can hear talking: the TV, music with words, or people nearby")
    if len(audio) and _dbfs(audio) > ROOM_LOUD_DB:
        out.append("it's loud: a fan, music or traffic close to the mic")
    return out


def _letters(text: str) -> int:
    return sum(ch.isalpha() for ch in text)


def min_speech_secs(text: str) -> float:
    """About the least speech reading ``text`` takes: a take isn't over before this."""
    return max(0.3, SECS_PER_LETTER[0] * _letters(text))


def length_problem(text: str, speech_secs: float) -> str:
    """Whether a take has far less or far more speech than reading ``text`` takes."""
    letters = _letters(text)
    if not letters:
        return ""
    low, high = SECS_PER_LETTER
    if speech_secs < low * letters:
        return "it stopped before the whole sentence was in"
    if speech_secs > high * letters + 1.0:
        return "there was much more talking than the sentence"
    return ""


def likeness(sentence: str, heard: str) -> int:
    """How like ``sentence`` the recogniser's ``heard`` is, 0-100."""
    from rapidfuzz import fuzz

    from ..improve.bench import normalize_text

    said = [w for w in normalize_text(sentence).split() if w not in WAKE_WORDS]
    got = [w for w in normalize_text(heard).split() if w not in WAKE_WORDS]
    if not said:
        return 100
    return round(fuzz.ratio(" ".join(said), " ".join(got)))


@dataclass(frozen=True)
class Check:
    problem: str = ""
    heard: str | None = None
    match: int | None = None


def check_take(prompt: Prompt, audio: np.ndarray, speech_secs: float, recognizer=None) -> Check:
    """Check a training take against its sentence."""
    unchecked = _record_attr("UNCHECKED_KINDS", UNCHECKED_KINDS)
    problem = length_problem(prompt.text, speech_secs)
    if recognizer is None or prompt.kind in unchecked:
        return Check(problem)
    heard = recognizer.transcribe(audio).strip()
    match = likeness(prompt.text, heard)
    if not problem and match < MIN_MATCH:
        problem = ("I couldn't make out any words" if not heard else
                   "that didn't sound like the sentence")
    return Check(problem, heard, match)


def _keys() -> str:
    """Keys pressed since the last look, lowercased, Enter as "\\n" (Windows console)."""
    try:
        import msvcrt
    except ImportError:
        return ""
    out = ""
    while msvcrt.kbhit():
        key = msvcrt.getwch()
        out += "\n" if key in ("\r", "\n") else key.lower()
    return out


def clip_meta(wav: Path) -> dict:
    try:
        return json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def session_meta(folder: Path) -> dict:
    try:
        return json.loads((folder / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sessions(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "session.json").exists()) \
        if root.is_dir() else []


def _write_wav(path: Path, audio: np.ndarray) -> None:
    import soundfile

    soundfile.write(str(path), np.clip(audio, -1.0, 1.0), RATE, subtype="PCM_16")


def new_session_folder(root: Path, meta: dict) -> Path:
    """A new ``<root>/s<when>/`` folder with ``session.json`` (``created`` plus ``meta``)."""
    root.mkdir(parents=True, exist_ok=True)
    stamp, n = time.strftime("s%Y%m%d-%H%M%S"), 1
    while True:
        folder = root / (stamp if n == 1 else f"{stamp}-{n}")
        try:
            folder.mkdir()
            break
        except FileExistsError:
            n += 1
    (folder / "session.json").write_text(json.dumps(
        {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), **meta}, indent=1), encoding="utf-8")
    return folder


class _Session:
    def __init__(self, root: Path, condition: str, mic_kind: str, which: str = "test"):
        self.root, self.condition, self.mic_kind, self.which = root, condition, mic_kind, which
        self.folder: Path | None = None
        self.saved = 0

    def save(self, prompt: Prompt, audio: np.ndarray, said: str,
             speech_secs: float | None = None, notes: dict | None = None) -> Path:
        if self.folder is None:
            self.folder = new_session_folder(self.root, {
                "set": self.which, "condition": self.condition, "mic": self.mic_kind})
        self.saved += 1
        wav = self.folder / f"clip-{self.saved:03d}.wav"
        _write_wav(wav, audio)
        wav.with_suffix(".txt").write_text(said, encoding="utf-8")
        wav.with_suffix(".json").write_text(json.dumps({
            "prompt_id": prompt.id, "kind": prompt.kind, "prompt": prompt.text,
            "said_as_written": said == prompt.text, "secs": round(len(audio) / RATE, 2),
            "speech_secs": round(speech_secs if speech_secs is not None else len(audio) / RATE, 2),
            **(notes or {})}, indent=1), encoding="utf-8")
        return wav

    def undo(self) -> bool:
        if self.folder is None or self.saved == 0:
            return False
        wav = self.folder / f"clip-{self.saved:03d}.wav"
        for path in (wav, wav.with_suffix(".txt"), wav.with_suffix(".json")):
            path.unlink(missing_ok=True)
        self.saved -= 1
        return True


def _choose_condition(ask: Callable[[str], str], suggested: str) -> str | None:
    print("\nWhere are you for this session?")
    keys = list(CONDITIONS)
    for i, (name, words) in enumerate(CONDITIONS.items(), 1):
        print(f"  {i}. {name:<6} {words}" + ("   <- suggested" if name == suggested else ""))
    while True:
        answer = ask(f"Choose 1-{len(keys)} (Enter = {suggested}, q = quit): ").strip().lower()
        if answer == "":
            return suggested
        if answer == "q":
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(keys):
            return keys[int(answer) - 1]
        if answer in CONDITIONS:
            return answer


def _open_mic(config, mic):
    if mic is not None:
        return "test", mic
    from ..voice.enroll import _Mic
    from ..voice_pipecat import setup_echo_cancellation

    kind = "echo cancellation" if setup_echo_cancellation(config) is not None else "plain"
    return kind, _Mic(config)


def _check_room(m, ask: Callable[[str], str]) -> bool:
    while True:
        print(f"\nChecking the room: stay quiet for {ROOM_SECS:.0f} seconds...")
        audio = m.record(lambda _so_far: False, max_secs=ROOM_SECS)
        issues = room_problems(audio)
        if not issues:
            print("  The room is quiet.")
            return True
        for issue in issues:
            print(f"  {issue[0].upper() + issue[1:]}.")
        answer = ask("  Make it quieter, then Enter = check again | c = carry on anyway | "
                     "q = stop: ").strip().lower()
        if answer == "q":
            return False
        if answer == "c":
            return True


def _take(m, keys: Callable[[], str], ends: str,
          text: str = "") -> tuple[np.ndarray, SpeechTracker, str]:
    tracker_cls = _record_attr("SpeechTracker", SpeechTracker)
    tracker, pressed, least = tracker_cls(), [], min_speech_secs(text)

    def done(audio: np.ndarray) -> bool:
        tracker.update(audio)
        hit = [k for k in keys() if k in ends]
        if hit:
            pressed.append(hit[0])
            return True
        if len(audio) >= WAIT_SECS * RATE and tracker.speech_secs == 0:
            return True
        return tracker.finished(min_speech_secs=least)

    audio = m.record(done, max_secs=MAX_SECS)
    tracker.update(audio)
    return audio, tracker, (pressed[0] if pressed else "")


def _train_loop(m, todo: list[Prompt], session: _Session, ask, keys, checks: bool = True,
                recognizer=None, min_speech: float = MIN_SPEECH_SECS) -> None:
    i, saved_at = 0, []
    while i < len(todo):
        prompt = todo[i]
        how = f"   ({prompt.note})" if prompt.note else ""
        print(f"\n[{i + 1}/{len(todo)}]  {prompt.text}{how}")
        audio, tracker, key = _take(m, keys, "\nrusqp", prompt.text)
        if key == "q":
            raise KeyboardInterrupt
        if key == "r":
            print("  Again:")
            continue
        if key == "s":
            i += 1
            continue
        if key == "u":
            if saved_at and session.undo():
                i = saved_at.pop()
                print("  Deleted the last take; read it again.")
            continue
        if key == "p" or tracker.speech_secs == 0:
            why = "Paused" if key == "p" else "I didn't hear anything, so I've paused"
            if ask(f"  {why}. Enter = carry on, q = stop: ").strip().lower() == "q":
                raise KeyboardInterrupt
            continue
        issues = problems(audio, tracker=tracker, min_speech=min_speech)
        if issues:
            print(f"  {issues[0][0].upper() + issues[0][1:]}. Again:")
            continue
        clip = trim(audio, tracker=tracker)
        check = check_take(prompt, clip, tracker.speech_secs, recognizer) if checks else Check()
        if check.problem:
            heard = f' I heard: "{check.heard}"' if check.heard else ""
            print(f"  {check.problem[0].upper() + check.problem[1:]}.{heard}")
            answer = ask("  Someone talking, or noise? Enter = read it again | k = keep it, I read "
                         "it right | s = skip | q = stop: ").strip().lower()
            if answer == "q":
                raise KeyboardInterrupt
            if answer == "s":
                i += 1
                continue
            if answer != "k":
                print("  Again:")
                continue
        notes = {} if check.heard is None else {"heard": check.heard, "match": check.match}
        if check.problem:
            notes["kept_despite"] = check.problem
        if prompt.note:
            notes["how"] = prompt.note
        session.save(prompt, clip, prompt.text, tracker.speech_secs, notes)
        saved_at.append(i)
        i += 1


def _speech_secs(meta: dict) -> float:
    return float(meta.get("speech_secs", meta.get("secs", 0)))


def _minutes(root: Path) -> float:
    return sum(_speech_secs(clip_meta(w)) for s in sessions(root) for w in s.glob("clip-*.wav")) / 60
