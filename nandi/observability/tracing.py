"""Tracing on OpenTelemetry, with spans kept in Nandi's local telemetry store.

Nothing leaves the machine: finished spans go through a ``BatchSpanProcessor``
into ``SQLiteSpanExporter`` (no collector, no network). Nandi's provider is also
installed as the global OpenTelemetry provider, so libraries that trace
themselves (Pipecat's voice pipeline: STT, TTS, turn spans) land in the same
store.

When the ``ops`` extra isn't installed every helper here is a no-op, so call
sites never need to check.

Nandi streams replies through generators, and a plain ``with span(...)`` around
a ``yield`` would leave the span "current" in whatever code consumes the
generator. ``traced_iter`` solves that: the span is made current only while
the wrapped iterator is producing the next item, and ended when it is
exhausted, fails, or the consumer stops early.
"""

from __future__ import annotations

import time
from contextlib import nullcontext
from typing import Iterable, Iterator, TypeVar

from ..logging_setup import get_logger

try:
    from opentelemetry import context as otel_context
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        SimpleSpanProcessor,
        SpanExporter,
        SpanExportResult,
    )
    from opentelemetry.trace import Status, StatusCode

    OTEL_AVAILABLE = True
except ImportError:  # the "ops" extra isn't installed
    OTEL_AVAILABLE = False
    SpanExporter = object  # type: ignore[assignment,misc]

log = get_logger("nandi.observability")

T = TypeVar("T")

_MAX_ATTR_CHARS = 500
_provider = None
_tracer = None


class _NoopSpan:
    def set_attribute(self, *_a, **_k) -> None: ...
    def set_attributes(self, *_a, **_k) -> None: ...
    def record_exception(self, *_a, **_k) -> None: ...
    def set_status(self, *_a, **_k) -> None: ...


_NOOP = _NoopSpan()


def _clean(attrs: dict) -> dict:
    """OpenTelemetry accepts only primitives; redact before truncating so partial secrets never leak."""
    from ..redact import redact

    out = {}
    for key, val in attrs.items():
        if val is None:
            continue
        if not isinstance(val, (bool, int, float, str)):
            val = str(val)
        if isinstance(val, str):
            val = redact(val)
            if len(val) > _MAX_ATTR_CHARS:
                val = val[:_MAX_ATTR_CHARS] + "..."
        out[key] = val
    return out


class SQLiteSpanExporter(SpanExporter):
    """Writes finished spans to a ``TelemetryStore``."""

    def __init__(self, store):
        self.store = store

    def export(self, spans) -> "SpanExportResult":
        import sqlite3

        try:
            self.store.add_spans([_to_record(s) for s in spans])
            return SpanExportResult.SUCCESS
        except sqlite3.ProgrammingError:
            # Store already closed during process shutdown.
            return SpanExportResult.SUCCESS
        except Exception:  # noqa: BLE001 - telemetry must never take Nandi down
            log.exception("could not store %d spans", len(spans))
            return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def _to_record(span: "ReadableSpan"):
    from ..redact import redact, redact_value
    from .store import SpanRecord

    ctx = span.context
    error = None
    ok = span.status.status_code != StatusCode.ERROR
    if not ok:
        error = span.status.description
        if not error:
            for event in span.events:
                if event.name == "exception":
                    error = f"{event.attributes.get('exception.type')}: {event.attributes.get('exception.message')}"
                    break
    start, end = span.start_time or 0, span.end_time or span.start_time or 0
    service = span.resource.attributes.get("service.name") if span.resource else None
    return SpanRecord(
        trace_id=format(ctx.trace_id, "032x"),
        span_id=format(ctx.span_id, "016x"),
        parent_id=format(span.parent.span_id, "016x") if span.parent else None,
        name=span.name,
        service=str(service) if service else None,
        start_ts=start / 1e9,
        duration_ms=(end - start) / 1e6,
        ok=ok,
        error=redact(error) if error else error,
        attributes=redact_value(_clean(dict(span.attributes or {}))),   # nandi.redact
    )


def setup_tracing(store, service_name: str = "nandi", batch: bool = True) -> bool:
    """Start tracing into ``store``. Returns False when OpenTelemetry isn't installed.

    ``batch=False`` writes each span as it ends (tests); the default batches
    writes on a background thread so tracing adds no latency to a turn.
    """
    if not OTEL_AVAILABLE:
        log.info("OpenTelemetry not installed; tracing is off (pip install -e \".[ops]\")")
        return False
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    exporter = SQLiteSpanExporter(store)
    # Written every 0.5 s (OpenTelemetry's default is 5 s): the dashboard learns a step ended only
    # when its span is stored, and the hologram held finished steps ~5 s too long (2026-12-16).
    # Still batched on the exporter's own thread, so a turn never waits on the database.
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=500)
                                if batch else SimpleSpanProcessor(exporter))
    if isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider):
        trace.set_tracer_provider(provider)  # let Pipecat & co. trace into the same store
    else:
        log.debug("a global tracer provider already exists; Nandi keeps its own")
    install_provider(provider)
    return True


def install_provider(provider) -> None:
    """Use ``provider`` for Nandi's own spans (``None`` turns tracing off)."""
    global _provider, _tracer
    _provider = provider
    _tracer = provider.get_tracer("nandi") if provider is not None else None


def current_provider():
    """Nandi's tracer provider (None when tracing is off), to add span processors to."""
    return _provider


def flush(timeout_millis: int = 5000) -> None:
    if _provider is not None:
        _provider.force_flush(timeout_millis)


def enabled() -> bool:
    return _tracer is not None


def span(name: str, **attrs):
    """Context manager: a span that is current for the ``with`` block.

    An exception escaping the block marks the span as failed.
    """
    if _tracer is None:
        return nullcontext(_NOOP)
    return _tracer.start_as_current_span(name, attributes=_clean(attrs))


def traced_iter(name: str, iterable: Iterable[T], **attrs) -> Iterator[T]:
    """Yield from ``iterable`` inside a span (see the module docstring).

    Records ``nandi.first_chunk_ms`` (time to the first item) and ``nandi.chunks``.
    The span's parent is whatever span is current when iteration starts.
    """
    if _tracer is None:
        yield from iterable
        return
    it = iter(iterable)
    sp = _tracer.start_span(name, attributes=_clean(attrs))
    ctx = trace.set_span_in_context(sp)
    started = time.perf_counter()
    chunks = 0
    try:
        while True:
            token = otel_context.attach(ctx)
            try:
                item = next(it)
            except StopIteration:
                break
            finally:
                otel_context.detach(token)
            if chunks == 0:
                sp.set_attribute("nandi.first_chunk_ms", round((time.perf_counter() - started) * 1000, 1))
            chunks += 1
            yield item
    except GeneratorExit:  # the consumer stopped early (e.g. the user barged in)
        sp.set_attribute("nandi.cancelled", True)
        raise
    except BaseException as exc:
        if getattr(exc, "nandi_cancelled", False):
            # A stop, not a failure (the orchestrator's TurnInterrupted: you talked over Nandi).
            # Counting it as an error inflated the turn error rate and sent interruptions to
            # diagnosis (2026-12-16: all 6 "failed turns" of the day were interruptions).
            sp.set_attribute("nandi.cancelled", True)
            raise
        sp.record_exception(exc)
        sp.set_status(Status(StatusCode.ERROR, f"{type(exc).__name__}: {exc}"))
        raise
    finally:
        close = getattr(it, "close", None)
        if close is not None:  # run the inner generator's cleanup inside the span too
            token = otel_context.attach(ctx)
            try:
                close()
            finally:
                otel_context.detach(token)
        sp.set_attribute("nandi.chunks", chunks)
        sp.end()


def set_attributes(**attrs) -> None:
    """Add attributes to the current span (no-op without one)."""
    if _tracer is not None:
        trace.get_current_span().set_attributes(_clean(attrs))


def mark_error(message: str) -> None:
    """Mark the current span failed, for errors the code handles itself."""
    if _tracer is not None:
        from ..redact import redact

        msg = redact(str(message))
        trace.get_current_span().set_status(Status(StatusCode.ERROR, msg[:_MAX_ATTR_CHARS]))


def current_ids() -> tuple[str, str] | None:
    """(trace_id, span_id) of the current span, for log correlation."""
    if not OTEL_AVAILABLE:
        return None
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return None
    return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")
