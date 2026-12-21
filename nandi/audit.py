"""Action audit log: every tool action Nandi takes (or is asked to take).

Stored in Nandi's SQLite DB (table ``audit_log``) so it is queryable later by the
self-healing layer, and mirrored to the JSON log. Statuses:

    ran                    tool executed (ok or not, see ``ok``)
    awaiting_confirmation  Nandi asked the user to confirm
    cancelled              user said no
    expired                confirmation timed out or was superseded
    invalid                rejected by ``validate`` before anything ran
    error                  the tool raised
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .logging_setup import get_logger

log = get_logger("nandi.audit")


class AuditLog:
    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS audit_log (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        ts       REAL NOT NULL,
        session  TEXT NOT NULL,
        tool     TEXT NOT NULL,
        action   TEXT,
        args     TEXT NOT NULL,
        status   TEXT NOT NULL,
        ok       INTEGER,
        message  TEXT
    );
    """

    def __init__(self, db_path):
        self._lock = threading.Lock()
        db_str = str(db_path)
        if db_str != ":memory:":
            Path(db_str).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_str, timeout=10, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        with self._conn:
            self._conn.executescript(self._SCHEMA)

    def record(self, session: str, tool: str, action: str | None, args: dict,
               status: str, ok: bool | None = None, message: str = "") -> None:
        log.info("audit", extra={"session": session, "tool": tool, "action": action,
                                 "status": status, "ok": ok})
        from .redact import redact, redact_value
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO audit_log (ts, session, tool, action, args, status, ok, message) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                # Secrets in what you asked for or what a tool returned (a command's output, a
                # document's text) are kept out of the log (nandi.redact).
                (time.time(), session, tool, action, json.dumps(redact_value(args), default=str),
                 status, None if ok is None else int(ok), redact(message[:2000])),
            )

    def recent(self, limit: int = 50) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
