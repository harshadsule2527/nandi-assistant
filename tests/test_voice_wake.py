"""Waking Nandi on your voice: the voice profile, the speaker check, the Pipecat wake gate,
and the instant replies to call and sleep phrases."""

import asyncio
import types
from pathlib import Path

import numpy as np
import pytest

from nandi.config import Config, load_config
from nandi.voice.speaker import (
    MODEL_FILE,
    VoiceProfile,
    setup_voice_check,
    setup_voice_wake,
    speech_only,
    to_float,
    voice_id_available,
)

ROOT = Path(__file__).resolve().parents[1]
SPEAKER_MODEL = ROOT / "models" / "speaker" / MODEL_FILE
PIPER_VOICE = ROOT / "models" / "piper" / "en_US-lessac-medium.onnx"


def _config(tmp_path, **voice):
    cfg = load_config()
    data = dict(cfg.data)
    data["voice"] = {**data.get("voice", {}), "voice_profile": str(tmp_path / "profile.json"),
                     **voice}
    return Config(data, root=cfg.root)


# ---- profile and audio helpers ------------------------------------------------------

def test_voice_profile_round_trip_and_bad_files(tmp_path):
    path = tmp_path / "voice" / "profile.json"
    assert VoiceProfile.load(path) is None
    VoiceProfile([[0.1, 0.2], [0.3, 0.4]], model="m.onnx").save(path)
    loaded = VoiceProfile.load(path)
    assert loaded.embeddings == [[0.1, 0.2], [0.3, 0.4]] and loaded.model == "m.onnx"
    path.write_text("{not json", encoding="utf-8")
    assert VoiceProfile.load(path) is None


def test_speech_only_drops_the_silence_around_speech():
    rate = 16000
    t = np.arange(rate) / rate
    tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    quiet = np.zeros(rate, dtype=np.float32)
    kept = speech_only(np.concatenate([quiet, tone, quiet]))
    assert abs(len(kept) - rate) < rate * 0.05
    assert to_float(b"\x00\x40").tolist() == [0.5]


def test_profile_check_scores_raw_takes_like_live_voice(tmp_path, monkeypatch, capsys):
    from contextlib import nullcontext

    from nandi.voice import enroll

    cfg = _config(tmp_path, voice_wake="off", voice_wake_threshold=0.62)
    path = tmp_path / "profile.json"
    VoiceProfile([[0.1, 0.2]]).save(path)
    original = path.read_bytes()
    silence = np.zeros(16000, dtype=np.float32)
    sentence = np.concatenate([silence, silence + 0.1, silence])
    takes = iter([sentence, sentence, None, sentence])
    scores = iter([0.62, 0.465, 0.75])

    def score(audio):
        assert audio is sentence
        return next(scores)

    verifier = types.SimpleNamespace(use_profile=lambda profile: None, score=score)
    mic = types.SimpleNamespace(describe=lambda: None)
    monkeypatch.setattr(enroll, "_ready", lambda config: verifier)
    monkeypatch.setattr(enroll, "_Mic", lambda config: nullcontext(mic))
    monkeypatch.setattr(enroll, "_sentence", lambda *args, **kw: next(takes))
    assert enroll.run_enroll(cfg, check=True) == 0
    report = capsys.readouterr().out
    assert "2 of 3 scored takes matched" in report and "1 unusable" in report
    assert "wakes Nandi" not in report
    assert path.read_bytes() == original


@pytest.mark.parametrize("consistency,follow_ups,success", [
    (0.4, [], False),
    (0.8, [0.7, 0.589], False),
    (0.8, [0.62, 0.75], True),
])
def test_reenroll_only_replaces_profile_after_fresh_checks(
        tmp_path, monkeypatch, consistency, follow_ups, success):
    from contextlib import nullcontext

    from nandi.voice import enroll

    cfg = _config(tmp_path, voice_wake="off", voice_wake_threshold=0.62)
    path = tmp_path / "profile.json"
    VoiceProfile([[0.1]]).save(path)
    original = path.read_bytes()
    scores = iter(follow_ups)
    audio = np.full(2 * 16000, 0.1, dtype=np.float32)
    verifier = types.SimpleNamespace(
        model=MODEL_FILE, use_profile=lambda profile: None,
        embed=lambda speech: np.array([0.5]), score_embedding=lambda e: consistency,
        score=lambda take: next(scores))
    monkeypatch.setattr(enroll, "_ready", lambda config: verifier)
    monkeypatch.setattr(enroll, "_Mic", lambda config: nullcontext(
        types.SimpleNamespace(describe=lambda: None)))
    monkeypatch.setattr(enroll, "_sentence", lambda *a: audio)
    assert (enroll.run_enroll(cfg) == 0) is success
    backups = list(tmp_path.glob("profile.previous-*.json"))
    if success:
        assert VoiceProfile.load(path).embeddings == [[0.5]] * len(enroll.LINES)
        assert len(backups) == 1 and backups[0].read_bytes() == original
    else:
        assert not backups and path.read_bytes() == original


# ---- turning it on ------------------------------------------------------------------

def test_setup_voice_wake_needs_a_profile_unless_off(tmp_path):
    assert setup_voice_wake(_config(tmp_path, voice_wake="off")) == (None, 0.0)
    assert setup_voice_wake(_config(tmp_path, voice_wake="auto")) == (None, 0.0)
    if voice_id_available():
        with pytest.raises(RuntimeError, match="voice-enroll"):
            setup_voice_wake(_config(tmp_path, voice_wake="on"))


def test_setup_voice_check_without_a_profile_falls_back_to_anyone(tmp_path):
    off = _config(tmp_path, voice_wake="off")
    assert setup_voice_check(off, owner_only=False) == (None, 0.0, False)
    assert setup_voice_check(off, owner_only=True) == (None, 0.0, False)   # no profile: warn only


# ---- the real speaker model ---------------------------------------------------------

needs_model = pytest.mark.skipif(
    not (voice_id_available() and SPEAKER_MODEL.exists() and PIPER_VOICE.exists()),
    reason="needs sherpa-onnx, models/speaker (nandi voice-enroll downloads it) and the Piper voice")


def _say(text: str) -> np.ndarray:
    """Piper speech, with its sampling noise off so every run hears the same audio."""
    import soxr
    from piper import PiperVoice, SynthesisConfig

    still = SynthesisConfig(noise_scale=0.0, noise_w_scale=0.0)
    chunks = list(PiperVoice.load(str(PIPER_VOICE)).synthesize(text, syn_config=still))
    audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
    return soxr.resample(audio, chunks[0].sample_rate, 16000).astype(np.float32)


@needs_model
def test_verifier_knows_the_enrolled_voice_and_rejects_noise(tmp_path):
    from nandi.voice.speaker import SpeakerVerifier

    verifier = SpeakerVerifier(SPEAKER_MODEL)
    assert verifier.score(_say("are you there")) == 0.0          # nothing enrolled yet
    lines = ["Nandi, are you there? I need a hand with something.",
             "Open my project folder and tell me what changed since yesterday.",
             "Listen, remind me to call my mother this evening at seven."]
    profile = VoiceProfile([verifier.embed(_say(t)).tolist() for t in lines], verifier.model)
    profile.save(tmp_path / "profile.json")
    verifier.use_profile(VoiceProfile.load(tmp_path / "profile.json"))

    assert verifier.score(_say("What's the weather like tomorrow?")) > 0.7
    assert verifier.score(_say("suno")) > 0.5                    # short calls too
    noise = (np.random.default_rng(0).standard_normal(32000) * 0.05).astype(np.float32)
    assert verifier.score(noise) < 0.5                           # below the default threshold
    assert verifier.score(np.zeros(1000, dtype=np.float32)) == 0.0   # too short to judge

    with pytest.raises(ValueError, match="voice-enroll"):
        verifier.use_profile(VoiceProfile(profile.embeddings, model="other.onnx"))


@needs_model
def test_setup_voice_wake_loads_the_saved_profile(tmp_path):
    from nandi.voice.speaker import SpeakerVerifier

    v = SpeakerVerifier(SPEAKER_MODEL)
    VoiceProfile([v.embed(_say("Nandi, are you there?")).tolist()], v.model).save(
        tmp_path / "profile.json")
    verifier, threshold = setup_voice_wake(_config(tmp_path, voice_wake="auto",
                                                   voice_wake_threshold=0.6))
    assert verifier is not None and verifier.enrolled and threshold == 0.6
    # voice_wake = "off" still loads it for answering only you, but not for waking.
    verifier, _t, wakes = setup_voice_check(_config(tmp_path, voice_wake="off"), owner_only=True)
    assert verifier is not None and not wakes
    assert setup_voice_check(_config(tmp_path, voice_wake="off"), owner_only=False)[0] is None


# ---- the Pipecat wake gate ----------------------------------------------------------

pipecat = pytest.importorskip("pipecat")


class _FakeVerifier:
    def __init__(self, score):
        self.value, self.calls = score, 0

    def score(self, audio):
        self.calls += 1
        return self.value


def _transcript(text, user=""):
    from pipecat.frames.frames import TranscriptionFrame
    return TranscriptionFrame(text, user, "2026-12-02T00:00:00")


def _mark(check, text="kidhar ho"):
    """Run ``check`` on one stretch of speech: (passed on?, user_id)."""
    async def run():
        frame = _transcript(text)
        keep = await check.apply(frame, check.start(b"\x00\x00" * 16000))
        return keep, frame.user_id
    return asyncio.run(run())


def test_owner_check_marks_your_voice_only_when_asked():
    from nandi.voice.stt_pipecat import OwnerCheck

    wanted = {"on": True}
    check = OwnerCheck(_FakeVerifier(0.8), 0.5, wanted=lambda: wanted["on"])
    assert _mark(check) == (True, "owner")
    check.verifier = _FakeVerifier(0.3)
    assert _mark(check) == (True, "")                                # someone else, passed on
    wanted["on"] = False                                             # a guest's turn: no check
    check.verifier = quiet = _FakeVerifier(0.9)
    assert _mark(check) == (True, "") and quiet.calls == 0


def test_owner_check_drops_other_voices_while_awake_for_you():
    from nandi.voice.stt_pipecat import OwnerCheck

    only = {"on": True}
    check = OwnerCheck(_FakeVerifier(0.55), 0.68, only_owner=lambda: only["on"])
    assert _mark(check, "Ambassador markers may shock a ball") == (False, "")   # the TV
    check.verifier = _FakeVerifier(0.8)
    assert _mark(check, "open notepad") == (True, "owner")                      # you
    unscored = OwnerCheck(_FakeVerifier(0.9), 0.68, wanted=lambda: False,
                          only_owner=lambda: True)
    assert _mark(unscored) == (False, "")        # can't be shown to be you: dropped too
    only["on"] = False
    check.verifier = _FakeVerifier(0.55)
    assert _mark(check) == (True, "")            # asleep or a guest's turn: passed on


def test_dropped_other_voices_are_reported_for_the_dashboard(monkeypatch):
    import nandi.voice.stt_pipecat as stt
    from nandi.voice.stt_pipecat import OwnerCheck

    seen = []
    monkeypatch.setattr(stt, "emit_voice_outcome", lambda kind, detail=None: seen.append(
        (kind, detail.get("score"))))
    check = OwnerCheck(_FakeVerifier(0.55), 0.68, only_owner=lambda: True)
    assert _mark(check, "She's a yellow man.") == (False, "")
    assert seen == [("speaker_below_threshold", 0.55)]


def test_wake_gate_opens_for_your_voice_and_sleeps_on_request():
    from pipecat.turns.types import ProcessFrameResult
    from pipecat.utils.asyncio.task_manager import TaskManager

    from nandi.voice.voice_wake import VOICE, VoiceWakeStrategy

    async def scenario():
        tm = TaskManager()
        gate = VoiceWakeStrategy(phrases=["hey nandi"], timeout=30)
        await gate.setup(types.SimpleNamespace(task_manager=tm))
        woke, turns = [], []

        @gate.event_handler("on_wake_phrase_detected")
        async def _woke(_s, phrase):
            woke.append(phrase)

        @gate.event_handler("on_user_turn_started")
        def _turn(_s, params):
            turns.append(params)

        @gate.event_handler("on_reset_aggregation")
        def _reset(_s):
            pass

        # Someone else talking, no wake phrase: stays asleep.
        assert await gate.process_frame(_transcript("what's on tv")) == ProcessFrameResult.STOP
        assert gate.listening_for_voice and not turns
        # You, in any words: wakes and starts your turn.
        await gate.process_frame(_transcript("suno", user="owner"))
        await asyncio.sleep(0.05)                    # the wake event handler runs as a task
        assert not gate.listening_for_voice and len(turns) == 1 and woke == [VOICE]
        assert (await gate.process_frame(_transcript("open notepad", user="owner"))
                == ProcessFrameResult.CONTINUE)
        # Awake for you: anything not marked as your voice is held back.
        assert await gate.process_frame(_transcript("open notepad")) == ProcessFrameResult.STOP

        # "Go to sleep": asleep, and your voice alone no longer wakes it...
        gate.sleep()
        assert gate.voice_paused and not gate.listening_for_voice
        await gate.process_frame(_transcript("are you there", user="owner"))
        assert len(turns) == 1
        # ...until a wake phrase, which also turns waking on your voice back on.
        await gate.process_frame(_transcript("hey nandi"))
        assert len(turns) == 2 and not gate.voice_paused
        await gate.cleanup()

    asyncio.run(scenario())


async def _gate(**kwargs):
    from pipecat.utils.asyncio.task_manager import TaskManager

    from nandi.voice.voice_wake import VoiceWakeStrategy

    gate = VoiceWakeStrategy(phrases=["hey nandi"], **kwargs)
    await gate.setup(types.SimpleNamespace(task_manager=TaskManager()))
    turns, slept = [], []

    @gate.event_handler("on_user_turn_started")
    def _turn(_s, params):
        turns.append(params)

    @gate.event_handler("on_reset_aggregation")
    def _reset(_s):
        pass

    @gate.event_handler("on_wake_phrase_timeout")
    async def _sleep(_s):
        slept.append(1)

    return gate, turns, slept


def test_awake_for_you_only_your_words_get_through_and_keep_it_awake():
    """This morning's failure: the TV woke Nandi once by sounding like its owner, then kept
    it awake and answered for half an hour. Awake for you, the TV's sound, partial words
    and (unchecked) transcripts start no turn and don't hold the window open."""
    from pipecat.frames.frames import (
        InterimTranscriptionFrame,
        UserSpeakingFrame,
        VADUserStartedSpeakingFrame,
    )
    from pipecat.turns.types import ProcessFrameResult

    STOP, CONTINUE = ProcessFrameResult.STOP, ProcessFrameResult.CONTINUE

    async def scenario():
        gate, turns, slept = await _gate(timeout=0.3)
        assert gate.needs_voice_check and not gate.only_owner     # asleep: score everything
        await gate.process_frame(_transcript("suno", user="owner"))
        assert gate.only_owner and gate.needs_voice_check and len(turns) == 1

        assert await gate.process_frame(_transcript("open notepad", user="owner")) == CONTINUE
        tv = [VADUserStartedSpeakingFrame(), UserSpeakingFrame(),
              InterimTranscriptionFrame("ambassador markers", "", "t"),
              _transcript("Ambassador markers may shock a ball")]
        for _ in range(8):                                  # the TV talks on for 0.4 s...
            for frame in tv:
                assert await gate.process_frame(frame) == STOP
            await asyncio.sleep(0.05)
        assert slept == [1] and not gate.only_owner         # ...and Nandi fell asleep anyway
        assert len(turns) == 1
        await gate.cleanup()

    asyncio.run(scenario())


def test_awake_for_you_stays_awake_while_nandi_talks():
    from pipecat.frames.frames import BotSpeakingFrame

    async def scenario():
        gate, _turns, slept = await _gate(timeout=0.3)
        await gate.process_frame(_transcript("tell me a story", user="owner"))
        for _ in range(8):
            await gate.process_frame(BotSpeakingFrame())
            await asyncio.sleep(0.05)
        assert not slept and gate.only_owner
        await gate.cleanup()

    asyncio.run(scenario())


def test_protected_first_turn_allows_bare_wake_but_rejects_unverified_command():
    async def scenario():
        gate, turns, _ = await _gate(timeout=30, voice=False, verify=True, protect_first_command=True)
        await gate.process_frame(_transcript("hey nandi read my calendar"))
        assert not gate.awake and not turns
        await gate.process_frame(_transcript("hey nandi"))
        assert gate.only_owner and len(turns) == 1
        gate.sleep()
        await gate.process_frame(_transcript("hey nandi read my calendar", user="owner"))
        assert gate.only_owner and len(turns) == 2
        await gate.cleanup()
    asyncio.run(scenario())


def test_any_wake_phrase_listens_only_to_you_by_default():
    # Your own "Hey Nandi" mostly scores under the threshold (29/36 takes, 2026-12-17), so a
    # wake phrase that doesn't sound like you must not open the gate to the room.
    async def scenario():
        gate, turns, _slept = await _gate(timeout=30)
        await gate.process_frame(_transcript("hey nandi"))              # not scored as you
        assert gate.only_owner and gate.needs_voice_check and len(turns) == 1
        await gate.cleanup()

    asyncio.run(scenario())


def test_owner_only_works_with_waking_on_your_voice_off():
    # voice_wake = "off" (the owner's setting since 12-14) used to turn this off too.
    from pipecat.turns.types import ProcessFrameResult

    async def scenario():
        gate, turns, _slept = await _gate(timeout=30, voice=False, verify=True)
        assert gate.needs_voice_check and not gate.listening_for_voice
        await gate.process_frame(_transcript("open notepad", user="owner"))
        assert not turns                                   # your voice alone doesn't wake it
        await gate.process_frame(_transcript("hey nandi"))
        assert gate.only_owner and len(turns) == 1
        assert await gate.process_frame(_transcript("she's a yellow man")) == ProcessFrameResult.STOP
        assert (await gate.process_frame(_transcript("open notepad", user="owner"))
                == ProcessFrameResult.CONTINUE)
        await gate.cleanup()

    asyncio.run(scenario())


def test_a_guest_wake_phrase_lets_anyone_talk_when_guests_can_wake():
    from pipecat.frames.frames import VADUserStartedSpeakingFrame
    from pipecat.turns.types import ProcessFrameResult

    async def scenario():
        gate, turns, _slept = await _gate(timeout=30, guests_can_wake=True)
        await gate.process_frame(_transcript("hey nandi"))                # a guest
        assert not gate.only_owner and not gate.needs_voice_check       # anyone; no scoring
        assert (await gate.process_frame(VADUserStartedSpeakingFrame())
                == ProcessFrameResult.CONTINUE)
        gate.sleep()
        await gate.process_frame(_transcript("hey nandi", user="owner"))  # you, by name
        assert gate.only_owner and len(turns) == 2
        await gate.cleanup()

    asyncio.run(scenario())


def test_voice_follow_ups_anyone_is_the_old_behaviour():
    async def scenario():
        gate, _turns, _slept = await _gate(timeout=30, owner_follow_ups=False)
        await gate.process_frame(_transcript("suno", user="owner"))
        assert not gate.only_owner and not gate.needs_voice_check
        await gate.cleanup()

    asyncio.run(scenario())


def test_voice_follow_ups_setting():
    from nandi.voice_pipecat import _owner_follow_ups

    def cfg(**voice):
        base = load_config()
        return Config({**base.data, "voice": {**base.data.get("voice", {}), **voice}},
                      root=base.root)

    assert _owner_follow_ups(cfg()) is True
    assert _owner_follow_ups(cfg(voice_follow_ups="anyone")) is False
    assert _owner_follow_ups(cfg(voice_follow_ups="typo")) is True     # fail safe


def test_voice_wake_off_is_the_plain_wake_phrase_gate():
    from nandi.voice.voice_wake import VoiceWakeStrategy

    gate = VoiceWakeStrategy(phrases=["hey nandi"], timeout=30, voice=False)
    assert not gate.listening_for_voice and not gate.needs_voice_check and not gate.only_owner


# ---- call and sleep phrases ----------------------------------------------------------

class _Context:
    def __init__(self, text):
        self._messages = [{"role": "user", "content": text}]

    def get_messages(self):
        return self._messages


class _NoModel:
    def handle_stream(self, *a, **kw):
        raise AssertionError("a call or sleep phrase must not reach the model")


def _reply(text, *, on_sleep=None, orchestrator=None):
    from pipecat.frames.frames import LLMContextFrame, LLMTextFrame

    from nandi.voice_pipecat import _build_nandi_llm_processor

    proc = _build_nandi_llm_processor(
        orchestrator or _NoModel(), "s", ["hey nandi", "nandi"],
        call_phrases=["are you there", "suno", "kidhar ho", "uth jao", "utho"],
        sleep_phrases=["go to sleep", "so jao"], on_sleep=on_sleep, sleep_reply="Okay.")
    pushed = []

    async def push(frame, direction=None):
        pushed.append(frame)

    proc.push_frame = push
    asyncio.run(proc._answer(LLMContextFrame(context=_Context(text))))
    return "".join(f.text for f in pushed if isinstance(f, LLMTextFrame))


def test_call_phrases_get_an_instant_reply():
    from nandi.voice_pipecat import CALL_REPLY

    assert _reply("Suno!") == CALL_REPLY
    assert _reply("Leo, suno.") == CALL_REPLY
    assert _reply("लियो सुनो") == CALL_REPLY
    assert _reply("Uth jao Leo, kaam hai.") == CALL_REPLY
    assert _reply("उठ जाओ काम है") == CALL_REPLY
    assert _reply("Hey Nandi, are you there?") == CALL_REPLY
    assert _reply("Kidhar ho?") == CALL_REPLY
    assert _reply("Hey Nandi.") == "Yes?"


def test_hearing_its_name_is_reported_to_the_dashboard(monkeypatch):
    # The dashboard can't tell "Yes?" from a reply while it is being said (a running speech span
    # has no text yet), so the hologram's "heard its name" state needs this event (2026-12-16).
    import nandi.observability as obs

    events = []
    monkeypatch.setattr(obs, "emit_event", lambda kind, name=None, **kw: events.append((kind, name)))
    assert _reply("Hey Nandi.") == "Yes?"
    assert events == [("voice.wake", "Hey Nandi.")]
    events.clear()
    assert _reply("Suno!") != "Yes?" and events == []


def test_a_failing_wake_event_never_breaks_the_reply(monkeypatch):
    import nandi.observability as obs

    def boom(*a, **kw):
        raise RuntimeError("telemetry is down")

    monkeypatch.setattr(obs, "emit_event", boom)
    assert _reply("Hey Nandi.") == "Yes?"


def test_filler_words_alone_are_not_requests():
    from nandi.voice.transcript_filter import is_filler

    for said in ("Yeah.", "Okay.", "So", "Um", "Right.", "Yeah. Okay.", "hmm, okay"):
        assert is_filler(said), said
    for said in ("Yes.", "No", "Stop", "Thank you", "Yeah. Failure.", "Okay, open YouTube",
                 "So we can", ""):
        assert not is_filler(said), said


class _Chat:
    """An orchestrator that echoes, replies with ``reply`` and may have a question parked."""

    def __init__(self, reply="Done.", waiting=False):
        self.reply, self.waiting, self.heard = reply, waiting, []

    def awaiting_answer(self, session):
        return self.waiting

    def handle_stream(self, text, session, extra_system=None, cancelled=None):
        self.heard.append(text)
        yield self.reply


def _voice_turns(orchestrator, *said):
    from pipecat.frames.frames import LLMContextFrame

    from nandi.voice_pipecat import _build_nandi_llm_processor

    proc = _build_nandi_llm_processor(orchestrator, "s", ["hey nandi"])

    async def push(frame, direction=None):
        pass

    proc.push_frame = push
    context = _Context("")
    context._messages = []

    async def run():
        for text in said:
            context._messages.append({"role": "user", "content": text})
            await proc._answer(LLMContextFrame(context=context))

    asyncio.run(run())
    return orchestrator.heard


def test_a_bare_filler_is_ignored_unless_nandi_asked_something():
    # 17 of ~115 voice turns up to 2026-12-18 were only "Yeah." / "Okay." / "Um", all answered.
    assert _voice_turns(_Chat(), "Yeah.", "Okay.", "open notepad") == ["open notepad"]
    # After a question in Nandi's reply, "okay" is an answer.
    assert _voice_turns(_Chat(reply="Want me to open it?"), "play music", "Okay.") == [
        "play music", "Okay."]
    # A parked "Should I ...? Say yes or no." has no question mark at the end.
    assert _voice_turns(_Chat(waiting=True), "Okay.") == ["Okay."]
    # "Hey Nandi, okay": the wake phrase is stripped first, so it is filler too.
    assert _voice_turns(_Chat(), "Hey Nandi, okay.") == []


def test_sleep_phrase_puts_nandi_to_sleep_only_with_a_wake_gate():
    slept = []
    assert _reply("Go to sleep.", on_sleep=lambda: slept.append(1)) == "Okay."
    assert slept == [1]

    class Model:
        def handle_stream(self, text, session, extra_system=None, cancelled=None):
            yield f"model got: {text}"

    # No wake gate to put to sleep: it's an ordinary request.
    assert _reply("go to sleep", orchestrator=Model()) == "model got: go to sleep"
