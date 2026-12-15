"""``nandi stt record``: read prompts aloud for the speech test set, one session at a time;
``nandi stt record --train``: the same for the training set, hands-free (see the end).

A session takes the next 50 prompts nobody has recorded yet (about 12 minutes) and asks where
you are (close, across the room, with background noise), so the set covers the ways you
really talk to Nandi. For each prompt: press Enter, read it; recording stops by itself about a
second after you finish (or press Enter again). Then you say whether you read it as written,
or type what you actually said: the reference must be what was said, or the recogniser is
blamed for your slips.

You are never shown what the recogniser heard. Otherwise takes get redone until it gets them
right, and the test set flatters it.

Saved as ``data/bench/speech/<session>/clip-NNN.wav`` (16 kHz mono, 1 s of room either side)
with ``.txt`` (what you said, which ``nandi bench`` scores against) and ``.json`` (the prompt, its
kind, the condition); ``session.json`` describes the session.

Training sessions (``--train``) are for volume: 100 prompts from ``train_prompts.py``, about
ten minutes, and no question after each take. The next prompt is listening as soon as the
last is saved; keys do the rest (r again, u undo the last one, s skip, p pause, q stop, Enter
done). Fluffed a word? Press r and read it again: a training take must be exactly what the
text says. Saved the same way under ``[stt] train_dir`` (``data/stt/train``), which
``nandi bench`` never reads, so nothing trained on is ever scored.

Bad audio is caught while you record, not afterwards (see "checking" below). Before a session,
the room is listened to for 3 s: talking (the TV, people) or loud noise is pointed out before
you start. A take doesn't end until there has been about enough speech for its sentence, so a
cough or a door can't end it early. And each training take is run through Nandi's own
recogniser: if what it heard is nothing like the sentence (someone else talking, you talking to
someone, loud noise), or there was far more or less speech than the sentence takes, you're told
what it heard and read it again, or press k to keep it if it was right (the recogniser is
wrong on exactly the words training is for). The test set is never checked this way: there you
are never shown what the recogniser heard (above).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..logging_setup import get_logger
from .prompts import KINDS, Prompt, prompt_set
from .train_prompts import training_prompts

log = get_logger("nandi.stt.record")

RATE = 16000
SESSION_SIZE = 50
TRAIN_SESSION_SIZE = 100
TRAIN_GOALS = (20, 45)  # minutes of training speech: enough to try a first tuning; a good amount
CONDITIONS = {
    "close": "where you usually sit, talking normally",
    "far": "across the room, two to four metres from the laptop",
    "noisy": "with background noise: a fan, music or the TV turned low",
    "other": "something else (a headset, another room, lying down...)",
}
SUGGESTED = ["close", "close", "far", "noisy"]   # session 1, 2, 3, 4 (then close again)
MAX_SECS = 15.0        # a take stops here whatever happens
QUIET_SECS = 1.2       # this much quiet after speech ends a take
WAIT_SECS = 10.0       # nothing said for this long: stop and say so
MIN_SPEECH_SECS = 0.4  # a take with less speech than this is redone

# Checking (see the module notes). Set from two real sessions on 2026-12-14: a clean one (the
# test set's first 50) and a training session spoilt by background noise and talk.
ROOM_SECS = 3.0           # the room is listened to this long before a session
ROOM_VOICE_SECS = 0.3     # this much speech while you're quiet: the TV or someone is talking
ROOM_LOUD_DB = -40.0      # louder than this (RMS, dB full scale) while you're quiet: a loud fan,
                          # music, traffic. Echo cancellation silences a normal room (-80 dB).
SECS_PER_LETTER = (0.035, 0.15)  # speech per letter of the sentence. Clean takes: 0.054-0.124.
                          # Below: it stopped before the sentence was in (spoilt takes had 0.3 s
                          # of speech for 57 letters). Above (plus 1 s): more talking than the
                          # sentence ("open spotify please" with 5 s of speech).
MIN_MATCH = 35            # how like the sentence the recogniser's words must be, 0-100
                          # (rapidfuzz ratio, wake words left out). Clean takes scored 41 and
                          # up; takes of other talk and noise, mostly under 35.
WAKE_WORDS = frozenset({"hey", "hi", "hello", "okay", "ok", "nandi", "leo"})  # often misheard,
                          # and what training is for: never a reason to redo a take
UNCHECKED_KINDS = {"hinglish"}   # Parakeet is English-only: Hindi comes out as made-up English


# -- listening for the end of a take -----------------------------------------------------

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
    """The take from ``pad_secs`` before the first speech to ``pad_secs`` after the last, so
    a long wait before you start isn't kept. Not tighter: Parakeet needs the room sound
    around speech. Your first 20 clips, cut to 0.3 s either side, went from 1.1% to 3.8%
    words wrong; 1 s kept them at 2.7% (measured 2026-12-11)."""
    span = (tracker or SpeechTracker(rate).update(audio)).span()
    if span is None:
        return audio
    pad = int(pad_secs * rate)
    return audio[max(0, span[0] - pad):min(len(audio), span[1] + pad)]


def problems(audio: np.ndarray, rate: int = RATE, max_secs: float = MAX_SECS,
             tracker: SpeechTracker | None = None,
             min_speech: float = MIN_SPEECH_SECS) -> list[str]:
    """What's wrong with a take, in words (empty if nothing). ``min_speech``: less speech
    than this is "didn't hear you" (lower for a take of one short phrase)."""
    out = []
    speech = (tracker or SpeechTracker(rate).update(audio)).speech_secs
    if speech < min_speech:
        out.append("I didn't hear you (check the mic, or speak up)")
    elif len(audio) >= (max_secs - 0.1) * rate:
        out.append(f"it ran to the {max_secs:.0f} s limit; was the whole sentence in?")
    if len(audio) and np.mean(np.abs(audio) > 0.99) > 0.002:
        out.append("it was too loud and distorted (move back a little)")
    return out


# -- checking the room and each take --------------------------------------------------------

def _dbfs(audio: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.mean(np.square(audio, dtype=np.float64))) + 1e-9))


def room_problems(audio: np.ndarray, rate: int = RATE,
                  tracker: SpeechTracker | None = None) -> list[str]:
    """What's wrong with the room, from a few seconds of it while you stay quiet."""
    out = []
    if (tracker or SpeechTracker(rate).update(audio)).speech_secs >= ROOM_VOICE_SECS:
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
    """Whether a take has far less or far more speech than reading ``text`` takes ("" if
    not). Works for any language, without the recogniser."""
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
    """How like ``sentence`` the recogniser's ``heard`` is, 0-100: letters in common, with
    "four"/"4" and the like counted the same and wake words left out."""
    from rapidfuzz import fuzz

    from ..improve.bench import normalize_text

    said = [w for w in normalize_text(sentence).split() if w not in WAKE_WORDS]
    got = [w for w in normalize_text(heard).split() if w not in WAKE_WORDS]
    if not said:
        return 100                              # only wake words: nothing to go on
    return round(fuzz.ratio(" ".join(said), " ".join(got)))


@dataclass(frozen=True)
class Check:
    """What checking a take found: ``problem`` ("" if none), and what the recogniser
    ``heard`` and its ``match`` to the sentence (None when it wasn't run)."""
    problem: str = ""
    heard: str | None = None
    match: int | None = None


def check_take(prompt: Prompt, audio: np.ndarray, speech_secs: float, recognizer=None) -> Check:
    """Check a training take against its sentence: its length, and with ``recognizer``
    (anything with ``transcribe(audio) -> str``) whether the words are like the sentence."""
    problem = length_problem(prompt.text, speech_secs)
    if recognizer is None or prompt.kind in UNCHECKED_KINDS:
        return Check(problem)
    heard = recognizer.transcribe(audio).strip()
    match = likeness(prompt.text, heard)
    if not problem and match < MIN_MATCH:
        problem = ("I couldn't make out any words" if not heard else
                   "that didn't sound like the sentence")
    return Check(problem, heard, match)


def load_recognizer(config):
    """Nandi's own speech recogniser (``[voice.stt]``) for checking takes, without hotwords;
    None, with a note, if it can't be loaded.

    Without hotwords sherpa decodes greedily, not by beam search: on the spoilt training
    session that was twice as fast (about 0.3 s a take against 0.56 s) and gave words where
    beam search often gave none, so 11 takes that matched their sentence weren't flagged as
    "no words" (measured 2026-12-14). A check only needs the gist, not the app names."""
    import dataclasses

    try:
        from ..voice.asr import ASRConfig, make_recognizer

        cfg = dataclasses.replace(ASRConfig.from_config(config), hotwords="", hotwords_apps=False)
        return make_recognizer(cfg)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        log.warning("stt take check off", extra={"error": str(exc)})
        print(f"(Can't check takes against their sentences: {exc}. Listen out for noise yourself.)")
        return None


def _keys() -> str:
    """Keys pressed since the last look, lowercased, Enter as "\n" (Windows console;
    elsewhere none, and only the quiet ends a take)."""
    try:
        import msvcrt
    except ImportError:
        return ""
    out = ""
    while msvcrt.kbhit():
        key = msvcrt.getwch()
        out += "\n" if key in ("\r", "\n") else key.lower()
    return out


# -- the test set on disk -----------------------------------------------------------------

def set_dir(config) -> Path:
    from ..improve.bench import bench_dir

    return bench_dir(config) / "speech"


def train_dir(config) -> Path:
    return config.resolve_path(config.get("stt", "train_dir", default="data/stt/train"))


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


def recorded_ids(root: Path) -> set[str]:
    return {m["prompt_id"] for s in sessions(root) for w in s.glob("clip-*.wav")
            if (m := clip_meta(w)).get("prompt_id")}


def recorded_prompts(root: Path) -> list[Prompt]:
    """The prompts recorded so far, from each take's notes."""
    out = {}
    for s in sessions(root):
        for w in sorted(s.glob("clip-*.wav")):
            m = clip_meta(w)
            if m.get("prompt_id") and m.get("prompt") and m.get("kind") in KINDS:
                out.setdefault(m["prompt_id"], Prompt(m["prompt_id"], m["kind"], m["prompt"]))
    return list(out.values())


def test_prompts(config, names: list[str]) -> list[Prompt]:
    """The test set as it stands: what you've recorded, plus the rest to record."""
    return prompt_set(names, recorded_prompts(set_dir(config)))


def app_names(config) -> list[str]:
    from ..tools.app_index import AppIndex
    from ..tools.permissions import load_permissions

    perms = load_permissions(config)
    return AppIndex(aliases=perms.allowed_apps(), deny=perms.denied_apps(),
                    background=False).spoken_names()


def _write_wav(path: Path, audio: np.ndarray) -> None:
    import soundfile

    soundfile.write(str(path), np.clip(audio, -1.0, 1.0), RATE, subtype="PCM_16")


def new_session_folder(root: Path, meta: dict) -> Path:
    """A new ``<root>/s<when>/`` folder with ``session.json`` (``created`` plus ``meta``).
    Never two sessions in one folder: a second one in the same second gets ``-2``."""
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


# -- a session ------------------------------------------------------------------------------

class _Session:
    def __init__(self, root: Path, condition: str, mic_kind: str, which: str = "test"):
        self.root, self.condition, self.mic_kind, self.which = root, condition, mic_kind, which
        self.folder: Path | None = None
        self.saved = 0

    def save(self, prompt: Prompt, audio: np.ndarray, said: str,
             speech_secs: float | None = None, notes: dict | None = None) -> Path:
        """Save a take. ``notes`` go into its ``.json`` too (a training take's check)."""
        if self.folder is None:                  # created with its first clip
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
        """Delete the last saved take (its files); False if there's none."""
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
    """Listen to the room before a session until it's quiet or you carry on anyway; False if
    you'd rather stop."""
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


def record_session(config, size: int | None = None, *, train: bool = False, mic=None,
                   ask: Callable[[str], str] = input, keys: Callable[[], str] = _keys,
                   names: list[str] | None = None, checks: bool = True,
                   recognizer=None) -> int:
    """Record one session of the test set, or with ``train`` of the training set. ``mic``,
    ``ask``, ``keys`` and ``names`` are for tests (the mic, questions on the console, keys
    pressed while recording, app names), as are ``checks`` (False: no room check, and
    training takes aren't checked) and ``recognizer`` (instead of Nandi's own, for checking
    training takes)."""
    names = app_names(config) if names is None else names
    root = train_dir(config) if train else set_dir(config)
    test = test_prompts(config, names)
    prompts = training_prompts(names, test) if train else test
    size = size or (TRAIN_SESSION_SIZE if train else SESSION_SIZE)
    label = "Training set" if train else "Speech test set"
    done = recorded_ids(root)
    todo = [p for p in prompts if p.id not in done][:max(1, size)]
    print(f"{label}: {len(done)} of {len(prompts)} prompts recorded in {len(sessions(root))} "
          f"session(s), {_minutes(root):.0f} minutes of speech.")
    if not todo:
        print("All of them are recorded.")
        return 0
    suggested = SUGGESTED[len(sessions(root)) % len(SUGGESTED)]
    if train:
        print(f"This session: {len(todo)} prompts, about {round(len(todo) * 6 / 60)} minutes, "
              "hands-free: each prompt is listening as soon as it shows, and the next comes "
              "when you finish. Read exactly what it says; if you fluff a word, press r and read "
              "it again. If someone talks to you, press p first. Each take is checked: if it "
              "doesn't sound like the sentence, you're asked before it's kept.\n  Keys: r again "
              "| u undo the last one | s skip | p pause | q stop | Enter done")
    else:
        print(f"This session: {len(todo)} prompts, about {round(len(todo) * 14 / 60)} minutes. "
              "Read each one in your normal voice, the way you'd say it to Nandi. Saved takes are "
              "kept if you stop early; the next session carries on.")
    condition = _choose_condition(ask, suggested)
    if condition is None:
        return 0
    if train and checks and recognizer is None:
        print("Loading the speech recogniser, to check each take...")
        recognizer = load_recognizer(config)
    mic_kind, mic_cm = _open_mic(config, mic)
    session = _Session(root, condition, mic_kind, "train" if train else "test")
    try:
        with mic_cm as m:
            # A noisy session is noisy on purpose; any other should start in a quiet room.
            if checks and condition != "noisy" and not _check_room(m, ask):
                raise KeyboardInterrupt
            if train:
                _train_loop(m, todo, session, ask, keys, checks, recognizer)
            else:
                _test_loop(m, todo, session, ask, keys)
    except KeyboardInterrupt:
        print("\nStopped.")
    where = f" in {session.folder}" if session.folder else ""
    print(f"Saved {session.saved} take(s){where}. {label}: {len(done) + session.saved} of "
          f"{len(prompts)}, {_minutes(root):.0f} minutes of speech.")
    log.info("stt session", extra={"set": session.which, "saved": session.saved,
                                   "condition": condition})
    return 0


def _take(m, keys: Callable[[], str], ends: str,
          text: str = "") -> tuple[np.ndarray, SpeechTracker, str]:
    """One take of ``text``: until you've spoken about enough for it and gone quiet, nothing
    is said for ``WAIT_SECS``, or a key in ``ends`` is pressed (returned, "" if none)."""
    tracker, pressed, least = SpeechTracker(), [], min_speech_secs(text)

    def done(audio: np.ndarray) -> bool:
        tracker.update(audio)
        hit = [k for k in keys() if k in ends]
        if hit:
            pressed.append(hit[0])
            return True
        if len(audio) >= WAIT_SECS * RATE and tracker.speech_secs == 0:
            return True                        # nothing said: stop waiting
        return tracker.finished(min_speech_secs=least)   # a cough alone doesn't end it

    audio = m.record(done, max_secs=MAX_SECS)
    tracker.update(audio)
    return audio, tracker, (pressed[0] if pressed else "")


def _test_loop(m, todo: list[Prompt], session: _Session, ask, keys) -> None:
    for i, prompt in enumerate(todo, 1):
        while True:
            start = ask(f"\n[{i}/{len(todo)}] {KINDS[prompt.kind]}\n    {prompt.text}\n"
                        "  Press Enter, then read it (q = stop): ").strip().lower()
            if start == "q":
                raise KeyboardInterrupt
            print("  ...recording (it stops when you do, or press Enter)")
            audio, tracker, _ = _take(m, keys, "\n", prompt.text)
            issues = problems(audio, tracker=tracker)
            if issues and issues[0].startswith("I didn't hear"):
                print(f"  {issues[0]}. Again.")
                continue
            for issue in issues:
                print(f"  Note: {issue}.")
            answer = ask("  Enter = keep | r = redo | e = I said it differently | "
                         "s = skip | q = stop: ").strip().lower()
            if answer == "r":
                continue
            if answer == "s":
                break
            if answer == "q":
                raise KeyboardInterrupt
            said = prompt.text
            if answer == "e":
                said = ask("  Type exactly what you said: ").strip()
                if not said:
                    continue
            session.save(prompt, trim(audio, tracker=tracker), said, tracker.speech_secs)
            break


def _train_loop(m, todo: list[Prompt], session: _Session, ask, keys, checks: bool = True,
                recognizer=None, min_speech: float = MIN_SPEECH_SECS) -> None:
    """Hands-free: keep what was read cleanly, redo the rest, without a question per take
    (only when its check finds a problem, see ``check_take``; none without ``checks``).
    A prompt's ``note`` (how to say it) is shown with it and kept in the take's notes."""
    i, saved_at = 0, []                        # saved_at: index of each take saved, for undo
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
        if issues:                             # cut off, too quiet or distorted: not training data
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
            notes["kept_despite"] = check.problem   # you said it was right
        if prompt.note:
            notes["how"] = prompt.note
        session.save(prompt, clip, prompt.text, tracker.speech_secs, notes)
        saved_at.append(i)
        i += 1


def _speech_secs(meta: dict) -> float:
    return float(meta.get("speech_secs", meta.get("secs", 0)))


def _minutes(root: Path) -> float:
    """Minutes of speech (not counting the room kept around each take)."""
    return sum(_speech_secs(clip_meta(w)) for s in sessions(root) for w in s.glob("clip-*.wav")) / 60


# -- status ---------------------------------------------------------------------------------

def status(config, names: list[str] | None = None) -> int:
    """How far the test and training sets have come: takes per kind and per place, what's
    left, your "Hey Nandi" takes (``wake.summary``), your kept conversation turns
    (``turns.summary``), and (training) minutes of speech, theirs included, against the goals."""
    names = app_names(config) if names is None else names
    root = set_dir(config)
    test = test_prompts(config, names)
    _set_status(f"Speech test set ({root})", root, test)
    older = [w for w in root.glob("*.wav") if w.with_suffix(".txt").exists()] if root.is_dir() else []
    if older:
        print(f"  plus {len(older)} older clip(s) from before the test set (also scored)")
    left = len(test) - len(recorded_ids(root) & {p.id for p in test})
    print(f"  Next: nandi stt record   ({min(left, SESSION_SIZE)} prompts)" if left else
          "  Complete. Score the recogniser on it: nandi bench --suite stt")

    # "Hey Nandi" takes (stt/wake.py): part test set, part training.
    from . import wake

    wroot = wake.wake_dir(config)
    print(f"\n{wake.KIND} ({wroot}):")
    print("\n".join(wake.summary(wroot)))

    # Kept turns of your conversations (stt/turns.py): part test set, part training.
    from .turns import conversations_dir, summary, training_minutes

    croot = conversations_dir(config)
    talk = summary(croot)
    if talk:
        print(f"\nYour conversations with Nandi ({croot}):")
        print("\n".join(talk))

    troot = train_dir(config)
    print()
    _set_status(f"Training set ({troot})", troot, training_prompts(names, test), counts=False)
    minutes = _minutes(troot) + training_minutes(config)
    first, good = TRAIN_GOALS
    if minutes < first:
        goal = f"{first} minutes to try a first tuning"
    elif minutes < good:
        goal = f"enough for a first tuning; {good} minutes is a good amount"
    else:
        goal = "a good amount"
    print(f"  {minutes:.1f} minutes of speech for training"
          f"{' (with your reviewed conversations)' if talk else ''}: {goal}")
    print(f"  Next: nandi stt record --train   ({TRAIN_SESSION_SIZE} prompts, about ten minutes)")
    if minutes >= first:
        print("  Ready to tune: nandi stt train   (with Nandi stopped; it's adopted only if better)")
    return 0


def _set_status(title: str, root: Path, prompts: list[Prompt], counts: bool = True) -> None:
    from collections import Counter

    folders = sessions(root)
    clips = [(w, clip_meta(w)) for s in folders for w in sorted(s.glob("clip-*.wav"))]
    done = {m.get("prompt_id") for _, m in clips} & {p.id for p in prompts}
    print(f"{title}:")
    print(f"  {len(done)} of {len(prompts)} prompts recorded, {len(clips)} takes in "
          f"{len(folders)} session(s), {_minutes(root):.1f} minutes of speech")
    if not clips:
        return
    have, want = Counter(m.get("kind") for _, m in clips), Counter(p.kind for p in prompts)
    print("  By kind:")
    for kind, words in KINDS.items():
        print(f"    {words:<34} {have.get(kind, 0):>4}" + (f" of {want.get(kind, 0)}" if counts else ""))
    places = Counter(session_meta(s).get("condition", "?") for s in folders for _ in s.glob("clip-*.wav"))
    print("  By place: " + ", ".join(f"{k} {v}" for k, v in places.most_common()))
    edited = sum(1 for _, m in clips if m.get("said_as_written") is False)
    if edited:
        print(f"  {edited} take(s) where you said it differently (scored against what you said)")
