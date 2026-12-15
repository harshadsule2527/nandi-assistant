"""Your real conversations with Nandi, as speech for testing and tuning the recogniser.

**Keeping turns** (``[stt] keep_turns = true``, or ``nandi voice --engine pipecat --keep-turns``
for one run): each turn Nandi took as you talking to it is saved exactly as the recogniser got
it (16 kHz mono, with the second of room before you spoke), with what it heard, in
``[stt] conversations_dir``: ``data/stt/conversations/<session>/clip-NNN.wav`` and ``.json``.
"Took as you talking to it": once you've enrolled your voice, only turns in your voice while
Nandi is awake or your voice is waking it. Not the TV or a guest, and nothing while it sleeps
after "go to sleep". Without a voice profile, every turn while it's awake (then a guest's
turns are kept too; delete them in review). Like all of ``data/``, it stays on this computer.

**Reviewing** (``nandi stt review``): what Nandi heard can't be used as the right text. It's
the very thing being tested, and training on it would teach the recogniser its own mistakes.
So nothing kept is used until you've checked it. Review plays each turn and shows what Nandi
heard: Enter if it's right, or type what you actually said; n deletes a turn that wasn't you
talking to Nandi (someone else, the TV, noise).

**Using them**: a quarter of the reviewed turns join the speech test set, which
``nandi bench`` and ``nandi stt train`` score, as the kind "conversations with Nandi". They're
chosen by a hash of each turn's name, so always the same ones. The rest join the training
takes, so no turn is both trained on and scored. Review and ``nandi stt status`` also say how
often Nandi heard you wrong live, and which words it misses most.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..logging_setup import get_logger
from .record import RATE, SpeechTracker, clip_meta, new_session_folder, sessions

log = get_logger("nandi.stt.turns")

DEFAULT_DIR = "data/stt/conversations"
KIND = "conversations with Nandi"   # the clips' kind in the test set's by-kind scores
TEST_SHARE = 0.25                   # of reviewed turns, scored in the test set; the rest trained on
RIGHT, FIXED, NOT_ME = "right", "fixed", "not me"   # what review decided about a turn


def conversations_dir(config) -> Path:
    return config.resolve_path(config.get("stt", "conversations_dir", default=DEFAULT_DIR))


def keep_turns_on(config) -> bool:
    return bool(config.get("stt", "keep_turns", default=False))


# -- keeping turns while you talk to Nandi ----------------------------------------------------

class TurnKeeper:
    """Saves the turns the voice pipeline hears. ``wanted(user_id)`` says whether a turn
    counts as you talking to Nandi (the speech-to-text service asks before passing the turn
    on, then saves it after). The session folder is made with the first turn kept."""

    def __init__(self, root: Path, model: str = "",
                 wanted: Callable[[str], bool] = lambda _user_id: True):
        self.root, self.model, self.wanted = root, model, wanted
        self.folder: Path | None = None
        self.saved = 0
        self._lock = threading.Lock()

    def save(self, audio: bytes, heard: str) -> Path | None:
        """Save one turn: ``audio`` is 16-bit 16 kHz mono PCM as the recogniser got it.
        Never raises: a full disk mustn't end the conversation (it's logged instead)."""
        import soundfile

        try:
            with self._lock:
                if self.folder is None:
                    self.folder = new_session_folder(
                        self.root, {"set": "conversation", "model": self.model})
                self.saved += 1
                wav = self.folder / f"clip-{self.saved:03d}.wav"
            pcm = np.frombuffer(audio, dtype="<i2")
            soundfile.write(str(wav), pcm, RATE, subtype="PCM_16")
            wav.with_suffix(".json").write_text(json.dumps({
                "kind": KIND, "heard": heard, "secs": round(len(pcm) / RATE, 2),
                "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "reviewed": False}, indent=1),
                encoding="utf-8")
            log.debug("kept turn", extra={"clip": str(wav), "heard": heard[:80]})
            return wav
        except Exception:  # noqa: BLE001 - saving is a side job; the conversation goes on
            log.exception("could not keep a turn")
            return None


# -- the kept turns on disk -------------------------------------------------------------------

@dataclass
class Turn:
    wav: Path
    meta: dict

    @property
    def name(self) -> str:
        return f"{self.wav.parent.name}/{self.wav.name}"

    @property
    def heard(self) -> str:
        return str(self.meta.get("heard", ""))

    @property
    def verdict(self) -> str | None:
        return self.meta.get("verdict") if self.meta.get("reviewed") else None

    @property
    def text(self) -> str:
        """What you said (written by review), "" until reviewed."""
        txt = self.wav.with_suffix(".txt")
        return txt.read_text(encoding="utf-8").strip() if txt.exists() else ""

    def write(self, meta: dict) -> None:
        self.meta = meta
        self.wav.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")


def turns(root: Path) -> list[Turn]:
    """Every kept turn, oldest first (turns deleted in review keep their notes only)."""
    return [Turn(j.with_suffix(".wav"), clip_meta(j.with_suffix(".wav")))
            for s in sessions(root) for j in sorted(s.glob("clip-*.json"))]


def side(name: str) -> str:
    """"test" or "train": a hash of the turn's name, so a turn never changes sides."""
    bucket = int(hashlib.sha1(name.encode("utf-8")).hexdigest()[:8], 16) / 2**32
    return "test" if bucket < TEST_SHARE else "train"


def usable(root: Path, which: str) -> list[Turn]:
    """Reviewed turns of yours on one side ("test" or "train"), audio and text present."""
    return [t for t in turns(root) if t.verdict in (RIGHT, FIXED) and t.wav.exists()
            and t.text and side(t.name) == which]


def test_clips(config) -> list[tuple[Path, str]]:
    """The turns scored in the speech test set: (audio, what you said)."""
    return [(t.wav, t.text) for t in usable(conversations_dir(config), "test")]


def for_training(wav: Path) -> bool:
    """Whether a turn may be trained on (reviewed as yours, and on the training side)."""
    meta = clip_meta(wav)
    return (bool(meta.get("reviewed")) and meta.get("verdict") in (RIGHT, FIXED)
            and side(f"{wav.parent.name}/{wav.name}") == "train")


def _speech_secs(t: Turn) -> float:
    return float(t.meta.get("speech_secs", t.meta.get("secs", 0)))


# -- what the turns say about the recogniser --------------------------------------------------

def missed_words(pairs: list[tuple[str, str]], top: int = 8) -> list[tuple[str, int]]:
    """The words you said that Nandi heard as something else or not at all, most often
    first. ``pairs``: (what you said, what it heard), both normalised."""
    import jiwer

    pairs = [(r, h) for r, h in pairs if r]
    if not pairs:
        return []
    out = jiwer.process_words([r for r, _ in pairs], [h for _, h in pairs])
    subs, _ins, dels = jiwer.collect_error_counts(out)
    missed: Counter = Counter()
    for (ref, _hyp), n in subs.items():
        missed[ref] += n
    for ref, n in dels.items():
        missed[ref] += n
    return missed.most_common(top)


def summary(root: Path) -> list[str]:
    """How the kept turns stand, and what they say about the recogniser, for status and review."""
    import jiwer

    from ..improve.bench import normalize_text

    kept = turns(root)
    if not kept:
        return []
    verdicts = Counter(t.verdict for t in kept)
    todo = sum(1 for t in kept if t.verdict is None and t.wav.exists())
    lines = [f"  {len(kept)} turns kept, {len(kept) - todo} reviewed: {verdicts[RIGHT]} heard "
             f"right, {verdicts[FIXED]} heard wrong, {verdicts[NOT_ME]} not you talking to Nandi"]
    pairs = [(normalize_text(t.text), normalize_text(t.heard))
             for t in kept if t.verdict in (RIGHT, FIXED)]
    pairs = [(r, h) for r, h in pairs if r]
    if pairs:
        wer = jiwer.wer([r for r, _ in pairs], [h for _, h in pairs])
        lines.append(f"  Live, Nandi heard {100 * wer:.1f}% of your words wrong "
                     f"({len(pairs)} turns, as heard at the time)")
        words = missed_words(pairs)
        if words:
            lines.append("  Words it misses most: " + ", ".join(f"{w} ({n})" for w, n in words))
    test, train = usable(root, "test"), usable(root, "train")
    if test or train:
        lines.append(f"  In the test set: {len(test)} turns. For training: {len(train)} turns, "
                     f"{sum(map(_speech_secs, train)) / 60:.1f} minutes of speech")
    lines.append(f"  Next: nandi stt review   ({todo} to go)" if todo else
                 "  All reviewed.")
    return lines


def training_minutes(config) -> float:
    return sum(map(_speech_secs, usable(conversations_dir(config), "train"))) / 60


# -- nandi stt review ---------------------------------------------------------------------------

class _Speakers:
    """Plays a turn without waiting for it to end, so you can answer while it plays."""

    def __init__(self):
        import sounddevice

        self._sd = sounddevice

    def play(self, audio: np.ndarray) -> None:
        self._sd.stop()
        self._sd.play(audio, RATE)

    def stop(self) -> None:
        self._sd.stop()


def _load(wav: Path) -> np.ndarray:
    import soundfile

    audio, _rate = soundfile.read(str(wav), dtype="float32")
    return audio


INTRO = ("Each turn plays, then shows what Nandi heard. Listen to the whole turn: a wrong word "
         "kept here is a wrong word learned.\n"
         "  Enter = that's what I said | type what you actually said | r = play again | "
         "n = not me talking to Nandi (deleted) | s = skip for now | u = undo the last one | "
         "q = stop")


def review(config, *, ask: Callable[[str], str] = input, speakers=None,
           tracker: Callable[[], SpeechTracker] = SpeechTracker) -> int:
    """``nandi stt review``. ``ask``, ``speakers`` and ``tracker`` are for tests."""
    from ..improve.bench import normalize_text

    root = conversations_dir(config)
    todo = [t for t in turns(root) if t.verdict is None and t.wav.exists()]
    print(f"Your conversations ({root}): {len(todo)} turn(s) to review.")
    if not todo:
        if not turns(root):
            print("None kept yet. Turn it on with [stt] keep_turns = true in config/nandi.toml, "
                  "or for one run: nandi voice --engine pipecat --keep-turns")
        print("\n".join(summary(root)))
        return 0
    print(INTRO)
    speakers = speakers or _Speakers()
    done: list[tuple[Turn, dict]] = []   # reviewed this run, with their notes before, for undo
    i, replay = 0, True
    try:
        while i < len(todo):
            t = todo[i]
            audio = _load(t.wav)
            if replay:
                speakers.play(audio)
            replay = True
            when = t.meta.get("time", "").replace("T", " ")
            answer = ask(f"\n[{i + 1}/{len(todo)}] {t.meta.get('secs', 0):.1f} s, {when}\n"
                         f"  Nandi heard: {t.heard or '(nothing)'}\n  > ").strip()
            key = answer.lower()
            if key == "q":
                break
            if key == "r":
                continue
            if key == "s":
                i += 1
                continue
            if key == "u":
                if not done:
                    print("  Nothing to undo.")
                    replay = False
                    continue
                last, before = done.pop()
                last.write(before)
                last.wav.with_suffix(".txt").unlink(missing_ok=True)
                i = todo.index(last)
                continue
            before = dict(t.meta)
            if key == "n":
                t.write({**t.meta, "reviewed": True, "verdict": NOT_ME})
            else:
                said = answer or t.heard
                if not said:
                    print("  Nandi heard nothing: type what you said, or n if it wasn't you.")
                    replay = False
                    continue
                verdict = RIGHT if normalize_text(said) == normalize_text(t.heard) else FIXED
                speech = tracker().update(audio).speech_secs
                t.wav.with_suffix(".txt").write_text(said, encoding="utf-8")
                t.write({**t.meta, "reviewed": True, "verdict": verdict,
                         "speech_secs": round(speech, 2)})
            done.append((t, before))
            i += 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
    finally:
        speakers.stop()
    # Turns that weren't you are deleted only now, so u could bring one back until here.
    gone = [t for t, _ in done if t.verdict == NOT_ME]
    for t in gone:
        t.wav.unlink(missing_ok=True)
    print(f"\nReviewed {len(done)} turn(s)" + (f", deleted {len(gone)} that weren't you" if gone
                                              else "") + ".")
    log.info("stt review", extra={"reviewed": len(done), "deleted": len(gone)})
    print("\n".join(summary(root)))
    return 0
