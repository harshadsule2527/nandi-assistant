"""SQLite-backed conversation memory.

Phase 1 provides short-term memory: per-session message history used to build
conversation context. A semantic (vector) long-term store is added later.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from .. models.base import Message

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session    TEXT NOT NULL,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    ts         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session, id);
"""


class MemoryStore:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript(_SCHEMA)

    def add(self, session: str, role: str, content: str) -> None:
        # A key or password you said is used for this turn, but not kept: what's stored (and
        # put back in front of the model in later turns) has it as [REDACTED] (nandi.redact).
        from ..redact import redact
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO messages (session, role, content, ts) VALUES (?, ?, ?, ?)",
                (session, role, redact(content), time.time()),
            )

    def recent(self, session: str, limit: int) -> list[Message]:
        """Return the most recent ``limit`` messages for a session, oldest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content FROM messages WHERE session = ? "
                "ORDER BY id DESC LIMIT ?",
                (session, int(limit)),
            ).fetchall()
        return [Message(role=r["role"], content=r["content"]) for r in reversed(rows)]

    def clear(self, session: str) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM messages WHERE session = ?", (session,))
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()
