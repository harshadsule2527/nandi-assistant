"""Tests for screen reading ("what's on my screen?") and the orchestrator's heads-up and
direct answers. Fakes stand in for the screenshot and the vision model: nothing here looks
at the real screen or calls Ollama."""

import base64
import tempfile
from pathlib import Path

import pytest

from nandi.audit import AuditLog
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.base import ModelBackend, ToolCall
from nandi.models.heavy import HeavyModel
from nandi.orchestrator import Orchestrator
from nandi.tools import ToolRegistry
from nandi.tools.base import Tool, ToolResult
from nandi.tools.permissions import Permissions
from nandi.tools.screen_read import (
    DEFAULT_QUESTION,
    ScreenReadTool,
    VisionSettings,
    parse,
    pick_monitor,
)

PNG = b"\x89PNG fake screenshot"


class FakeVision:
    """The vision model's OllamaBackend: records each chat, answers with ``answer``."""

    def __init__(self, answer="You're in VS Code, looking at a failing test.", installed=True,
                 loaded=False, error=None):
        self.answer, self.installed, self.loaded, self.error = answer, installed, loaded, error
        self.chats = []

    def has_model(self, name):
        return self.installed

    def loaded_models(self):
        return {"qwen3-vl:4b-instruct"} if self.loaded else set()

    def chat(self, messages, **opts):
        self.chats.append((messages, opts))
        if self.error:
            raise self.error
        yield from self.answer.split(" ")[:1]
        yield " " + " ".join(self.answer.split(" ")[1:])


class FakeTimer:
    started: list = []

    def __init__(self, secs, fn):
        self.secs, self.fn, self.daemon = secs, fn, False

    def start(self):
        FakeTimer.started.append(self)

    def cancel(self):
        pass


def _tool(vision=None, capture=lambda side: PNG, settings=None):
    tool = ScreenReadTool(settings or VisionSettings(), vision or FakeVision(), capture=capture)
    tool.slot = HeavyModel(tool.backend, tool.settings.model, keep_alive=tool.settings.keep_alive,
                           timer_factory=FakeTimer)
    return tool


# -- understanding requests ----------------------------------------------------------------

@pytest.mark.parametrize("said, question", [
    ("what's on my screen", DEFAULT_QUESTION),
    ("What is on the screen right now?", DEFAULT_QUESTION),
    ("what am I looking at", DEFAULT_QUESTION),
    ("Nandi, read my screen", DEFAULT_QUESTION),
    ("describe the screen", DEFAULT_QUESTION),
    ("screen pe kya hai", DEFAULT_QUESTION),
    ("look at my screen and tell me what this error means", "what this error means"),
    ("how do I fix the error on my screen", "how do I fix the error on my screen"),
    ("what does the message on my screen say", "what does the message on my screen say"),
])
def test_parse_claims_screen_requests(said, question):
    assert parse(said) == {"question": question}


@pytest.mark.parametrize("said", [
    "my screen keeps flickering, what could cause that",
    "how do I take a screenshot",
    "set the brightness of my screen to 40",
    "what is a screen reader",
    "open my documents",
])
def test_parse_leaves_other_requests(said):
    assert parse(said) is None


def test_model_call_maps_to_question():
    tool = _tool()
    assert tool.args_for("look_at_screen", {"question": "read this error"}) == {"question": "read this error"}
    assert tool.args_for("look_at_screen", {}) == {"question": DEFAULT_QUESTION}
    assert tool.args_for("something_else", {}) is None


# -- capture -------------------------------------------------------------------------------

def test_pick_monitor_follows_the_active_window():
    monitors = [{"left": -1920, "top": 0, "width": 3840, "height": 1080},          # all together
                {"left": 0, "top": 0, "width": 1920, "height": 1080, "is_primary": True},
                {"left": -1920, "top": 0, "width": 1920, "height": 1080}]
    assert pick_monitor(monitors, (-500, 400)) is monitors[2]
    assert pick_monitor(monitors, (500, 400)) is monitors[1]
    assert pick_monitor(monitors, None) is monitors[1]            # no window: the primary one
    assert pick_monitor(monitors, (9999, 9999)) is monitors[1]    # off every screen: the primary


# -- running -------------------------------------------------------------------------------

def test_sends_the_screenshot_and_question_to_the_local_vision_model():
    vision = FakeVision()
    FakeTimer.started.clear()
    tool = _tool(vision)
    rewarmed = []
    tool.rewarm_hook = lambda: rewarmed.append(True)
    result = tool.run({"question": "what's this error?"})
    assert result.ok and result.message == "You're in VS Code, looking at a failing test."
    (messages, opts), = vision.chats
    assert messages[-1]["content"] == "what's this error?"
    assert messages[-1]["images"] == [base64.b64encode(PNG).decode("ascii")]
    assert opts["model"] == "qwen3-vl:4b-instruct" and opts["keep_alive"] == "1m"
    # The resident model comes back once the vision model has been unloaded.
    assert len(FakeTimer.started) == 1 and FakeTimer.started[0].secs == 63
    FakeTimer.started[0].fn()
    assert rewarmed == [True]


def test_scales_to_max_side():
    sides = []
    _tool(capture=lambda side: sides.append(side) or PNG,
          settings=VisionSettings(max_side=1280)).run({"question": "x"})
    assert sides == [1280]


def test_model_not_pulled_says_how_to_get_it():
    result = _tool(FakeVision(installed=False)).run({"question": "x"})
    assert not result.ok and "ollama pull qwen3-vl:4b-instruct" in result.message


def test_cloud_model_refused_before_any_screenshot():
    taken = []
    tool = _tool(capture=lambda side: taken.append(side) or PNG,
                 settings=VisionSettings(model="qwen3-vl:235b-cloud"))
    result = tool.run({"question": "x"})
    assert not result.ok and "must stay on this PC" in result.message and taken == []


def test_screenshot_failure_and_model_failure_are_reported():
    def broken(side):
        raise OSError("screen is locked")
    assert "couldn't take a screenshot" in _tool(capture=broken).run({"question": "x"}).message
    result = _tool(FakeVision(error=RuntimeError("Ollama returned 500"))).run({"question": "x"})
    assert not result.ok and "couldn't read your screen" in result.message


def test_heads_up_depends_on_whether_the_model_is_loaded():
    assert _tool(FakeVision(loaded=True)).heads_up({}) == "Let me look."
    assert _tool(FakeVision(loaded=False)).heads_up({}) == "Let me have a look, one moment."


# -- orchestrator: heads-up and direct answers ----------------------------------------------

class ScriptedBackend(ModelBackend):
    name = "scripted"
    supports_tools = True

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = 0

    def available(self):
        return True

    def generate(self, messages, **opts):
        yield "plain chat reply"

    def generate_with_tools(self, messages, tools, **opts):
        self.calls += 1
        yield from self.steps.pop(0)


def _orch(tmp, tools, backend, require=()):
    perms = Permissions({"confirmation": {"require_for": list(require)}}, tmp)
    return Orchestrator(load_config(), backend, MemoryStore(tmp / "m.db"),
                        registry=ToolRegistry(tools), permissions=perms, audit=AuditLog(tmp / "a.db"))


def _close(orch):
    orch.memory.close()
    orch.audit.close()


def test_fast_path_says_heads_up_then_answer():
    with tempfile.TemporaryDirectory() as d:
        orch = _orch(Path(d), [_tool()], ScriptedBackend([]))
        try:
            chunks = list(orch.handle_stream("what's on my screen", "s"))
            assert chunks[0] == "Let me have a look, one moment. "
            assert "".join(chunks[1:]).strip() == "You're in VS Code, looking at a failing test."
        finally:
            _close(orch)


def test_model_call_ends_the_turn_on_the_screen_answer():
    with tempfile.TemporaryDirectory() as d:
        backend = ScriptedBackend([
            [ToolCall("look_at_screen", {"question": "what does this error mean"})],
            ["this second step must never be asked for"],
        ])
        orch = _orch(Path(d), [_tool()], backend)
        try:
            reply = orch.handle("what does this error mean", "s")
            assert reply == ("Let me have a look, one moment. "
                             "You're in VS Code, looking at a failing test.")
            assert backend.calls == 1   # no rewording step: the resident model isn't reloaded
        finally:
            _close(orch)


class _SlowAndRisky(Tool):
    name = "slow"
    confirm_action = "risky"

    def match(self, text):
        return {} if text == "do the slow thing" else None

    def heads_up(self, args):
        return "Working on it."

    def describe(self, args):
        return "do the slow thing"

    def run(self, args):
        return ToolResult(True, "Done.")


def test_no_heads_up_before_asking_for_a_yes():
    with tempfile.TemporaryDirectory() as d:
        orch = _orch(Path(d), [_SlowAndRisky()], ScriptedBackend([]), require=["risky"])
        try:
            assert orch.handle("do the slow thing", "s") == "Should I do the slow thing? Say yes or no."
            assert orch.handle("yes", "s") == "Done."
        finally:
            _close(orch)


# -- wiring --------------------------------------------------------------------------------

def test_registered_with_the_rewarm_hook(monkeypatch):
    from nandi import app
    from nandi.tools import build_registry

    names = build_registry(load_config()).names()
    # Its place in the model's tool list matters to qwen2.5:7b (see build_registry).
    assert names.index("screen_read") == names.index("open_website") + 1
    seen = {}
    real = app.Orchestrator

    def spy(*args, **kwargs):
        seen["orch"] = real(*args, **kwargs)
        return seen["orch"]
    monkeypatch.setattr(app, "Orchestrator", spy)
    monkeypatch.setattr(app, "start_mcp", lambda config: None)
    from nandi.models.mock_backend import MockBackend
    monkeypatch.setattr(app, "build_live_backend", lambda config: MockBackend())  # never starts Ollama
    orch = app.build_orchestrator(load_config())
    try:
        tool = next(t for t in orch.registry.tools if isinstance(t, ScreenReadTool))
        assert tool.rewarm_hook == orch.rewarm
    finally:
        orch.memory.close()
