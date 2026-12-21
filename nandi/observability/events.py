"""Live data for the dashboard: span starts, state changes, log records and heartbeats.

Every Nandi process (voice, chat, ``serve``, the notifier) writes these to its telemetry store
(``data/telemetry.db``), where the dashboard process tails them by row id and pushes them to
the browser (Phase 7). SQLite is the bus, so a restart loses nothing and the dashboard keeps
working when Nandi is down.

Monitoring must never slow down or break Nandi (Phase 7, rule 2):

* Callers only ever do a ``put_nowait`` on a bounded queue. When it is full the item is
  dropped and counted (``EventSink.dropped``, also stored on the process row), never
  waited on.
* One daemon thread per process redacts (``nandi.redact``) and writes in batches. A failing
  write is logged at most once a minute and the batch is dropped.
* Every hook here swallows its own errors.

What gets written:

* ``span.start``: from ``SpanStartProcessor.on_start``, so work in progress shows before
  its span ends ("running now"). The finished span still arrives through the span exporter.
* State changes, from ``emit_event``: ``model.fallback`` / ``model.back``,
  ``model.heavy_fallback``, ``mic.reopened`` / ``mic.lost``, ``process.start`` /
  ``process.stop``.
* Log records: ``TelemetryLogHandler``, a ``QueueHandler`` whose queue never blocks.
* A heartbeat every ``[dashboard] heartbeat_secs`` on the process row, so "Nandi stopped"
  can be told apart from "Nandi is quiet".
"""

from __future__ import annotations

import atexit
import json
import logging
import logging.handlers
import os
import queue
import socket
import sqlite3
import sys
import threading
import time
from typing import Callable

from .store import TelemetryStore

# Own logger: its records are kept out of the log table, so a broken database can't feed
# its own error messages back into the queue.
log = logging.getLogger("nandi.observability.events")

_MAX_DETAIL_CHARS = 4000
_BATCH = 500
_LOG_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


def _span_ids() -> tuple[str, str] | None:
    from .tracing import current_ids
    try:
        return current_ids()
    except Exception:  # noqa: BLE001
        return None


class EventSink:
    """A bounded queue and the one thread that writes it to the store."""

    def __init__(self, store: TelemetryStore, service: str, process_id: int | None = None,
                 maxsize: int = 5000, flush_secs: float = 0.25):
        self.store = store
        self.service = service
        self.process_id = process_id
        self.flush_secs = float(flush_secs)
        self.queue: queue.Queue = queue.Queue(maxsize=max(1, int(maxsize)))
        self.dropped = 0
        self._last_error = float("-inf")
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="nandi-telemetry-writer", daemon=True)
        self._thread.start()

    # -- callers' side: never blocks --------------------------------------------------

    def put(self, item: tuple) -> bool:
        try:
            self.queue.put_nowait(item)
            return True
        except queue.Full:
            self.dropped += 1
            return False

    def emit(self, kind: str, name: str | None = None, *, status: str | None = None,
             summary: str | None = None, details: dict | None = None, trace_id: str | None = None,
             span_id: str | None = None, parent_id: str | None = None, ts: float | None = None) -> bool:
        if trace_id is None and span_id is None:
            ids = _span_ids()
            if ids:
                trace_id, span_id = ids
        return self.put(("event", (time.time() if ts is None else ts, kind, trace_id, span_id,
                                   parent_id, name, status, summary, details)))

    def beat(self, owner: bool) -> bool:
        if self.process_id is None:
            return False
        return self.put(("beat", (self.process_id, time.time(), owner)))

    # -- the writer thread ------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                first = self.queue.get(timeout=self.flush_secs)
            except queue.Empty:
                continue
            items = [first]
            while len(items) < _BATCH:
                try:
                    items.append(self.queue.get_nowait())
                except queue.Empty:
                    break
            self._write(items)

    def _write(self, items: list[tuple]) -> None:
        from ..redact import redact, redact_value

        events, logs, resources, beats, waiters = [], [], [], {}, []
        for item in items:
            kind, row = item[0], item[1]
            try:
                if kind == "event":
                    ts, ekind, trace_id, span_id, parent_id, name, status, summary, details = row
                    events.append((ts, ekind, self.process_id, self.service, trace_id or None,
                                   span_id or None, parent_id, redact(str(name)) if name else name,
                                   redact(str(status)) if status else status,
                                   redact(summary) if summary else summary,
                                   _dump(redact_value(details)) if details else None))
                elif kind == "log":
                    ts, level, levelno, logger, trace_id, span_id, message, exc, extra = row
                    logs.append((ts, level, levelno, logger, self.process_id, self.service, trace_id,
                                 span_id, redact(message), redact(exc) if exc else None,
                                 _dump(redact_value(extra)) if extra else None))
                elif kind == "resource":
                    ts, rkind, name, value, details = row
                    resources.append((ts, self.process_id, rkind, name, value,
                                      _dump(redact_value(details)) if details else None))
                elif kind == "beat":
                    row_id, ts, owner = row
                    beats[row_id] = (row_id, ts, owner, self.dropped)
                elif kind == "flush":
                    waiters.append(row)
            except Exception:  # noqa: BLE001 - one bad item must not lose the batch
                self.dropped += 1
        try:
            self.store.write_batch(events, logs, resources, list(beats.values()))
        except sqlite3.ProgrammingError:
            # The store was closed (shutdown, or a test's cleanup): nothing more can be written.
            self.dropped += len(events) + len(logs) + len(resources)
            self._stop.set()
        except Exception as exc:  # noqa: BLE001 - monitoring must never take Nandi down
            self.dropped += len(events) + len(logs) + len(resources)
            now = time.monotonic()
            if now - self._last_error > 60:
                self._last_error = now
                log.warning("could not write dashboard telemetry (%s); dropping it", exc)
        for done in waiters:
            done.set()

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until everything queued so far is written (tests, shutdown)."""
        if self._stop.is_set() or not self._thread.is_alive():
            return False
        done = threading.Event()
        deadline = time.monotonic() + timeout
        while not self.put(("flush", done)):
            if self._stop.is_set() or not self._thread.is_alive() or time.monotonic() > deadline:
                return False
            time.sleep(0.01)
        return done.wait(max(0.0, deadline - time.monotonic()))

    def close(self, timeout: float = 2.0) -> None:
        self.flush(timeout)
        self._stop.set()
        self._thread.join(timeout)


def _dump(value) -> str:
    """Serialize details to valid JSON, redacting non-primitive str() representations and
    preserving valid JSON even when truncated."""
    from ..redact import redact

    text = redact(json.dumps(value, default=str, ensure_ascii=False))
    if len(text) <= _MAX_DETAIL_CHARS:
        return text
    return json.dumps({"_truncated": True, "preview": text[:_MAX_DETAIL_CHARS]}, ensure_ascii=False)


# -- span starts ---------------------------------------------------------------------------

try:
    from opentelemetry.sdk.trace import SpanProcessor as _SpanProcessorBase
except ImportError:  # the "ops" extra isn't installed: no spans, nothing to hook
    _SpanProcessorBase = object  # type: ignore[assignment,misc]


class SpanStartProcessor(_SpanProcessorBase):
    """Writes a ``span.start`` event when a span begins (spans are stored only once they end,
    so without this the dashboard couldn't show what is running now)."""

    def __init__(self, sink: EventSink):
        self.sink = sink

    def on_start(self, span, parent_context=None) -> None:
        try:
            from .tracing import _clean

            ctx = span.context
            self.sink.emit("span.start", span.name,
                           trace_id=format(ctx.trace_id, "032x"), span_id=format(ctx.span_id, "016x"),
                           parent_id=format(span.parent.span_id, "016x") if span.parent else None,
                           details=_clean(dict(span.attributes or {})) or None,
                           ts=(span.start_time or time.time_ns()) / 1e9)
        except Exception:  # noqa: BLE001
            self.sink.dropped += 1

    def on_end(self, span) -> None:
        return None

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


# -- log records -----------------------------------------------------------------------------

class TelemetryLogHandler(logging.handlers.QueueHandler):
    """Log records into the ``logs`` table. A ``QueueHandler`` on the sink's queue, except that a
    full queue drops the record (the stock one would raise and print to stderr)."""

    def __init__(self, sink: EventSink, level: int = logging.INFO):
        super().__init__(sink.queue)
        self.sink = sink
        self.setLevel(level)
        self._fmt = logging.Formatter()
        # Exclude all nandi.observability logs so span/event DB failures never feed back into EventSink.
        self.addFilter(lambda r: not r.name.startswith("nandi.observability"))

    def prepare(self, record: logging.LogRecord):
        exc = None
        if record.exc_info:
            exc = self._fmt.formatException(record.exc_info)
        elif record.exc_text:
            exc = record.exc_text
        extra = {k: v for k, v in record.__dict__.items()
                 if k not in _LOG_RESERVED and not k.startswith("_")} or None
        ids = _span_ids() or (None, None)
        return ("log", (record.created, record.levelname, record.levelno, record.name, ids[0], ids[1],
                        record.getMessage(), exc, extra))

    def enqueue(self, record) -> None:
        self.sink.put(record)


# -- the process row and its heartbeat ------------------------------------------------------

class Heartbeat:
    """Marks this process alive every ``interval`` seconds, with whether it owns the shared
    background jobs (``owner_probe``)."""

    def __init__(self, sink: EventSink, interval: float = 10.0):
        self.sink = sink
        self.interval = max(1.0, float(interval))
        self.owner_probe: Callable[[], bool] | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="nandi-heartbeat", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            owner = False
            try:
                owner = bool(self.owner_probe()) if self.owner_probe else False
            except Exception:  # noqa: BLE001
                pass
            self.sink.beat(owner)

    def stop(self) -> None:
        self._stop.set()


# -- this process's instance ---------------------------------------------------------------

_sink: EventSink | None = None
_heartbeat: Heartbeat | None = None
_handler: TelemetryLogHandler | None = None


def start_events(store: TelemetryStore, config, service: str, provider=None) -> EventSink | None:
    """Register this process and start its event writer, heartbeat and log handler. Called once
    per process by ``setup_observability``. Returns None (and Nandi runs on) if it fails."""
    global _sink, _heartbeat, _handler
    if _sink is not None:
        return _sink
    d = lambda key, default: config.get("dashboard", key, default=default)  # noqa: E731
    beat = float(d("heartbeat_secs", 10))
    try:
        from .. import __version__
        command = " ".join([os.path.basename(sys.argv[0] or "python")] + sys.argv[1:])
        from ..redact import redact
        row_id = store.register_process(os.getpid(), service, redact(command), socket.gethostname(),
                                        __version__, beat)
    except Exception:  # noqa: BLE001
        log.warning("could not register this process for the dashboard", exc_info=True)
        return None
    sink = EventSink(store, service, row_id, maxsize=int(d("queue_size", 5000)))
    _sink = sink
    if provider is not None and _SpanProcessorBase is not object:
        provider.add_span_processor(SpanStartProcessor(sink))
    level = logging.getLevelName(str(d("log_level", "INFO")).upper())
    level = level if isinstance(level, int) else logging.INFO
    # WARNING and above are always kept, whatever log_level says.
    _handler = TelemetryLogHandler(sink, min(level, logging.WARNING))
    logging.getLogger().addHandler(_handler)
    _heartbeat = Heartbeat(sink, beat)
    sink.emit("process.start", service, summary=f"{service} started (pid {os.getpid()})",
              trace_id="", span_id="")
    atexit.register(_on_exit, store, row_id)
    return sink


def _on_exit(store: TelemetryStore, row_id: int) -> None:
    try:
        if _sink is None:
            return      # already stopped (stop_events)
        _sink.emit("process.stop", _sink.service, summary=f"{_sink.service} stopped",
                   trace_id="", span_id="")
        stop_events()
        store.stop_process(row_id)
    except Exception:  # noqa: BLE001
        pass


def stop_events() -> None:
    """Stop this process's writer, heartbeat and log handler (before its store is closed)."""
    global _sink, _heartbeat, _handler
    if _handler is not None:
        logging.getLogger().removeHandler(_handler)
        _handler = None
    if _heartbeat is not None:
        _heartbeat.stop()
        _heartbeat = None
    if _sink is not None:
        _sink.close(2.0)
        _sink = None


def event_sink() -> EventSink | None:
    return _sink


def set_owner_probe(fn: Callable[[], bool]) -> None:
    """Tell the heartbeat how to ask whether this process owns the shared background jobs."""
    if _heartbeat is not None:
        _heartbeat.owner_probe = fn


def emit_event(kind: str, name: str | None = None, **kw) -> None:
    """Record a state change for the dashboard (no-op when observability is off). Never raises."""
    if _sink is None:
        return
    try:
        _sink.emit(kind, name, **kw)
    except Exception:  # noqa: BLE001
        pass


def record_resource(kind: str, name: str, value: float | None, details: dict | None = None) -> None:
    """Record one resource sample (CPU, memory, GPU, a loaded model). Never raises."""
    if _sink is None:
        return
    try:
        _sink.put(("resource", (time.time(), kind, name, value, details)))
    except Exception:  # noqa: BLE001
        pass
