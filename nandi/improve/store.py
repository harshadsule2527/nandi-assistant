"""Self-improvement records: candidates, their trials, adoptions, and your own test cases.

One SQLite file (``[improve] db_path``, default ``data/improve.db``).

A candidate's life::

    new -> (trial) -> rejected | proposed | waiting | staged
    proposed -> (you: nandi improve adopt) -> staged
    staged -> (switchover) -> adopted -> kept | rolled_back
    staged -> stale (the code or packages changed since the trial: tried again later)
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    key         TEXT NOT NULL UNIQUE,
    kind        TEXT NOT NULL,
    origin      TEXT NOT NULL,
    title       TEXT NOT NULL,
    spec        TEXT NOT NULL,
    from_web    INTEGER NOT NULL,
    owner_reason TEXT,
    status      TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    attempts    INTEGER NOT NULL DEFAULT 0,
    next_try    REAL NOT NULL DEFAULT 0,
    created     REAL NOT NULL,
    updated     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS trials (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL,
    ts           REAL NOT NULL,
    seconds      REAL NOT NULL,
    tests_ok     INTEGER,
    baseline     TEXT,
    result       TEXT,
    verdict      TEXT,
    decision     TEXT NOT NULL,
    reason       TEXT NOT NULL,
    changes      TEXT NOT NULL,
    pre          TEXT NOT NULL,
    workdir      TEXT
);
CREATE TABLE IF NOT EXISTS adoptions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id    INTEGER NOT NULL,
    trial_id        INTEGER NOT NULL,
    status          TEXT NOT NULL,
    staged_ts       REAL NOT NULL,
    applied_ts      REAL,
    probation_until REAL,
    backup_dir      TEXT,
    applied         TEXT NOT NULL DEFAULT '{}',
    reason          TEXT NOT NULL DEFAULT '',
    done_ts         REAL
);
CREATE TABLE IF NOT EXISTS cases (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL NOT NULL,
    session  TEXT NOT NULL,
    say      TEXT NOT NULL,
    did      TEXT NOT NULL,
    followup TEXT NOT NULL,
    status   TEXT NOT NULL,
    UNIQUE (session, ts)
);
CREATE TABLE IF NOT EXISTS runs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL NOT NULL,
    trials  INTEGER NOT NULL,
    note    TEXT NOT NULL,
    kind    TEXT NOT NULL DEFAULT 'daily'   -- daily | mistakes (an idle-gap run)
);
"""

# Candidate statuses that end its story (never tried again).
FINAL = ("rejected", "kept", "rolled_back", "dismissed")


@dataclass
class Candidate:
    key: str                     # unique: "package:<name>:<version>", "setting:<key>=<value>"...
    kind: str                    # package | setting | code
    origin: str                  # research | discovery | explore | diagnosis | manual
    title: str
    spec: dict = field(default_factory=dict)
    from_web: bool = False       # built from text fetched online (never adopted without you)
    owner_reason: str | None = None   # why only you may adopt it (None: Nandi may, by level)
    status: str = "new"
    note: str = ""
    attempts: int = 0
    next_try: float = 0.0
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    id: int | None = None


@dataclass
class Trial:
    candidate_id: int
    decision: str                # adopt | propose | reject | wait | error
    reason: str
    seconds: float = 0.0
    tests_ok: bool | None = None
    baseline: dict | None = None
    result: dict | None = None
    verdict: dict | None = None
    changes: dict = field(default_factory=dict)   # what adopting does (files, packages, setting)
    pre: dict = field(default_factory=dict)       # what the live state must still be to adopt
    workdir: str | None = None
    ts: float = field(default_factory=time.time)
    id: int | None = None
    retry_at: float | None = None                 # decision "wait": when to try again (not stored)
    stopped: bool = False                         # stopped part-way: you talked to Nandi, or it
                                                  # exited (not stored); the run doesn't count


@dataclass
class Adoption:
    candidate_id: int
    trial_id: int
    status: str                  # staged | applied | rollback_pending | kept | rolled_back | stale | failed
    staged_ts: float = field(default_factory=time.time)
    applied_ts: float | None = None
    probation_until: float | None = None
    backup_dir: str | None = None
    applied: dict = field(default_factory=dict)   # what was actually done (for the undo)
    reason: str = ""
    done_ts: float | None = None
    id: int | None = None


@dataclass
class Case:
    session: str
    say: str                     # what you asked
    did: str                     # what Nandi answered
    followup: str                # your correction
    ts: float
    status: str = "new"          # new | added | skipped
    id: int | None = None


class ImproveStore:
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
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(runs)")}
            if "kind" not in cols:   # databases from before idle-gap runs
                self._conn.execute("ALTER TABLE runs ADD COLUMN kind TEXT NOT NULL DEFAULT 'daily'")

    # -- candidates ------------------------------------------------------------------

    def add_candidate(self, c: Candidate) -> int | None:
        """Insert a new candidate; None when one with the same key exists already."""
        now = time.time()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO candidates (key, kind, origin, title, spec, from_web, "
                "owner_reason, status, note, attempts, next_try, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (c.key, c.kind, c.origin, c.title, json.dumps(c.spec, default=str),
                 int(c.from_web), c.owner_reason, c.status, c.note, c.attempts, c.next_try, now, now))
            return int(cur.lastrowid) if cur.rowcount else None

    def update_candidate(self, cid: int, **fields) -> None:
        if not fields:
            return
        if "spec" in fields:
            fields["spec"] = json.dumps(fields["spec"], default=str)
        fields["updated"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE candidates SET {cols} WHERE id = ?", (*fields.values(), cid))

    def candidate(self, cid: int) -> Candidate | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM candidates WHERE id = ?", (cid,)).fetchone()
        return self._candidate(row) if row else None

    def candidate_by_key(self, key: str) -> Candidate | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM candidates WHERE key = ?", (key,)).fetchone()
        return self._candidate(row) if row else None

    def candidates(self, statuses: tuple[str, ...] | None = None, limit: int = 100) -> list[Candidate]:
        sql, params = "SELECT * FROM candidates", []
        if statuses:
            sql += f" WHERE status IN ({','.join('?' * len(statuses))})"
            params += list(statuses)
        sql += " ORDER BY id DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, (*params, limit)).fetchall()
        return [self._candidate(r) for r in rows]

    def recover_interrupted(self) -> int:
        """Candidates left "trialing" by a Nandi that stopped mid-trial: try them again. Call it
        holding the cycle lock (then no trial is running anywhere)."""
        with self._lock, self._conn:
            return self._conn.execute(
                "UPDATE candidates SET status = 'waiting', next_try = 0, updated = ?, "
                "note = 'Nandi stopped during its trial; tried again' WHERE status = 'trialing'",
                (time.time(),)).rowcount

    def due(self, now: float) -> list[Candidate]:
        """Candidates to try next, oldest first: new ones, and waiting/stale ones whose time came."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM candidates WHERE status IN ('new', 'waiting', 'stale', 'error') "
                "AND next_try <= ? ORDER BY id", (now,)).fetchall()
        return [self._candidate(r) for r in rows]

    @staticmethod
    def _candidate(r: sqlite3.Row) -> Candidate:
        return Candidate(id=r["id"], key=r["key"], kind=r["kind"], origin=r["origin"],
                         title=r["title"], spec=json.loads(r["spec"] or "{}"),
                         from_web=bool(r["from_web"]), owner_reason=r["owner_reason"],
                         status=r["status"], note=r["note"], attempts=r["attempts"],
                         next_try=r["next_try"], created=r["created"], updated=r["updated"])

    # -- trials ------------------------------------------------------------------------

    def add_trial(self, t: Trial) -> int:
        dump = lambda v: None if v is None else json.dumps(v, default=str)  # noqa: E731
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO trials (candidate_id, ts, seconds, tests_ok, baseline, result, verdict, "
                "decision, reason, changes, pre, workdir) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (t.candidate_id, t.ts, t.seconds, None if t.tests_ok is None else int(t.tests_ok),
                 dump(t.baseline), dump(t.result), dump(t.verdict), t.decision, t.reason,
                 json.dumps(t.changes, default=str), json.dumps(t.pre, default=str), t.workdir))
            return int(cur.lastrowid)

    def trial(self, tid: int) -> Trial | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM trials WHERE id = ?", (tid,)).fetchone()
        return self._trial(row) if row else None

    def trials_for(self, cid: int) -> list[Trial]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM trials WHERE candidate_id = ? ORDER BY id DESC",
                                      (cid,)).fetchall()
        return [self._trial(r) for r in rows]

    @staticmethod
    def _trial(r: sqlite3.Row) -> Trial:
        load = lambda v: None if v is None else json.loads(v)  # noqa: E731
        return Trial(id=r["id"], candidate_id=r["candidate_id"], ts=r["ts"], seconds=r["seconds"],
                     tests_ok=None if r["tests_ok"] is None else bool(r["tests_ok"]),
                     baseline=load(r["baseline"]), result=load(r["result"]),
                     verdict=load(r["verdict"]), decision=r["decision"], reason=r["reason"],
                     changes=json.loads(r["changes"]), pre=json.loads(r["pre"]), workdir=r["workdir"])

    # -- adoptions ---------------------------------------------------------------------

    def add_adoption(self, a: Adoption) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO adoptions (candidate_id, trial_id, status, staged_ts, applied_ts, "
                "probation_until, backup_dir, applied, reason, done_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (a.candidate_id, a.trial_id, a.status, a.staged_ts, a.applied_ts, a.probation_until,
                 a.backup_dir, json.dumps(a.applied, default=str), a.reason, a.done_ts))
            return int(cur.lastrowid)

    def update_adoption(self, aid: int, **fields) -> None:
        if "applied" in fields:
            fields["applied"] = json.dumps(fields["applied"], default=str)
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE adoptions SET {cols} WHERE id = ?", (*fields.values(), aid))

    def adoption(self, aid: int) -> Adoption | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM adoptions WHERE id = ?", (aid,)).fetchone()
        return self._adoption(row) if row else None

    def adoptions(self, statuses: tuple[str, ...] | None = None, limit: int = 50) -> list[Adoption]:
        sql, params = "SELECT * FROM adoptions", []
        if statuses:
            sql += f" WHERE status IN ({','.join('?' * len(statuses))})"
            params += list(statuses)
        sql += " ORDER BY id DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, (*params, limit)).fetchall()
        return [self._adoption(r) for r in rows]

    def adoption_for(self, cid: int) -> Adoption | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM adoptions WHERE candidate_id = ? ORDER BY id DESC "
                                     "LIMIT 1", (cid,)).fetchone()
        return self._adoption(row) if row else None

    @staticmethod
    def _adoption(r: sqlite3.Row) -> Adoption:
        return Adoption(id=r["id"], candidate_id=r["candidate_id"], trial_id=r["trial_id"],
                        status=r["status"], staged_ts=r["staged_ts"], applied_ts=r["applied_ts"],
                        probation_until=r["probation_until"], backup_dir=r["backup_dir"],
                        applied=json.loads(r["applied"] or "{}"), reason=r["reason"],
                        done_ts=r["done_ts"])

    # -- your own cases ------------------------------------------------------------------

    def add_case(self, c: Case) -> int | None:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO cases (ts, session, say, did, followup, status) "
                "VALUES (?, ?, ?, ?, ?, ?)", (c.ts, c.session, c.say, c.did, c.followup, c.status))
            return int(cur.lastrowid) if cur.rowcount else None

    def cases(self, status: str | None = "new", limit: int = 100) -> list[Case]:
        sql, params = "SELECT * FROM cases", []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY id LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, (*params, limit)).fetchall()
        return [self._case(r) for r in rows]

    def case(self, case_id: int) -> Case | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return self._case(row) if row else None

    @staticmethod
    def _case(r: sqlite3.Row) -> Case:
        return Case(id=r["id"], ts=r["ts"], session=r["session"], say=r["say"], did=r["did"],
                    followup=r["followup"], status=r["status"])

    def set_case_status(self, case_id: int, status: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE cases SET status = ? WHERE id = ?", (status, case_id))

    def last_case_ts(self) -> float:
        with self._lock:
            row = self._conn.execute("SELECT MAX(ts) AS ts FROM cases").fetchone()
        return float(row["ts"] or 0)

    # -- runs ------------------------------------------------------------------------------

    def add_run(self, trials: int, note: str = "", kind: str = "daily") -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO runs (ts, trials, note, kind) VALUES (?, ?, ?, ?)",
                               (time.time(), trials, note, kind))

    def last_run(self, kind: str | None = "daily") -> sqlite3.Row | None:
        """The latest run of ``kind`` (None: of any kind)."""
        sql, params = "SELECT * FROM runs", ()
        if kind is not None:
            sql, params = sql + " WHERE kind = ?", (kind,)
        with self._lock:
            return self._conn.execute(sql + " ORDER BY id DESC LIMIT 1", params).fetchone()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
