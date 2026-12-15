"""The heavy model path: asking for it, routing a turn to it, falling back, re-warming the
resident model, its use in diagnosis, and keeping Ollama cloud models out."""

import json

import pytest

from nandi.config import Config, load_config
from nandi.health.checks import FAIL, OK, WARN, OllamaCheck
from nandi.health.diagnosis import Diagnoser
from nandi.memory import MemoryStore
from nandi.models.base import ModelBackend
from nandi.models.heavy import HeavyModel, parse_keep_alive
from nandi.models.mock_backend import MockBackend
from nandi.models.ollama_backend import is_cloud_model
from nandi.orchestrator import Orchestrator
from nandi.orchestrator.orchestrator import (
    HEAVY_FAILED,
    HEAVY_HEADS_UP_COLD,
    HEAVY_HEADS_UP_WARM,
    HEAVY_MISSING,
    split_heavy_request,
)
from nandi.tools import ToolRegistry
from nandi.tools.base import Tool, ToolResult, function_spec

HEAVY = "qwen3-coder:30b"


class _Timers:
    """Stands in for threading.Timer and records what was scheduled."""

    def __init__(self):
        self.made = []

    def __call__(self, delay, fn):
        t = type("T", (), {})()
        t.delay, t.fn, t.cancelled, t.started, t.daemon = delay, fn, False, False, False
        t.start = lambda: setattr(t, "started", True)
        t.cancel = lambda: setattr(t, "cancelled", True)
        self.made.append(t)
        return t


class _Ollama(ModelBackend):
    name = "ollama"
    model = "qwen2.5:7b-instruct"

    def __init__(self, pulled=True, loaded=(), tools=False, heavy_error=None):
        self.pulled, self.loaded, self.supports_tools = pulled, set(loaded), tools
        self.heavy_error = heavy_error  # raised when a call asks for the heavy model
        self.calls = []

    def available(self):
        return True

    def has_model(self, name):
        return self.pulled and name == HEAVY

    def loaded_models(self):
        return self.loaded

    def _maybe_fail(self, opts):
        if self.heavy_error is not None and opts.get("model") == HEAVY:
            raise self.heavy_error

    def generate(self, messages, **opts):
        self.calls.append(("chat", opts, messages))
        self._maybe_fail(opts)
        yield "Here is a careful answer."

    def generate_with_tools(self, messages, tools, **opts):
        self.calls.append(("tools", opts, messages))
        self._maybe_fail(opts)
        yield "Here is a careful answer with the tools available."


class _Note(Tool):
    name = "note"

    def match(self, text):
        return {"text": text[5:]} if text.lower().startswith("note ") else None

    def run(self, args):
        return ToolResult(True, f"Noted: {args['text']}")

    def functions(self):
        return [function_spec("note", "save a note", {"text": {"type": "string"}}, ["text"])]

    def args_for(self, function, arguments):
        return {"text": arguments.get("text", "")}


def _orch(tmp_path, backend, timers=None, tools=None):
    heavy = HeavyModel(backend, HEAVY, keep_alive="2m", num_ctx=8192, num_predict=1500,
                       timer_factory=timers or _Timers())
    return Orchestrator(load_config(), backend, MemoryStore(tmp_path / "m.db"),
                        registry=ToolRegistry(tools or []), heavy=heavy)


# -- asking for it -----------------------------------------------------------------


@pytest.mark.parametrize("said, expected", [
    ("think hard about whether I should move", "Think about whether I should move"),
    ("Take your time and explain how the watchdog works", "Explain how the watchdog works"),
    ("use the big model to write a cover letter", "Write a cover letter"),
    ("please think it through: should I learn Rust", "Should I learn Rust"),
    ("what's the best way to back up my photos, think carefully", "What's the best way to back up my photos"),
    ("plan my week. Take your time.", "Plan my week"),
    ("think hard", None),
    ("I think hard work pays off", None),
    ("what time is it", None),
])
def test_heavy_requests_are_recognized(said, expected):
    assert split_heavy_request(said) == expected


def test_keep_alive_parsing():
    assert parse_keep_alive("2m") == 120 and parse_keep_alive("1h30m") == 5400
    assert parse_keep_alive("90s") == 90 and parse_keep_alive(300) == 300 and parse_keep_alive("45") == 45
    assert parse_keep_alive("-1") is None and parse_keep_alive(-1) is None
    with pytest.raises(ValueError):
        parse_keep_alive("soon")


# -- routing a turn ----------------------------------------------------------------


def test_ordinary_turns_stay_on_the_resident_model(tmp_path):
    backend = _Ollama()
    orch = _orch(tmp_path, backend)
    assert orch.handle("tell me a joke", "s") == "Here is a careful answer."
    assert "model" not in backend.calls[0][1]
    orch.memory.close()


def test_a_heavy_turn_warns_first_runs_on_the_heavy_model_and_rewarms(tmp_path):
    backend, timers = _Ollama(), _Timers()
    orch = _orch(tmp_path, backend, timers)
    chunks = list(orch.handle_stream("think hard about my budget", "s"))
    assert chunks[0] == HEAVY_HEADS_UP_COLD
    kind, opts, messages = backend.calls[0]
    assert opts["model"] == HEAVY and opts["keep_alive"] == "2m" and opts["num_ctx"] == 8192
    assert messages[-1].content == "Think about my budget"
    history = [(m.role, m.content) for m in orch.memory.recent("s", 10)]
    assert history == [("user", "Think about my budget"), ("assistant", "Here is a careful answer.")]

    timer = timers.made[-1]
    assert timer.started and timer.delay == 123          # 2 min keep_alive + 3 s
    timer.fn()                                           # heavy unloaded: reload the 7B
    assert "model" not in backend.calls[-1][1]
    orch.memory.close()


def test_already_loaded_heavy_model_gets_the_short_heads_up_and_cancels_the_rewarm(tmp_path):
    backend, timers = _Ollama(loaded={HEAVY}), _Timers()
    orch = _orch(tmp_path, backend, timers)
    orch.handle("take your time and explain DNS", "s")
    first = timers.made[-1]
    chunks = list(orch.handle_stream("take your time and explain TLS", "s"))
    assert chunks[0] == HEAVY_HEADS_UP_WARM
    assert first.cancelled and timers.made[-1] is not first
    orch.memory.close()


def test_agent_turns_use_the_heavy_model_for_tool_calling_too(tmp_path):
    backend = _Ollama(tools=True)
    orch = _orch(tmp_path, backend, tools=[_Note()])
    orch.handle("use the big model to draft a plan for my garden", "s")
    kind, opts, _ = backend.calls[0]
    assert kind == "tools" and opts["model"] == HEAVY and opts["num_predict"] == 1500
    assert opts["temperature"] == orch.agent_temperature
    orch.memory.close()


def test_missing_heavy_model_falls_back_with_a_note(tmp_path):
    backend, timers = _Ollama(pulled=False), _Timers()
    orch = _orch(tmp_path, backend, timers)
    chunks = list(orch.handle_stream("think hard about my budget", "s"))
    assert chunks[0] == HEAVY_MISSING and "model" not in backend.calls[0][1]
    assert timers.made == []
    orch.memory.close()


@pytest.mark.parametrize("tools", [False, True])
def test_heavy_model_failing_to_start_falls_back_to_the_resident_model(tmp_path, tools):
    crash = RuntimeError('Ollama returned 500: {"error":"llama-server process has terminated: CUDA error"}')
    backend, timers = _Ollama(tools=tools, heavy_error=crash), _Timers()
    orch = _orch(tmp_path, backend, timers, tools=[_Note()] if tools else None)
    chunks = list(orch.handle_stream("think hard about my budget", "s"))
    assert chunks[0] == HEAVY_HEADS_UP_COLD and chunks[1] == HEAVY_FAILED
    assert backend.calls[0][1]["model"] == HEAVY and "model" not in backend.calls[1][1]
    assert chunks[-1].startswith("Here is a careful answer")
    roles = [m.role for m in orch.memory.recent("s", 10)]
    assert roles == ["user", "assistant"]                # no stray message from the failed try
    assert timers.made == []                             # the 7B was never pushed out
    orch.memory.close()


def test_heavy_model_without_tool_calling_does_not_switch_tools_off_for_the_7b(tmp_path):
    backend = _Ollama(tools=True, heavy_error=RuntimeError("model does not support tools"))
    orch = _orch(tmp_path, backend, tools=[_Note()])
    orch.handle("take your time and plan my day", "s")
    assert orch._tools_broken is False and backend.calls[-1][0] == "tools"
    orch.memory.close()


def test_a_fast_path_tool_ignores_the_heavy_phrase(tmp_path):
    backend = _Ollama()
    orch = _orch(tmp_path, backend, tools=[_Note()])
    assert orch.handle("note buy milk, take your time", "s") == "Noted: buy milk"
    assert backend.calls == []
    orch.memory.close()


def test_heavy_model_config():
    backend = _Ollama()
    cfg = lambda heavy: Config({"models": {"heavy": heavy}}, load_config().root)  # noqa: E731
    h = HeavyModel.from_config(cfg({"model": HEAVY, "keep_alive": "5m"}), backend)
    assert h.model == HEAVY and h.opts()["keep_alive"] == "5m"
    assert HeavyModel.from_config(cfg({"model": HEAVY, "enabled": False}), backend) is None
    assert HeavyModel.from_config(cfg({"model": "glm-5.3-flash:cloud"}), backend) is None
    assert HeavyModel.from_config(cfg({"model": HEAVY}), MockBackend()) is None
    legacy = Config({"models": {"ollama": {"heavy_model": "qwen2.5-coder:14b"}}}, load_config().root)
    assert HeavyModel.from_config(legacy, backend).model == "qwen2.5-coder:14b"


# -- cloud models stay out -----------------------------------------------------------


def test_cloud_model_names():
    assert is_cloud_model("glm-5.3-flash:cloud") and is_cloud_model("gpt-oss:120b-cloud")
    assert not is_cloud_model(HEAVY) and not is_cloud_model("cloudy") and not is_cloud_model("")


def test_ollama_health_check_warns_about_the_heavy_and_cloud_models():
    tags = lambda *names: (lambda url, timeout: {"models": [{"name": n} for n in names]})  # noqa: E731
    ok = OllamaCheck("http://x:1", "qwen2.5:7b-instruct", fetch=tags("qwen2.5:7b-instruct", HEAVY),
                     heavy_model=HEAVY).run()
    assert ok[0] == OK and HEAVY in ok[1]
    status, detail = OllamaCheck("http://x:1", "qwen2.5:7b-instruct", fetch=tags("qwen2.5:7b-instruct"),
                                 heavy_model=HEAVY).run()
    assert status == WARN and f"ollama pull {HEAVY}" in detail
    status, detail = OllamaCheck("http://x:1", "glm-5.3-flash:cloud", fetch=tags("glm-5.3-flash:cloud")).run()
    assert status == WARN and "Ollama's servers" in detail
    assert OllamaCheck("http://x:1", "llama3", fetch=tags("llama3:latest")).run()[0] == OK
    assert OllamaCheck("http://x:1", "mistral", fetch=tags("llama3:latest")).run()[0] == FAIL


# -- diagnosis -----------------------------------------------------------------------


_TB = 'Traceback (most recent call last):\n  File "x.py", line 1, in f\nKeyError: \'stale\''
_ANSWER = json.dumps({"summary": "s", "cause": "c", "confidence": "low", "fix_steps": [],
                      "code_change": ""})


class _DiagModel(_Ollama):
    def complete(self, messages, **opts):
        self.calls.append(("complete", opts, messages))
        return _ANSWER


def _log_error(tmp_path):
    from datetime import datetime, timezone
    rec = {"ts": datetime.now(timezone.utc).isoformat(), "level": "ERROR", "logger": "x",
           "msg": "boom", "exc": _TB}
    (tmp_path / "nandi.log").write_text(json.dumps(rec) + "\n", encoding="utf-8")


def test_diagnosis_uses_the_heavy_model_and_rewarms(tmp_path):
    _log_error(tmp_path)
    backend, timers = _DiagModel(), _Timers()
    cfg = Config({"diagnosis": {"model": "heavy"},
                  "models": {"heavy": {"model": HEAVY, "keep_alive": "2m"}},
                  "logging": {"dir": str(tmp_path)}}, tmp_path)
    diag = Diagnoser.from_config(cfg)
    assert diag.model == HEAVY and diag.keep_alive == "2m"
    diag.backend_factory = lambda: backend
    diag._heavy = HeavyModel(backend, HEAVY, keep_alive="2m", timer_factory=timers)
    assert diag.diagnose("t").source == "llm"
    opts = backend.calls[0][1]
    assert opts["model"] == HEAVY and opts["keep_alive"] == "2m"
    assert timers.made and timers.made[-1].delay == 123


def test_diagnosis_falls_back_to_the_resident_model_and_refuses_cloud_models(tmp_path):
    _log_error(tmp_path)
    backend = _DiagModel(pulled=False)
    diag = Diagnoser(log_dir=tmp_path, code_root=tmp_path, backend_factory=lambda: backend,
                     model=HEAVY, keep_alive="2m")
    assert diag.diagnose("t").source == "llm" and "model" not in backend.calls[0][1]

    cloud = _DiagModel()
    cloud.model = "glm-5.3-flash:cloud"
    diag = Diagnoser(log_dir=tmp_path, code_root=tmp_path, backend_factory=lambda: cloud)
    assert diag.diagnose("t").source == "none" and cloud.calls == []

    off = Config({"diagnosis": {"model": "heavy"}, "models": {"heavy": {"enabled": False}}}, tmp_path)
    assert Diagnoser.from_config(off).model == ""


def test_resident_model_context_is_sent_with_every_request():
    from nandi.models.ollama_backend import OllamaBackend
    b = OllamaBackend(host="http://127.0.0.1:1", model="qwen2.5:7b-instruct", num_ctx=8192)
    assert b._payload([], {})["options"]["num_ctx"] == 8192
    assert b._payload([], {"num_ctx": 16384})["options"]["num_ctx"] == 16384   # the heavy model's own
    assert "num_ctx" not in OllamaBackend(host="http://127.0.0.1:1", model="m")._payload([], {})["options"]


def test_whole_model_on_the_gpu_only_for_the_resident_model():
    from nandi.models.ollama_backend import OllamaBackend
    b = OllamaBackend(host="http://127.0.0.1:1", model="qwen2.5:7b-instruct", num_gpu=99)
    assert b._payload([], {})["options"]["num_gpu"] == 99
    # The heavy model (30B) can't fit a small GPU: Ollama decides for it.
    assert "num_gpu" not in b._payload([], {"model": "qwen3-coder:30b"})["options"]


def test_out_of_gpu_memory_falls_back_to_ollamas_split_for_the_session():
    from nandi.models.base import Message
    from nandi.models.ollama_backend import OllamaBackend
    b = OllamaBackend(host="http://127.0.0.1:1", model="qwen2.5:7b-instruct", num_gpu=99)
    sent = []

    def fake(payload):
        sent.append(dict(payload["options"]))
        if "num_gpu" in payload["options"]:
            raise RuntimeError("Ollama returned 500: llama runner process has terminated: "
                               "cudaMalloc failed: out of memory")
        yield "hello"

    b._stream_once = fake
    assert "".join(b.generate([Message("user", "hi")])) == "hello"
    assert [("num_gpu" in o) for o in sent] == [True, False]
    assert b.num_gpu == 0
    assert "".join(b.generate([Message("user", "hi")])) == "hello"
    assert "num_gpu" not in sent[-1]            # not forced again this session


def test_non_sticky_fallback_tries_the_gpu_again_next_time():
    from nandi.models.ollama_backend import OllamaBackend
    b = OllamaBackend(host="http://127.0.0.1:1", model="qwen3-vl:4b-instruct", num_gpu=99,
                      sticky_gpu_fallback=False)
    sent = []

    def fake(payload):
        sent.append(dict(payload["options"]))
        if "num_gpu" in payload["options"] and len(sent) == 1:
            raise RuntimeError("Ollama returned 500: cudaMalloc failed: out of memory")
        yield "seen"

    b._stream_once = fake
    assert "".join(b.chat([{"role": "user", "content": "x"}])) == "seen"
    assert "".join(b.chat([{"role": "user", "content": "x"}])) == "seen"
    assert [("num_gpu" in o) for o in sent] == [True, False, True]   # split once, then GPU again
    assert b.num_gpu == 99


def test_other_errors_are_not_retried():
    import pytest
    from nandi.models.base import Message
    from nandi.models.ollama_backend import OllamaBackend
    b = OllamaBackend(host="http://127.0.0.1:1", model="qwen2.5:7b-instruct", num_gpu=99)
    calls = []

    def fake(payload):
        calls.append(1)
        raise RuntimeError("Ollama returned 400: model does not support tools")
        yield  # pragma: no cover

    b._stream_once = fake
    with pytest.raises(RuntimeError, match="400"):
        list(b.generate([Message("user", "hi")]))
    assert calls == [1] and b.num_gpu == 99
