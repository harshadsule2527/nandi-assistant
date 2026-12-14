"""Nandi uses Ollama whenever it answers: it starts a local Ollama that isn't running, and when
it had to start on the offline fallback it switches back as soon as Ollama is up."""

from __future__ import annotations

import threading
import urllib.error

import pytest

from nandi.config import load_config
from nandi.models.base import Message, ModelBackend, ToolCall
from nandi.models.factory import build_live_backend, start_local_ollama
from nandi.models.failover import FailoverBackend, unreachable
from nandi.models.mock_backend import MockBackend


def gone() -> RuntimeError:
    """What OllamaBackend raises when nothing listens on its port."""
    try:
        raise urllib.error.URLError(ConnectionRefusedError(10061, "actively refused"))
    except urllib.error.URLError as exc:
        try:
            raise RuntimeError("Could not reach Ollama at http://127.0.0.1:11434") from exc
        except RuntimeError as wrapped:
            return wrapped


class FakeOllama(ModelBackend):
    name = "ollama"
    supports_tools = True
    model = "qwen2.5:7b-instruct"
    host = "http://localhost:11434"

    def __init__(self, up=True, fail_after=None, error=None):
        self.up = up
        self.fail_after = fail_after     # die after this many chunks
        self.error = error               # raise this instead (a model error, not a dead server)
        self.calls = 0

    def available(self):
        return self.up

    def has_model(self, name):
        return self.up and name == self.model

    def _reply(self, chunks):
        self.calls += 1
        if self.error is not None:
            raise self.error
        if not self.up:
            raise gone()
        for i, c in enumerate(chunks):
            if self.fail_after is not None and i == self.fail_after:
                raise gone()
            yield c

    def generate(self, messages, **opts):
        return self._reply(["real ", "answer"])

    def generate_with_tools(self, messages, tools, **opts):
        return self._reply(["real ", ToolCall("open_app", {"name": "x"})])


def test_starts_on_the_fallback_and_switches_back_when_ollama_answers():
    ollama = FakeOllama(up=False)
    changes = []
    b = FailoverBackend(ollama, MockBackend(), on_change=changes.append)
    assert not b.up and b.name == "mock" and b.supports_tools is False and b.model is None
    assert "mock" in "".join(b.generate([Message("user", "hi")]))
    ollama.up = True
    assert b.check() is True
    assert changes == [True]
    assert b.name == "ollama" and b.supports_tools and b.model == "qwen2.5:7b-instruct"
    assert "".join(b.generate([Message("user", "hi")])) == "real answer"
    b.check()
    assert changes == [True]          # no change, no second call


def test_ollama_dying_mid_session_falls_back_for_that_request():
    ollama = FakeOllama(up=True)
    changes = []
    b = FailoverBackend(ollama, MockBackend(), on_change=changes.append)
    ollama.up = False
    reply = "".join(b.generate([Message("user", "hello there")]))
    assert "mock" in reply and "hello there" in reply      # answered, not an error
    assert not b.up and changes == [False]


def test_a_tool_turn_when_ollama_dies_is_answered_as_plain_chat():
    ollama = FakeOllama(up=True)
    b = FailoverBackend(ollama, MockBackend())
    ollama.up = False
    out = list(b.generate_with_tools(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "open spotify"},
         {"role": "assistant", "content": "", "tool_calls": []}, {"role": "tool", "content": "x"}],
        [{"type": "function"}]))
    assert out and all(isinstance(x, str) for x in out) and "open spotify" in "".join(out)


def test_errors_after_speaking_or_from_the_model_itself_are_not_hidden():
    b = FailoverBackend(FakeOllama(up=True, fail_after=1), MockBackend())
    with pytest.raises(RuntimeError):
        list(b.generate([Message("user", "hi")]))           # half an answer can't be switched
    bad = RuntimeError("Ollama returned 400: model does not support tools")
    b = FailoverBackend(FakeOllama(up=True, error=bad), MockBackend())
    with pytest.raises(RuntimeError, match="400"):
        list(b.generate_with_tools([], []))
    assert b.up                                            # a bad request isn't a dead server


def test_unreachable_tells_a_dead_server_from_a_bad_request():
    assert unreachable(gone())
    assert unreachable(ConnectionRefusedError())
    http = urllib.error.HTTPError("http://x", 500, "boom", {}, None)
    assert not unreachable(RuntimeError("Ollama returned 500"))
    try:
        raise RuntimeError("Ollama returned 500") from http
    except RuntimeError as exc:
        assert not unreachable(exc)


def test_everything_else_is_asked_of_ollama():
    b = FailoverBackend(FakeOllama(up=False), MockBackend())
    assert b.host == "http://localhost:11434"
    assert hasattr(b, "has_model")        # so the heavy model is set up even if Ollama starts late
    assert b.has_model("qwen2.5:7b-instruct") is False


def test_background_check_switches_within_its_interval():
    ollama = FakeOllama(up=False)
    switched = threading.Event()
    b = FailoverBackend(ollama, MockBackend(), probe_secs=1.0,
                        on_change=lambda up: up and switched.set()).start()
    try:
        ollama.up = True
        assert switched.wait(5), "didn't switch to Ollama"
        assert b.name == "ollama"
    finally:
        b.stop()


# -- starting Ollama at launch ---------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, secs):
        self.t += secs


def overlay(tmp_path, text):
    p = tmp_path / "extra.toml"
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture
def config(monkeypatch, tmp_path):
    monkeypatch.setenv("NANDI_CONFIG_EXTRA", str(overlay(tmp_path, "")))
    return load_config()


def test_ollama_already_up_is_not_started(config):
    started = []
    assert start_local_ollama(config, FakeOllama(up=True), starter=lambda: started.append(1))
    assert started == []


def test_a_local_ollama_that_is_down_is_started_and_waited_for(config):
    ollama, clock = FakeOllama(up=False), Clock()

    def start():
        clock.on = True

    def sleep(secs):
        clock.sleep(secs)
        if clock.t >= 28:          # ~30 s to find the GPU after boot
            ollama.up = True

    assert start_local_ollama(config, ollama, wait_secs=60, starter=start, clock=clock, sleep=sleep)
    assert clock.t == 28


def test_gives_up_waiting_and_reports_down(config):
    clock = Clock()
    assert not start_local_ollama(config, FakeOllama(up=False), wait_secs=10, starter=lambda: None,
                                  clock=clock, sleep=clock.sleep)
    assert clock.t >= 10


def test_not_installed_or_remote_or_turned_off(config, monkeypatch, tmp_path):
    def missing():
        raise RuntimeError("ollama is not installed or not on PATH")
    assert not start_local_ollama(config, FakeOllama(up=False), starter=missing)
    remote = FakeOllama(up=False)
    remote.host = "http://192.168.1.20:11434"
    started = []
    assert not start_local_ollama(config, remote, starter=lambda: started.append(1))
    monkeypatch.setenv("NANDI_CONFIG_EXTRA", str(overlay(tmp_path, "[models.ollama]\nstart_if_down = false\n")))
    assert not start_local_ollama(load_config(), FakeOllama(up=False), starter=lambda: started.append(1))
    assert started == []


def test_live_backend_wraps_ollama_and_plain_mock_stays_plain(monkeypatch, tmp_path):
    monkeypatch.setenv("NANDI_CONFIG_EXTRA", str(overlay(tmp_path, '[models]\ndefault = "mock"\n')))
    assert isinstance(build_live_backend(load_config()), MockBackend)
    monkeypatch.setenv("NANDI_CONFIG_EXTRA", str(overlay(
        tmp_path, '[models.ollama]\nhost = "http://127.0.0.1:9"\nstart_if_down = false\nretry_secs = 60\n')))
    b = build_live_backend(load_config())
    try:
        assert isinstance(b, FailoverBackend) and not b.up and b.name == "mock"
    finally:
        b.stop()


def test_a_conversation_moves_to_ollama_when_it_comes_back(tmp_path):
    """End to end through the orchestrator: mock while down, real answers (and tools) after."""
    from nandi.memory import MemoryStore
    from nandi.orchestrator import Orchestrator
    from nandi.tools import ToolRegistry

    ollama = FakeOllama(up=False)
    b = FailoverBackend(ollama, MockBackend())
    orch = Orchestrator(load_config(), b, MemoryStore(tmp_path / "m.db"), registry=ToolRegistry([]))
    warmed = []
    b.on_change = lambda up: up and warmed.append(orch.rewarm())
    try:
        assert "mock" in "".join(orch.handle_stream("capital of France?", "s"))
        ollama.up = True
        b.check()
        assert warmed                                      # the model is loaded right away
        assert "".join(orch.handle_stream("capital of France?", "s")) == "real answer"
        assert not orch._tools_broken
    finally:
        orch.memory.close()
