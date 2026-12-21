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
from .common import (  # noqa: F401 - re-exported for callers & tests
    CONDITIONS,
    MAX_SECS,
    MIN_MATCH,
    MIN_SPEECH_SECS,
    QUIET_SECS,
    RATE,
    ROOM_LOUD_DB,
    ROOM_SECS,
    ROOM_VOICE_SECS,
    SECS_PER_LETTER,
    UNCHECKED_KINDS,
    WAIT_SECS,
    WAKE_WORDS,
    Check,
    SpeechTracker,
    _check_room,
    _choose_condition,
    _dbfs,
    _keys,
    _letters,
    _minutes,
    _open_mic,
    _Session,
    _speech_secs,
    _take,
    _train_loop,
    _write_wav,
    check_take,
    clip_meta,
    length_problem,
    likeness,
    min_speech_secs,
    new_session_folder,
    problems,
    room_problems,
    session_meta,
    sessions,
    trim,
)
from .prompts import KINDS, Prompt, prompt_set
from .train_prompts import training_prompts

log = get_logger("nandi.stt.record")

SESSION_SIZE = 50
TRAIN_SESSION_SIZE = 100
# Minutes of training speech: enough to try a first tuning; a good amount.
# The first was 20 until 2026-12-20, when a dry run on 4.3 min (106 takes + 25 Hey Nandi)
# already beat the current model on the test set: 15.5% -> 12.5% words wrong, Hey Nandi
# 60% -> 0%, Hinglish and app names barely moved. The owner chose to start tuning on what
# was recorded; self-improvement's trial still decides whether the tuned model is kept.
TRAIN_GOALS = (4, 45)
SUGGESTED = ["close", "close", "far", "noisy"]   # session 1, 2, 3, 4 (then close again)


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


def set_dir(config) -> Path:
    from ..improve.bench import bench_dir

    return bench_dir(config) / "speech"


def train_dir(config) -> Path:
    return config.resolve_path(config.get("stt", "train_dir", default="data/stt/train"))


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
