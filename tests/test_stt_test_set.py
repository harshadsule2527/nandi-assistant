"""Phase 1 of tuning the speech recogniser to your voice: the test set (``nandi stt record``)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from nandi.config import Config, load_config
from nandi.stt import record
from nandi.stt.prompts import APP_PROMPTS, FIXED, KINDS, app_prompts, prompt_set

ROOT = Path(__file__).resolve().parents[1]
PIPER_VOICE = ROOT / "models" / "piper" / "en_US-lessac-medium.onnx"
APPS = [f"App {chr(65 + i)}{chr(65 + j)}" for i in range(6) for j in range(6)]


def _config(tmp_path) -> Config:
    cfg = load_config()
    data = dict(cfg.data)
    data["bench"] = {**data.get("bench", {}), "dir": str(tmp_path / "bench")}
    data["stt"] = {**data.get("stt", {}), "train_dir": str(tmp_path / "train")}
    return Config(data, root=cfg.root)


# -- prompts --------------------------------------------------------------------------------

def test_prompts_cover_every_kind_with_stable_unique_ids():
    prompts = prompt_set(APPS)
    assert len(prompts) == sum(map(len, FIXED.values())) + APP_PROMPTS == 200
    assert len({p.id for p in prompts}) == len(prompts)
    assert {p.kind for p in prompts} == set(KINDS)
    assert [p.id for p in prompt_set(APPS)] == [p.id for p in prompts]       # same order
    assert prompts[:10] != sorted(prompts[:10], key=lambda p: p.kind)        # kinds mixed


def test_a_recorded_prompt_stays_in_the_set_whatever_happens_to_its_app():
    first = prompt_set(APPS)
    recorded = [p for p in first if p.kind == "apps"][:3] + [first[0]]
    gone = [a for a in APPS if any(a in p.text for p in recorded[:3])]
    later = prompt_set([a for a in APPS if a not in gone] + ["New App"], recorded)
    assert {p.id for p in recorded} <= {p.id for p in later}
    assert len(later) == 200 and sum(p.kind == "apps" for p in later) == APP_PROMPTS
    # installing an app changes no other app's command
    more = {p.id for p in app_prompts(APPS + ["Zed"], count=100)}
    assert {p.id for p in app_prompts(APPS, count=100)} <= more


def test_app_prompts_come_from_the_apps_and_skip_unsayable_names():
    picked = app_prompts(["Claude", "", "x", "A" * 40, "Spotify"], count=5)
    assert len(picked) == 2
    assert {next(a for a in ("Claude", "Spotify") if a in p.text) for p in picked} == {"Claude", "Spotify"}
    assert [p.id for p in app_prompts(APPS)] == [p.id for p in app_prompts(list(reversed(APPS)))]
    assert len(app_prompts(APPS)) == APP_PROMPTS


# -- a session, with a fake mic and fake voice detection ------------------------------------

class _FakeTracker:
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


class _FakeMic:
    def __init__(self, takes):
        self.takes = list(takes)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def record(self, done, max_secs):
        audio = self.takes.pop(0)
        done(audio)
        return audio


def _take(secs=1.0):
    return np.concatenate([np.zeros(48000, np.float32), np.full(int(secs * 16000), 0.1, np.float32),
                           np.zeros(48000, np.float32)])


def _answers(*items):
    it = iter(items)
    return lambda _prompt: next(it)


def test_a_session_saves_takes_with_what_you_said(tmp_path, monkeypatch):
    monkeypatch.setattr(record, "SpeechTracker", _FakeTracker)
    config = _config(tmp_path)
    first = prompt_set(APPS)[:4]
    silent = np.zeros(48000, np.float32)
    answers = _answers(
        "2",                                  # condition: far
        "", "",                               # 1: read, keep
        "", "r", "", "",                      # 2: read, redo, read, keep
        "", "", "e", "I said this instead",   # 3: not heard (so again), then edited
        "", "s",                              # 4: skipped
    )
    rc = record.record_session(config, checks=False, size=4, mic=_FakeMic([_take(), _take(), _take(), silent,
                                                             _take(), _take()]),
                               ask=answers, keys=lambda: "", names=APPS)
    assert rc == 0
    [folder] = record.sessions(record.set_dir(config))
    assert record.session_meta(folder)["condition"] == "far"
    clips = sorted(folder.glob("clip-*.wav"))
    assert [c.name for c in clips] == ["clip-001.wav", "clip-002.wav", "clip-003.wav"]
    assert clips[0].with_suffix(".txt").read_text(encoding="utf-8") == first[0].text
    assert clips[2].with_suffix(".txt").read_text(encoding="utf-8") == "I said this instead"
    meta = json.loads(clips[2].with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["prompt_id"] == first[2].id and meta["said_as_written"] is False
    import soundfile
    audio, rate = soundfile.read(str(clips[0]))
    assert rate == 16000 and 2.9 < len(audio) / rate < 3.1          # trimmed to speech +-1 s
    # the skipped prompt comes back next session; recorded ones don't
    assert record.recorded_ids(record.set_dir(config)) == {p.id for p in first[:3]}


def test_stopping_early_keeps_what_was_saved_and_the_next_session_carries_on(tmp_path, monkeypatch):
    monkeypatch.setattr(record, "SpeechTracker", _FakeTracker)
    config = _config(tmp_path)
    prompts = prompt_set(APPS)
    record.record_session(config, checks=False, mic=_FakeMic([_take()]), ask=_answers("", "", "", "q"),
                          keys=lambda: "", names=APPS)
    record.record_session(config, checks=False, mic=_FakeMic([_take()]), ask=_answers("q"),
                          keys=lambda: "", names=APPS)      # quit at the question
    assert record.recorded_ids(record.set_dir(config)) == {prompts[0].id}
    record.record_session(config, checks=False, size=1, mic=_FakeMic([_take()]), ask=_answers("", "", ""),
                          keys=lambda: "", names=APPS)
    assert record.recorded_ids(record.set_dir(config)) == {prompts[0].id, prompts[1].id}


def test_status_and_bench_see_the_sessions_and_score_by_kind(tmp_path, monkeypatch, capsys):
    from nandi.improve import bench

    monkeypatch.setattr(record, "SpeechTracker", _FakeTracker)
    config = _config(tmp_path)
    record.record_session(config, checks=False, size=2, mic=_FakeMic([_take(), _take()]),
                          ask=_answers("", "", "", "", ""), keys=lambda: "", names=APPS)
    old = record.set_dir(config) / "clip-001.wav"                     # from before the test set
    record._write_wav(old, _take())
    old.with_suffix(".txt").write_text("Hey Nandi.", encoding="utf-8")
    capsys.readouterr()
    record.status(config, names=APPS)
    out = capsys.readouterr().out
    assert "2 of 200 prompts recorded" in out and "plus 1 older clip" in out and "close 2" in out
    assert "Training set" in out and "20 minutes to try a first tuning" in out
    clips = bench.speech_clips(record.set_dir(config))
    assert len(clips) == 3
    assert {bench.clip_kind(p) for p, _ in clips} == {p.kind for p in prompt_set(APPS)[:2]} | {"older clips"}


def test_bench_record_runs_the_test_set_recorder(monkeypatch):
    from nandi.improve.cli import bench_command

    seen = []
    monkeypatch.setattr(record, "record_session", lambda config, size, **kw: seen.append((size, kw)) or 0)
    bench_command(object(), "record", [], None, None, False, None)
    assert seen == [(None, {})]                          # the test set, its usual 50


def test_cli_has_the_stt_command(monkeypatch):
    from nandi import __main__ as cli

    called = []
    monkeypatch.setattr(record, "status", lambda config: called.append("status") or 0)
    monkeypatch.setattr(record, "record_session",
                        lambda config, size, train=False: called.append((size, train)) or 0)
    assert cli.main(["stt", "status"]) == 0 and cli.main(["stt", "record", "--count", "7"]) == 0
    assert cli.main(["stt", "record", "--train"]) == 0
    assert called == ["status", (7, False), (None, True)]


# -- scoring --------------------------------------------------------------------------------

def test_scoring_counts_the_same_words_written_differently_as_the_same():
    from nandi.improve.bench import normalize_text

    assert normalize_text("Remind me at four.") == normalize_text("remind me at 4")
    assert normalize_text("I'll call you later") == normalize_text("I will call you later")
    assert normalize_text("Set a timer for twenty five minutes.") == \
        normalize_text("set a timer for 25 minutes")
    assert normalize_text("Music chala do, Nandi!") == "music chala do nandi"


def test_the_report_breaks_word_errors_down_by_kind():
    from nandi.improve.bench import BenchResult, format_result

    result = BenchResult(metrics={"stt.wer": 0.05}, samples={"stt.wer": 3})
    result.details["stt_kinds"] = {"apps": {"wer": 0.1, "clips": 1},
                                   "numbers": {"wer": 0.0, "clips": 2}}
    text = format_result(result)
    assert "by kind" in text and "apps" in text and "(2 clips)" in text


# -- real voice detection -------------------------------------------------------------------

@pytest.mark.skipif(not PIPER_VOICE.exists(), reason="the Piper voice isn't downloaded")
def test_a_take_ends_about_a_second_after_you_stop_and_is_trimmed_to_the_speech():
    import soxr
    from piper import PiperVoice, SynthesisConfig

    voice = PiperVoice.load(str(PIPER_VOICE))
    pcm = np.concatenate([np.frombuffer(c.audio_int16_bytes, dtype=np.int16) for c in voice.synthesize(
        "Remind me to call the dentist tomorrow at four.",
        syn_config=SynthesisConfig(noise_scale=0.0, noise_w_scale=0.0))])
    speech = soxr.resample(pcm.astype(np.float32) / 32768, voice.config.sample_rate, 16000)
    rng = np.random.default_rng(0)
    room = lambda secs: rng.normal(0, 0.003, int(secs * 16000)).astype(np.float32)  # noqa: E731
    take = np.concatenate([room(1.0), speech.astype(np.float32), room(3.0)])
    tracker, stopped = record.SpeechTracker(), None
    for n in range(800, len(take), 800):                   # as the mic delivers it, 50 ms at a time
        if tracker.update(take[:n]).finished():
            stopped = n / 16000
            break
    ends = 1.0 + len(speech) / 16000
    assert stopped is not None and ends + 0.8 < stopped < ends + 1.8
    trimmed = record.trim(take, tracker=record.SpeechTracker().update(take))
    assert len(speech) / 16000 + 1.2 < len(trimmed) / 16000 < len(speech) / 16000 + 2.9
    assert not record.problems(take)
    assert record.problems(room(3.0))[0].startswith("I didn't hear")


# -- the training set -----------------------------------------------------------------------

def test_training_prompts_never_repeat_the_test_set_or_its_apps():
    from nandi.stt.train_prompts import WEIGHTS, training_prompts

    names = APPS + ["Claude", "Spotify", "vs code"]
    test = prompt_set(names)
    train = training_prompts(names, test)
    assert len(train) > 1000 and len({p.id for p in train}) == len(train)
    assert not {p.text.lower() for p in train} & {p.text.lower() for p in test}
    test_apps = {a for a in names if any(a in p.text for p in test if p.kind == "apps")}
    assert not [p for p in train if p.kind == "apps" and any(a in p.text for a in test_apps)]
    assert not [p for p in train if "vs code" in p.text]          # lowercase nicknames read oddly
    first = train[:200]                                          # the mix holds early on
    share = {k: sum(p.kind == k for p in first) / len(first) for k in WEIGHTS}
    assert share["nandi"] > share["numbers"] * 2 and share["hinglish"] > share["files"]
    assert sum("Nandi" in p.text for p in first) > len(first) / 3   # lots of practice calling Nandi
    assert "twenty five" in " ".join(p.text for p in train) or "twenty" in " ".join(p.text for p in train)
    assert not any(ch.isdigit() for p in train for ch in p.text)  # numbers as words, as Parakeet writes


class _KeyMic(_FakeMic):
    """Each take comes with the keys pressed during it."""

    def __init__(self, takes):
        super().__init__([a for a, _ in takes])
        self.keys = [k for _, k in takes]
        self.now = ""

    def record(self, done, max_secs):
        self.now = self.keys.pop(0)
        return super().record(done, max_secs)


def test_training_is_hands_free_with_keys_for_again_undo_skip_and_pause(tmp_path, monkeypatch):
    from nandi.stt.train_prompts import training_prompts

    monkeypatch.setattr(record, "SpeechTracker", _FakeTracker)
    config = _config(tmp_path)
    train = training_prompts(APPS, record.test_prompts(config, APPS))
    silent = np.zeros(16000 * 11, np.float32)
    mic = _KeyMic([(_take(), ""),        # 1 saved
                   (_take(), "r"),       # 2 fluffed: again
                   (_take(), ""),        # 2 saved
                   (_take(), "u"),       # undo 2 -> read 2 again
                   (_take(), ""),        # 2 saved again
                   (_take(), "s"),       # 3 skipped
                   (silent, ""),         # 4: nothing said -> paused
                   (_take(), ""),        # 4 saved
                   (_take(), "q")])      # stop
    rc = record.record_session(config, checks=False, train=True, mic=mic, ask=_answers("", ""),
                               keys=lambda: mic.now, names=APPS)
    assert rc == 0
    root = record.train_dir(config)
    assert record.recorded_ids(root) == {train[0].id, train[1].id, train[3].id}
    [folder] = record.sessions(root)
    assert record.session_meta(folder)["set"] == "train"
    assert len(list(folder.glob("clip-*.wav"))) == 3
    meta = record.clip_meta(folder / "clip-002.wav")
    assert meta["prompt"] == train[1].text and meta["speech_secs"] == 1.0   # speech, not room
    assert not record.recorded_ids(record.set_dir(config))                 # test set untouched


def test_training_takes_are_never_scored(tmp_path, monkeypatch):
    from nandi.improve import bench

    monkeypatch.setattr(record, "SpeechTracker", _FakeTracker)
    config = _config(tmp_path)
    mic = _KeyMic([(_take(), ""), (_take(), "q")])
    record.record_session(config, checks=False, train=True, mic=mic, ask=_answers(""), keys=lambda: mic.now,
                          names=APPS)
    assert record.recorded_ids(record.train_dir(config))
    assert not bench.speech_clips(bench.bench_dir(config) / "speech")
    assert not str(record.train_dir(config)).startswith(str(bench.bench_dir(config)))


def test_the_training_folder_is_set_in_config_and_kept_out_of_the_bench():
    from nandi.improve import bench

    config = load_config()
    assert record.train_dir(config) == config.resolve_path("data/stt/train")
    assert bench.bench_dir(config) not in record.train_dir(config).parents


# -- checking the room and each training take -----------------------------------------------

def test_the_room_check_hears_talking_and_loud_noise_but_not_a_quiet_room():
    rng = np.random.default_rng(0)
    assert record.room_problems(np.zeros(48000, np.float32)) == []
    assert record.room_problems((rng.standard_normal(48000) * 0.0003).astype(np.float32)) == []
    loud = record.room_problems((rng.standard_normal(48000) * 0.1).astype(np.float32))
    assert len(loud) == 1 and "loud" in loud[0]          # noise, but no voice in it


@pytest.mark.skipif(not PIPER_VOICE.exists(), reason="needs the Piper voice to make speech")
def test_the_room_check_hears_a_voice():
    from piper import PiperVoice

    voice = PiperVoice.load(str(PIPER_VOICE))
    pcm = b"".join(c.audio_int16_bytes for c in voice.synthesize("I was just saying, the match is on."))
    audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768 * 0.05   # quiet, far off
    import scipy.signal
    audio = scipy.signal.resample_poly(audio, 16000, voice.config.sample_rate).astype(np.float32)
    assert any("talking" in p for p in record.room_problems(audio))


def test_a_take_must_be_about_as_long_as_its_sentence():
    assert record.length_problem("open spotify please", 1.2) == ""
    assert "more talking" in record.length_problem("open spotify please", 5.0)
    assert "stopped before" in record.length_problem(
        "actually can you keep track of how much I am spending", 0.3)
    assert record.length_problem("", 3.0) == ""
    assert record.min_speech_secs("hi") == 0.3
    assert 1.0 < record.min_speech_secs("actually can you keep track of how much I am spending") < 2.0


def test_likeness_ignores_wake_words_and_how_numbers_are_written():
    assert record.likeness("Hey Nandi, set a timer for twenty five minutes.",
                           "hey nandy set a timer for 25 minutes") >= 90
    assert record.likeness("Hey Nandi, open notepad", "Hey Nandi. Open Notepad.") == 100
    assert record.likeness("Hey Nandi, open notepad", "hello and he open notepad") > 70  # misheard wake
    assert record.likeness("Hey Nandi!", "hello and he") == 100       # nothing to go on
    assert record.likeness("open notepad", "") == 0
    assert record.likeness("start terminal", "so i think i think you can not") < record.MIN_MATCH


class _FakeRecognizer:
    def __init__(self, *heard):
        self.heard, self.calls = list(heard), 0

    def transcribe(self, audio):
        self.calls += 1
        return self.heard.pop(0)


def test_check_take_flags_other_talk_and_skips_hindi():
    from nandi.stt.prompts import Prompt

    english = Prompt("x", "apps", "Hey Nandi, start terminal")
    secs = 1.5
    assert record.check_take(english, np.zeros(1), secs, _FakeRecognizer("hey nandi start terminal")) \
        == record.Check("", "hey nandi start terminal", 100)
    other = record.check_take(english, np.zeros(1), secs, _FakeRecognizer("so i think you can not"))
    assert "didn't sound like" in other.problem and other.match < record.MIN_MATCH
    assert "couldn't make out" in record.check_take(english, np.zeros(1), secs, _FakeRecognizer("")).problem
    hindi, rec = Prompt("y", "hinglish", "kya haal hai"), _FakeRecognizer()
    assert record.check_take(hindi, np.zeros(1), 0.8, rec) == record.Check() and rec.calls == 0
    assert "stopped before" in record.check_take(hindi, np.zeros(1), 0.01, rec).problem
    assert record.check_take(english, np.zeros(1), secs) == record.Check()      # no recogniser


def _reading(prompt, per_letter=0.07):
    """A fake take about as long as reading ``prompt`` takes."""
    return _take(per_letter * record._letters(prompt.text))


def test_a_training_session_checks_the_room_and_each_take(tmp_path, monkeypatch):
    from nandi.stt.train_prompts import training_prompts

    monkeypatch.setattr(record, "SpeechTracker", _FakeTracker)
    monkeypatch.setattr(record, "UNCHECKED_KINDS", set())
    config = _config(tmp_path)
    train = training_prompts(APPS, record.test_prompts(config, APPS))
    talking_room = np.full(48000, 0.001, np.float32)      # "speech" to the fake tracker
    quiet_room = np.zeros(48000, np.float32)
    mic = _KeyMic([(talking_room, ""), (quiet_room, ""),
                   (_reading(train[0]), ""),               # 1 heard right: saved
                   (_reading(train[1]), ""),               # 2 other talk: read it again
                   (_reading(train[1]), ""),               # 2 heard right: saved
                   (_reading(train[2]), ""),               # 3 misheard, but you read it right: kept
                   (_take(0.05), ""),                      # 4 cut off: skipped
                   (_take(), "q")])
    rec = _FakeRecognizer(train[0].text, "so i think i think you can not", train[1].text, "")
    answers = _answers("",                                 # condition: close
                       "",                                 # room: talking -> check again
                       "",                                 # 2: read it again
                       "k",                                # 3: keep it
                       "s")                                # 4: skip
    record.record_session(config, train=True, mic=mic, ask=answers, keys=lambda: mic.now,
                          names=APPS, recognizer=rec)
    root = record.train_dir(config)
    assert record.recorded_ids(root) == {train[0].id, train[1].id, train[2].id}
    [folder] = record.sessions(root)
    first, kept = (record.clip_meta(folder / f"clip-00{n}.wav") for n in (1, 3))
    assert first["heard"] == train[0].text and first["match"] == 100 and "kept_despite" not in first
    assert kept["heard"] == "" and "couldn't make out" in kept["kept_despite"]
    assert not mic.takes and not rec.heard                  # every take and answer used


def test_stopping_at_the_room_check_saves_nothing_and_noisy_sessions_skip_it(tmp_path, monkeypatch):
    monkeypatch.setattr(record, "SpeechTracker", _FakeTracker)
    config = _config(tmp_path)
    loud = np.full(48000, 0.5, np.float32)
    record.record_session(config, mic=_FakeMic([loud]), ask=_answers("", "q"), keys=lambda: "",
                          names=APPS)
    assert not record.sessions(record.set_dir(config))
    first = prompt_set(APPS)[0]
    record.record_session(config, size=1, mic=_FakeMic([_reading(first)]),    # no room take
                          ask=_answers("3", "", ""), keys=lambda: "", names=APPS)
    [folder] = record.sessions(record.set_dir(config))
    assert record.session_meta(folder)["condition"] == "noisy"
    assert "heard" not in record.clip_meta(folder / "clip-001.wav")         # test set: never checked


def test_no_recogniser_means_no_check_not_no_session(monkeypatch, capsys):
    import nandi.voice.asr as asr

    def broken(*a, **k):
        raise OSError("model folder missing")

    monkeypatch.setattr(asr, "make_recognizer", broken)
    assert record.load_recognizer(load_config()) is None
    assert "model folder missing" in capsys.readouterr().out
