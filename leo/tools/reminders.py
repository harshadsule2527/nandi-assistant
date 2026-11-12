"""Reminders tool: create and list reminders (stored in Leo's own SQLite DB).

Safe tool: it only writes to Leo's local database, so no confirmation needed.
Understands phrases like:
    "remind me to call mom in 10 minutes"
    "remind me to take a break at 3pm"
    "set a reminder to pay rent tomorrow"
    "list my reminders"
Time parsing is intentionally simple (relative "in N units", absolute "at H[:MM]
[am|pm]", and "tomorrow"); anything unparsed is stored with no due time.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta

from .base import Tool, ToolResult, function_spec

_CREATE_RE = re.compile(
    r"^\s*(?:remind me(?:\s+to)?|set(?:\s+up)?\s+a\s+reminder(?:\s+to)?|reminder:?)\s+(?P<body>.+)$",
    re.IGNORECASE,
)
_LIST_RE = re.compile(
    r"^\s*(?:list|show|what(?:'s| is| are)?)\s+(?:my\s+)?reminders?\s*\??\s*$"
    r"|^\s*my\s+reminders?\s*$",
    re.IGNORECASE,
)

_REL_RE = re.compile(r"\bin\s+(\d+)\s+(second|minute|min|hour|day|week)s?\b", re.IGNORECASE)
_AT_RE = re.compile(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.IGNORECASE)
_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)
_TODAY_RE = re.compile(r"\btoday\b", re.IGNORECASE)

_UNIT_SECONDS = {"second": 1, "minute": 60, "min": 60, "hour": 3600, "day": 86400, "week": 604800}


def _parse_due(body: str, now: datetime | None = None) -> tuple[float | None, str]:
    """Return (due_timestamp or None, reminder_text_with_time_phrase_removed)."""
    now = now or datetime.now()
    text = body
    due: datetime | None = None

    m = _REL_RE.search(text)
    if m:
        due = now + timedelta(seconds=int(m.group(1)) * _UNIT_SECONDS[m.group(2).lower()])
        text = _REL_RE.sub("", text)

    base_day = now
    if _TOMORROW_RE.search(text):
        base_day = now + timedelta(days=1)
        text = _TOMORROW_RE.sub("", text)
    elif _TODAY_RE.search(text):
        text = _TODAY_RE.sub("", text)

    m = _AT_RE.search(text)
    if m:
        hour = int(m.group(1)) % 24
        minute = int(m.group(2) or 0)
        ampm = (m.group(3) or "").lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        cand = base_day.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if cand <= now and not _TOMORROW_RE.search(body):
            cand += timedelta(days=1)  # time already passed today -> tomorrow
        due = cand
        text = _AT_RE.sub("", text)
    elif due is None and base_day != now:
        due = base_day.replace(hour=9, minute=0, second=0, microsecond=0)  # "tomorrow" -> 9am

    cleaned = re.sub(r"\s{2,}", " ", text).strip(" ,.")
    return (due.timestamp() if due else None, cleaned)


class ReminderStore:
    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS reminders (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        text       TEXT NOT NULL,
        due_ts     REAL,
        created_ts REAL NOT NULL,
        done       INTEGER NOT NULL DEFAULT 0,
        fired      INTEGER NOT NULL DEFAULT 0
    );
    """

    def __init__(self, db_path):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript(self._SCHEMA)
            # Migrate older DBs that predate the 'fired' column.
            cols = {row[1] for row in self._conn.execute("PRAGMA table_info(reminders)")}
            if "fired" not in cols:
                self._conn.execute("ALTER TABLE reminders ADD COLUMN fired INTEGER NOT NULL DEFAULT 0")

    def add(self, text: str, due_ts: float | None) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO reminders (text, due_ts, created_ts) VALUES (?, ?, ?)",
                (text, due_ts, time.time()),
            )
            return int(cur.lastrowid)

    def pending(self) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                "SELECT id, text, due_ts FROM reminders WHERE done = 0 AND fired = 0 "
                "ORDER BY (due_ts IS NULL), due_ts ASC"
            ).fetchall()

    def due_now(self, now_ts: float) -> list[sqlite3.Row]:
        """Reminders whose time has arrived and that haven't fired yet."""
        with self._lock:
            return self._conn.execute(
                "SELECT id, text, due_ts FROM reminders "
                "WHERE done = 0 AND fired = 0 AND due_ts IS NOT NULL AND due_ts <= ? "
                "ORDER BY due_ts ASC",
                (now_ts,),
            ).fetchall()

    def mark_fired(self, rid: int) -> bool:
        """Claim a reminder for firing. False if it was already claimed, e.g. by
        another Leo process polling the same database."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE reminders SET fired = 1 WHERE id = ? AND fired = 0", (rid,))
            return cur.rowcount == 1

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class RemindersTool(Tool):
    name = "reminders"
    description = "Create and list reminders."
    confirm_action = None  # safe: writes only to Leo's own DB

    def __init__(self, store: ReminderStore):
        self.store = store

    def match(self, text: str) -> dict | None:
        if _LIST_RE.match(text):
            return {"op": "list"}
        m = _CREATE_RE.match(text)
        if m:
            return {"op": "create", "body": m.group("body").strip()}
        return None

    def functions(self) -> list[dict]:
        return [function_spec(
            "reminders",
            "Set a reminder, or list the pending reminders.",
            {
                "action": {"type": "string", "enum": ["set", "list"]},
                "text": {"type": "string", "description": "What to remind about (set only)."},
                "when": {"type": "string",
                         "description": "When, like 'in 20 minutes', 'at 5pm', 'tomorrow at 9am' (set only)."},
            },
            ["action"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        if str(arguments.get("action", "set")).lower() == "list":
            return {"op": "list"}
        text = str(arguments.get("text", "")).strip()
        when = str(arguments.get("when", "") or "").strip()
        if not text:
            return None
        # "20 minutes" / "20 minutes from now" -> "in 20 minutes" for the parser.
        when = re.sub(r"\s+from\s+now$", "", when, flags=re.IGNORECASE)
        if re.match(r"^\d+\s+\w+", when):
            when = "in " + when
        return {"op": "create", "body": f"{text} {when}".strip()}

    def run(self, args: dict) -> ToolResult:
        if args.get("op") == "list":
            return self._list()
        return self._create(args["body"])

    def _create(self, body: str) -> ToolResult:
        due_ts, cleaned = _parse_due(body)
        if not cleaned:
            cleaned = body.strip()
        rid = self.store.add(cleaned, due_ts)
        when = ""
        if due_ts:
            when = " for " + datetime.fromtimestamp(due_ts).strftime("%a %d %b %H:%M")
        return ToolResult(True, f"Reminder #{rid} set: \"{cleaned}\"{when}.",
                          {"id": rid, "due_ts": due_ts})

    def _list(self) -> ToolResult:
        rows = self.store.pending()
        if not rows:
            return ToolResult(True, "You have no reminders.")
        lines = ["Your reminders:"]
        for r in rows:
            when = datetime.fromtimestamp(r["due_ts"]).strftime("%a %d %b %H:%M") if r["due_ts"] else "no time"
            lines.append(f"  #{r['id']} {r['text']} ({when})")
        return ToolResult(True, "\n".join(lines), {"count": len(rows)})
