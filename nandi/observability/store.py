"""Local telemetry store: finished trace spans and health-check results.

Everything lives in one SQLite file (``[observability] db_path``, default
``data/telemetry.db``), separate from Nandi's main DB so heavy tracing never
contends with conversation writes. Several Nandi processes (service, voice,
notifier) may write at once: WAL mode plus a busy timeout handles that.

Metrics are computed from the spans (count, error rate, latency percentiles
per operation over a time window), so there is one source of truth and no
second pipeline to keep in sync.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
import threading
import time
from dataclasses import dataclass
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS spans (
    trace_id    TEXT NOT NULL,
    span_id     TEXT NOT NULL,
    parent_id   TEXT,
    name        TEXT NOT NULL,
    service     TEXT,
    start_ts    REAL NOT NULL,
    duration_ms REAL NOT NULL,
    ok          INTEGER NOT NULL,
    error       TEXT,
    attributes  TEXT NOT NULL,
    PRIMARY KEY (trace_id, span_id)
);
CREATE INDEX IF NOT EXISTS spans_start ON spans (start_ts);
CREATE INDEX IF NOT EXISTS spans_name_start ON spans (name, start_ts);

CREATE TABLE IF NOT EXISTS health_checks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    name        TEXT NOT NULL,
    status      TEXT NOT NULL,
    detail      TEXT NOT NULL,
    duration_ms REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS health_ts ON health_checks (ts);

CREATE TABLE IF NOT EXISTS diagnoses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    trigger     TEXT NOT NULL,
    source      TEXT NOT NULL,
    summary     TEXT NOT NULL,
    cause       TEXT NOT NULL,
    confidence  TEXT NOT NULL,
    fix_steps   TEXT NOT NULL,
    code_change TEXT NOT NULL,
    model       TEXT,
    evidence    TEXT NOT NULL,
    status      TEXT NOT NULL,
    fix_ref     TEXT
);
"""


@dataclass
class SpanRecord:
    trace_id: str
    span_id: str
    parent_id: str | None
    name: str
    service: str | None
    start_ts: float          # unix seconds
    duration_ms: float
    ok: bool
    error: str | None
    attributes: dict


@dataclass
class OperationStats:
    name: str
    count: int
    errors: int
    p50_ms: float
    p95_ms: float
    max_ms: float

    @property
    def error_rate(self) -> float:
        return self.errors / self.count if self.count else 0.0


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    # statistics.quantiles needs n>=2; "inclusive" keeps results inside the data range.
    cuts = statistics.quantiles(sorted_vals, n=100, method="inclusive")
    return cuts[max(0, min(98, round(q * 100) - 1))]


class TelemetryStore:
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

    # -- writes ----------------------------------------------------------------

    def add_spans(self, spans: list[SpanRecord]) -> None:
        if not spans:
            return
        rows = [(s.trace_id, s.span_id, s.parent_id, s.name, s.service, s.start_ts, s.duration_ms,
                 int(s.ok), (s.error or None) and s.error[:2000],
                 json.dumps(s.attributes, default=str, ensure_ascii=False)) for s in spans]
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO spans (trace_id, span_id, parent_id, name, service, start_ts, "
                "duration_ms, ok, error, attributes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)

    def add_health(self, ts: float, results) -> None:
        """Record one health run (``results``: objects with name/status/detail/duration_ms)."""
        rows = [(ts, r.name, r.status, r.detail[:1000], r.duration_ms) for r in results]
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT INTO health_checks (ts, name, status, detail, duration_ms) VALUES (?, ?, ?, ?, ?)",
                rows)

    # -- diagnoses ---------------------------------------------------------------

    def add_diagnosis(self, d) -> int:
        """Save a ``nandi.health.diagnosis.Diagnosis``; returns its id."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO diagnoses (ts, trigger, source, summary, cause, confidence, fix_steps, "
                "code_change, model, evidence, status, fix_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (d.ts, d.trigger, d.source, d.summary, d.cause, d.confidence,
                 json.dumps(d.fix_steps, ensure_ascii=False), d.code_change, d.model,
                 json.dumps(d.evidence, default=str, ensure_ascii=False), d.status, d.fix_ref))
            return int(cur.lastrowid)

    def set_diagnosis_status(self, diag_id: int, status: str, fix_ref: str | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE diagnoses SET status = ?, fix_ref = COALESCE(?, fix_ref) "
                               "WHERE id = ?", (status, fix_ref, diag_id))

    def diagnoses(self, limit: int = 20) -> list:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM diagnoses ORDER BY id DESC LIMIT ?",
                                      (limit,)).fetchall()
        return [self._diagnosis(r) for r in rows]

    def get_diagnosis(self, diag_id: int):
        with self._lock:
            row = self._conn.execute("SELECT * FROM diagnoses WHERE id = ?", (diag_id,)).fetchone()
        return self._diagnosis(row) if row else None

    @staticmethod
    def _diagnosis(r: sqlite3.Row):
        from ..health.diagnosis import Diagnosis

        return Diagnosis(id=r["id"], ts=r["ts"], trigger=r["trigger"], source=r["source"],
                         summary=r["summary"], cause=r["cause"], confidence=r["confidence"],
                         fix_steps=json.loads(r["fix_steps"] or "[]"), code_change=r["code_change"],
                         model=r["model"], evidence=json.loads(r["evidence"] or "{}"),
                         status=r["status"], fix_ref=r["fix_ref"])

    def prune(self, span_days: float, health_days: float, now: float | None = None) -> tuple[int, int]:
        """Delete spans older than ``span_days`` and health rows and diagnoses older than
        ``health_days``. Returns (spans, health rows) deleted."""
        now = time.time() if now is None else now
        with self._lock, self._conn:
            s = self._conn.execute("DELETE FROM spans WHERE start_ts < ?",
                                   (now - span_days * 86400,)).rowcount
            h = self._conn.execute("DELETE FROM health_checks WHERE ts < ?",
                                   (now - health_days * 86400,)).rowcount
            self._conn.execute("DELETE FROM diagnoses WHERE ts < ?", (now - health_days * 86400,))
        return s, h

    # -- reads -----------------------------------------------------------------

    def operation_stats(self, window_secs: float, now: float | None = None,
                        prefix: str | None = None) -> list[OperationStats]:
        """Per-operation count, errors and latency over the ``window_secs`` up to ``now``."""
        now = time.time() if now is None else now
        sql = "SELECT name, duration_ms, ok FROM spans WHERE start_ts >= ? AND start_ts <= ?"
        params: list = [now - window_secs, now]
        if prefix:
            sql += " AND substr(name, 1, ?) = ?"
            params += [len(prefix), prefix]
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        by_name: dict[str, list[tuple[float, int]]] = {}
        for r in rows:
            by_name.setdefault(r["name"], []).append((r["duration_ms"], r["ok"]))
        out = []
        for name, vals in by_name.items():
            durs = sorted(d for d, _ in vals)
            out.append(OperationStats(name=name, count=len(vals),
                                      errors=sum(1 for _, ok in vals if not ok),
                                      p50_ms=_percentile(durs, 0.50), p95_ms=_percentile(durs, 0.95),
                                      max_ms=durs[-1]))
        return sorted(out, key=lambda s: (-s.count, s.name))

    def attribute_values(self, name: str, attribute: str, window_secs: float,
                         now: float | None = None) -> list[float]:
        """Numeric values of one span attribute (e.g. ``nandi.first_chunk_ms`` of
        ``nandi.turn``) over the ``window_secs`` up to ``now``, sorted."""
        now = time.time() if now is None else now
        path = '$."' + attribute.replace('"', "") + '"'
        with self._lock:
            rows = self._conn.execute(
                "SELECT json_extract(attributes, ?) AS v FROM spans "
                "WHERE name = ? AND start_ts >= ? AND start_ts <= ? AND v IS NOT NULL",
                (path, name, now - window_secs, now)).fetchall()
        return sorted(float(r["v"]) for r in rows)

    @staticmethod
    def percentile(sorted_vals: list[float], q: float) -> float:
        return _percentile(sorted_vals, q)

    def recent_errors(self, limit: int = 20, since: float | None = None) -> list[SpanRecord]:
        sql = "SELECT * FROM spans WHERE ok = 0"
        params: list = []
        if since is not None:
            sql += " AND start_ts >= ?"
            params.append(since)
        sql += " ORDER BY start_ts DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._span(r) for r in rows]

    def trace(self, trace_id: str) -> list[SpanRecord]:
        """All spans of one trace, oldest first."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM spans WHERE trace_id = ? ORDER BY start_ts",
                                      (trace_id,)).fetchall()
        return [self._span(r) for r in rows]

    def latest_health(self) -> list[sqlite3.Row]:
        """The most recent result of every check name."""
        with self._lock:
            return self._conn.execute(
                "SELECT h.* FROM health_checks h JOIN ("
                "  SELECT name, MAX(id) AS id FROM health_checks GROUP BY name"
                ") latest ON latest.id = h.id ORDER BY h.name").fetchall()

    @staticmethod
    def _span(r: sqlite3.Row) -> SpanRecord:
        return SpanRecord(trace_id=r["trace_id"], span_id=r["span_id"], parent_id=r["parent_id"],
                          name=r["name"], service=r["service"], start_ts=r["start_ts"],
                          duration_ms=r["duration_ms"], ok=bool(r["ok"]), error=r["error"],
                          attributes=json.loads(r["attributes"] or "{}"))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
