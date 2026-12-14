"""The research agent's records: what it has already looked at, its proposals, and its
runs. One SQLite file (``[research] db_path``, default ``data/research.db``)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
    key      TEXT PRIMARY KEY,
    ts       REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS proposals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    finding     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    relevant    INTEGER NOT NULL,
    importance  TEXT NOT NULL,
    summary     TEXT NOT NULL,
    impact      TEXT NOT NULL,
    steps       TEXT NOT NULL,
    code_change TEXT NOT NULL,
    model       TEXT,
    data        TEXT NOT NULL,
    status      TEXT NOT NULL,
    fix_ref     TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    fetched   INTEGER NOT NULL,
    found     INTEGER NOT NULL,
    proposals INTEGER NOT NULL,
    note      TEXT NOT NULL
);
"""

IMPORTANCE = ("low", "medium", "high")


@dataclass
class Proposal:
    finding: str                   # the Finding key it came from
    kind: str                      # package | feed
    title: str
    url: str
    relevant: bool
    importance: str                # low | medium | high
    summary: str                   # what changed
    impact: str                    # what it means for Nandi
    steps: list[str] = field(default_factory=list)   # for you to do (upgrade commands, settings)
    code_change: str = ""          # a change to Nandi's code the coding agent could make
    model: str | None = None
    data: dict = field(default_factory=dict)          # the finding (package, versions, files...)
    ts: float = field(default_factory=time.time)
    id: int | None = None
    status: str = "open"           # open | done | dismissed | fix_started | fix_done | fix_failed
    fix_ref: str | None = None


class ResearchStore:
    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=10000")
            self._conn.executescript(_SCHEMA)

    def seen(self, key: str) -> bool:
        with self._lock:
            return self._conn.execute("SELECT 1 FROM seen WHERE key = ?", (key,)).fetchone() is not None

    def mark_seen(self, key: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT OR IGNORE INTO seen (key, ts) VALUES (?, ?)", (key, time.time()))

    def add_proposal(self, p: Proposal) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO proposals (ts, finding, kind, title, url, relevant, importance, summary, "
                "impact, steps, code_change, model, data, status, fix_ref) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (p.ts, p.finding, p.kind, p.title, p.url, int(p.relevant), p.importance, p.summary,
                 p.impact, json.dumps(p.steps, ensure_ascii=False), p.code_change, p.model,
                 json.dumps(p.data, default=str, ensure_ascii=False), p.status, p.fix_ref))
            self._conn.execute("INSERT OR IGNORE INTO seen (key, ts) VALUES (?, ?)", (p.finding, p.ts))
            return int(cur.lastrowid)

    def set_status(self, pid: int, status: str, fix_ref: str | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE proposals SET status = ?, fix_ref = COALESCE(?, fix_ref) "
                               "WHERE id = ?", (status, fix_ref, pid))

    def get(self, pid: int) -> Proposal | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
        return self._proposal(row) if row else None

    def proposals(self, *, include_all: bool = False, limit: int = 50) -> list[Proposal]:
        """Newest first. By default only relevant ones that are still open."""
        where = "" if include_all else "WHERE relevant = 1 AND status IN ('open', 'fix_failed')"
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM proposals {where} ORDER BY id DESC LIMIT ?",
                                      (limit,)).fetchall()
        return [self._proposal(r) for r in rows]

    def add_run(self, fetched: int, found: int, proposals: int, note: str = "") -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO runs (ts, fetched, found, proposals, note) "
                               "VALUES (?, ?, ?, ?, ?)", (time.time(), fetched, found, proposals, note))

    def last_run(self) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()

    @staticmethod
    def _proposal(r: sqlite3.Row) -> Proposal:
        return Proposal(id=r["id"], ts=r["ts"], finding=r["finding"], kind=r["kind"], title=r["title"],
                        url=r["url"], relevant=bool(r["relevant"]), importance=r["importance"],
                        summary=r["summary"], impact=r["impact"], steps=json.loads(r["steps"] or "[]"),
                        code_change=r["code_change"], model=r["model"],
                        data=json.loads(r["data"] or "{}"), status=r["status"], fix_ref=r["fix_ref"])

    def close(self) -> None:
        with self._lock:
            self._conn.close()
