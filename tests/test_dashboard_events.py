"""Dashboard data (Phase 7, D1): span starts, events, logs, heartbeats, capabilities, resources.

The rule under test throughout: monitoring never slows down or breaks Nandi. A full queue
drops, a broken or locked database never blocks the caller, and nothing unredacted is stored.
"""

import json
import logging
import sqlite3
import statistics
import threading
import time

import pytest

pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402

from nandi.config import load_config  # noqa: E402
from nandi.memory import MemoryStore  # noqa: E402
from nandi.models.mock_backend import MockBackend  # noqa: E402
from nandi.observability import TelemetryStore, span  # noqa: E402
from nandi.observability.events import (  # noqa: E402
    EventSink,
    Heartbeat,
    SpanStartProcessor,
    TelemetryLogHandler,
)
from nandi.observability.samplers import capability_rows  # noqa: E402
from nandi.observability.store import SCHEMA_VERSION  # noqa: E402
from nandi.observability.tracing import SQLiteSpanExporter, install_provider  # noqa: E402
from nandi.orchestrator import Orchestrator  # noqa: E402

SECRET = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"


@pytest.fixture
def store(tmp_path):
    st = TelemetryStore(tmp_path / "telemetry.db")
    yield st
    st.close()


@pytest.fixture
def sink(store):
    pid = store.register_process(1234, "nandi-test", "pytest", "host", "0", 10)
    s = EventSink(store, "nandi-test", pid, flush_secs=0.02)
    yield s
    s.close()


def _rows(store, sql, *params):
    return store._conn.execute(sql, params).fetchall()


class _BlockedStore:
    """A store whose writes hang until released (a database stuck behind a lock)."""

    def __init__(self):
        self.release = threading.Event()

    def write_batch(self, *a, **k):
        self.release.wait(5)


class _BrokenStore:
    def write_batch(self, *a, **k):
        raise sqlite3.OperationalError("disk I/O error")


def test_schema_version_and_new_tables(store):
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    names = {r[0] for r in _rows(store, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"events", "logs", "processes", "capabilities", "resources", "spans"} <= names


def test_an_old_store_gains_the_new_tables(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE spans (trace_id TEXT, span_id TEXT, parent_id TEXT, name TEXT, "
                 "service TEXT, start_ts REAL, duration_ms REAL, ok INTEGER, error TEXT, "
                 "attributes TEXT, PRIMARY KEY (trace_id, span_id))")
    conn.execute("INSERT INTO spans VALUES ('t', 's', NULL, 'nandi.turn', NULL, 1, 2, 1, NULL, '{}')")
    conn.commit()
    conn.close()
    st = TelemetryStore(path)
    try:
        assert st.trace("t")[0].name == "nandi.turn"       # old data kept
        assert _rows(st, "SELECT COUNT(*) FROM events")[0][0] == 0
    finally:
        st.close()


def test_events_are_written_with_this_process(store, sink):
    sink.emit("model.fallback", "ollama", status="error", summary="ollama stopped answering",
              details={"fallback": "mock"}, trace_id="", span_id="")
    assert sink.flush()
    row = _rows(store, "SELECT * FROM events")[0]
    assert (row["kind"], row["name"], row["status"], row["service"]) == \
        ("model.fallback", "ollama", "error", "nandi-test")
    assert row["process_id"] == sink.process_id
    assert row["trace_id"] is None                        # "" means "not part of a trace"
    assert json.loads(row["details"]) == {"fallback": "mock"}


def test_a_full_queue_drops_instead_of_blocking():
    st = _BlockedStore()
    s = EventSink(st, "t", 1, maxsize=5, flush_secs=0.01)
    try:
        time.sleep(0.05)
        started = time.perf_counter()
        results = [s.emit("x", trace_id="", span_id="") for _ in range(200)]
        elapsed = time.perf_counter() - started
        assert elapsed < 0.1                          # never waited on the stuck writer
        assert results.count(False) >= 190 and s.dropped >= 190
    finally:
        st.release.set()
        s.close()


def test_a_broken_database_never_reaches_the_caller():
    s = EventSink(_BrokenStore(), "t", 1, flush_secs=0.01)
    try:
        for _ in range(10):
            s.emit("x", summary="hello", trace_id="", span_id="")
        assert s.flush()
        assert s.dropped == 10
    finally:
        s.close()


def test_a_locked_database_does_not_block_callers(store, sink):
    other = sqlite3.connect(store.path, timeout=0)
    other.execute("BEGIN EXCLUSIVE")         # another process holds the write lock
    try:
        started = time.perf_counter()
        for _ in range(100):
            sink.emit("x", trace_id="", span_id="")
        assert time.perf_counter() - started < 0.05
    finally:
        other.rollback()
        other.close()
    assert sink.flush(15)
    assert _rows(store, "SELECT COUNT(*) FROM events WHERE kind = 'x'")[0][0] == 100


def test_secrets_never_reach_the_new_tables(store, sink):
    handler = TelemetryLogHandler(sink, logging.INFO)
    lg = logging.getLogger("nandi.test.secret")
    lg.addHandler(handler)
    lg.setLevel(logging.INFO)
    try:
        sink.emit("x", summary=f"key {SECRET}", details={"token": SECRET, "nested": [f"a {SECRET}"]},
                  trace_id="", span_id="")
        lg.warning("calling with %s", SECRET, extra={"api": SECRET})
        try:
            raise ValueError(f"bad key {SECRET}")
        except ValueError:
            lg.exception("failed")
        assert sink.flush()
    finally:
        lg.removeHandler(handler)
    dump = json.dumps([dict(r) for r in _rows(store, "SELECT * FROM events")] +
                      [dict(r) for r in _rows(store, "SELECT * FROM logs")])
    assert SECRET not in dump
    assert "calling with" in dump and "ValueError" in dump


def test_log_records_carry_level_logger_and_trace_ids(store, sink):
    provider = TracerProvider()
    install_provider(provider)
    handler = TelemetryLogHandler(sink, logging.INFO)
    lg = logging.getLogger("nandi.test.logs")
    lg.addHandler(handler)
    lg.setLevel(logging.DEBUG)
    try:
        with span("nandi.turn"):
            lg.info("inside the turn")
        lg.debug("not kept at INFO")
        assert sink.flush()
    finally:
        lg.removeHandler(handler)
        install_provider(None)
    rows = _rows(store, "SELECT * FROM logs")
    assert [r["message"] for r in rows] == ["inside the turn"]
    assert rows[0]["level"] == "INFO" and rows[0]["logger"] == "nandi.test.logs"
    assert rows[0]["trace_id"] and rows[0]["span_id"]


def test_the_writer_does_not_log_its_own_failures_into_the_queue():
    s = EventSink(_BrokenStore(), "t", 1, flush_secs=0.01)
    handler = TelemetryLogHandler(s, logging.INFO)
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        s.emit("x", trace_id="", span_id="")
        assert s.flush()
        queued = s.queue.qsize()
        assert queued == 0
    finally:
        root.removeHandler(handler)
        s.close()


def test_span_start_is_recorded_before_the_span_ends(store, sink):
    provider = TracerProvider()
    provider.add_span_processor(SpanStartProcessor(sink))
    provider.add_span_processor(SimpleSpanProcessor(SQLiteSpanExporter(store)))
    install_provider(provider)
    try:
        with span("nandi.tool", **{"nandi.tool": "boom"}):
            assert sink.flush()
            starts = _rows(store, "SELECT * FROM events WHERE kind = 'span.start'")
            assert [r["name"] for r in starts] == ["nandi.tool"]
            assert json.loads(starts[0]["details"]) == {"nandi.tool": "boom"}
            running = _rows(store, "SELECT COUNT(*) FROM spans")[0][0]
            assert running == 0                         # not finished yet: "running now"
        assert _rows(store, "SELECT span_id FROM spans")[0][0] == starts[0]["span_id"]
    finally:
        install_provider(None)


def test_heartbeat_updates_the_process_row(store, sink):
    hb = Heartbeat(sink, interval=1)
    hb.owner_probe = lambda: True
    try:
        before = _rows(store, "SELECT heartbeat_ts FROM processes")[0][0]
        time.sleep(1.2)
        assert sink.flush()
        row = _rows(store, "SELECT * FROM processes")[0]
        assert row["heartbeat_ts"] > before and row["owner"] == 1
    finally:
        hb.stop()
    store.stop_process(sink.process_id)
    assert _rows(store, "SELECT stopped_ts FROM processes")[0][0] is not None


def test_prune_keeps_recent_rows_and_warnings_longer(store, sink):
    now = time.time()
    old, mid = now - 40 * 86400, now - 10 * 86400
    store.write_batch(
        events=[(old, "x", 1, "s", None, None, None, None, None, None, None),
                (now, "x", 1, "s", None, None, None, None, None, None, None)],
        logs=[(mid, "INFO", 20, "l", 1, "s", None, None, "old info", None, None),
              (mid, "WARNING", 30, "l", 1, "s", None, None, "old warning", None, None),
              (now, "INFO", 20, "l", 1, "s", None, None, "new info", None, None)],
        resources=[(old, 1, "cpu_percent", "s", 1.0, None)])
    store.prune(span_days=30, health_days=30, now=now, info_log_days=7)
    assert _rows(store, "SELECT COUNT(*) FROM events")[0][0] == 1
    assert [r[0] for r in _rows(store, "SELECT message FROM logs ORDER BY id")] == \
        ["old warning", "new info"]
    assert _rows(store, "SELECT COUNT(*) FROM resources")[0][0] == 0


def test_ollama_token_counts_land_on_the_model_span(store):
    from nandi.models.ollama_backend import _record_usage

    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SQLiteSpanExporter(store)))
    install_provider(provider)
    try:
        with span("nandi.model"):
            _record_usage({"done": True, "prompt_eval_count": 120, "eval_count": 40,
                           "eval_duration": 2_000_000_000, "load_duration": 5_000_000})
    finally:
        install_provider(None)
    attrs = _rows(store, "SELECT attributes FROM spans")[0][0]
    attrs = json.loads(attrs)
    assert attrs["nandi.tokens.in"] == 120 and attrs["nandi.tokens.out"] == 40
    assert attrs["nandi.tokens_per_sec"] == 20.0 and attrs["nandi.load_ms"] == 5.0


def test_turn_span_keeps_the_request_unless_turned_off(store, tmp_path):
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SQLiteSpanExporter(store)))
    install_provider(provider)
    try:
        config = load_config()
        assert config.get("dashboard", "keep_request_text") is False
        config.data["privacy"]["local_only"] = False
        config.data["dashboard"]["keep_request_text"] = True
        orch = Orchestrator(config, MockBackend(), MemoryStore(tmp_path / "m.db"))
        "".join(orch.handle_stream(f"remember the key {SECRET}", "s"))
        orch.keep_request_text = False
        "".join(orch.handle_stream("hello there", "s"))
    finally:
        install_provider(None)
    turns = [json.loads(r[0]) for r in
             _rows(store, "SELECT attributes FROM spans WHERE name = 'nandi.turn' ORDER BY start_ts")]
    assert turns[0]["nandi.request"].startswith("remember the key") and SECRET not in turns[0]["nandi.request"]
    assert "nandi.request" not in turns[1]


def test_capability_rows_describe_each_tool():
    from nandi.tools import ToolRegistry
    from nandi.tools.base import Tool, function_spec

    class _T(Tool):
        name = "lamp"
        description = "Turn the lamp on."
        confirm_action = "device"

        def match(self, text):
            return None

        def run(self, args):
            return None

        def functions(self):
            return [function_spec("lamp_on", "on", {})]

    rows = capability_rows(ToolRegistry([_T()]))
    assert rows == [{"name": "lamp", "description": "Turn the lamp on.", "functions": ["lamp_on"],
                     "confirm": "device", "source": "built-in", "enabled": True, "reason": None}]


def test_unavailable_capabilities_have_reasons(tmp_path):
    from nandi.tools import ToolRegistry
    from nandi.tools.calendar_read import CalendarReadTool
    from nandi.tools.web import WebTool, WebSettings
    from nandi.observability import samplers
    from unittest.mock import Mock

    cal = tmp_path / "calendar.ics"
    registry = ToolRegistry([CalendarReadTool(str(cal)), WebTool(WebSettings(enabled=False))])
    store = Mock()
    assert samplers.publish_capabilities(store, registry, force=True)
    assert all(not r["enabled"] and r["reason"] for r in store.replace_capabilities.call_args.args[0])
    cal.touch()
    assert samplers.publish_capabilities(store, registry)
    assert store.replace_capabilities.call_args.args[0][0]["enabled"]


def test_capability_probe_tracks_disconnected_tools_and_vision():
    from unittest.mock import Mock
    from nandi.mcp_client import McpToolset
    from nandi.tools import ToolRegistry
    from nandi.tools.screen_read import ScreenReadTool, VisionSettings

    backend, manager = Mock(), Mock()
    backend.has_model.return_value = False
    manager.tools.return_value = []
    manager.status.return_value = {"time": "failed: private failure details"}
    registry = ToolRegistry([ScreenReadTool(VisionSettings(), backend)])
    registry.add_provider(McpToolset(manager))
    rows = capability_rows(registry)
    backend.has_model.assert_not_called()
    assert rows[1]["name"] == "mcp:time" and not rows[1]["enabled"]
    assert "private" not in rows[1]["reason"]
    assert not capability_rows(registry, probe=True)[0]["enabled"]
    manager.status.return_value = {"time": "connected"}
    backend.has_model.return_value = True
    rows = capability_rows(registry, probe=True)
    assert len(rows) == 1 and rows[0]["enabled"]


def _turn_times(orch, n):
    times = []
    for i in range(n):
        started = time.perf_counter()
        "".join(orch.handle_stream(f"hello {i}", "s"))
        times.append((time.perf_counter() - started) * 1000)
    return statistics.median(times)


def test_dashboard_instrumentation_adds_under_5_ms_per_turn(store, tmp_path):
    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp_path / "m.db"))
    exporter = SQLiteSpanExporter(store)

    plain = TracerProvider()
    plain.add_span_processor(SimpleSpanProcessor(exporter))
    install_provider(plain)
    try:
        _turn_times(orch, 5)                     # warm up
        base = _turn_times(orch, 40)
    finally:
        install_provider(None)

    pid = store.register_process(1, "t", "", "", "", 10)
    s = EventSink(store, "t", pid)
    handler = TelemetryLogHandler(s, logging.INFO)
    root = logging.getLogger()
    root.addHandler(handler)
    watched = TracerProvider()
    watched.add_span_processor(SpanStartProcessor(s))
    watched.add_span_processor(SimpleSpanProcessor(exporter))
    install_provider(watched)
    try:
        _turn_times(orch, 5)
        with_dashboard = _turn_times(orch, 40)
    finally:
        install_provider(None)
        root.removeHandler(handler)
        s.close()
    assert with_dashboard - base < 5.0, (base, with_dashboard)
