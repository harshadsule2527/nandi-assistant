"""Speech recognisers ([voice.stt]): choosing one, model folders and their first-run
download, hotwords, and the Pipecat services (offline and streaming)."""

import asyncio
import io
import tarfile
import types
from pathlib import Path

import numpy as np
import pytest

from nandi.config import Config, load_config
from nandi.voice.asr import (
    ASRConfig,
    HotwordSource,
    ensure_model,
    hotword_lines,
    model_files,
    to_float,
)

ROOT = Path(__file__).resolve().parents[1]
PARAKEET = ROOT / "models" / "asr" / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
PIPER_VOICE = ROOT / "models" / "piper" / "en_US-lessac-medium.onnx"


def _config(**stt):
    cfg = load_config()
    data = dict(cfg.data)
    data["voice"] = {**data.get("voice", {}), "stt": {**data.get("voice", {}).get("stt", {}), **stt}}
    return Config(data, root=cfg.root)


def _model_folder(path: Path, int8: bool = True) -> Path:
    path.mkdir(parents=True)
    for part in ("encoder", "decoder", "joiner"):
        (path / f"{part}.onnx").write_bytes(b"x")
        if int8:
            (path / f"{part}.int8.onnx").write_bytes(b"x")
    (path / "tokens.txt").write_text("<blk> 0\n▁N 1\nand 2\ni 3\n▁No 4\nte 5\np 6\nad 7\n",
                                     encoding="utf-8")
    return path


# ---- choosing a recogniser ----------------------------------------------------------

def test_config_reads_the_engine_and_resolves_sherpa_models():
    cfg = ASRConfig.from_config(_config(engine="sherpa-offline", model="models/asr/x",
                                        hotwords="Nandi", hotwords_score=1.5))
    assert cfg.engine == "sherpa-offline" and not cfg.streaming
    assert Path(cfg.model).is_absolute() and Path(cfg.model).name == "x"
    assert cfg.hotwords == "Nandi" and cfg.hotwords_score == 1.5
    assert cfg.hotwords_apps                          # on unless turned off
    assert not ASRConfig.from_config(_config(engine="sherpa-offline", model="m",
                                             hotwords_apps=False)).hotwords_apps
    whisper = ASRConfig.from_config(_config(engine="whisper", model="base.en"))
    assert whisper.model == "base.en"                # a size, not a path
    assert ASRConfig.from_config(_config(engine="sherpa-streaming", model="m")).streaming


def test_blank_penalty_reaches_sherpa_with_and_without_hotwords(tmp_path):
    """Live, 2026-12-15: "Hey Nandi" said alone came back empty 5 times in 6 until the blank
    (sherpa's "heard nothing") was penalised; the penalty applies to beam and greedy search."""
    from nandi.voice.asr import _hotwords

    assert ASRConfig.from_config(_config(engine="sherpa-offline", model="m",
                                         blank_penalty=1.0)).blank_penalty == 1.0
    tokens = _model_folder(tmp_path / "m") / "tokens.txt"
    _, beam = _hotwords(ASRConfig("sherpa-offline", "m", hotwords="Nandi", blank_penalty=1.0),
                        str(tokens), None)
    assert beam == {"decoding_method": "modified_beam_search", "hotwords_score": 1.5,
                    "blank_penalty": 1.0}
    _, greedy = _hotwords(ASRConfig("sherpa-offline", "m", blank_penalty=0.5), str(tokens), None)
    assert greedy == {"blank_penalty": 0.5}


def test_config_refuses_an_unknown_engine():
    with pytest.raises(ValueError, match="engine"):
        ASRConfig.from_config(_config(engine="siri"))


def test_model_files_prefer_int8_and_name_what_is_missing(tmp_path):
    files = model_files(_model_folder(tmp_path / "m"))
    assert files["encoder"].endswith("encoder.int8.onnx") and files["tokens"].endswith("tokens.txt")
    assert model_files(_model_folder(tmp_path / "plain", int8=False))["joiner"].endswith("joiner.onnx")
    (tmp_path / "m" / "tokens.txt").unlink()
    with pytest.raises(FileNotFoundError, match="tokens"):
        model_files(tmp_path / "m")


def test_hotwords_are_spelled_in_the_models_tokens(tmp_path):
    tokens = _model_folder(tmp_path / "m") / "tokens.txt"
    assert hotword_lines("Nandi, Notepad", tokens) == ["▁N and i", "▁No te p ad"]
    assert hotword_lines("Zebra", tokens) == []      # can't be spelled: left out


def test_hotword_source_adds_the_app_names_and_follows_changes(tmp_path):
    tokens = _model_folder(tmp_path / "m") / "tokens.txt"
    apps = ["Notepad"]
    source = HotwordSource("Nandi", tokens, extra=lambda: apps)
    assert source.active and source.current() == "▁N and i/▁No te p ad"
    apps = ["Notepad", "notepad ", "Nandi", "Zebra"]        # dupes, the fixed one, unspellable
    assert source.current() == "▁N and i/▁No te p ad"
    apps = []                                            # an app uninstalled
    assert source.current() == "▁N and i"


def test_hotword_source_without_hotwords_or_with_a_broken_app_list(tmp_path):
    tokens = _model_folder(tmp_path / "m") / "tokens.txt"
    assert not HotwordSource("", tokens).active          # greedy search, as before
    assert not HotwordSource("Zebra", tokens).active     # nothing it can spell
    later = HotwordSource("", tokens, extra=lambda: [])  # app index not built yet...
    assert later.active and later.current() == ""        # ...beam search, nothing yet

    def broken():
        raise OSError("index gone")

    assert HotwordSource("Nandi", tokens, extra=broken).current() == "▁N and i"


def test_spoken_app_names_come_without_waiting_for_the_index():
    import threading

    from nandi.tools.app_index import NICKNAMES, AppEntry, AppIndex, spoken_name

    assert spoken_name("Python 3.12 (64-bit)") == "Python"
    assert spoken_name("Notepad++") == "Notepad"
    assert spoken_name("Git FAQs (Frequently Asked Questions)") == "Git FAQs"
    gate = threading.Event()

    def slow_scan():
        gate.wait(5)
        return {"claude": AppEntry("Claude", "claude.lnk", "startapps")}

    index = AppIndex(scanners=[slow_scan], background=True)
    assert index.spoken_names() == []                    # still scanning: no wait, nothing yet
    gate.set()
    index._ready.wait(5)
    names = index.spoken_names()
    assert "Claude" in names and "Notepad" in names and set(NICKNAMES) <= set(names)


def test_voice_finds_the_app_names_in_nandis_tool_registry():
    from nandi.tools import ToolRegistry
    from nandi.tools.app_index import AppEntry, AppIndex
    from nandi.tools.app_launch import AppLaunchTool
    from nandi.tools.permissions import Permissions
    from nandi.voice_pipecat import _app_names

    perms = Permissions({}, Path("."))
    index = AppIndex(scanners=[lambda: {"claude": AppEntry("Claude", "c.lnk", "startapps")}],
                     background=False)
    registry = ToolRegistry([AppLaunchTool(perms, launcher=lambda t: None, index=index)])
    names = _app_names(types.SimpleNamespace(registry=registry))
    assert "Claude" in names()
    assert _app_names(types.SimpleNamespace(registry=ToolRegistry([]))) is None
    assert _app_names(types.SimpleNamespace(registry=None)) is None


def test_to_float_handles_bytes_int16_and_float():
    assert to_float(b"\x00\x40").tolist() == [0.5]
    assert to_float(np.array([16384], dtype=np.int16)).tolist() == [0.5]
    assert to_float(np.array([0.25], dtype=np.float64)).dtype == np.float32


# ---- first-run download ---------------------------------------------------------------

def _archive(name: str, folder_name: str | None = None) -> bytes:
    src = io.BytesIO()
    with tarfile.open(fileobj=src, mode="w:bz2") as tar:
        for member, data in [("encoder.int8.onnx", b"e"), ("decoder.int8.onnx", b"d"),
                             ("joiner.int8.onnx", b"j"), ("tokens.txt", b"<blk> 0\n")]:
            info = tarfile.TarInfo(f"{folder_name or name}/{member}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return src.getvalue()


def test_ensure_model_downloads_a_released_model_once(tmp_path, monkeypatch):
    import urllib.request
    monkeypatch.setattr("nandi.privacy.active", lambda: False)

    name = "sherpa-onnx-test-model"
    asked = []

    def fake_urlopen(url, timeout=None):
        asked.append(url)
        return io.BytesIO(_archive(name))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    folder = ensure_model(tmp_path / "asr" / name, progress=lambda _m: None)
    assert (folder / "encoder.int8.onnx").read_bytes() == b"e"
    assert asked == [f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{name}.tar.bz2"]
    ensure_model(folder, progress=lambda _m: None)  # there now: no second download
    assert len(asked) == 1
    assert [p.name for p in (tmp_path / "asr").iterdir()] == [name]   # no leftovers


def test_ensure_model_refuses_what_it_cannot_download(tmp_path, monkeypatch):
    import urllib.request
    monkeypatch.setattr("nandi.privacy.active", lambda: False)

    with pytest.raises(FileNotFoundError):
        ensure_model(tmp_path / "my-own-model")      # not a sherpa-onnx release
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda url, timeout=None: io.BytesIO(_archive("x", folder_name="other")))
    with pytest.raises(RuntimeError, match="did not contain"):
        ensure_model(tmp_path / "sherpa-onnx-x", progress=lambda _m: None)
    assert not (tmp_path / "sherpa-onnx-x").exists()


# ---- the Pipecat services -------------------------------------------------------------

pipecat = pytest.importorskip("pipecat")


class _Verifier:
    def __init__(self, score):
        self.value = score

    def score(self, audio):
        return self.value


class _OfflineRec:
    streaming = False

    def __init__(self, text):
        self.text = text
        self.cfg = types.SimpleNamespace(model="m", language="en")

    def transcribe(self, audio):
        return self.text


def _collect(gen_fn):
    async def run():
        return [f async for f in gen_fn()]
    return asyncio.run(run())


def test_offline_service_transcribes_marks_you_and_drops_phantoms():
    from nandi.voice.stt_pipecat import OwnerCheck, SherpaSegmentedSTT

    stt = SherpaSegmentedSTT(recognizer=_OfflineRec("Hey Nandi, open Notepad."),
                             owner=OwnerCheck(_Verifier(0.9), 0.68))
    stt._user_id = ""
    frames = _collect(lambda: stt.run_stt(b"\x00\x00" * 16000))
    assert [f.text for f in frames] == ["Hey Nandi, open Notepad."] and frames[0].user_id == "owner"
    assert not stt.wants_wav_segments
    stt._rec = _OfflineRec("Thanks for watching!")
    assert _collect(lambda: stt.run_stt(b"\x00\x00" * 16000)) == []


def test_language_guard_keeps_clear_english_and_wake_phrases(tmp_path, monkeypatch):
    from nandi.voice.asr import LanguageGuard

    guard = LanguageGuard(tmp_path, ["hey nandi", "nandi"])
    pcm = b"\x10\x01" * 32000
    assert not guard.uncertain("Hey Nandi", -0.8, pcm * 4)
    assert guard.uncertain("Nandi do", -0.8, pcm * 4)
    assert guard.uncertain("Open something", -0.3, pcm)
    monkeypatch.setattr(guard, "_english_probability", lambda _: 0.1)
    assert not guard.uncertain("Open Notepad", -0.04, pcm)
    assert not guard.uncertain("Hey Nandi!", -0.8, pcm)
    assert not guard.uncertain("", None, bytes(len(pcm)))
    assert guard.uncertain("open something", -0.22, pcm)
    monkeypatch.setattr(guard, "_english_probability", lambda _: 0.85)
    assert not guard.uncertain("open something", -0.22, pcm)
    long = "I think the meeting should be moved to tomorrow at noon."
    assert guard.uncertain(long, -0.18, pcm * 3)
    assert not guard.uncertain(long, -0.04, pcm * 3)
    assert guard.uncertain("uncertain", -0.9, pcm)


def test_language_guard_respects_sleep_and_speaker(tmp_path):
    from pipecat.frames.frames import LLMTextFrame, TranscriptionFrame
    from nandi.voice.asr import LanguageGuard
    from nandi.voice.stt_pipecat import OwnerCheck, SherpaSegmentedSTT

    rec = _OfflineRec("unreliable")
    rec.transcribe_scored = lambda _: (rec.text, -0.8)
    guard = LanguageGuard(tmp_path, ["nandi"])
    owner = OwnerCheck(_Verifier(0.1), 0.68, only_owner=lambda: True)
    stt = SherpaSegmentedSTT(recognizer=rec, owner=owner, guard=guard, addressed=lambda _: True)
    stt._user_id = ""
    def frames():
        return _collect(lambda: stt.run_stt(b"\x10\x01" * 32000))

    assert frames() == []
    owner.verifier = _Verifier(0.9)
    result = frames()
    assert not any(isinstance(f, TranscriptionFrame) for f in result)
    assert any(isinstance(f, LLMTextFrame) and "English" in f.text for f in result)
    stt._addressed = lambda _: False
    assert not any(isinstance(f, LLMTextFrame) for f in frames())
    rec.text = "Nandi open something"
    assert frames() == []


def test_wake_retry_only_accepts_wake_phrases_while_asleep(tmp_path):
    pytest.importorskip("scipy.signal")
    from pipecat.frames.frames import TranscriptionFrame
    from nandi.voice.asr import LanguageGuard
    from nandi.voice.stt_pipecat import SherpaSegmentedSTT

    rec = _OfflineRec("Hey Nandi")
    rec.wake_candidates = lambda _: iter([rec.text])
    rec.transcribe_scored = lambda _: ("Mandy", -0.7)
    stt = SherpaSegmentedSTT(recognizer=rec, guard=LanguageGuard(tmp_path, ["hey nandi"]),
                             addressed=lambda _: False)
    stt._user_id = ""

    def heard():
        frames = _collect(lambda: stt.run_stt(b"\x10\x01" * 32000))
        return [f.text for f in frames if isinstance(f, TranscriptionFrame)]

    assert heard() == ["Mandy"]
    stt._wake_retry = True
    assert heard() == ["Hey Nandi"]
    rec.text = "Hey Nandi open notepad"
    assert heard() == ["Mandy"]
    stt._addressed = lambda _: True
    rec.wake_candidates = lambda _: pytest.fail("retried a command while awake")
    assert heard() == []


def test_wake_retry_skips_silence_and_confident_speech(tmp_path):
    from nandi.voice.asr import LanguageGuard
    guard = LanguageGuard(tmp_path, ["hey nandi"])
    rec = _OfflineRec("")
    rec.wake_candidates = lambda _: iter(["open calculator", "Hey Nandi!"])
    pcm = b"\x10\x01" * 32000
    assert guard.recover_wake(rec, pcm, "", None) == "Hey Nandi!"
    assert not guard.recover_wake(rec, bytes(len(pcm)), "", None)
    assert not guard.recover_wake(rec, pcm, "Monday", -0.02)
    assert not guard.recover_wake(rec, pcm * 3, "Monday", -0.8)
    assert not guard.recover_wake(rec, pcm, "Hey Nandi stop", -0.8)


def test_hinglish_decode_is_addressed_and_respects_wake_expiry(tmp_path):
    from unittest.mock import Mock
    from pipecat.frames.frames import TranscriptionFrame
    from nandi.voice.asr import LanguageGuard
    from nandi.voice.stt_pipecat import SherpaSegmentedSTT

    rec = _OfflineRec("")
    mixed = Mock()
    mixed.transcribe.return_value = "Kal subah dawai lena yaad dila dena"
    rec.transcribe_scored = lambda _: ("something invented", -0.8)
    stt = SherpaSegmentedSTT(recognizer=rec, guard=LanguageGuard(tmp_path, ["nandi"]),
                             mixed=mixed, addressed=lambda _: False)
    stt._user_id = ""

    def heard():
        frames = _collect(lambda: stt.run_stt(b"\x10\x01" * 32000))
        return [f.text for f in frames if isinstance(f, TranscriptionFrame)]

    heard()
    mixed.transcribe.assert_not_called()
    stt._addressed = lambda _: True
    assert heard() == [mixed.transcribe.return_value]
    rec.transcribe_scored = lambda _: ("Open Notepad", -0.03)
    assert heard() == ["Open Notepad"]
    mixed.transcribe.assert_called_once()
    rec.transcribe_scored = lambda _: ("unreliable", -0.8)
    stt._addressed = Mock(side_effect=[True, True, False])
    assert heard() == []


def test_whisper_auto_language_and_local_model(tmp_path):
    config = _config(engine="whisper", model="models/multi", language="auto")
    (tmp_path / "models/multi").mkdir(parents=True)
    cfg = ASRConfig.from_config(Config(config.data, root=tmp_path))
    assert cfg.language == ""
    assert Path(cfg.model) == tmp_path / "models/multi"


def test_missed_number_is_rechecked_only_while_listening(tmp_path):
    from unittest.mock import Mock
    from pipecat.frames.frames import TranscriptionFrame
    from nandi.voice.asr import LanguageGuard
    from nandi.voice.stt_pipecat import SherpaSegmentedSTT
    from nandi.voice.mixed_speech import MixedSpeech

    rec = _OfflineRec("Tusk minute baad Arav ko call karna yaad dilana")
    rec.transcribe_scored = lambda _: (rec.text, -0.01)
    mixed = MixedSpeech(tmp_path, verifier=tmp_path)
    mixed._swift = True
    mixed._decode_swift = Mock(return_value="Das minute baad Arav ko call karna yaad dilana")
    mixed._hindi = Mock()
    mixed._hindi.transcribe.return_value = "दस मिनट बाद अरव को कॉल करना याद दिलाना"
    stt = SherpaSegmentedSTT(recognizer=rec, guard=LanguageGuard(tmp_path, ["hey nandi"]),
                             mixed=mixed, names={"Arav": "Aarav"}, addressed=lambda _: False)
    stt._user_id = ""

    def heard():
        frames = _collect(lambda: stt.run_stt(b"\x10\x01" * 32000))
        return [f.text for f in frames if isinstance(f, TranscriptionFrame)]

    heard()
    mixed._decode_swift.assert_not_called()
    mixed._hindi.transcribe.assert_not_called()
    stt._addressed = lambda _: True
    assert heard() == ["Das minute baad Aarav ko call karna yaad dilana"]
    mixed._hindi.transcribe.return_value = "बीस मिनट बाद अरव को कॉल करना याद दिलाना"
    assert heard() == [rec.text]  # the orchestrator will ask for the missing number
    mixed._hindi.transcribe.return_value = "दस मिनट बाद नेहा को कॉल करना याद दिलाना"
    assert heard() == [rec.text]
    rec.text = "Remind me to call Arav in ten minutes"
    assert heard() == [rec.text] and mixed._hindi.transcribe.call_count == 3


class _Session:
    def __init__(self, words):
        self.words, self.fed, self.text, self.finished = list(words), 0, "", False

    def feed(self, audio):
        self.fed += len(audio)
        if self.words:
            self.text = (self.text + " " + self.words.pop(0)).strip()
            return True
        return False

    def finish(self):
        self.finished = True
        return self.text + " please"


class _StreamingRec:
    streaming = True

    def __init__(self, words):
        self.cfg = types.SimpleNamespace(model="m", language="en")
        self.words = words
        self.sessions = []

    def session(self):
        self.sessions.append(_Session(self.words))
        return self.sessions[-1]


def test_streaming_service_gives_partial_then_final_text(monkeypatch):
    from pipecat.frames.frames import (
        InterimTranscriptionFrame,
        TranscriptionFrame,
        VADUserStartedSpeakingFrame,
        VADUserStoppedSpeakingFrame,
    )
    from pipecat.services.stt_service import STTService

    from nandi.voice.stt_pipecat import SherpaStreamingSTT

    async def nothing(self, frame):
        pass

    monkeypatch.setattr(STTService, "_handle_vad_user_started_speaking", nothing)
    monkeypatch.setattr(STTService, "_handle_vad_user_stopped_speaking", nothing)
    rec = _StreamingRec(["open", "notepad"])
    stt = SherpaStreamingSTT(recognizer=rec, preroll_secs=0.5)
    stt._user_id = ""
    pushed = []

    async def push(frame, direction=None):
        pushed.append(frame)

    stt.push_frame = push
    chunk = b"\x00\x00" * 1600                          # 100 ms

    async def scenario():
        out = []
        for _ in range(10):                             # 1 s before you speak: kept as pre-roll
            out += [f async for f in stt.run_stt(chunk)]
        assert out == [] and not rec.sessions
        await stt._handle_vad_user_started_speaking(VADUserStartedSpeakingFrame())
        for _ in range(3):
            out += [f async for f in stt.run_stt(chunk)]
        await stt._handle_vad_user_stopped_speaking(VADUserStoppedSpeakingFrame())
        return out

    interim = asyncio.run(scenario())
    assert [f.text for f in interim] == ["open", "open notepad"]
    assert all(isinstance(f, InterimTranscriptionFrame) for f in interim)
    session = rec.sessions[0]
    assert session.finished and session.fed == 8000 * 2 + 3 * len(chunk)   # 0.5 s pre-roll + speech
    final = [f for f in pushed if isinstance(f, TranscriptionFrame)]
    assert [f.text for f in final] == ["open notepad please"] and final[0].finalized


def test_build_stt_follows_the_engine(monkeypatch):
    from nandi.voice import asr, stt_pipecat

    monkeypatch.setattr(asr, "make_recognizer",
                        lambda cfg, **kw: _StreamingRec([]) if cfg.streaming else _OfflineRec(""))
    assert isinstance(stt_pipecat.build_stt(_config(engine="sherpa-offline", model="m")),
                      stt_pipecat.SherpaSegmentedSTT)
    assert isinstance(stt_pipecat.build_stt(_config(engine="sherpa-streaming", model="m")),
                      stt_pipecat.SherpaStreamingSTT)


# ---- the real model (when downloaded) --------------------------------------------------

@pytest.mark.skipif(not (PARAKEET.is_dir() and PIPER_VOICE.exists()),
                    reason="Parakeet or the Piper voice isn't downloaded")
def test_parakeet_hears_nandi_with_the_hotword():
    import soxr
    from piper import PiperVoice, SynthesisConfig

    from nandi.voice.asr import make_recognizer

    voice = PiperVoice.load(str(PIPER_VOICE))
    pcm = np.concatenate([np.frombuffer(c.audio_int16_bytes, dtype=np.int16)
                          # No random variation: the same speech every run.
                          for c in voice.synthesize("Hey Nandi, open notepad.", syn_config=SynthesisConfig(
                              noise_scale=0.0, noise_w_scale=0.0))])
    audio = soxr.resample(pcm.astype(np.float32) / 32768, voice.config.sample_rate, 16000)
    audio = np.concatenate([np.zeros(8000, np.float32), audio.astype(np.float32)])
    rec = make_recognizer(ASRConfig("sherpa-offline", str(PARAKEET), hotwords="Nandi"))
    heard = rec.transcribe(audio).lower()
    assert "nandi" in heard and "notepad" in heard


@pytest.mark.skipif(not (PARAKEET.is_dir() and PIPER_VOICE.exists()),
                    reason="Parakeet or the Piper voice isn't downloaded")
def test_parakeet_hears_an_app_name_passed_as_a_hotword():
    """Live, 2026-12-11: "Open Claude." came out as "Open clawed." until the app names were
    hotwords. They reach sherpa with each stream, so a changed app list applies at once."""
    import soxr
    from piper import PiperVoice, SynthesisConfig

    from nandi.voice.asr import make_recognizer

    voice = PiperVoice.load(str(PIPER_VOICE))
    pcm = np.concatenate([np.frombuffer(c.audio_int16_bytes, dtype=np.int16)
                          for c in voice.synthesize("Open Claude.", syn_config=SynthesisConfig(
                              noise_scale=0.0, noise_w_scale=0.0))])
    audio = soxr.resample(pcm.astype(np.float32) / 32768, voice.config.sample_rate, 16000)
    audio = np.concatenate([np.zeros(4000, np.float32), audio.astype(np.float32),
                            np.zeros(4000, np.float32)])
    apps: list[str] = []
    rec = make_recognizer(ASRConfig("sherpa-offline", str(PARAKEET), hotwords="Nandi",
                                    hotwords_apps=True), extra_hotwords=lambda: apps)
    assert "claude" not in rec.transcribe(audio).lower()      # "Open clawed."
    apps = ["Claude", "Notepad"]                              # the index finished building
    assert "claude" in rec.transcribe(audio).lower()
