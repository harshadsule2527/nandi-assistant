"""Long-term memory: a small SQLite-backed vector store.

Stores facts with their embedding and does brute-force cosine search in pure
Python — more than fast enough for a personal assistant's volume. Rows record
which embedder produced them, so switching embedders never compares
incompatible vectors (mismatched rows are simply skipped).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass

from ..logging_setup import get_logger
from .embeddings import Embedder

log = get_logger("leo.memory.ltm")


@dataclass
class MemoryHit:
    score: float
    text: str
    meta: dict
    id: int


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

    def __init__(self, db_path, embedder: Embedder):
        self.embedder = embedder
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript(self._SCHEMA)

    def add(self, text: str, meta: dict | None = None) -> int:
        vec = self.embedder.embed(text)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO ltm (text, meta, embedder, vec, ts) VALUES (?, ?, ?, ?, ?)",
                (text, json.dumps(meta or {}), self.embedder.name, json.dumps(vec), time.time()),
            )
            return int(cur.lastrowid)

    def search(self, query: str, k: int = 4, min_score: float = 0.0) -> list[MemoryHit]:
        qvec = self.embedder.embed(query)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, meta, vec FROM ltm WHERE embedder = ?",
                (self.embedder.name,),
            ).fetchall()

        hits: list[MemoryHit] = []
        for row in rows:
            vec = json.loads(row["vec"])
            score = _dot(qvec, vec)
            if score >= min_score:
                hits.append(MemoryHit(score, row["text"], json.loads(row["meta"] or "{}"), row["id"]))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:k]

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
