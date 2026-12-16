"""Observability: traces, metrics and health history, all stored locally.

* Traces: OpenTelemetry spans for every turn, model call, tool run and memory
  recall (plus Pipecat's own voice spans), written to ``data/telemetry.db``.
* Metrics: computed from those spans (``TelemetryStore.operation_stats``).
* Logs: JSON log lines carry the ``trace_id`` / ``span_id`` of the span that
  was current, so a log line can be joined to its trace.
* Dashboard data (Phase 7): span starts, state changes, log records, a heartbeat,
  the capabilities on offer and resource samples, through a non-blocking queue
  (``nandi.observability.events``).

This is the input to self-healing: health checks read error rates and
latencies from here, and every health run is recorded here too.
"""

from __future__ import annotations

from ..logging_setup import set_trace_id_provider
from .store import OperationStats, SpanRecord, TelemetryStore
from .tracing import (
    current_ids,
    flush,
    mark_error,
    set_attributes,
    setup_tracing,
    span,
    traced_iter,
)
from .tracing import enabled as tracing_enabled
from .events import emit_event, event_sink, record_resource, set_owner_probe

__all__ = [
    "OperationStats", "SpanRecord", "TelemetryStore", "current_ids", "emit_event", "event_sink",
    "flush", "mark_error", "record_resource", "set_owner_probe",
    "open_store", "set_attributes", "setup_observability", "span", "telemetry_store",
    "traced_iter", "tracing_enabled",
]

_store: TelemetryStore | None = None


def store_path(config):
    return config.resolve_path(config.get("observability", "db_path", default="data/telemetry.db"))


def open_store(config) -> TelemetryStore:
    """Open the telemetry store (e.g. to read metrics from another process)."""
    return TelemetryStore(store_path(config))


def setup_observability(config, service_name: str = "nandi", live: bool = False) -> TelemetryStore | None:
    """Open the store and start tracing, once per process.

    ``service_name`` tells processes apart in the data (``nandi-serve``,
    ``nandi-voice``, ...). ``live`` (the long-running processes: voice, chat, ``serve``,
    the notifier) also starts the dashboard feed: span starts, logs and a heartbeat. One-shot
    commands only store their finished spans. Returns None when ``[observability] enabled``
    is false.
    """
    global _store
    if _store is not None:
        return _store
    if not config.get("observability", "enabled", default=True):
        return None
    store = open_store(config)
    setup_tracing(store, service_name=service_name)
    set_trace_id_provider(current_ids)
    _store = store
    if live and config.get("dashboard", "enabled", default=True):
        from .events import start_events
        from .tracing import current_provider

        start_events(store, config, service_name, provider=current_provider())
    return store


def telemetry_store() -> TelemetryStore | None:
    """This process's store, if ``setup_observability`` ran."""
    return _store
