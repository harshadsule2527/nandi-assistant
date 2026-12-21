"""``nandi stt record --wake``: "Hey Nandi" on its own, said many ways, to tune the speech
recogniser to the name as *you* say it, and to measure how often it would wake Nandi.

Why: said alone (about 0.7 s of speech), "Hey Nandi" is the hardest thing Nandi has to hear. On
six said to the mic (2026-12-15) Parakeet heard nothing at all in five, and wrote the rest as
"Hennandy", "Hen and the" and "A N and D", which no wake phrase matches. ``[voice.stt]
blank_penalty`` fixed some of the empty ones; the rest is how the model hears your voice, which
only tuning it on your voice can change.

**A session** (about 3 minutes): 36 takes, each a wake phrase ("Hey Nandi", "Hi Nandi",
"Okay Nandi", "Hello Nandi", "Nandi") with how to say it ("quickly, in passing", "louder, as
if from across the room"...). "Hey Nandi", what you say most, comes twice as often.
Hands-free, like a training session (``record.py``): say it, stop, and the next one is
listening; keys r again, u undo, s skip, p pause, q stop. Saved like the other takes, under
``[stt] wake_dir`` (``data/stt/wake/<session>/clip-NNN.wav``, ``.txt``, ``.json``). Sessions
can be recorded again and again: more takes, in more places, are better.

**Using them**: as with your conversation turns (``turns.py``), a quarter (by a hash of each
take's name, so always the same ones) are on the test side. ``nandi bench`` scores them with
the rest of your test set, as the kind "Hey Nandi on its own", and reports ``stt.wake_pct``:
how many of them the recogniser heard well enough to wake Nandi (your ``[voice]
wake_phrases``, matched the way Pipecat matches them). ``nandi stt train`` trains on the rest
and counts a tuned model that wakes clearly more often as better.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from pathlib import Path

from ..logging_setup import get_logger
from .common import (
    _check_room,
    _choose_condition,
    _keys,
    _open_mic,
    _Session,
    _train_loop,
    clip_meta,
    session_meta,
    sessions,
    side,
)
from .prompts import Prompt

log = get_logger("nandi.stt.wake")

DEFAULT_DIR = "data/stt/wake"
KIND = "Hey Nandi on its own"     # the takes' kind in the test set's by-kind scores
PHRASES = ("Hey Nandi", "Hi Nandi", "Okay Nandi", "Hello Nandi", "Nandi")
STYLES = (                        # how to say it, and the take's punctuation
    ("the way you usually say it", "."),
    ("quickly, in passing", "."),
    ("quietly", "."),
    ("louder, as if from across the room", "."),
    ("slowly and clearly", "."),
    ("as a question", "?"),
)
MIN_SPEECH_SECS = 0.25            # "Nandi" alone can be under the usual 0.4 s
SUGGESTED = ["close", "far", "noisy"]   # session 1, 2, 3 (then close again)


def wake_dir(config) -> Path:
    return config.resolve_path(config.get("stt", "wake_dir", default=DEFAULT_DIR))


def prompts() -> list[Prompt]:
    """One session's takes: every phrase in every style, "Hey Nandi" twice, in a fixed
    shuffle so the phrases and styles come mixed."""
    out = []
    for phrase in PHRASES:
        for how, end in STYLES:
            for n in range(2 if phrase == "Hey Nandi" else 1):
                pid = f"wake-{hashlib.sha1(f'{phrase}|{how}|{n}'.encode()).hexdigest()[:8]}"
                out.append(Prompt(pid, KIND, phrase + end, how))
    return sorted(out, key=lambda p: p.id)


# -- would it wake Nandi? -----------------------------------------------------------------------

def wake_phrases(config) -> list[str]:
    return [str(p) for p in config.get("voice", "wake_phrases", default=[]) or []]


def _pattern(phrase: str) -> re.Pattern:
    # As Pipecat's WakePhraseUserTurnStartStrategy builds them: the words, any spacing
    # between them, whole words, any case. (A test checks the two agree.)
    return re.compile(r"\b" + r"\s*".join(re.escape(w) for w in phrase.split()) + r"\b",
                      re.IGNORECASE)


def wakes(text: str, phrases: list[str]) -> bool:
    """Whether Nandi's voice would wake on hearing ``text``: one of ``phrases`` in it, with
    punctuation taken out (not made a space: "Hey,Nandi" is "HeyNandi"), as Pipecat does."""
    plain = re.sub(r"[^\w\s]", "", text)
    return any(_pattern(p).search(plain) for p in phrases)


# -- the takes on disk --------------------------------------------------------------------------

def _clips(root: Path) -> list[tuple[Path, str]]:
    out = []
    for folder in sessions(root):
        for wav in sorted(folder.glob("clip-*.wav")):
            txt = wav.with_suffix(".txt")
            if txt.exists() and (text := txt.read_text(encoding="utf-8").strip()):
                out.append((wav, text))
    return out


def _side(wav: Path) -> str:
    return side(f"{wav.parent.name}/{wav.name}")


def test_clips(config) -> list[tuple[Path, str]]:
    """The takes scored in the speech test set: (audio, what you said)."""
    return [(w, t) for w, t in _clips(wake_dir(config)) if _side(w) == "test"]


def for_training(wav: Path) -> bool:
    """Whether a take may be trained on (it's on the training side)."""
    return _side(wav) == "train"


def summary(root: Path) -> list[str]:
    """Lines for ``nandi stt status``."""
    from collections import Counter

    clips = _clips(root)
    if not clips:
        return ["  None yet. They teach the recogniser the name as you say it: "
                "nandi stt record --wake   (about 3 minutes)"]
    test = sum(_side(w) == "test" for w, _ in clips)
    places = Counter(session_meta(w.parent).get("condition", "?") for w, _ in clips)
    secs = sum(float(clip_meta(w).get("speech_secs", 0)) for w, _ in clips)
    return [f"  {len(clips)} takes in {len(sessions(root))} session(s), {secs / 60:.1f} minutes "
            f"of speech: {test} in the test set, {len(clips) - test} for training",
            "  By place: " + ", ".join(f"{k} {v}" for k, v in places.most_common()),
            "  How often they'd wake Nandi: nandi bench --suite stt",
            "  More (another place is best): nandi stt record --wake"]


# -- recording a session ------------------------------------------------------------------------

def record_session(config, size: int | None = None, *, mic=None,
                   ask: Callable[[str], str] = input, keys: Callable[[], str] = _keys,
                   checks: bool = True) -> int:
    """Record one session of wake takes. ``mic``, ``ask``, ``keys`` and ``checks`` are for
    tests, as in ``record.record_session``."""
    root = wake_dir(config)
    todo = prompts()[:max(1, size)] if size else prompts()
    before = len(_clips(root))
    print(f"Hey Nandi on its own: {before} take(s) so far, in {len(sessions(root))} session(s).")
    print(f"This session: {len(todo)} takes, about {max(1, round(len(todo) * 5 / 60))} minutes, "
          "hands-free. Each shows a wake phrase and how to say it: say it that way, once, then "
          "stop; the next one is listening as soon as it shows. Fluffed it, or said something "
          "else? Press r and say it again.\n  Keys: r again | u undo the last one | s skip | "
          "p pause | q stop | Enter done")
    condition = _choose_condition(ask, SUGGESTED[len(sessions(root)) % len(SUGGESTED)])
    if condition is None:
        return 0
    mic_kind, mic_cm = _open_mic(config, mic)
    session = _Session(root, condition, mic_kind, "wake")
    try:
        with mic_cm as m:
            # A noisy session is noisy on purpose; any other should start in a quiet room.
            if checks and condition != "noisy" and not _check_room(m, ask):
                raise KeyboardInterrupt
            # No recogniser check: mishearing the name is exactly what these takes are for.
            _train_loop(m, todo, session, ask, keys, checks, None,
                        min_speech=MIN_SPEECH_SECS)
    except KeyboardInterrupt:
        print("\nStopped.")
    where = f" in {session.folder}" if session.folder else ""
    print(f"Saved {session.saved} take(s){where}. Hey Nandi on its own: "
          f"{before + session.saved} take(s).")
    log.info("stt session", extra={"set": "wake", "saved": session.saved,
                                   "condition": condition})
    return 0
