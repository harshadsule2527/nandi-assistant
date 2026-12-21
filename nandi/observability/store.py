"""Local telemetry store: finished trace spans and health-check results.

Everything lives in one SQLite file (``[observability] db_path``, default
``data/telemetry.db``), separate from Nandi's main DB so heavy tracing never
contends with conversation writes. Several Nandi processes (service, voice,
notifier) may write at once: WAL mode plus a busy timeout handles that.

Metrics are computed from the spans (count, error rate, latency percentiles
per operation over a time window), so there is one source of truth and no
second pipeline to keep in sync.

The dashboard (Phase 7) reads the same file. For it, every Nandi process also writes:
``events`` (span starts, so "running now" is visible before a span ends, plus state
changes such as a model fallback or the mic reopening), ``logs`` (log records joined to
traces), ``processes`` (one row per process, with a heartbeat), ``capabilities`` (the tools
on offer) and ``resources`` (CPU, memory, GPU, loaded models). Those writes come from
``nandi.observability.events``, through a bounded queue, never from a turn's own thread.
The schema version is kept in ``PRAGMA user_version``.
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

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    kind        TEXT NOT NULL,
    process_id  INTEGER,
    service     TEXT,
    trace_id    TEXT,
    span_id     TEXT,
    parent_id   TEXT,
    name        TEXT,
    status      TEXT,
    summary     TEXT,
    details     TEXT
);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);
CREATE INDEX IF NOT EXISTS events_kind_ts ON events (kind, ts);

CREATE TABLE IF NOT EXISTS logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    level       TEXT NOT NULL,
    levelno     INTEGER NOT NULL,
    logger      TEXT NOT NULL,
    process_id  INTEGER,
    service     TEXT,
    trace_id    TEXT,
    span_id     TEXT,
    message     TEXT NOT NULL,
    exception   TEXT,
    extra       TEXT
);
CREATE INDEX IF NOT EXISTS logs_ts ON logs (ts);
CREATE INDEX IF NOT EXISTS logs_trace ON logs (trace_id);

CREATE TABLE IF NOT EXISTS processes (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    pid            INTEGER NOT NULL,
    service        TEXT NOT NULL,
    command        TEXT,
    host           TEXT,
    version        TEXT,
    started_ts     REAL NOT NULL,
    heartbeat_ts   REAL NOT NULL,
    heartbeat_secs REAL NOT NULL,
    owner          INTEGER NOT NULL DEFAULT 0,
    dropped        INTEGER NOT NULL DEFAULT 0,
    stopped_ts     REAL
);

CREATE TABLE IF NOT EXISTS capabilities (
    name        TEXT PRIMARY KEY,
    description TEXT,
    functions   TEXT NOT NULL,
    confirm     TEXT,
    source      TEXT NOT NULL,
    enabled     INTEGER NOT NULL,
    reason      TEXT,
    updated_ts  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS resources (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    process_id  INTEGER,
    kind        TEXT NOT NULL,
    name        TEXT NOT NULL,
    value       REAL,
    details     TEXT
);
CREATE INDEX IF NOT EXISTS resources_ts ON resources (ts);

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


SCHEMA_VERSION = 2   # 1: spans, health_checks, diagnoses; 2: + events, logs, processes, capabilities, resources

# Row shapes the event writer hands to ``write_batch`` (kept here, next to the tables).
EVENT_COLUMNS = ("ts", "kind", "process_id", "service", "trace_id", "span_id", "parent_id", "name",
                 "status", "summary", "details")
LOG_COLUMNS = ("ts", "level", "levelno", "logger", "process_id", "service", "trace_id", "span_id",
               "message", "exception", "extra")
RESOURCE_COLUMNS = ("ts", "process_id", "kind", "name", "value", "details")


def _insert(table: str, columns: tuple[str, ...]) -> str:
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})"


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
            # Every table is CREATE IF NOT EXISTS, so an older file just gains the new ones;
            # the version says which tables a reader (the dashboard) may expect.
            if self._conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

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
        from ..redact import redact

        rows = [(ts, r.name, r.status, redact(str(r.detail))[:1000], r.duration_ms) for r in results]
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT INTO health_checks (ts, name, status, detail, duration_ms) VALUES (?, ?, ?, ?, ?)",
                rows)

    # -- dashboard data (written by nandi.observability.events) -----------------

    def write_batch(self, events: list[tuple] = (), logs: list[tuple] = (),
                    resources: list[tuple] = (), beats: list[tuple] = ()) -> None:
        """Write one batch from the event writer in a single transaction. ``beats`` are
        (process row id, heartbeat ts, owner, dropped) heartbeat updates."""
        if not (events or logs or resources or beats):
            return
        with self._lock, self._conn:
            if events:
                self._conn.executemany(_insert("events", EVENT_COLUMNS), events)
            if logs:
                self._conn.executemany(_insert("logs", LOG_COLUMNS), logs)
            if resources:
                self._conn.executemany(_insert("resources", RESOURCE_COLUMNS), resources)
            for row_id, ts, owner, dropped in beats:
                self._conn.execute("UPDATE processes SET heartbeat_ts = ?, owner = ?, dropped = ? "
                                   "WHERE id = ?", (ts, int(bool(owner)), int(dropped), row_id))

    def register_process(self, pid: int, service: str, command: str, host: str, version: str,
                         heartbeat_secs: float, now: float | None = None) -> int:
        """Add this process's row (one per start; a pid can be reused). Returns its id."""
        now = time.time() if now is None else now
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO processes (pid, service, command, host, version, started_ts, "
                "heartbeat_ts, heartbeat_secs) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, service, command[:300], host, version, now, now, heartbeat_secs))
            return int(cur.lastrowid)

    def live_processes(self) -> list[sqlite3.Row]:
        """Process rows not marked stopped (a crashed process stays here until its heartbeat
        goes stale; readers judge that)."""
        with self._lock:
            return self._conn.execute("SELECT id, pid, service, heartbeat_ts FROM processes "
                                      "WHERE stopped_ts IS NULL").fetchall()

    def stop_process(self, row_id: int, now: float | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE processes SET stopped_ts = ?, heartbeat_ts = ? WHERE id = ?",
                               (time.time() if now is None else now,) * 2 + (row_id,))

    def replace_capabilities(self, rows: list[dict], now: float | None = None) -> None:
        """Make the capabilities table match ``rows`` (name, description, functions, confirm,
        source, enabled, reason)."""
        now = time.time() if now is None else now
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM capabilities")
            self._conn.executemany(
                "INSERT OR REPLACE INTO capabilities (name, description, functions, confirm, source, "
                "enabled, reason, updated_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(r["name"], r.get("description") or "", json.dumps(r.get("functions") or [],
                                                                     ensure_ascii=False),
                  r.get("confirm"), r.get("source") or "built-in", int(bool(r.get("enabled", True))),
                  r.get("reason"), now) for r in rows])

    # -- diagnoses ---------------------------------------------------------------

    def add_diagnosis(self, d) -> int:
        """Save a ``nandi.health.diagnosis.Diagnosis``; returns its id."""
        from ..redact import redact, redact_value

        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO diagnoses (ts, trigger, source, summary, cause, confidence, fix_steps, "
                "code_change, model, evidence, status, fix_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (d.ts, redact(str(d.trigger)), d.source, redact(str(d.summary)),
                 redact(str(d.cause)), d.confidence,
                 json.dumps(redact_value(d.fix_steps), ensure_ascii=False),
                 redact(str(d.code_change)) if d.code_change else "", d.model,
                 redact(json.dumps(redact_value(d.evidence), default=str, ensure_ascii=False)),
                 d.status, d.fix_ref))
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

    def prune(self, span_days: float, health_days: float, now: float | None = None,
              info_log_days: float | None = None) -> tuple[int, int]:
        """Delete spans, events, logs, resource samples and stopped processes older than
        ``span_days``; health rows and diagnoses older than ``health_days``; and INFO and DEBUG
        log rows older than ``info_log_days`` (default: ``span_days``). Returns (spans, health
        rows) deleted."""
        now = time.time() if now is None else now
        cutoff = now - span_days * 86400
        info_cutoff = now - (span_days if info_log_days is None else info_log_days) * 86400
        with self._lock, self._conn:
            s = self._conn.execute("DELETE FROM spans WHERE start_ts < ?", (cutoff,)).rowcount
            h = self._conn.execute("DELETE FROM health_checks WHERE ts < ?",
                                   (now - health_days * 86400,)).rowcount
            self._conn.execute("DELETE FROM diagnoses WHERE ts < ?", (now - health_days * 86400,))
            self._conn.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
            self._conn.execute("DELETE FROM resources WHERE ts < ?", (cutoff,))
            self._conn.execute("DELETE FROM logs WHERE ts < ? OR (levelno < 30 AND ts < ?)",
                               (cutoff, info_cutoff))
            self._conn.execute(
                "DELETE FROM processes WHERE (stopped_ts IS NOT NULL AND stopped_ts < ?) "
                "OR (stopped_ts IS NULL AND heartbeat_ts < ?)",
                (cutoff, cutoff),
            )
        try:
            with self._lock:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        return s, h

    # -- reads -----------------------------------------------------------------

    def operation_stats(self, window_secs: float, now: float | None = None,
                        prefix: str | None = None) -> list[OperationStats]:
        """Per-operation count, errors and latency over the ``window_secs`` up to ``now``."""
        now = time.time() if now is None else now
        sql = "SELECT name, duration_ms, ok FROM spans WHERE start_ts >= ? AND start_ts <= ?"
        params: list = [now - window_secs, now]
        if prefix:
            sql += " AND name >= ? AND name < ?"
            params += [prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)]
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

    def turn_started(self, since: float, now: float | None = None) -> bool:
        """Whether a Nandi turn started between ``since`` and ``now``, finished or not.

        Spans are stored only when they end, so a turn still waiting on the model is missing
        from ``operation_stats``; its ``span.start`` event (written within a second) isn't.
        """
        now = time.time() if now is None else now
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT 1 FROM events WHERE kind = 'span.start' AND name = 'nandi.turn' "
                    "AND ts >= ? AND ts <= ? LIMIT 1", (since, now)).fetchone()
        except sqlite3.Error:
            return False
        return row is not None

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
