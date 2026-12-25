"""Made-up transcripts are dropped, and only real words interrupt Nandi while it talks."""

import asyncio
import types

import pytest

from nandi.voice.transcript_filter import is_barge_in, normalize, phantom_reason, weak_segment

STOP_WORDS = {"stop", "wait", "ruko"}


# ---- what the recogniser made up ----------------------------------------------------

@pytest.mark.parametrize("text", [
    "Thanks for watching!",
    "Please subscribe.",
    " you ",
    "Good morning. Good morning. Good morning. Good morning.",
    "I'm sorry. I'm sorry. I'm sorry.",
    "Kiro Kiro Kiro Kiro",
])
def test_phantoms_are_recognised(text):
    assert phantom_reason(text)


@pytest.mark.parametrize("text", [
    "Thank you.",                          # people do say it to Nandi
    "No no no",                            # a real "no", and a real interruption
    "I feel it, I feel it.",               # said twice, not a loop
    "Open notepad",
    "Are you there? I need help with something.",
    "",
])
def test_real_speech_is_kept(text):
    assert phantom_reason(text) is None


def test_weak_segments_use_whispers_own_limits():
    assert weak_segment(-1.2, 1.0)            # guessing
    assert weak_segment(-0.5, 2.6)            # repeating itself
    assert not weak_segment(-0.94, 1.0)       # the lowest real clip measured
    assert not weak_segment(None, None)


def test_normalize():
    assert normalize("Don't STOP!") == "dont stop"


# ---- what interrupts Nandi ------------------------------------------------------------

@pytest.mark.parametrize("text, interrupts", [
    ("wait, stop", True),
    ("hold on a second", True),
    ("Stop!", True),                       # a short phrase on its own
    ("ruko", True),
    ("mm", False),
    ("yeah", False),
    ("Thanks for watching", False),        # made up, whatever its length
    ("", False),
])
def test_barge_in(text, interrupts):
    assert is_barge_in(text, 2, STOP_WORDS) is interrupts


# ---- Nandi's Whisper service ----------------------------------------------------------

def _segment(text, logprob=-0.4, ratio=1.0, no_speech=0.1):
    return types.SimpleNamespace(text=text, avg_logprob=logprob, compression_ratio=ratio,
                                 no_speech_prob=no_speech)


def _stt(monkeypatch, segments):
    from pipecat.services.whisper.stt import WhisperSTTService

    from nandi.voice.stt_pipecat import NandiWhisperSTT

    monkeypatch.setattr(WhisperSTTService, "__init__", lambda self, **kw: None)
    stt = NandiWhisperSTT()
    stt._model = types.SimpleNamespace(transcribe=lambda audio, **kw: (iter(segments), None))
    stt._settings = types.SimpleNamespace(language="en", hotwords="Nandi", initial_prompt=None,
                                          no_speech_prob=0.4)
    stt._user_id = ""
    handled = []

    async def nothing(*a, **kw):
        pass

    async def handle(text, final, language=None):
        handled.append(text)

    stt.start_processing_metrics = stt.stop_processing_metrics = nothing
    stt._handle_transcription = handle
    return stt, handled


def _texts(stt):
    async def run():
        return [f.text for f in [f async for f in stt.run_stt(b"\x00\x00" * 16000)]]
    return asyncio.run(run())


def test_whisper_keeps_confident_speech(monkeypatch):
    stt, handled = _stt(monkeypatch, [_segment(" Open notepad"), _segment(" and write a poem.")])
    assert _texts(stt) == ["Open notepad and write a poem."]
    assert handled == ["Open notepad and write a poem."]


def test_whisper_auto_preserves_multilingual_text(monkeypatch):
    stt, handled = _stt(monkeypatch, [])
    stt._settings.language = None

    def detect(audio, **kwargs):
        assert kwargs["language"] is None
        return iter([_segment("नमस्ते Nandi")]), None

    stt._model.transcribe = detect
    assert _texts(stt) == handled == ["नमस्ते Nandi"]


def test_whisper_drops_weak_and_silent_segments(monkeypatch):
    stt, _ = _stt(monkeypatch, [_segment(" Open notepad"),
                                _segment(" mumble", logprob=-1.4),
                                _segment(" la la la", ratio=3.0),
                                _segment(" hiss", no_speech=0.6)])
    assert _texts(stt) == ["Open notepad"]


def test_whisper_drops_a_phantom_transcript(monkeypatch):
    stt, handled = _stt(monkeypatch, [_segment(" Good morning."), _segment(" Good morning."),
                                      _segment(" Good morning.")])
    assert _texts(stt) == [] and handled == []


# ---- the interruption gate in the pipeline ------------------------------------------

def test_barge_in_strategy():
    from pipecat.frames.frames import (
        BotStartedSpeakingFrame,
        BotStoppedSpeakingFrame,
        TranscriptionFrame,
        VADUserStartedSpeakingFrame,
    )
    from pipecat.turns.types import ProcessFrameResult
    from pipecat.utils.asyncio.task_manager import TaskManager

    from nandi.voice.barge_in import BargeInStartStrategy

    def said(text):
        return TranscriptionFrame(text, "", "2026-12-10T00:00:00")

    async def scenario():
        gate = BargeInStartStrategy(min_words=2, phrases=["stop", "Wait!"])
        await gate.setup(types.SimpleNamespace(task_manager=TaskManager()))
        turns, resets = [], []

        @gate.event_handler("on_user_turn_started")
        def _turn(_s, params):
            turns.append(params)

        @gate.event_handler("on_reset_aggregation")
        def _reset(_s):
            resets.append(1)

        # Nandi quiet: any speech starts your turn at once.
        assert await gate.process_frame(VADUserStartedSpeakingFrame()) == ProcessFrameResult.STOP
        assert len(turns) == 1
        await gate.handle_user_turn_started()

        # Nandi talking: sound alone, or one stray word, doesn't interrupt...
        await gate.process_frame(BotStartedSpeakingFrame())
        assert gate.bot_speaking
        assert await gate.process_frame(VADUserStartedSpeakingFrame()) == ProcessFrameResult.CONTINUE
        assert await gate.process_frame(said("mm")) == ProcessFrameResult.CONTINUE
        assert len(turns) == 1 and len(resets) == 1      # "mm" isn't kept for the next turn
        # ...but a stop word on its own, or two words, do.
        assert await gate.process_frame(said("wait")) == ProcessFrameResult.STOP
        assert len(turns) == 2
        await gate.handle_user_turn_started()
        assert not gate.bot_speaking
        await gate.process_frame(BotStartedSpeakingFrame())
        assert await gate.process_frame(said("hold on")) == ProcessFrameResult.STOP
        assert len(turns) == 3

        # Nandi done talking: speech starts a turn at once again.
        await gate.process_frame(BotStoppedSpeakingFrame())
        assert await gate.process_frame(VADUserStartedSpeakingFrame()) == ProcessFrameResult.STOP
        await gate.cleanup()

    asyncio.run(scenario())


# ---- the benchmark's clip loader ----------------------------------------------------

def test_bench_loads_clips_as_16k_mono(tmp_path):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("soxr")
    from nandi.improve.bench import _load_audio

    stereo = np.zeros((22050, 2), dtype=np.float32)
    stereo[:, 0] = 0.5
    sf.write(tmp_path / "clip.wav", stereo, 22050)
    audio = _load_audio(tmp_path / "clip.wav")
    assert audio.dtype == np.float32 and abs(len(audio) - 16000) <= 16
    assert abs(float(audio[8000]) - 0.25) < 0.01          # the two channels averaged
