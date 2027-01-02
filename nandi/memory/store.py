"""SQLite-backed conversation memory.

Phase 1 provides short-term memory: per-session message history used to build
conversation context. A semantic (vector) long-term store is added later.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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
CREATE TABLE IF NOT EXISTS reply_preferences (
    session TEXT NOT NULL,
    setting TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY(session, setting)
);
CREATE TABLE IF NOT EXISTS personal_memory (
    session TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    entries TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS document_access (
    session TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    entries TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS draft_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    body TEXT NOT NULL,
    operation TEXT NOT NULL,
    created REAL NOT NULL,
    UNIQUE(session, name, version)
);
CREATE TABLE IF NOT EXISTS meeting_prep (
    session TEXT NOT NULL,
    starts REAL NOT NULL,
    revision INTEGER NOT NULL,
    draft_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    calendar_key TEXT NOT NULL,
    source_revision INTEGER,
    lead INTEGER,
    reminder_id INTEGER,
    completed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(session, starts)
);
CREATE TABLE IF NOT EXISTS project_state (
    session TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    active TEXT,
    projects TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_check_in (
    session TEXT PRIMARY KEY,
    last_day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS smart_check_in (
    session TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_context (
    session TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plan_jobs (
    session TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    due REAL,
    state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plan_jobs_due ON plan_jobs(due);
CREATE TABLE IF NOT EXISTS workflows (
    session TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS routine_settings (
    session TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL,
    revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS routine_days (
    session TEXT NOT NULL,
    day TEXT NOT NULL,
    activity TEXT NOT NULL CHECK(activity IN ('brief', 'focus', 'next', 'progress')),
    slot INTEGER NOT NULL CHECK(slot BETWEEN 0 AND 11),
    PRIMARY KEY(session, day, activity)
);
"""

ROUTINE_DAYS = 28


@dataclass(frozen=True)
class WorkSnapshot:
    revision: int
    state: dict
    project_revision: int
    active: str | None
    projects: dict

    @property
    def version(self):
        return self.revision, self.project_revision

    def subject(self, state: dict) -> str:
        if "project" not in state:
            return state.get("topic", "")
        project = self.projects[state["project"]]
        task = project["tasks"][state["index"]]
        return f'{project["name"]}, {task["text"]}'


def _first_day(today: date) -> str:
    return (today - timedelta(days=ROUTINE_DAYS - 1)).isoformat()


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
            self._conn.execute("DELETE FROM routine_days WHERE day < ?", (_first_day(date.today()),))

    def add(self, session: str, role: str, content: str) -> None:
        # A key or password you said is used for this turn, but not kept: what's stored (and
        # put back in front of the model in later turns) has it as [REDACTED] (nandi.redact).
        from ..redact import redact
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO messages (session, role, content, ts) VALUES (?, ?, ?, ?)",
                (session, role, redact(content), time.time()),
            )

    def add_exchange(self, session: str, question: str, reply: str) -> int:
        """Save a contiguous redacted pair and return its assistant message id."""
        from ..redact import redact
        with self._lock, self._conn:
            for role, text in (("user", question), ("assistant", reply)):
                row = self._conn.execute(
                    "INSERT INTO messages (session,role,content,ts) VALUES (?,?,?,?)",
                    (session, role, redact(text), time.time()))
            return row.lastrowid

    def exchange_at(self, session: str, reply_id: int, limit: int) -> list[Message]:
        """A cleared, replaced or out-of-window exchange can never be resumed."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,role,content FROM messages WHERE session=? ORDER BY id DESC LIMIT ?",
                (session, max(0, limit))).fetchall()
        for reply, question in zip(rows, rows[1:]):
            if (reply["id"] == reply_id and reply["role"] == "assistant"
                    and question["id"] == reply_id - 1 and question["role"] == "user"):
                return [Message(m["role"], m["content"]) for m in (question, reply)]
        return []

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

    def reply_preferences(self, session: str) -> dict[str, str]:
        with self._lock:
            return dict(self._conn.execute(
                "SELECT setting, value FROM reply_preferences WHERE session = ?", (session,)))

    def set_reply_preference(self, session: str, setting: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO reply_preferences(session, setting, value) VALUES (?, ?, ?)",
                (session, setting, value))

    def reset_reply_preferences(self, session: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM reply_preferences WHERE session = ?", (session,))

    def routine_settings(self, session: str) -> tuple[bool, int]:
        with self._lock:
            row = self._conn.execute(
                "SELECT enabled,revision FROM routine_settings WHERE session=?", (session,)).fetchone()
        return (bool(row[0]), row[1]) if row else (False, 0)

    def change_routines(self, session: str, revision: int, op: str) -> bool:
        """Reject stale confirmations, including a pending enable after another client erased data."""
        if op not in {"enable", "pause", "forget"}:
            raise ValueError("Unknown routine setting")
        with self._lock, self._conn:
            enabled = int(op == "enable")
            if revision == 0:
                changed = self._conn.execute(
                    "INSERT OR IGNORE INTO routine_settings(session,enabled,revision) VALUES (?,?,1)",
                    (session, enabled))
            else:
                changed = self._conn.execute(
                    "UPDATE routine_settings SET enabled=?,revision=revision+1 WHERE session=? AND revision=?",
                    (enabled, session, revision))
            if not changed.rowcount:
                return False
            if op == "forget":
                self._conn.execute("DELETE FROM routine_days WHERE session=?", (session,))
            return True

    def observe_routine(self, session: str, activity: str, now: datetime) -> None:
        """One coarse first-use slot per local day. No prompt, task, project or exact timestamp."""
        enabled, revision = self.routine_settings(session)
        if not enabled:
            return
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM routine_days WHERE session=? AND day < ?",
                               (session, _first_day(now.date())))
            self._conn.execute(
                "INSERT INTO routine_days(session,day,activity,slot) "
                "SELECT session,?,?,? FROM routine_settings WHERE session=? AND enabled=1 AND revision=? "
                "ON CONFLICT(session,day,activity) DO NOTHING",
                (now.date().isoformat(), activity, now.hour // 2, session, revision))

    def routine_counts(self, session: str, today: date, *, review=False) -> list[sqlite3.Row]:
        """Paused observations can only be read during explicit review."""
        with self._lock:
            return self._conn.execute(
                "SELECT activity,slot,COUNT(*) AS days FROM routine_days JOIN routine_settings USING(session) "
                "WHERE session=? AND day BETWEEN ? AND ? AND (enabled=1 OR ?) "
                "GROUP BY activity,slot ORDER BY activity,days DESC,slot",
                (session, _first_day(today), today.isoformat(), int(review))).fetchall()

    def claim_check_in(self, session: str, day: str) -> bool:
        """Atomically claim a local ISO date, retaining no priority or notification text."""
        with self._lock, self._conn:
            return self._claim_day(session, day)

    def _claim_day(self, session, day):
        change = self._conn.execute(
            "INSERT INTO daily_check_in(session,last_day) VALUES (?,?) "
            "ON CONFLICT(session) DO UPDATE SET last_day=excluded.last_day "
            "WHERE daily_check_in.last_day < excluded.last_day", (session, day))
        return change.rowcount == 1

    def smart_check_in(self, session: str) -> tuple[int, dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT revision,state FROM smart_check_in WHERE session=?", (session,)).fetchone()
        return (row[0], json.loads(row[1])) if row else (0, {})

    def save_smart_check_in(self, session, revision, state, *, work_version=None, personal_revision=None,
                            routine_revision=None):
        """A notification and its daily limit commit together, even across processes."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute(
                "SELECT revision FROM smart_check_in WHERE session=?", (session,)).fetchone()
            if (row[0] if row else 0) != revision:
                return False
            if work_version is not None:
                if self._work_version(session) != work_version:
                    return False
                if routine_revision is not None:
                    routine = self._conn.execute(
                        "SELECT enabled,revision FROM routine_settings WHERE session=?", (session,)).fetchone()
                    if not routine or tuple(routine) != (1, routine_revision):
                        return False
                if personal_revision is not None:
                    current = self._conn.execute(
                        "SELECT revision FROM personal_memory WHERE session=?", (session,)).fetchone()
                    if (current[0] if current else 0) != personal_revision:
                        return False
                if self._conn.execute(
                        "SELECT 1 FROM reply_preferences WHERE session=? AND setting='suggestions' "
                        "AND value='requested'", (session,)).fetchone():
                    return False
                if not self._claim_day(session, state["day"]):
                    return False
            self._conn.execute("INSERT OR REPLACE INTO smart_check_in(session,revision,state) VALUES (?,?,?)",
                               (session, revision + 1, json.dumps(state)))
            return True

    def open_personal_kinds(self, session: str) -> tuple[int, set[str]]:
        """The background job gets a revision and categories only, never names, IDs or notes."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT p.revision, json_extract(e.value, '$.kind') "
                "FROM personal_memory p LEFT JOIN json_each(p.entries) e "
                "ON json_extract(e.value, '$.kind') IN ('commitment','goal') "
                "AND NOT COALESCE(json_extract(e.value, '$.done'), 0) WHERE p.session=?",
                (session,)).fetchall()
        return (rows[0][0] if rows else 0), {row[1] for row in rows if row[1]}

    def personal_state(self, session: str) -> tuple[int, dict]:
        """Read one session's structured records independently of chat and semantic recall."""
        with self._lock:
            row = self._conn.execute(
                "SELECT revision, entries FROM personal_memory WHERE session=?", (session,)
            ).fetchone()
        return (row[0], json.loads(row[1])) if row else (0, {})

    def save_personal(self, session: str, revision: int, entries: dict) -> bool:
        """Commit only the reviewed snapshot. Keep the revision even after clearing."""
        data = json.dumps(entries, ensure_ascii=False)
        with self._lock, self._conn:
            if revision == 0:
                changed = self._conn.execute(
                    "INSERT OR IGNORE INTO personal_memory(session,revision,entries) VALUES (?,1,?)",
                    (session, data))
            else:
                changed = self._conn.execute(
                    "UPDATE personal_memory SET revision=revision+1, entries=? WHERE session=? AND revision=?",
                    (data, session, revision))
            return changed.rowcount == 1

    def draft(self, session, name, version=None):
        """One immutable draft snapshot. The id stays unique even after delete and recreate."""
        with self._lock:
            query = "SELECT id,version,body FROM draft_versions WHERE session=? AND name=?"
            if version is None:
                return self._conn.execute(query + " ORDER BY version DESC LIMIT 1", (session, name)).fetchone()
            return self._conn.execute(query + " AND version=?", (session, name, version)).fetchone()

    def draft_summary(self, session, name=None):
        with self._lock:
            if name is None:
                return self._conn.execute(
                    "SELECT name,MAX(version) FROM draft_versions WHERE session=? GROUP BY name ORDER BY name",
                    (session,)).fetchall()
            return self._conn.execute(
                "SELECT version,operation,created FROM draft_versions WHERE session=? AND name=? "
                "ORDER BY version DESC LIMIT 10", (session, name)).fetchall()

    def save_draft(self, session, name, expected_id, operation, body, *, source_revision=None, plan_revision=None):
        """Return the verified insert id, True for deletion or False on a stale review."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if source_revision is not None:
                source = self._conn.execute("SELECT revision FROM document_access WHERE session=?", (session,)).fetchone()
                if not source or source[0] != source_revision:
                    return False
            if plan_revision is not None:
                plan = self._conn.execute("SELECT revision FROM project_state WHERE session=?", (session,)).fetchone()
                if not plan or plan[0] != plan_revision:
                    return False
            head = ("SELECT id,version,body FROM draft_versions WHERE session=? AND name=? "
                    "ORDER BY version DESC LIMIT 1")
            previous = self._conn.execute(head, (session, name)).fetchone()
            if (previous[0] if previous else None) != expected_id:
                return False
            if operation == "delete":
                if not previous:
                    return False
                self._conn.execute("DELETE FROM draft_versions WHERE session=? AND name=?", (session, name))
                if self._conn.execute(head, (session, name)).fetchone():
                    raise sqlite3.IntegrityError("Draft deletion verification failed")
                return True
            version = previous[1] + 1 if previous else 1
            return self._insert_draft(session, name, version, body, operation)

    def _insert_draft(self, session, name, version, body, operation):
        cursor = self._conn.execute(
            "INSERT INTO draft_versions(session,name,version,body,operation,created) VALUES (?,?,?,?,?,?)",
            (session, name, version, body, operation, time.time()))
        saved = self._conn.execute("SELECT id,version,body FROM draft_versions WHERE session=? AND name=? "
                                   "ORDER BY version DESC LIMIT 1", (session, name)).fetchone()
        if not saved or tuple(saved) != (cursor.lastrowid, version, body):
            raise sqlite3.IntegrityError("Draft verification failed")
        return cursor.lastrowid

    def meeting_preps(self, session, after):
        """A meeting checklist is separate from the user's active project and focus timer."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM meeting_prep WHERE session=? AND starts>? ORDER BY starts",
                                      (session, after))
            return [dict(row) for row in rows]

    def save_meeting(self, session, starts, name, body, calendar_key, source_revision, lead):
        """Commit the reviewed draft and its progress record together, or neither."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if source_revision is not None:
                row = self._conn.execute("SELECT revision FROM document_access WHERE session=?", (session,)).fetchone()
                if not row or row[0] != source_revision:
                    return False
            if (self._conn.execute("SELECT 1 FROM meeting_prep WHERE session=? AND starts=?", (session, starts)).fetchone()
                    or self._conn.execute("SELECT 1 FROM draft_versions WHERE session=? AND name=?", (session, name)).fetchone()):
                return False
            draft_id = self._insert_draft(session, name, 1, body, "meeting")
            values = session, starts, 1, draft_id, name, calendar_key, source_revision, lead
            self._conn.execute("INSERT INTO meeting_prep(session,starts,revision,draft_id,name,calendar_key,"
                               "source_revision,lead) VALUES (?,?,?,?,?,?,?,?)", values)
            saved = self._conn.execute("SELECT session,starts,revision,draft_id,name,calendar_key,source_revision,"
                                       "lead FROM meeting_prep WHERE session=? AND starts=?", (session, starts)).fetchone()
            if not saved or tuple(saved) != values:
                raise sqlite3.IntegrityError("Meeting preparation verification failed")
            return draft_id

    def meeting_alert(self, rid):
        with self._lock:
            row = self._conn.execute("SELECT due_ts,done,fired FROM reminders WHERE id=?", (rid,)).fetchone()
            return tuple(row) if row else None

    def update_meeting(self, prep, action, *, alert_text=None, expected_alert=None):
        """Advance once. Reminder insertion/cancellation and progress share one SQLite transaction."""
        key = prep["session"], prep["starts"]
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute("SELECT * FROM meeting_prep WHERE session=? AND starts=?", key).fetchone()
            if not row or dict(row) != prep:
                return False
            rid, completed = prep["reminder_id"], prep["completed"]
            if action == "reset":
                if rid and self._conn.execute("SELECT 1 FROM reminders WHERE id=? AND done=0 AND fired=0",
                                              (rid,)).fetchone():
                    return False
                self._conn.execute("DELETE FROM meeting_prep WHERE session=? AND starts=?", key)
                if self._conn.execute("SELECT 1 FROM meeting_prep WHERE session=? AND starts=?", key).fetchone():
                    raise sqlite3.IntegrityError("Meeting reset verification failed")
                return True
            if action != "cancel":
                draft = self._conn.execute("SELECT id FROM draft_versions WHERE session=? AND name=? "
                                           "ORDER BY version DESC LIMIT 1", (key[0], prep["name"])).fetchone()
                if not draft or draft[0] != prep["draft_id"]:
                    return False
            if action == "finish":
                completed += 1
            elif action == "remind" and not rid and prep["lead"]:
                if prep["source_revision"] is not None:
                    source = self._conn.execute("SELECT revision FROM document_access WHERE session=?", (key[0],)).fetchone()
                    if not source or source[0] != prep["source_revision"]:
                        return False
                due = prep["starts"] - prep["lead"] * 60
                rid = self._conn.execute("INSERT INTO reminders(text,due_ts,created_ts) VALUES (?,?,?)",
                                         (alert_text, due, time.time())).lastrowid
                check = self._conn.execute("SELECT text,due_ts,done,fired FROM reminders WHERE id=?", (rid,)).fetchone()
                if not check or tuple(check) != (alert_text, due, 0, 0):
                    raise sqlite3.IntegrityError("Meeting reminder verification failed")
            elif action == "cancel" and rid and expected_alert:
                changed = self._conn.execute("UPDATE reminders SET done=1 WHERE id=? AND due_ts=? AND done=0 AND fired=0",
                                             (rid, expected_alert[0]))
                if changed.rowcount != 1:
                    return False
                closed = self._conn.execute("SELECT done FROM reminders WHERE id=?", (rid,)).fetchone()
                if not closed or closed[0] != 1:
                    raise sqlite3.IntegrityError("Meeting reminder cancellation failed")
            else:
                return False
            self._conn.execute("UPDATE meeting_prep SET revision=revision+1,reminder_id=?,completed=? "
                               "WHERE session=? AND starts=?", (rid, completed, *key))
            check = self._conn.execute("SELECT revision,reminder_id,completed FROM meeting_prep "
                                       "WHERE session=? AND starts=?", key).fetchone()
            if not check or tuple(check) != (prep["revision"] + 1, rid, completed):
                raise sqlite3.IntegrityError("Meeting progress verification failed")
            return True

    def document_access(self, session: str) -> tuple[int, dict]:
        """Only approved filenames, file metadata and digests. No passages or questions."""
        with self._lock:
            row = self._conn.execute("SELECT revision,entries FROM document_access WHERE session=?",
                                     (session,)).fetchone()
        return (row[0], json.loads(row[1])) if row else (0, {})

    def save_document_access(self, session: str, revision: int, entries: dict) -> bool:
        data = json.dumps(entries, ensure_ascii=False)
        with self._lock, self._conn:
            if not revision:
                cursor = self._conn.execute(
                    "INSERT OR IGNORE INTO document_access VALUES (?,1,?)", (session, data))
            else:
                cursor = self._conn.execute(
                    "UPDATE document_access SET revision=revision+1,entries=? WHERE session=? AND revision=?",
                    (data, session, revision))
            return cursor.rowcount == 1

    def project_state(self, session: str) -> tuple[int, str | None, dict]:
        """Return an independent snapshot. Project edits never read conversation history."""
        with self._lock:
            row = self._conn.execute(
                "SELECT revision, active, projects FROM project_state WHERE session = ?", (session,)
            ).fetchone()
        if row is None:
            return 0, None, {}
        return row["revision"], row["active"], json.loads(row["projects"])

    def work_snapshot(self, session: str) -> WorkSnapshot:
        """Resolve task references and their revision in the same SQLite snapshot."""
        with self._lock:
            row = self._conn.execute(
                "SELECT w.revision,w.state,p.revision,p.active,p.projects FROM (SELECT ? AS session) s "
                "LEFT JOIN work_context w USING(session) LEFT JOIN project_state p USING(session)",
                (session,)).fetchone()
        return WorkSnapshot(row[0] or 0, json.loads(row[1] or "{}"), row[2] or 0,
                            row[3], json.loads(row[4] or "{}"))

    def _work_version(self, session):
        return tuple(self._conn.execute(
            "SELECT COALESCE((SELECT revision FROM work_context WHERE session=?),0),"
            "COALESCE((SELECT revision FROM project_state WHERE session=?),0)",
            (session, session)).fetchone())

    def save_work(self, session: str, version: tuple[int, int], state: dict) -> bool:
        """Compare both versions under a write lock. Clearing retains only a revision and {}."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            if self._work_version(session) != version:
                return False
            self._write_work(session, version[0] + 1, state)
            return True

    def _write_work(self, session, revision, state):
        data = json.dumps(state, ensure_ascii=False)
        self._conn.execute(
            "INSERT OR REPLACE INTO work_context(session,revision,state) VALUES (?,?,?)",
            (session, revision, data))
        row = self._conn.execute("SELECT revision,state FROM work_context WHERE session=?", (session,)).fetchone()
        if not row or tuple(row) != (revision, data):
            raise sqlite3.IntegrityError("Focus verification failed")

    def workflow(self, session: str) -> tuple[int, dict]:
        with self._lock:
            row = self._conn.execute("SELECT revision,state FROM workflows WHERE session=?", (session,)).fetchone()
        return (row[0], json.loads(row[1])) if row else (0, {})

    def save_workflow(self, session: str, revision: int, state: dict) -> bool:
        """A stale review cannot claim a step twice or replace a newer workflow."""
        data = json.dumps(state, ensure_ascii=False)
        with self._lock, self._conn:
            if revision:
                cursor = self._conn.execute(
                    "UPDATE workflows SET revision=revision+1,state=? WHERE session=? AND revision=?",
                    (data, session, revision))
            else:
                cursor = self._conn.execute("INSERT OR IGNORE INTO workflows VALUES (?,1,?)", (session, data))
            if cursor.rowcount != 1:
                return False
            row = self._conn.execute("SELECT revision,state FROM workflows WHERE session=?", (session,)).fetchone()
            if not row or tuple(row) != (revision + 1, data):
                raise sqlite3.IntegrityError("Workflow verification failed")
            return True

    def plan_job(self, session: str) -> tuple[int, dict]:
        with self._lock:
            row = self._conn.execute("SELECT revision,state FROM plan_jobs WHERE session=?", (session,)).fetchone()
        return (row[0], json.loads(row[1])) if row else (0, {})

    def _reminder_in_window(self, start, end):
        # The scheduler only needs a yes/no answer, never reminder text.
        return self._conn.execute(
            "SELECT 1 FROM reminders WHERE done=0 AND fired=0 AND due_ts>=? AND due_ts<? LIMIT 1",
            (start, end)).fetchone() is not None

    def reminder_in_window(self, start, end):
        with self._lock:
            return self._reminder_in_window(start, end)

    def reminder_times(self, start, end):
        """Only expose due times when looking for open plan windows."""
        with self._lock:
            return [row[0] for row in self._conn.execute(
                "SELECT due_ts FROM reminders WHERE done=0 AND fired=0 AND due_ts>=? AND due_ts<?",
                (start, end))]

    def save_plan_job(self, session, revision, job, version, *, focus=None, check_reminders=False,
                      project_update=None, review_blocks=()) -> bool:
        """Commit the verified effect and its receipt together or roll back both."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute("SELECT revision FROM plan_jobs WHERE session=?", (session,)).fetchone()
            if (row[0] if row else 0) != revision or self._work_version(session) != version:
                return False
            # A new reminder could have arrived during the calendar check. Re-evaluate
            # on the next tick rather than starting on a stale availability result.
            if check_reminders and self._reminder_in_window(job["start"], job["end"]):
                return False
            if any(self._reminder_in_window(start, end) for _, start, end in review_blocks):
                return False
            if project_update is not None:
                active, projects = project_update
                data = json.dumps(projects, ensure_ascii=False)
                self._conn.execute(
                    "INSERT INTO project_state(session,revision,active,projects) VALUES (?,?,?,?) "
                    "ON CONFLICT(session) DO UPDATE SET revision=excluded.revision,active=excluded.active,"
                    "projects=excluded.projects", (session, version[1] + 1, active, data))
                self._verify_projects(session, version[1] + 1, active, data)
            if focus is not None:
                self._write_work(session, version[0] + 1, focus)
            data = json.dumps(job)
            self._conn.execute(
                "INSERT OR REPLACE INTO plan_jobs(session,revision,due,state) VALUES (?,?,?,?)",
                (session, revision + 1, job.get("due"), data))
            saved = self._conn.execute(
                "SELECT revision,due,state FROM plan_jobs WHERE session=?", (session,)).fetchone()
            if not saved or tuple(saved) != (revision + 1, job.get("due"), data):
                raise sqlite3.IntegrityError("Job verification failed")
            return True

    @staticmethod
    def due_plan_jobs(path: Path, now: float) -> list[str]:
        """Poll without opening the normal store or writing anything on idle ticks."""
        from contextlib import closing
        if not path.is_file():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plan_jobs'").fetchone():
                return []
            return [r[0] for r in db.execute(
                "SELECT session FROM plan_jobs WHERE due<=? ORDER BY due LIMIT 16", (now,))]

    def _sync_work(self, session, active, projects):
        """Project edits and any resulting focus change commit together. Task indices are stable."""
        row = self._conn.execute("SELECT state, revision FROM work_context WHERE session=?", (session,)).fetchone()
        state = json.loads(row[0]) if row else {}
        key = state.get("project")
        if key is None:
            return
        tasks = projects.get(key, {}).get("tasks", [])
        index = state["index"]
        if index >= len(tasks) or tasks[index]["done"]:
            state = {}
        elif key != active and state["phase"] == "active":
            state["phase"] = "switched"
            state.pop("since", None)
        else:
            return
        self._write_work(session, row[1] + 1, state)

    def save_projects(self, session: str, revision: int, active: str | None, projects: dict,
                      *, work_revision: int | None = None) -> bool:
        """Compare and swap across voice, chat and service processes, including first creation."""
        data = json.dumps(projects, ensure_ascii=False)
        with self._lock, self._conn:
            if work_revision is not None:
                self._conn.execute("BEGIN IMMEDIATE")
                if self._work_version(session) != (work_revision, revision):
                    return False
            if revision == 0:
                changed = self._conn.execute(
                    "INSERT OR IGNORE INTO project_state(session,revision,active,projects) VALUES (?,1,?,?)",
                    (session, active, data))
            else:
                changed = self._conn.execute(
                    "UPDATE project_state SET revision=revision+1, active=?, projects=? "
                    "WHERE session=? AND revision=?", (active, data, session, revision))
            if changed.rowcount == 1:
                self._sync_work(session, active, projects)
                self._verify_projects(session, revision + 1, active, data)
            return changed.rowcount == 1

    def _verify_projects(self, session, revision, active, data):
        row = self._conn.execute(
            "SELECT revision,active,projects FROM project_state WHERE session=?", (session,)).fetchone()
        if not row or tuple(row) != (revision, active, data):
            raise sqlite3.IntegrityError("Project verification failed")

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
