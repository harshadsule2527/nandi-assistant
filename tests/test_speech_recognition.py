"""Speech recognisers ([voice.stt]): choosing one, model folders and their first-run
download, hotwords, and the Pipecat services (offline and streaming)."""

import asyncio
import io
import tarfile
import types
from pathlib import Path

import numpy as np
import pytest

from leo.config import Config, load_config
from leo.voice.asr import ASRConfig, ensure_model, hotword_lines, model_files, to_float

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
    (path / "tokens.txt").write_text("<blk> 0\n▁L 1\ne 2\no 3\n▁No 4\nte 5\np 6\nad 7\n",
                                     encoding="utf-8")
    return path


# ---- choosing a recogniser ----------------------------------------------------------

def test_config_reads_the_engine_and_resolves_sherpa_models():
    cfg = ASRConfig.from_config(_config(engine="sherpa-offline", model="models/asr/x",
                                        hotwords="Leo", hotwords_score=1.5))
    assert cfg.engine == "sherpa-offline" and not cfg.streaming
    assert Path(cfg.model).is_absolute() and Path(cfg.model).name == "x"
    assert cfg.hotwords == "Leo" and cfg.hotwords_score == 1.5
    whisper = ASRConfig.from_config(_config(engine="whisper", model="base.en"))
    assert whisper.model == "base.en"                # a size, not a path
    assert ASRConfig.from_config(_config(engine="sherpa-streaming", model="m")).streaming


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
    assert hotword_lines("Leo, Notepad", tokens) == ["▁L e o", "▁No te p ad"]
    assert hotword_lines("Zebra", tokens) == []      # can't be spelled: left out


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
    from leo.voice.stt_pipecat import OwnerCheck, SherpaSegmentedSTT

    stt = SherpaSegmentedSTT(recognizer=_OfflineRec("Hey Leo, open Notepad."),
                             owner=OwnerCheck(_Verifier(0.9), 0.68))
    stt._user_id = ""
    frames = _collect(lambda: stt.run_stt(b"\x00\x00" * 16000))
    assert [f.text for f in frames] == ["Hey Leo, open Notepad."] and frames[0].user_id == "owner"
    assert not stt.wants_wav_segments
    stt._rec = _OfflineRec("Thanks for watching!")
    assert _collect(lambda: stt.run_stt(b"\x00\x00" * 16000)) == []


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

    from leo.voice.stt_pipecat import SherpaStreamingSTT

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
    from leo.voice import asr, stt_pipecat

    monkeypatch.setattr(asr, "make_recognizer",
                        lambda cfg: _StreamingRec([]) if cfg.streaming else _OfflineRec(""))
    assert isinstance(stt_pipecat.build_stt(_config(engine="sherpa-offline", model="m")),
                      stt_pipecat.SherpaSegmentedSTT)
    assert isinstance(stt_pipecat.build_stt(_config(engine="sherpa-streaming", model="m")),
                      stt_pipecat.SherpaStreamingSTT)


# ---- the real model (when downloaded) --------------------------------------------------

@pytest.mark.skipif(not (PARAKEET.is_dir() and PIPER_VOICE.exists()),
                    reason="Parakeet or the Piper voice isn't downloaded")
def test_parakeet_hears_leo_with_the_hotword():
    import soxr
    from piper import PiperVoice, SynthesisConfig

    from leo.voice.asr import make_recognizer

    voice = PiperVoice.load(str(PIPER_VOICE))
    pcm = np.concatenate([np.frombuffer(c.audio_int16_bytes, dtype=np.int16)
                          # No random variation: the same speech every run.
                          for c in voice.synthesize("Hey Leo, open notepad.", syn_config=SynthesisConfig(
                              noise_scale=0.0, noise_w_scale=0.0))])
    audio = soxr.resample(pcm.astype(np.float32) / 32768, voice.config.sample_rate, 16000)
    audio = np.concatenate([np.zeros(8000, np.float32), audio.astype(np.float32)])
    rec = make_recognizer(ASRConfig("sherpa-offline", str(PARAKEET), hotwords="Leo"))
    heard = rec.transcribe(audio).lower()
    assert "leo" in heard and "notepad" in heard
