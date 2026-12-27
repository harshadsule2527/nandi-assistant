"""Tests for the system controls (volume, media, brightness, lock) and their fast path.

A fake backend stands in for Windows, so nothing here touches the real volume or screen.
"""

import sys
import tempfile
from pathlib import Path

import pytest

from nandi.audit import AuditLog
from nandi.config import load_config
from nandi.evals.tool_calls import load_cases, sandbox_orchestrator
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator import Orchestrator
from nandi.tools import ToolRegistry
from nandi.tools.permissions import Permissions
from nandi.tools.system_control import (
    BrightnessUnsupported,
    MediaState,
    SystemControlTool,
    parse,
)


class FakeSystem:
    def __init__(self, volume=50, muted=False, media=None, brightness=60, brightness_ok=True):
        self.volume, self.muted, self.media = volume, muted, media
        self.brightness, self.brightness_ok = brightness, brightness_ok
        self.calls: list[tuple] = []

    def get_volume(self):
        return self.volume, self.muted

    def set_volume(self, percent):
        self.calls.append(("set_volume", percent))
        self.volume = percent

    def set_mute(self, muted):
        self.calls.append(("set_mute", muted))
        self.muted = muted

    def media_state(self):
        return self.media

    def media_command(self, action):
        self.calls.append(("media_command", action))
        return True

    def media_key(self, action):
        self.calls.append(("media_key", action))

    def get_brightness(self):
        if not self.brightness_ok:
            raise BrightnessUnsupported("no DDC/CI")
        return self.brightness

    def set_brightness(self, percent):
        if not self.brightness_ok:
            raise BrightnessUnsupported("no DDC/CI")
        self.calls.append(("set_brightness", percent))
        self.brightness = percent

    def lock(self):
        self.calls.append(("lock",))


def _run(tool, text):
    args = tool.match(text)
    assert args is not None, text
    return tool.run(args)


# -- understanding requests ------------------------------------------------------------------

@pytest.mark.parametrize("said, kind, action, level", [
    ("volume 40", "volume", "set", 40),
    ("Set the volume to forty percent.", "volume", "set", 40),
    ("turn the volume up to seventy percent", "volume", "set", 70),
    ("set the volume to a hundred percent", "volume", "set", 100),
    ("volume to max", "volume", "set", 100),
    ("volume up", "volume", "up", None),
    ("turn the volume down a bit", "volume", "down", None),
    ("turn the volume down by 20", "volume", "down", 20),
    ("turn the volume up by fifteen percent", "volume", "up", 15),
    ("louder", "volume", "up", None),
    ("make it quieter", "volume", "down", None),
    ("Thoda volume kam karo.", "volume", "down", None),
    ("volume badhao", "volume", "up", None),
    ("mute", "volume", "mute", None),
    ("unmute the sound", "volume", "unmute", None),
    ("what's the volume", "volume", "get", None),
    ("Nandi, volume down", "volume", "down", None),
    ("pause", "media", "pause", None),
    ("stop the music", "media", "pause", None),
    ("play", "media", "play", None),
    ("resume the music", "media", "play", None),
    ("next song", "media", "next", None),
    ("skip", "media", "next", None),
    ("skip to the next track", "media", "next", None),
    ("previous track", "media", "previous", None),
    ("what's playing", "media", "now_playing", None),
    ("what song is this", "media", "now_playing", None),
    ("brightness 70", "brightness", "set", 70),
    ("Set the brightness to forty percent.", "brightness", "set", 40),
    ("brightness up", "brightness", "up", None),
    ("dim the screen", "brightness", "down", None),
    ("what's the brightness", "brightness", "get", None),
    ("lock my PC", "lock", "lock", None),
    ("Lock the computer.", "lock", "lock", None),
])
def test_parse_claims_whole_sentence_commands(said, kind, action, level):
    assert parse(said) == {"kind": kind, "action": action, "level": level}


@pytest.mark.parametrize("said", [
    "play despacito on youtube",          # a specific song: the model's job
    "set volume to 40 and open chrome",   # compound
    "stop", "wait", "next", "continue",   # barge-in words / too vague on their own
    "what's the volume of a sphere",
    "set it to a hundred percent",        # "it" is unknown
    "open chrome",
    "lock the door",
])
def test_parse_leaves_everything_else(said):
    assert parse(said) is None


def test_polite_requests_take_the_fast_path():
    registry = ToolRegistry([SystemControlTool(FakeSystem())])
    tool, args = registry.dispatch("Can you please set the volume to 30 for me?")
    assert tool.name == "system_control"
    assert args == {"kind": "volume", "action": "set", "level": 30}


# -- model-driven calls ------------------------------------------------------------------------

def test_model_calls_map_to_the_same_args():
    registry = ToolRegistry([SystemControlTool(FakeSystem())])
    assert registry.resolve_call("set_volume", {"action": "set", "level": "30"})[1] == \
        {"kind": "volume", "action": "set", "level": 30}
    assert registry.resolve_call("control_media", {"action": "pause"})[1] == \
        {"kind": "media", "action": "pause", "level": None}
    assert registry.resolve_call("lock_pc", {})[1] == {"kind": "lock", "action": "lock", "level": None}
    # "down to 30" is a target; "down by 20" an amount
    assert registry.resolve_call("set_volume", {"action": "down", "level": 30})[1] == \
        {"kind": "volume", "action": "set", "level": 30}
    assert registry.resolve_call("set_brightness", {"action": "down", "by": "20"})[1] == \
        {"kind": "brightness", "action": "down", "level": 20}
    assert registry.resolve_call("set_volume", {"action": "set"}) is None       # no level
    assert registry.resolve_call("set_volume", {"action": "explode"}) is None
    assert registry.resolve_call("set_brightness", {"action": "up", "level": "lots"}) is None


def test_out_of_range_levels_are_refused_before_running():
    fake = FakeSystem()
    tool = SystemControlTool(fake)
    result = tool.run({"kind": "volume", "action": "set", "level": 150})
    assert not result.ok and "between 0 and 100" in result.message
    assert fake.calls == []


# -- volume -------------------------------------------------------------------------------------

def test_set_volume():
    fake = FakeSystem(volume=20)
    result = _run(SystemControlTool(fake), "volume 45")
    assert result.ok and result.message == "Volume at 45%."
    assert fake.calls == [("set_volume", 45)]


def test_volume_steps_and_clamps():
    fake = FakeSystem(volume=95)
    tool = SystemControlTool(fake, step=10)
    assert _run(tool, "volume up").message == "Volume at 100%."
    assert _run(tool, "volume up").message == "The volume is already at maximum."
    assert _run(tool, "turn the volume down by 30").message == "Volume at 70%."


def test_asking_for_sound_unmutes():
    fake = FakeSystem(volume=30, muted=True)
    assert _run(SystemControlTool(fake), "volume up").message == "Volume at 40%."
    assert fake.muted is False


def test_turning_down_while_muted_stays_muted():
    fake = FakeSystem(volume=30, muted=True)
    _run(SystemControlTool(fake), "volume down")
    assert fake.muted is True and fake.volume == 20


def test_mute_unmute_and_read():
    fake = FakeSystem(volume=35)
    tool = SystemControlTool(fake)
    assert _run(tool, "mute").message == "Muted."
    assert _run(tool, "mute").message == "It's already muted."
    assert _run(tool, "what's the volume").message == "The volume is at 35%, and muted."
    assert _run(tool, "unmute").message == "Unmuted. The volume is at 35%."


# -- media ----------------------------------------------------------------------------------------

def test_pause_uses_the_media_session():
    fake = FakeSystem(media=MediaState("playing", "Song", "Band"))
    assert _run(SystemControlTool(fake), "pause the music").message == "Paused."
    assert fake.calls == [("media_command", "pause")]


def test_pause_never_toggles_playback_on():
    paused = FakeSystem(media=MediaState("paused"))
    assert _run(SystemControlTool(paused), "pause").message == "It's already paused."
    nothing = FakeSystem(media=None)
    assert _run(SystemControlTool(nothing), "pause").message == "Nothing is playing right now."
    assert paused.calls == nothing.calls == []


def test_play_next_previous_fall_back_to_media_keys_without_a_session():
    fake = FakeSystem(media=None)
    tool = SystemControlTool(fake)
    assert _run(tool, "play").message == "I pressed play."
    _run(tool, "next song")
    _run(tool, "previous track")
    assert fake.calls == [("media_key", "play_pause"), ("media_key", "next"), ("media_key", "previous")]


def test_play_when_already_playing():
    fake = FakeSystem(media=MediaState("playing"))
    assert _run(SystemControlTool(fake), "play").message == "It's already playing."
    assert fake.calls == []


def test_now_playing():
    tool = SystemControlTool(FakeSystem(media=MediaState("playing", "Kesariya", "Arijit Singh")))
    assert _run(tool, "what's playing").message == "This is Kesariya by Arijit Singh."
    tool = SystemControlTool(FakeSystem(media=MediaState("paused", "Intro")))
    assert _run(tool, "what song is this").message == "This is Intro. It's paused."
    tool = SystemControlTool(FakeSystem(media=MediaState("stopped")))
    assert _run(tool, "what's playing").message == "Nothing is playing right now."


# -- brightness and lock ----------------------------------------------------------------------

def test_brightness():
    fake = FakeSystem(brightness=60)
    tool = SystemControlTool(fake)
    assert _run(tool, "brightness 30").message == "Brightness at 30%."
    assert _run(tool, "dim the screen").message == "Brightness at 20%."
    assert _run(tool, "what's the brightness").message == "The brightness is at 20%."


def test_brightness_unsupported_screen():
    result = _run(SystemControlTool(FakeSystem(brightness_ok=False)), "brightness up")
    assert not result.ok and "doesn't let me change its brightness" in result.message


def test_missing_library_says_how_to_install():
    class NoLibs(FakeSystem):
        def get_volume(self):
            raise ImportError("No module named 'pycaw'")
    result = _run(SystemControlTool(NoLibs()), "volume up")
    assert not result.ok and ".[system]" in result.message


def test_lock_runs_without_asking_by_default_and_asks_when_configured():
    for require, asks in (([], False), (["lock_pc"], True)):
        fake = FakeSystem()
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            perms = Permissions({"confirmation": {"require_for": require}}, tmp)
            orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp / "m.db"),
                                registry=ToolRegistry([SystemControlTool(fake)]),
                                permissions=perms, audit=AuditLog(tmp / "a.db"))
            try:
                reply = orch.handle("lock my pc", "s1")
                if asks:
                    assert reply.startswith("Should I lock the PC?") and fake.calls == []
                    assert orch.handle("yes", "s1") == "Locking the PC."
                else:
                    assert reply == "Locking the PC."
                assert fake.calls == [("lock",)]
            finally:
                orch.memory.close()
                orch.audit.close()


# -- wiring ----------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="registered on Windows only")
def test_registered_before_memory_and_still_reached_by_its_phrases(tmp_path):
    from nandi.memory.embeddings import HashingEmbedder
    from nandi.memory import LongTermMemory
    from nandi.tools import build_registry
    ltm = LongTermMemory(tmp_path / "ltm.db", HashingEmbedder())
    try:
        config = load_config()
        config.data["privacy"]["local_only"] = False
        registry = build_registry(config, ltm=ltm)
        names = registry.names()
        # Its place in the model's tool list matters to qwen2.5:7b (see build_registry).
        assert names.index("system_control") == names.index("forget") - 1
        assert names.index("system_control") > names.index("coding_agent")
        for said in ("volume 40", "mute", "pause", "play", "skip", "next song", "what's playing",
                     "brightness up", "dim the screen", "lock my PC", "Can you turn the volume down a bit?"):
            tool, _ = registry.dispatch(said)
            assert tool.name == "system_control", said
    finally:
        ltm.close()


def test_eval_cases_preview_without_touching_the_system():
    cases = [c for c in load_cases(Path("evals/tool_calls.jsonl")) if c["category"] == "system"]
    assert cases
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        orch = sandbox_orchestrator(load_config(), MockBackend(), Path(tmp))
        try:
            for case in cases:
                if parse(case["say"]) is None:
                    continue  # needs the model; the mock backend can't be scored on it
                decision = orch.preview(case["say"])
                assert decision.route == "fast" and decision.tool == "system_control", case["id"]
        finally:
            orch.memory.close()
            for tool in orch.registry.tools:  # the sandbox's reminder and memory databases
                for attr in ("store", "ltm"):
                    handle = getattr(tool, attr, None)
                    if handle is not None:
                        handle.close()
