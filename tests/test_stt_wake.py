"""``nandi stt record --wake``: "Hey Nandi" on its own, for tuning the recogniser to the name
as you say it and for measuring how often it would wake Nandi (``nandi/stt/wake.py``)."""

from __future__ import annotations

import types
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from nandi.config import Config, load_config
from nandi.improve.bench import BenchResult
from nandi.stt import record, train, wake


def _config(tmp_path, **stt) -> Config:
    cfg = load_config()
    data = dict(cfg.data)
    data["bench"] = {**data.get("bench", {}), "dir": str(tmp_path / "bench")}
    data["stt"] = {**data.get("stt", {}), "train_dir": str(tmp_path / "train"),
                   "conversations_dir": str(tmp_path / "talk"), "wake_dir": str(tmp_path / "wake"),
                   "runs_dir": str(tmp_path / "runs"), **stt}
    return Config(data, root=tmp_path)


class _Tracker:
    """Speech is wherever the fake audio is non-zero."""

    def __init__(self, rate: int = 16000):
        self.audio = np.zeros(0, np.float32)

    def update(self, audio):
        self.audio = audio
        return self

    @property
    def speech_secs(self):
        return float(np.count_nonzero(self.audio)) / 16000

    def finished(self, *a, **k):
        return self.speech_secs > 0

    def span(self):
        nz = np.flatnonzero(self.audio)
        return (int(nz[0]), int(nz[-1]) + 1) if len(nz) else None


class _Mic:
    """Each take comes with the keys pressed during it."""

    def __init__(self, takes):
        self.takes, self.now = list(takes), ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def record(self, done, max_secs):
        audio, self.now = self.takes.pop(0)
        done(audio)
        return audio


def _said(secs=0.3):
    return np.concatenate([np.zeros(16000, np.float32), np.full(int(secs * 16000), 0.1, np.float32),
                           np.zeros(16000, np.float32)])


def _answers(*items):
    it = iter(items)
    return lambda _prompt: next(it)


def _sessions(config, n: int) -> list[Path]:
    """``n`` saved wake takes, in sessions of up to 36, as a wake session writes them."""
    out, todo = [], []
    while len(out) < n:
        todo = todo or wake.prompts()
        s = record._Session(wake.wake_dir(config), "close", "test", "wake")
        for p in todo[:n - len(out)]:
            out.append(s.save(p, _said(), p.text, speech_secs=0.7, notes={"how": p.note}))
        todo = []
        s.folder = None    # the next batch is a new session
    return out


# -- a session's takes ----------------------------------------------------------------------------

def test_a_session_is_every_phrase_every_way_with_hey_nandi_twice():
    prompts = wake.prompts()
    assert len(prompts) == 36 and len({p.id for p in prompts}) == 36
    said = Counter(p.text.rstrip(".?") for p in prompts)
    assert said == {"Hey Nandi": 12, "Hi Nandi": 6, "Okay Nandi": 6, "Hello Nandi": 6, "Nandi": 6}
    assert all(p.kind == wake.KIND and p.note for p in prompts)
    assert {p.text for p in prompts if p.note == "as a question"} >= {"Hey Nandi?", "Nandi?"}
    assert wake.prompts() == prompts                            # the same order every time
    assert prompts[0].text.rstrip(".?") != prompts[1].text.rstrip(".?") or \
        prompts[0].note != prompts[1].note                      # mixed, not in runs


def test_recording_a_session_is_hands_free_and_keeps_short_takes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(record, "SpeechTracker", _Tracker)
    config = _config(tmp_path)
    todo = wake.prompts()
    mic = _Mic([(_said(), ""),          # 1: 0.3 s of speech, under the usual 0.4 s: kept
                (_said(), "r"),         # 2 fluffed: again
                (_said(), ""),          # 2 kept
                (_said(0.1), ""),       # 3 too little to be the phrase: again
                (_said(), "q")])        # stop
    assert wake.record_session(config, ask=_answers(""), keys=lambda: mic.now, mic=mic,
                               checks=False) == 0
    out = capsys.readouterr().out
    assert f"{todo[0].text}   ({todo[0].note})" in out           # how to say it is shown
    [folder] = record.sessions(wake.wake_dir(config))
    assert record.session_meta(folder)["set"] == "wake"
    assert record.session_meta(folder)["condition"] == "close"  # the first session's suggestion
    first, second = (record.clip_meta(folder / f"clip-00{n}.wav") for n in (1, 2))
    assert first["prompt"] == todo[0].text and first["how"] == todo[0].note
    assert first["kind"] == wake.KIND and second["prompt"] == todo[1].text
    assert (folder / "clip-001.txt").read_text(encoding="utf-8") == todo[0].text
    assert not (folder / "clip-003.wav").exists()
    assert not record.recorded_ids(record.train_dir(config))   # nothing else touched
    assert "Saved 2 take(s)" in out


# -- would it wake Nandi? -------------------------------------------------------------------------

def test_waking_matches_the_way_pipecat_matches_wake_phrases():
    pytest.importorskip("pipecat")
    from pipecat.turns.user_start.wake_phrase_user_turn_start_strategy import (
        WakePhraseUserTurnStartStrategy,
    )

    phrases = wake.wake_phrases(load_config())
    pipecat_patterns = WakePhraseUserTurnStartStrategy(phrases=phrases)._patterns
    heard = ["Hey, Nandi.", "Hey Nandi", "hey nandy?", "Okay  Nandi", "Nandi?", "Hennandy?",
             "Hen and the", "A N and D.", "Henandi", "Hey Andy", "", "Hey, Nandi, open notepad.",
             "N-andi", "Hey,Nandi"]
    for text in heard:
        plain = WakePhraseUserTurnStartStrategy._strip_punctuation(text)
        assert wake.wakes(text, phrases) == any(p.search(plain) for p in pipecat_patterns), text
    assert [t for t in heard if wake.wakes(t, phrases)] == [
        "Hey, Nandi.", "Hey Nandi", "hey nandy?", "Okay  Nandi", "Nandi?", "Hey, Nandi, open notepad.",
        "N-andi", "Hey,Nandi"]


# -- using them -----------------------------------------------------------------------------------

def test_a_quarter_are_scored_and_the_rest_trained_on_never_both(tmp_path):
    config = _config(tmp_path)
    saved = _sessions(config, 80)
    scored = {w for w, _ in wake.test_clips(config)}
    trained = {w for w in saved if wake.for_training(w)}
    assert scored | trained == set(saved) and not scored & trained
    assert 0.12 < len(scored) / len(saved) < 0.38


def test_the_benchmark_scores_them_and_says_how_often_they_would_wake_nandi(tmp_path, monkeypatch):
    from nandi.improve import bench
    from nandi.voice import asr

    config = _config(tmp_path)
    _sessions(config, 80)
    clips = wake.test_clips(config)
    heard = iter(["Hey, Nandi.", "Hennandy?"] * len(clips))     # every other one would wake
    monkeypatch.setattr(bench, "_app_names", lambda config, cfg: None)
    monkeypatch.setattr(asr, "make_recognizer",
                        lambda cfg, **kw: types.SimpleNamespace(transcribe=lambda a: next(heard)))
    result = BenchResult()
    bench.run_stt(config, result)
    woke = (len(clips) + 1) // 2
    assert result.metrics["stt.wake_pct"] == round(100 * woke / len(clips), 1)
    assert result.samples["stt.wake_pct"] == len(clips)
    assert result.details["stt_kinds"][wake.KIND]["clips"] == len(clips)


def test_no_wake_takes_no_wake_score(tmp_path, monkeypatch):
    from nandi.improve import bench
    from nandi.voice import asr

    config = _config(tmp_path)
    s = record._Session(record.set_dir(config), "close", "test")
    s.save(wake.prompts()[0], _said(), "Open notepad.")
    monkeypatch.setattr(bench, "_app_names", lambda config, cfg: None)
    monkeypatch.setattr(asr, "make_recognizer",
                        lambda cfg, **kw: types.SimpleNamespace(transcribe=lambda a: "open notepad"))
    result = BenchResult()
    bench.run_stt(config, result)
    assert "stt.wer" in result.metrics and "stt.wake_pct" not in result.metrics


def test_training_adds_the_training_side(tmp_path):
    config = _config(tmp_path)
    _sessions(config, 40)
    lines = []
    assert train.train(config, out=lines.append) == 1            # far from the minimum yet
    trained = len(train.takes(wake.wake_dir(config), keep=wake.for_training))
    assert any(line.startswith(f"Hey Nandi takes: {trained},") for line in lines)


def _bench(wer: float, wake_pct: float | None = None) -> BenchResult:
    r = BenchResult()
    r.metrics["stt.wer"] = wer
    if wake_pct is not None:
        r.metrics["stt.wake_pct"] = wake_pct
    return r


def test_waking_clearly_more_often_counts_as_better_unless_words_get_worse():
    assert train.clearly_better(_bench(0.14, 40), _bench(0.14, 75))
    assert not train.clearly_better(_bench(0.14, 40), _bench(0.14, 45))   # within the noise
    assert not train.clearly_better(_bench(0.14, 40), _bench(0.20, 90))   # words much worse
    assert not train.clearly_better(_bench(0.14, 60), _bench(0.10, 20))   # wakes much less
    assert train.clearly_better(_bench(0.14, 60), _bench(0.10, 60))
    lines = "\n".join(train.report(_bench(0.14, 40), _bench(0.12, 75)))
    assert "Hey Nandi takes that would wake it" in lines and "40%" in lines and "75%" in lines


def test_status_shows_the_wake_takes(tmp_path, capsys):
    config = _config(tmp_path)
    assert record.status(config, names=[]) == 0
    assert "nandi stt record --wake" in capsys.readouterr().out   # none yet: how to start
    _sessions(config, 40)
    assert record.status(config, names=[]) == 0
    out = capsys.readouterr().out
    assert f"{wake.KIND} (" in out and "40 takes in 2 session(s)" in out


def test_the_cli_records_wake_takes(monkeypatch):
    import nandi.__main__ as cli

    called = []
    monkeypatch.setattr(wake, "record_session", lambda config, size: called.append(size) or 0)
    assert cli.main(["stt", "record", "--wake", "--count", "5"]) == 0 and called == [5]
    assert cli.main(["stt", "record", "--wake", "--train"]) == 2 and called == [5]


def test_every_hotword_phrase_would_wake_nandi_and_spells_in_parakeets_tokens():
    """The recogniser listens harder for the whole wake phrases ("Hey" runs into the name when
    said alone), so each one written as a hotword must be one the wake check accepts, and the
    real model must be able to spell it (one it can't is silently left out)."""
    config = load_config()
    hotwords = [p.strip() for p in config.get("voice", "stt", "hotwords").split(",") if p.strip()]
    phrases = wake.wake_phrases(config)
    assert "Hey Nandi" in hotwords
    assert all(wake.wakes(h, phrases) for h in hotwords), hotwords
    model = Path(__file__).resolve().parents[1] / config.get("voice", "stt", "model")
    if not (model / "tokens.txt").exists():
        pytest.skip("Parakeet not downloaded")
    from nandi.voice.asr import hotword_lines
    assert len(hotword_lines(", ".join(hotwords), model / "tokens.txt")) == len(hotwords)
