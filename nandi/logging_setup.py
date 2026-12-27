"""Structured logging for Nandi.

Writes human-readable lines to the console and JSON lines to ``logs/nandi.log``.
The JSON log is raw material for the self-healing layer, so every record carries
a timestamp, level, logger name, and message, plus the trace/span ids of the
span that was current (see ``nandi.observability``).
"""

from __future__ import annotations

import json
import logging
import logging.handlers
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

_CONFIGURED = False

# Set by nandi.observability: returns (trace_id, span_id) of the current span, or None.
_trace_ids: Callable[[], tuple[str, str] | None] | None = None


def set_trace_id_provider(fn: Callable[[], tuple[str, str] | None] | None) -> None:
    """Let JSON log lines carry the current trace/span ids (log <-> trace correlation)."""
    global _trace_ids
    _trace_ids = fn


class _RedactingFormatter(logging.Formatter):
    """The console format with secrets removed (nandi.redact)."""

    def format(self, record: logging.LogRecord) -> str:
        from .redact import redact
        return redact(super().format(record))


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        if _trace_ids is not None:
            try:
                ids = _trace_ids()
            except Exception:  # noqa: BLE001 - a log line must never fail
                ids = None
            if ids:
                payload["trace_id"], payload["span_id"] = ids
        # Include any structured extras attached via logger.info(..., extra={...}).
        from . import privacy
        for key, val in record.__dict__.items():
            if key == "heard" and privacy.active():
                continue
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = val
        # Secrets (keys, tokens, passwords) never reach the log file: each string value is
        # redacted before it's serialized, so the JSON stays valid.
        from .redact import redact_value
        return json.dumps(redact_value(payload), ensure_ascii=False, default=str)


_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class _SafeRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """RotatingFileHandler that tolerates Windows WinError 32 when another Nandi process
    holds the log file open during rotation: keeps writing rather than crashing the log call."""

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except PermissionError:
            if self.stream is None and not self.delay:
                self.stream = self._open()


def setup_logging(level: str = "INFO", log_dir: str | Path = "logs",
                  console_level: str | None = None) -> None:
    """Configure root logging once. Safe to call multiple times."""
    global _CONFIGURED
    if _CONFIGURED:
        return

    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))

    console = logging.StreamHandler()
    console.setFormatter(_RedactingFormatter("%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
                                             datefmt="%H:%M:%S"))
    if console_level:  # keep the console quiet (chat output) while the file log stays detailed
        console.setLevel(getattr(logging, str(console_level).upper(), logging.WARNING))
    root.addHandler(console)

    file_handler = _SafeRotatingFileHandler(
        log_path / "nandi.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(_JsonFormatter())
    root.addHandler(file_handler)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
