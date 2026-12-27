"""Nandi's voice ([voice.tts]): choosing Pocket TTS, Kokoro or Piper for the Pipecat engine."""

import pytest

from nandi.config import Config, load_config
from nandi.voice.tts_pipecat import TTSConfig, build_tts


def _config(**tts):
    cfg = load_config()
    data = dict(cfg.data)
    data["voice"] = {**data.get("voice", {}), "tts": {"engine": "pocket", "voice": "",
                                                      "voice_path": "", **tts}}
    return Config(data, root=cfg.root)


def test_each_engine_has_a_default_voice():
    assert TTSConfig.from_config(_config()).voice == "alba"
    assert TTSConfig.from_config(_config(engine="kokoro")).voice == "af_heart"
    assert TTSConfig.from_config(_config(engine="piper")).voice == "en_US-lessac-medium"
    assert TTSConfig.from_config(_config(engine="Kokoro", voice="bf_emma", speed=1.1)) == \
        TTSConfig("kokoro", "bf_emma", 1.1, "")


def test_unknown_engine_is_refused():
    with pytest.raises(ValueError, match="engine"):
        TTSConfig.from_config(_config(engine="espeak"))


pipecat = pytest.importorskip("pipecat")


def _capture(monkeypatch, module_path, cls_name):
    """Replace a Pipecat TTS service with a recorder of how it was built."""
    import importlib

    module = importlib.import_module(module_path)
    real = getattr(module, cls_name)

    class Fake:
        Settings = real.Settings

        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(module, cls_name, Fake)
    return Fake


def test_kokoro_uses_the_models_folder_and_the_voices_accent(monkeypatch):
    pytest.importorskip("kokoro_onnx")
    from pipecat.transcriptions.language import Language

    _capture(monkeypatch, "pipecat.services.kokoro.tts", "KokoroTTSService")
    tts = build_tts(_config(engine="kokoro", voice="bf_emma", speed=1.2))
    assert tts.kwargs["model_path"].replace("\\", "/").endswith("models/kokoro/kokoro-v1.0.onnx")
    s = tts.kwargs["settings"]
    assert (s.voice, s.speed, s.language) == ("bf_emma", 1.2, Language.EN_GB)
    assert type(tts.kwargs["text_filters"][0]).__name__ == "MarkdownTextFilter"


def test_pocket_and_piper_get_their_voice(monkeypatch, tmp_path):
    pytest.importorskip("pocket_tts")
    _capture(monkeypatch, "pipecat.services.pocket_tts.tts", "PocketTTSService")
    _capture(monkeypatch, "pipecat.services.piper.tts", "PiperTTSService")
    assert build_tts(_config(voice="marius")).kwargs["settings"].voice == "marius"
    piper = build_tts(_config(engine="piper", voice_path=str(tmp_path / "en_GB-alan-low.onnx")))
    assert piper.kwargs["settings"].voice == "en_GB-alan-low"
    assert piper.kwargs["download_dir"] == tmp_path


def test_voice_models_load_from_disk_without_going_online(monkeypatch):
    from huggingface_hub import constants
    from huggingface_hub.errors import LocalEntryNotFoundError

    from nandi.voice.tts_pipecat import offline_first
    monkeypatch.setattr("nandi.privacy.active", lambda: False)

    seen = []

    def cached():
        seen.append(constants.HF_HUB_OFFLINE)
        return "model"

    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", False)
    before = constants.HF_HUB_OFFLINE
    assert offline_first(cached) == "model" and seen == [True]     # no network for a cached model
    assert constants.HF_HUB_OFFLINE == before

    tries = []

    def first_run():
        tries.append(constants.HF_HUB_OFFLINE)
        if constants.HF_HUB_OFFLINE:
            raise LocalEntryNotFoundError("not downloaded yet")
        return "downloaded"

    assert offline_first(first_run) == "downloaded" and tries == [True, before]
    assert constants.HF_HUB_OFFLINE == before
    monkeypatch.setattr("nandi.privacy.active", lambda: True)
    tries.clear()
    with pytest.raises(LocalEntryNotFoundError):
        offline_first(first_run)
    assert tries == [True] and constants.HF_HUB_OFFLINE == before
    monkeypatch.setattr("nandi.privacy.active", lambda: False)
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", True)
    with pytest.raises(LocalEntryNotFoundError):
        offline_first(first_run)
    assert constants.HF_HUB_OFFLINE is True
