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
CREATE TABLE IF NOT EXISTS checkpoints (
    session TEXT PRIMARY KEY,
    note TEXT NOT NULL
);
"""


class MemoryStore:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, timeout=10, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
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

    def checkpoint(self, session: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT note FROM checkpoints WHERE session = ?", (session,)).fetchone()
        return row["note"] if row else None

    def set_checkpoint(self, session: str, note: str | None) -> None:
        """An explicit bookmark survives context truncation and application restarts."""
        from ..redact import redact
        with self._lock, self._conn:
            if note is None:
                self._conn.execute("DELETE FROM checkpoints WHERE session = ?", (session,))
            else:
                self._conn.execute("INSERT OR REPLACE INTO checkpoints(session, note) VALUES (?, ?)",
                                   (session, redact(note)))

    def last_id(self, session: str) -> int:
        """Latest message row id for ``session`` (0 when empty)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(id) AS m FROM messages WHERE session = ?", (session,)
            ).fetchone()
        return int(row["m"]) if row and row["m"] is not None else 0

    def delete_after(self, session: str, msg_id: int) -> int:
        """Remove messages in ``session`` added after ``msg_id`` (e.g. an unspoken turn)."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM messages WHERE session = ? AND id > ?",
                (session, int(msg_id)),
            )
            return cur.rowcount

    def clear(self, session: str) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM messages WHERE session = ?", (session,))
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()
