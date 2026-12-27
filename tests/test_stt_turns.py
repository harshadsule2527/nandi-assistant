"""Keeping your real turns with Nandi (``[stt] keep_turns``) and reviewing them
(``nandi stt review``): they become test and training speech only once you've checked them."""

from __future__ import annotations

import asyncio
import json
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile

from nandi.config import Config, load_config
from nandi.stt import record, train, turns


def _config(tmp_path, **stt) -> Config:
    cfg = load_config()
    data = dict(cfg.data)
    data["bench"] = {**data.get("bench", {}), "dir": str(tmp_path / "bench")}
    data["stt"] = {**data.get("stt", {}), "train_dir": str(tmp_path / "train"),
                   "conversations_dir": str(tmp_path / "talk"), "runs_dir": str(tmp_path / "runs"),
                   **stt}
    return Config(data, root=tmp_path)


def _pcm(secs: float = 2.0) -> bytes:
    t = np.arange(int(16000 * secs)) / 16000
    return (0.2 * np.sin(2 * np.pi * 220 * t) * 32767).astype("<i2").tobytes()


def _kept(root: Path, heard: list[str]) -> list[Path]:
    keeper = turns.TurnKeeper(root, model="models/asr/parakeet")
    return [keeper.save(_pcm(), h) for h in heard]


class _Speakers:
    def __init__(self):
        self.played, self.stopped = 0, False

    def play(self, audio):
        assert audio.dtype == np.float32 and len(audio) == 32000
        self.played += 1

    def stop(self):
        self.stopped = True


class _Tracker:
    def update(self, audio):
        return types.SimpleNamespace(speech_secs=1.25)


def _review(config, answers: list[str]):
    asked = []
    speakers = _Speakers()

    def ask(prompt):
        asked.append(prompt)
        if not answers:
            raise EOFError
        return answers.pop(0)

    assert turns.review(config, ask=ask, speakers=speakers, tracker=_Tracker) == 0
    return asked, speakers


# -- keeping turns ------------------------------------------------------------------------------

def test_a_kept_turn_is_the_audio_the_recogniser_got_and_what_it_heard(tmp_path):
    a, b = _kept(tmp_path / "talk", ["open notepad", "what time is it"])
    assert a.parent == b.parent and a.name == "clip-001.wav" and b.name == "clip-002.wav"
    audio, rate = soundfile.read(str(a), dtype="int16")
    assert rate == 16000 and audio.tobytes() == _pcm()
    meta = json.loads(a.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["heard"] == "open notepad" and meta["kind"] == turns.KIND
    assert meta["secs"] == 2.0 and meta["reviewed"] is False
    assert not a.with_suffix(".txt").exists()      # nothing is a reference until reviewed
    session = json.loads((a.parent / "session.json").read_text(encoding="utf-8"))
    assert session["set"] == "conversation" and session["model"] == "models/asr/parakeet"


def test_keeping_a_turn_never_stops_the_conversation(tmp_path):
    (tmp_path / "talk").write_text("a file where the folder should be")
    assert turns.TurnKeeper(tmp_path / "talk").save(_pcm(), "hello") is None


def test_unreviewed_turns_are_neither_scored_nor_trained_on(tmp_path):
    config = _config(tmp_path)
    _kept(tmp_path / "talk", [f"turn {i}" for i in range(20)])
    assert turns.test_clips(config) == []
    assert train.takes(tmp_path / "talk", keep=turns.for_training) == []


def test_a_turn_always_lands_on_the_same_side_about_a_quarter_in_the_test_set():
    names = [f"s20261215-1000{i % 60:02d}/clip-{i:03d}.wav" for i in range(2000)]
    sides = [turns.side(n) for n in names]
    assert sides == [turns.side(n) for n in names]
    assert 0.2 < sides.count("test") / len(sides) < 0.3


# -- reviewing them -------------------------------------------------------------------------------

def test_review_right_fixed_not_me_skip_and_replay(tmp_path):
    config = _config(tmp_path)
    wavs = _kept(tmp_path / "talk", ["open note pad", "call mom", "thanks for watching",
                                     "set a timer"])
    asked, speakers = _review(config, ["", "r", "Call Dad.", "n", "s"])
    assert len(asked) == 5 and "Nandi heard: open note pad" in asked[0]
    assert speakers.played == 5 and speakers.stopped

    first, second = (json.loads(w.with_suffix(".json").read_text(encoding="utf-8"))
                     for w in wavs[:2])
    assert first["verdict"] == turns.RIGHT and first["speech_secs"] == 1.25
    assert wavs[0].with_suffix(".txt").read_text(encoding="utf-8") == "open note pad"
    assert second["verdict"] == turns.FIXED
    assert wavs[1].with_suffix(".txt").read_text(encoding="utf-8") == "Call Dad."
    assert not wavs[2].exists()                      # not you: its audio is deleted
    assert json.loads(wavs[2].with_suffix(".json").read_text())["verdict"] == turns.NOT_ME
    assert wavs[3].exists() and not wavs[3].with_suffix(".txt").exists()   # skipped: still to do

    asked, _ = _review(config, ["q"])                # next time: only what's left
    assert len(asked) == 1 and "set a timer" in asked[0]


def test_typing_the_same_words_counts_as_heard_right(tmp_path):
    config = _config(tmp_path)
    wav, = _kept(tmp_path / "talk", ["open notepad"])
    _review(config, ["Open Notepad."])
    assert json.loads(wav.with_suffix(".json").read_text())["verdict"] == turns.RIGHT


def test_undo_brings_back_the_last_turn_even_one_marked_not_me(tmp_path):
    config = _config(tmp_path)
    a, b, c = _kept(tmp_path / "talk", ["hello there", "open spotify", "stop"])
    # a right, b not me; at c: u (back to b), fixed; at c: u, u (back to a), "x"; at b: q.
    asked, _ = _review(config, ["", "n", "u", "open Spotify please", "u", "u", "x", "q"])
    assert ["hello there" in asked[0], "open spotify" in asked[3], "hello there" in asked[6],
            "open spotify" in asked[7]] == [True] * 4
    assert b.exists() and not b.with_suffix(".txt").exists()      # not deleted, not reviewed
    assert json.loads(b.with_suffix(".json").read_text())["reviewed"] is False
    assert a.with_suffix(".txt").read_text() == "x"
    assert json.loads(a.with_suffix(".json").read_text())["verdict"] == turns.FIXED


def test_a_turn_heard_as_nothing_needs_the_words_typed(tmp_path):
    config = _config(tmp_path)
    wav, = _kept(tmp_path / "talk", [""])
    asked, _ = _review(config, ["", "remind me at five"])
    assert len(asked) == 2 and "(nothing)" in asked[0]
    assert wav.with_suffix(".txt").read_text() == "remind me at five"


def test_review_with_nothing_kept_says_how_to_turn_it_on(tmp_path, capsys):
    assert turns.review(_config(tmp_path), ask=lambda _p: pytest.fail("asked")) == 0
    assert "keep_turns = true" in capsys.readouterr().out


# -- what they're used for ------------------------------------------------------------------------

def _reviewed(tmp_path, n: int) -> list[Path]:
    wavs = _kept(tmp_path / "talk", [f"open app number {i}" for i in range(n)])
    for i, wav in enumerate(wavs):
        said = f"open app number {i}" if i % 2 else f"open apps number {i} now"
        wav.with_suffix(".txt").write_text(said, encoding="utf-8")
        meta = json.loads(wav.with_suffix(".json").read_text())
        verdict = turns.RIGHT if i % 2 else turns.FIXED
        wav.with_suffix(".json").write_text(json.dumps(
            {**meta, "reviewed": True, "verdict": verdict, "speech_secs": 1.5}))
    return wavs


def test_reviewed_turns_split_between_the_test_set_and_training(tmp_path):
    config = _config(tmp_path)
    wavs = _reviewed(tmp_path, 40)
    test = {w for w, _ in turns.test_clips(config)}
    trained = {t.wav for t in train.takes(tmp_path / "talk", keep=turns.for_training)}
    assert test and trained and not test & trained and test | trained == set(wavs)
    assert turns.training_minutes(config) == pytest.approx(len(trained) * 1.5 / 60)


def test_the_benchmark_scores_the_test_side_turns_by_kind(tmp_path, monkeypatch):
    from nandi.improve import bench
    from nandi.voice import asr

    config = _config(tmp_path)
    _reviewed(tmp_path, 40)
    monkeypatch.setattr(bench, "_app_names", lambda config, cfg: None)
    monkeypatch.setattr(asr, "make_recognizer",
                        lambda cfg, **kw: types.SimpleNamespace(transcribe=lambda a: "open app"))
    result = bench.BenchResult()
    bench.run_stt(config, result)
    n = len(turns.test_clips(config))
    assert result.samples["stt.wer"] == n
    assert result.details["stt_kinds"] == {turns.KIND: {"wer": result.metrics["stt.wer"],
                                                        "clips": n}}


def test_training_adds_your_reviewed_turns(tmp_path, monkeypatch):
    config = _config(tmp_path)
    _reviewed(tmp_path, 40)
    lines = []
    assert train.train(config, out=lines.append) == 1          # far from the minimum yet
    trained = len(train.takes(tmp_path / "talk", keep=turns.for_training))
    assert any(line.startswith(f"Reviewed conversation turns: {trained},") for line in lines)


def test_the_summary_says_how_often_it_heard_you_wrong_and_which_words(tmp_path):
    _reviewed(tmp_path, 4)
    lines = "\n".join(turns.summary(tmp_path / "talk"))
    assert "4 turns kept, 4 reviewed: 2 heard right, 2 heard wrong, 0 not you" in lines
    assert "Live, Nandi heard" in lines and "Words it misses most: apps (2)" in lines
    assert "All reviewed." in lines


def test_status_shows_your_conversations(tmp_path, capsys):
    config = _config(tmp_path)
    _kept(tmp_path / "talk", ["open notepad"])
    assert record.status(config, names=[]) == 0
    out = capsys.readouterr().out
    assert "Your conversations with Nandi" in out and "Next: nandi stt review   (1 to go)" in out


# -- which turns the voice pipeline keeps -------------------------------------------------------

pipecat = pytest.importorskip("pipecat")


class _Rec:
    streaming = False
    cfg = types.SimpleNamespace(model="m", language="en")

    def __init__(self, text):
        self.text = text

    def transcribe(self, audio):
        return self.text


def test_the_service_passes_the_turn_on_then_keeps_it(tmp_path):
    from nandi.voice.stt_pipecat import SherpaSegmentedSTT

    wanted = []
    keeper = turns.TurnKeeper(tmp_path / "talk", wanted=lambda uid: wanted.append(uid) or True)
    stt = SherpaSegmentedSTT(recognizer=_Rec("open notepad"), keeper=keeper)
    stt._user_id = ""

    async def run():
        return [f.text async for f in stt.run_stt(_pcm())]

    assert asyncio.run(run()) == ["open notepad"] and wanted == [""]
    kept = turns.turns(tmp_path / "talk")
    assert len(kept) == 1 and kept[0].heard == "open notepad"

    keeper.wanted = lambda uid: False
    assert asyncio.run(run()) == ["open notepad"] and len(turns.turns(tmp_path / "talk")) == 1


def test_only_turns_said_to_nandi_are_kept(tmp_path, capsys):
    from nandi.voice_pipecat import _turn_keeper

    config = _config(tmp_path, keep_turns=False, keep_turns_owner_only=False)
    assert _turn_keeper(config, None, None) is None                  # off by default
    wake = types.SimpleNamespace(addressed=lambda mine: mine or wake.awake, awake=False)

    keeper = _turn_keeper(config, wake, object(), force=True)        # enrolled: yours only
    assert "nandi stt review" in capsys.readouterr().out
    assert keeper.wanted("owner") and not keeper.wanted("")
    keeper = _turn_keeper(config, wake, None, force=True)            # no voice profile
    assert not keeper.wanted("")
    wake.awake = True
    assert keeper.wanted("")
    enabled = _config(tmp_path, keep_turns=True, keep_turns_owner_only=False)
    assert _turn_keeper(enabled, None, None).wanted("")


def test_owner_only_collection_requires_verification_even_when_forced(tmp_path):
    from nandi.voice_pipecat import _turn_keeper

    config = _config(tmp_path, keep_turns=True, keep_turns_owner_only=True)
    wake = types.SimpleNamespace(addressed=lambda mine: wake.awake, awake=True)
    for force in (False, True):
        assert _turn_keeper(config, wake, None, force=force) is None
        assert _turn_keeper(config, None, object(), force=force) is None
    assert not (tmp_path / "talk").exists()
    keeper = _turn_keeper(config, wake, object())
    assert keeper.wanted("owner") and not keeper.wanted("") and not keeper.wanted("guest")
    wake.awake = False
    assert not keeper.wanted("owner")


def test_the_wake_gate_says_whether_speech_is_said_to_nandi():
    from pipecat.frames.frames import TranscriptionFrame
    from pipecat.utils.asyncio.task_manager import TaskManager

    from nandi.voice.voice_wake import VoiceWakeStrategy

    async def scenario():
        gate = VoiceWakeStrategy(phrases=["hey nandi"], timeout=30)
        await gate.setup(types.SimpleNamespace(task_manager=TaskManager()))
        for event in ("on_user_turn_started", "on_reset_aggregation"):
            gate.event_handler(event)(lambda *_a: None)
        # Asleep: your voice would wake it, someone else's wouldn't.
        assert not gate.awake and gate.addressed(True) and not gate.addressed(False)
        gate.sleep()                                 # "go to sleep": your voice alone won't wake it
        assert not gate.addressed(True)
        await gate.process_frame(TranscriptionFrame("hey nandi", "", "2026-12-15T00:00:00"))
        assert gate.awake and gate.addressed(False)
        await gate.cleanup()

    asyncio.run(scenario())


def test_the_cli_has_review(monkeypatch):
    import nandi.__main__ as cli

    called = []
    monkeypatch.setattr(turns, "review", lambda config: called.append(config) or 0)
    assert cli.main(["stt", "review"]) == 0 and len(called) == 1
