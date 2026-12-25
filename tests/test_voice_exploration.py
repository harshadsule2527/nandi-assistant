"""Exploration tests for the voice bugs (spec ``system-audit-voice-fix``, task 1.3).

Regression tests for wake recall, pause recovery and uncertain speech.

They run on the owner's own recordings, through the same pieces the live voice uses
(``build_stt`` -> ``run_stt`` -> ``VoiceWakeStrategy`` / ``NandiLLMProcessor``), and skip when
the recogniser model or the recordings aren't on this machine.

Measured 2026-12-17 on the unfixed code (Parakeet, current hotwords and blank_penalty):
* wake set ``data/stt/wake/s20261215-134833``: woke on 19 of 36 takes (53%); misses such as
  "Hey Nandi?" -> "In indeed?", "Okay Nandi." -> "Okay, Mandy.", "Nandi." -> "Monday.".
* Hinglish takes ``data/stt/rejected/s20261211-184039``: "Kya haal hai?" -> "Yeah.",
  "Baarish hogi kya aaj?" -> "Hooray!", "Insomnia khol do." -> "So many of them.".
"""

from __future__ import annotations

import asyncio
import json
import re
import types
import wave
from pathlib import Path

import pytest

from nandi.config import load_config

pytest.importorskip("pipecat")

ROOT = Path(__file__).resolve().parents[1]
WAKE_SET = ROOT / "data" / "stt" / "wake" / "s20261215-134833"
HINGLISH_SET = ROOT / "data" / "stt" / "rejected" / "s20261211-184039"

# Requirement 2.3: wake on at least 70% of the owner's recorded wake takes.
WAKE_TARGET = 0.70


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def _pcm(wav: Path) -> bytes:
    with wave.open(str(wav)) as w:
        assert w.getframerate() == 16000 and w.getsampwidth() == 2
        return w.readframes(w.getnframes())


@pytest.fixture(scope="module")
def stt():
    """The live speech-to-text service, built as the voice pipeline builds it. Metrics and the
    transcription span hook are switched off: they need a running pipeline and would write to
    the real telemetry database."""
    pytest.importorskip("sherpa_onnx")
    from nandi.voice.stt_pipecat import SherpaSegmentedSTT, build_stt

    try:
        service = build_stt(load_config())
    except Exception as exc:  # noqa: BLE001  (model files missing on this machine)
        pytest.skip(f"speech recogniser not loadable: {exc}")
    if not isinstance(service, SherpaSegmentedSTT):
        pytest.skip("these recordings were measured on the segmented Parakeet recogniser")

    async def nothing(*a, **kw):
        pass

    service.start_processing_metrics = service.stop_processing_metrics = nothing
    service._handle_transcription = nothing
    if not hasattr(service, "_user_id"):
        service._user_id = ""
    return service


def _heard(stt, wav: Path) -> list:
    """Every frame the recogniser sends on for one take."""
    async def run():
        return [f async for f in stt.run_stt(_pcm(wav))]
    return asyncio.run(run())


def _texts(frames) -> list[str]:
    from pipecat.frames.frames import TranscriptionFrame
    return [f.text for f in frames if isinstance(f, TranscriptionFrame)]


# ---- (a) a short "Hey Nandi" doesn't wake Nandi (bug 1.1) ---------------------------------

def _wakes(frames, phrases: list[str]) -> bool:
    """Feed the transcriptions to a fresh wake gate (voice wake off, as in nandi.local.toml)."""
    from pipecat.frames.frames import TranscriptionFrame
    from pipecat.utils.asyncio.task_manager import TaskManager

    from nandi.voice.voice_wake import VoiceWakeStrategy

    async def run():
        gate = VoiceWakeStrategy(phrases=phrases, timeout=30, voice=False)
        await gate.setup(types.SimpleNamespace(task_manager=TaskManager()))
        woke = []

        @gate.event_handler("on_wake_phrase_detected")
        async def _woke(_s, phrase):
            woke.append(phrase)

        @gate.event_handler("on_user_turn_started")
        def _turn(_s, params):
            pass

        @gate.event_handler("on_reset_aggregation")
        def _reset(_s):
            pass

        for f in frames:
            if isinstance(f, TranscriptionFrame):
                await gate.process_frame(f)
        await asyncio.sleep(0.05)          # the wake event handler runs as a task
        awake = gate.awake
        await gate.cleanup()
        return awake or bool(woke)

    return asyncio.run(run())


@pytest.mark.parametrize("apps", [False, True])
def test_short_wake_phrase_takes_wake_nandi(stt, apps, monkeypatch):
    """Requirement 1.1 / 2.3: the owner's recorded "Hey Nandi" takes wake Nandi on at least 70%
    of attempts. Unfixed: 19 of 36 (empty or misheard turns, no wake)."""
    from nandi.stt.wake import wake_phrases

    takes = sorted(WAKE_SET.glob("clip-*.wav"))
    if not takes:
        pytest.skip("the owner's wake recordings aren't on this machine")
    if apps:
        from nandi.improve.bench import _app_names
        monkeypatch.setattr(stt._rec.hotwords, "_extra", _app_names(load_config(), stt._rec.cfg))
    monkeypatch.setattr(stt, "_addressed", lambda _: False)
    phrases = wake_phrases(load_config())
    missed = []
    for wav in takes:
        frames = _heard(stt, wav)
        if not _wakes(frames, phrases):
            said = wav.with_suffix(".txt").read_text(encoding="utf-8").strip()
            missed.append(f"{wav.stem}: said {said!r}, heard {' | '.join(_texts(frames)) or '<empty turn>'!r}")
    rate = 1 - len(missed) / len(takes)
    assert rate >= WAKE_TARGET, (
        f"woke on {len(takes) - len(missed)} of {len(takes)} takes ({rate:.0%}); missed:\n"
        + "\n".join(missed))


# ---- (b) a pause splits one sentence: two answers, and an unspoken reply saved (bug 1.7) --

class _Context:
    def __init__(self, messages):
        self._messages = messages

    def get_messages(self):
        return self._messages


def _run_processor(proc, frames):
    from pipecat.frames.frames import LLMTextFrame
    from pipecat.processors.frame_processor import FrameDirection

    pushed = []

    async def push(frame, direction=None):
        pushed.append(frame)

    proc.push_frame = push

    async def run():
        for frame in frames:
            await proc.process_frame(frame, FrameDirection.DOWNSTREAM)
    asyncio.run(run())
    return "".join(f.text for f in pushed if isinstance(f, LLMTextFrame))


def test_pause_split_sentence_is_answered_once(tmp_path):
    """Requirement 1.7 / 2.8: "Can you explain ... how rainbows form", split by a pause, reaches
    the orchestrator as one request, and history keeps only what was spoken. The second half
    arrives before any of the first reply was spoken (no BotStartedSpeakingFrame came back up
    from the speaker in between). Real orchestrator on the offline mock backend."""
    from pipecat.frames.frames import LLMContextFrame

    from nandi.memory import MemoryStore
    from nandi.models.mock_backend import MockBackend
    from nandi.orchestrator import Orchestrator
    from nandi.voice_pipecat import _build_nandi_llm_processor

    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp_path / "m.db"))
    asked = []
    real = orch.handle_stream

    def watched(text, *a, **kw):
        asked.append(text)
        return real(text, *a, **kw)

    orch.handle_stream = watched
    proc = _build_nandi_llm_processor(orch, "s", ["hey nandi", "nandi"])
    first = [{"role": "user", "content": "Can you explain"}]
    try:
        reply = _run_processor(proc, [LLMContextFrame(context=_Context(first))])
        # Pipecat's assistant aggregator adds the reply to the context as text is produced,
        # spoken or not; then the second half of the sentence arrives.
        second = first + [{"role": "assistant", "content": reply},
                          {"role": "user", "content": "how rainbows form"}]
        _run_processor(proc, [LLMContextFrame(context=_Context(second))])
        saved = [(m.role, m.content) for m in orch.memory.recent("s", 20)]
    finally:
        orch.memory.close()

    users = [_plain(c) for r, c in saved if r == "user"]
    assert [_plain(t) for t in asked][-1:] == ["can you explain how rainbows form"], (
        f"orchestrator asked {asked!r}")
    assert "how rainbows form" not in [_plain(t) for t in asked], f"fragment answered alone: {asked!r}"
    assert users == ["can you explain how rainbows form"], f"history saved {saved!r}"


@pytest.mark.parametrize("second,expected", [
    ("in ten minutes", [("call Sam", True)]),
    ("Remind me to buy milk", [("buy milk", False), ("call Sam", False)]),
])
def test_pause_after_reminder_never_replays_create(tmp_path, second, expected):
    from pipecat.frames.frames import LLMContextFrame
    from nandi.audit import AuditLog
    from nandi.memory import MemoryStore
    from nandi.models.mock_backend import MockBackend
    from nandi.orchestrator import Orchestrator
    from nandi.tools import ToolRegistry
    from nandi.tools.reminders import ReminderStore, RemindersTool
    from nandi.voice_pipecat import _build_nandi_llm_processor

    db = tmp_path / "voice.db"
    store = ReminderStore(db)
    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(db),
                        registry=ToolRegistry([RemindersTool(store)]), audit=AuditLog(db))
    try:
        proc = _build_nandi_llm_processor(orch, "s", ["hey nandi"])
        history = []
        for request in ("Remind me to call Sam", second):
            history.append({"role": "user", "content": request})
            reply = _run_processor(proc, [LLMContextFrame(context=_Context(history.copy()))])
            history.append({"role": "assistant", "content": reply})
        assert [(r["text"], bool(r["due_ts"])) for r in store.open_reminders()] == expected
        actions = [json.loads(r["args"])["op"] for r in orch.audit.recent()]
        assert actions.count("create") == len(expected)
        assert len(actions) == 2
    finally:
        orch.close()


def test_wake_retry_adds_no_wakes_to_recorded_non_wake_speech(stt, monkeypatch):
    """Protect recall improvements against false positives on the available speech set."""
    from nandi.improve.bench import _app_names, _load_audio, speech_clips

    clips = speech_clips(ROOT / "data" / "bench" / "speech")
    if not clips or not stt._guard or not stt._wake_retry:
        pytest.skip("needs the local speech benchmark and wake retry")
    monkeypatch.setattr(stt._rec.hotwords, "_extra", _app_names(load_config(), stt._rec.cfg))
    false_wakes = []
    for path, reference in clips:
        if stt._guard.has_wake_phrase(reference):
            continue
        samples = _load_audio(path)
        text, confidence = stt._rec.transcribe_scored(samples)
        if stt._guard.recover_wake(stt._rec, samples, text, confidence):
            false_wakes.append(path.name)
    assert not false_wakes


# ---- (c) Hinglish answered as invented English (bug 1.4) ----------------------------------

HINGLISH_TAKES = ["clip-009", "clip-014", "clip-025", "clip-032", "clip-034", "clip-047",
                  "clip-052", "clip-065"]   # each came out as non-empty invented English


def test_recorded_hinglish_reminders_keep_task_and_time(stt, monkeypatch):
    """Development recordings, separate from the held-out speech benchmark."""
    from nandi import hinglish
    from nandi.improve.bench import _app_names
    from nandi.voice.mixed_speech import installed

    if not stt._mixed or not stt._mixed.verifier or not installed(stt._mixed.path):
        pytest.skip("needs both optional local Hinglish models")
    if not Path(stt._rec.cfg.model).name.startswith("nandi-tuned-"):
        pytest.skip("these recordings use the owner's local tuned profile")
    clips = {}
    for meta in sorted((ROOT / "data/stt/train").glob("*/*.json")):
        prompt = json.loads(meta.read_text(encoding="utf-8")).get("prompt")
        if prompt:
            clips.setdefault(prompt, meta.with_suffix(".wav"))
    expected = [
        ("Dus minute baad bill bharna yaad dila dena.", {"बिल भरना", "bill bharna"}, "in 10 minutes"),
        ("Dus minute baad paudhon ko pani dena yaad dila dena.",
         {"पौधों को पानी देना", "paudhon ko pani dena", "paudhon ko paani dena"}, "in 10 minutes"),
        ("Kal subah dawai lena yaad dila dena.", {"दवाई लेना", "dawai lena", "davai lena"}, "tomorrow morning"),
        ("Dus minute baad doodh lana yaad dila dena.", {"दूध लाना", "doodh lana", "doodh laana"}, "in 10 minutes"),
    ]
    if not all(prompt in clips and clips[prompt].is_file() for prompt, _, _ in expected):
        pytest.skip("these local speech samples are absent")
    monkeypatch.setattr(stt._rec.hotwords, "_extra", _app_names(load_config(), stt._rec.cfg))
    for prompt, tasks, when in expected:
        texts = _texts(_heard(stt, clips[prompt]))
        assert len(texts) == 1, prompt
        request = hinglish.reminder(texts[0])
        assert request and request.task.lower() in tasks and request.when == when, texts


def test_addressed_hinglish_attention_and_family_recordings(stt, monkeypatch):
    """Keep the original prompts for WER. Check actual speech and safe outcomes here."""
    from pipecat.frames.frames import LLMTextFrame
    from nandi import hinglish
    from nandi.improve.bench import _app_names

    folder = ROOT / "data/bench/speech/s20261211-160346"
    recordings = [folder / f"clip-{i:03d}.wav" for i in (14, 22, 23, 48)]
    if not all(p.is_file() for p in recordings):
        pytest.skip("needs the local December Hinglish recordings")
    if not stt._mixed or not (stt._mixed.ctc and stt._mixed.verifier and stt._mixed._swift):
        pytest.skip("needs the local Hinglish and Hindi models")
    monkeypatch.setattr(stt._rec.hotwords, "_extra", _app_names(load_config(), stt._rec.cfg))
    monkeypatch.setattr(stt, "_addressed", lambda owner: True)
    attention, named, family, water = [_heard(stt, p) for p in recordings]
    assert [hinglish.normalized(t) for t in _texts(attention)] == ["uth jao kaam hai"]
    assert [hinglish.normalized(t) for t in _texts(named)] == ["leo suno"]
    assert [hinglish.reminder(t) for t in _texts(family)] == [hinglish.Reminder("Mummy ko call karna hai")]
    assert not _texts(water)
    assert any(isinstance(f, LLMTextFrame) and "Paani pilane" in f.text for f in water)


class _Listener:
    """Stands in for the orchestrator to record what it would be asked to answer."""

    def __init__(self):
        self.asked = []

    def handle_stream(self, text, session, extra_system=None, cancelled=None):
        self.asked.append(text)
        yield "Sure."


@pytest.mark.parametrize("clip", HINGLISH_TAKES)
def test_hinglish_is_not_answered_as_invented_english(stt, clip):
    """Requirement 1.4 / 2.6: a Hinglish take is either understood (what reaches the orchestrator
    is what was said) or Nandi says plainly the language isn't supported. Unfixed: the
    recogniser's invented English goes to the orchestrator as a request."""
    from pipecat.frames.frames import LLMContextFrame, TextFrame, TranscriptionFrame

    from nandi.voice_pipecat import _build_nandi_llm_processor

    wav = HINGLISH_SET / f"{clip}.wav"
    if not wav.exists():
        pytest.skip("the owner's Hinglish recordings aren't on this machine")
    said = json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))["prompt"]

    frames = _heard(stt, wav)
    told = " ".join(f.text for f in frames
                    if isinstance(f, TextFrame) and not isinstance(f, TranscriptionFrame))
    listener = _Listener()
    proc = _build_nandi_llm_processor(listener, "s", ["hey nandi", "nandi"])
    for text in _texts(frames):
        told += " " + _run_processor(
            proc, [LLMContextFrame(context=_Context([{"role": "user", "content": text}]))])

    invented = [t for t in listener.asked if _plain(t) != _plain(said)]
    unsupported = re.search(r"english|language", told, re.IGNORECASE)
    assert not invented and (listener.asked or unsupported), (
        f"said {said!r}; orchestrator asked {listener.asked!r}; Nandi said {told.strip()!r}")
