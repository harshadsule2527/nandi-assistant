"""Tracing, the telemetry store, and log <-> trace correlation."""

import json
import logging

import pytest

pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402

from nandi.config import load_config  # noqa: E402
from nandi.logging_setup import _JsonFormatter, set_trace_id_provider  # noqa: E402
from nandi.memory import MemoryStore  # noqa: E402
from nandi.models.base import ModelBackend, ToolCall  # noqa: E402
from nandi.models.mock_backend import MockBackend  # noqa: E402
from nandi.observability import TelemetryStore, current_ids, span, traced_iter  # noqa: E402
from nandi.observability.store import SpanRecord  # noqa: E402
from nandi.observability.tracing import SQLiteSpanExporter, install_provider  # noqa: E402
from nandi.orchestrator import Orchestrator  # noqa: E402
from nandi.tools import ToolRegistry  # noqa: E402
from nandi.tools.base import Tool, ToolResult, function_spec  # noqa: E402


@pytest.fixture
def store(tmp_path):
    st = TelemetryStore(tmp_path / "telemetry.db")
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SQLiteSpanExporter(st)))  # write as spans end
    install_provider(provider)
    yield st
    install_provider(None)
    st.close()


def _spans(store):
    rows = store._conn.execute("SELECT trace_id FROM spans").fetchall()
    out = []
    for tid in {r["trace_id"] for r in rows}:
        out += store.trace(tid)
    return {s.name: s for s in out}


class _BoomTool(Tool):
    name = "boom"

    def match(self, text):
        return {} if text == "boom" else None

    def run(self, args):
        raise OSError("disk on fire")

    def functions(self):
        return [function_spec("boom", "explode", {})]

    def args_for(self, function, arguments):
        return {}


class _ToolCallingBackend(ModelBackend):
    name = "scripted"
    model = "test-model"
    supports_tools = True

    def __init__(self):
        self.step = 0

    def available(self):
        return True

    def generate(self, messages, **opts):
        yield "chat"

    def generate_with_tools(self, messages, tools, **opts):
        self.step += 1
        if self.step == 1:
            yield ToolCall("boom", {})
        else:
            yield "It failed, sorry."


class _BrokenBackend(MockBackend):
    def generate(self, messages, **opts):
        yield "partial "
        raise RuntimeError("model crashed")


def test_chat_turn_is_traced_with_model_child(store, tmp_path):
    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp_path / "m.db"))
    assert orch.handle("hello", "s1")
    spans = _spans(store)
    turn, model = spans["nandi.turn"], spans["nandi.model"]
    assert turn.ok and turn.parent_id is None
    assert model.parent_id == turn.span_id and model.trace_id == turn.trace_id
    assert turn.attributes["nandi.intent"] == "chat"
    assert turn.attributes["nandi.session"] == "s1"
    assert "nandi.first_chunk_ms" in turn.attributes and turn.attributes["nandi.chunks"] >= 1
    assert model.attributes["nandi.backend"] == "mock"
    orch.memory.close()


def test_failing_tool_is_an_error_span_under_the_turn(store, tmp_path):
    orch = Orchestrator(load_config(), _ToolCallingBackend(), MemoryStore(tmp_path / "m.db"),
                        registry=ToolRegistry([_BoomTool()]))
    reply = orch.handle("please explode", "s1")
    assert "sorry" in reply.lower()
    spans = _spans(store)
    turn, tool = spans["nandi.turn"], spans["nandi.tool"]
    assert tool.parent_id == turn.span_id
    assert not tool.ok and "disk on fire" in tool.error
    assert turn.ok  # Nandi handled it and answered
    assert turn.attributes["nandi.intent"] == "agent" and turn.attributes["nandi.agent.steps"] == 2
    orch.memory.close()


def test_model_crash_marks_the_turn_failed(store, tmp_path):
    orch = Orchestrator(load_config(), _BrokenBackend(), MemoryStore(tmp_path / "m.db"))
    with pytest.raises(RuntimeError):
        orch.handle("hello", "s1")
    spans = _spans(store)
    assert not spans["nandi.turn"].ok and "model crashed" in spans["nandi.turn"].error
    assert not spans["nandi.model"].ok
    orch.memory.close()


def test_interrupted_turn_is_cancelled_not_failed(store, tmp_path):
    # Talking over Nandi is a normal stop: it must not count towards the turn error rate.
    from nandi.orchestrator import TurnInterrupted

    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp_path / "m.db"))
    with pytest.raises(TurnInterrupted):
        list(orch.handle_stream("hello", "s1", cancelled=lambda: True))
    turn = _spans(store)["nandi.turn"]
    assert turn.ok and turn.error is None
    assert turn.attributes["nandi.cancelled"] is True
    assert turn.attributes["nandi.interrupted"] is True
    orch.memory.close()


def test_traced_iter_keeps_the_span_current_only_while_producing(store):
    seen = []

    def gen():
        for i in range(3):
            seen.append(current_ids())
            yield i

    it = traced_iter("work", gen())
    assert next(it) == 0
    assert current_ids() is None  # not leaked into the consumer between items
    assert list(it) == [1, 2]
    assert all(ids is not None for ids in seen) and len({ids[0] for ids in seen}) == 1
    assert _spans(store)["work"].attributes["nandi.chunks"] == 3


def test_stopping_early_ends_the_span_and_runs_cleanup(store):
    cleaned = []

    def gen():
        try:
            yield 1
            yield 2
        finally:
            cleaned.append(current_ids() is not None)

    it = traced_iter("cut", gen())
    next(it)
    it.close()
    assert cleaned == [True]  # inner cleanup ran inside the span
    sp = _spans(store)["cut"]
    assert sp.attributes["nandi.cancelled"] is True and sp.ok


def test_json_log_lines_carry_trace_ids(store):
    set_trace_id_provider(current_ids)
    try:
        record = logging.makeLogRecord({"msg": "hi", "levelname": "INFO", "name": "t"})
        assert "trace_id" not in json.loads(_JsonFormatter().format(record))
        with span("op"):
            line = json.loads(_JsonFormatter().format(record))
            assert len(line["trace_id"]) == 32 and len(line["span_id"]) == 16
    finally:
        set_trace_id_provider(None)


def test_helpers_are_no_ops_without_tracing():
    install_provider(None)
    assert list(traced_iter("x", iter([1, 2]))) == [1, 2]
    with span("x") as sp:
        sp.set_attribute("a", 1)
    assert current_ids() is None


def _rec(name, start, ms, ok=True, attrs=None, sid="0"):
    return SpanRecord(trace_id="t" * 32, span_id=sid.rjust(16, "0"), parent_id=None, name=name,
                      service="nandi", start_ts=start, duration_ms=ms, ok=ok,
                      error=None if ok else "boom", attributes=attrs or {})


def test_store_metrics_errors_and_pruning(tmp_path):
    st = TelemetryStore(tmp_path / "t.db")
    now = 10_000.0
    st.add_spans([_rec("nandi.turn", now - 10 - i, 100 * (i + 1), ok=i != 0,
                       attrs={"nandi.first_chunk_ms": 50 * (i + 1)}, sid=str(i)) for i in range(10)])
    st.add_spans([_rec("nandi.tool", now - 5000, 7, sid="99")])  # outside a 1h window
    stats = {s.name: s for s in st.operation_stats(3600, now=now)}
    turn = stats["nandi.turn"]
    assert set(stats) == {"nandi.turn"}
    assert turn.count == 10 and turn.errors == 1 and turn.error_rate == pytest.approx(0.1)
    assert turn.p50_ms == pytest.approx(550) and turn.max_ms == 1000 and 900 <= turn.p95_ms <= 1000
    assert st.attribute_values("nandi.turn", "nandi.first_chunk_ms", 3600, now=now)[:2] == [50, 100]
    assert [e.name for e in st.recent_errors()] == ["nandi.turn"]
    assert st.operation_stats(3600, now=now, prefix="nandi.to") == []
    assert st.prune(span_days=1 / 24, health_days=1, now=now) == (1, 0)
    st.close()
