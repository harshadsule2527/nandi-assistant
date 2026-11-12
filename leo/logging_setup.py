"""Structured logging for Leo.

Writes human-readable lines to the console and JSON lines to ``logs/leo.log``.
The JSON log is the raw material the self-healing layer will consume later, so
every record carries a timestamp, level, logger name, and message.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
from datetime import datetime, timezone
from pathlib import Path

_CONFIGURED = False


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
        # Include any structured extras attached via logger.info(..., extra={...}).
        for key, val in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = val
        return json.dumps(payload, ensure_ascii=False)


_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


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
    console.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
                                            datefmt="%H:%M:%S"))
    if console_level:  # keep the console quiet (chat output) while the file log stays detailed
        console.setLevel(getattr(logging, str(console_level).upper(), logging.WARNING))
    root.addHandler(console)

    file_handler = logging.handlers.RotatingFileHandler(
        log_path / "leo.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(_JsonFormatter())
    root.addHandler(file_handler)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
