"""Long-term memory: a small SQLite-backed vector store.

Stores facts with their embedding and ranks them by cosine similarity. When
the ``sqlite-vec`` extension is installed the comparison runs inside SQLite;
otherwise a pure-Python scan does the same job (ample for a personal
assistant's volume).

Each row records which embedder produced it. When Nandi starts with a different
embedder, existing facts are re-embedded from their text, so switching models
never loses memories. Saving a fact that says the same thing as an existing
one replaces it instead of piling up duplicates.
"""

from __future__ import annotations

import json
import sqlite3
import struct
import threading
import time
from dataclasses import dataclass

from ..logging_setup import get_logger
from .embeddings import Embedder

log = get_logger("nandi.memory.ltm")


@dataclass
class MemoryHit:
    score: float
    text: str
    meta: dict
    id: int


def _pack(vec: list[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)  # float32 blob: sqlite-vec's native format


def _unpack(raw) -> list[float]:
    if isinstance(raw, (bytes, memoryview)):
        raw = bytes(raw)
        return list(struct.unpack(f"{len(raw) // 4}f", raw))
    return json.loads(raw)  # rows written before the float32 format


class LongTermMemory:
    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS ltm (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        text      TEXT NOT NULL,
        meta      TEXT,
        embedder  TEXT NOT NULL,
        vec       TEXT NOT NULL,
        ts        REAL NOT NULL
    );
    """

    def __init__(self, db_path, embedder: Embedder, reindex: bool = True):
        self.embedder = embedder
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript(self._SCHEMA)
        self._vec = self._load_sqlite_vec()
        if reindex:
            try:
                self.reindex()
            except Exception:  # noqa: BLE001 - old memories stay stored; retried next start
                log.exception("could not re-embed existing memories")

    def _load_sqlite_vec(self) -> bool:
        try:
            import sqlite_vec
            self._conn.enable_load_extension(True)
            sqlite_vec.load(self._conn)
            self._conn.enable_load_extension(False)
            return True
        except Exception as exc:  # noqa: BLE001 - not installed / extensions disabled
            log.debug("sqlite-vec unavailable (%s); using the Python scan", exc)
            return False

    def reindex(self) -> int:
        """Re-embed facts stored by a different embedder. Returns how many."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text FROM ltm WHERE embedder != ?", (self.embedder.name,)).fetchall()
        for row in rows:
            vec = _pack(self.embedder.embed(row["text"]))
            with self._lock, self._conn:
                self._conn.execute("UPDATE ltm SET embedder = ?, vec = ? WHERE id = ?",
                                   (self.embedder.name, vec, row["id"]))
        if rows:
            log.info("re-embedded %d memories with %s", len(rows), self.embedder.name)
        return len(rows)

    def _rank(self, qvec: list[float], k: int, min_score: float) -> list[MemoryHit]:
        with self._lock:
            if self._vec:
                rows = self._conn.execute(
                    "SELECT id, text, meta, 1.0 - vec_distance_cosine(vec, ?) AS score FROM ltm "
                    "WHERE embedder = ? ORDER BY score DESC LIMIT ?",
                    (_pack(qvec), self.embedder.name, int(k)),
                ).fetchall()
                scored = [(float(r["score"]), r) for r in rows]
            else:
                rows = self._conn.execute(
                    "SELECT id, text, meta, vec FROM ltm WHERE embedder = ?",
                    (self.embedder.name,),
                ).fetchall()
                scored = sorted(((_dot(qvec, _unpack(r["vec"])), r) for r in rows),
                                key=lambda pair: pair[0], reverse=True)[:k]
        return [MemoryHit(score, r["text"], json.loads(r["meta"] or "{}"), r["id"])
                for score, r in scored if score >= min_score]

    def add(self, text: str, meta: dict | None = None) -> int:
        """Store a fact. If an existing one says the same thing, it is replaced
        by the new wording (the newest version wins) and its id is returned. Secrets are
        never stored (``nandi.redact``; the remember tool refuses them before this)."""
        from ..redact import redact
        text = redact(text)
        vec = self.embedder.embed(text)
        same = self._rank(vec, 1, self.embedder.duplicate_floor)
        with self._lock, self._conn:
            if same:
                self._conn.execute("UPDATE ltm SET text = ?, meta = ?, vec = ?, ts = ? WHERE id = ?",
                                   (text, json.dumps(meta or {}), _pack(vec), time.time(), same[0].id))
                return same[0].id
            cur = self._conn.execute(
                "INSERT INTO ltm (text, meta, embedder, vec, ts) VALUES (?, ?, ?, ?, ?)",
                (text, json.dumps(meta or {}), self.embedder.name, _pack(vec), time.time()),
            )
            return int(cur.lastrowid)

    def search(self, query: str, k: int = 4, min_score: float | None = None) -> list[MemoryHit]:
        """Most relevant facts for ``query``. ``min_score`` None uses the
        embedder's own relevance threshold."""
        if min_score is None:
            min_score = self.embedder.recall_floor
        return self._rank(self.embedder.embed_query(query), k, min_score)

    def delete(self, memory_id: int) -> bool:
        with self._lock, self._conn:
            return self._conn.execute("DELETE FROM ltm WHERE id = ?", (memory_id,)).rowcount == 1

    def count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM ltm").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _dot(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0  # different embedder/dim — not comparable
    return sum(x * y for x, y in zip(a, b))
