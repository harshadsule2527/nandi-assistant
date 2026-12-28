"""Reminders tool: create, list, snooze and complete reminders (Nandi's own SQLite DB).

Safe tool: it only writes to Nandi's local database, so no confirmation needed.
Understands phrases like:
    "remind me to call mom in 10 minutes"
    "remind me to call the dentist next friday at 4pm"
    "remind me to take vitamins every day at 9am"      (recurring)
    "list my reminders"
    "snooze"  /  "snooze for 30 minutes"  /  "snooze reminder 3 for an hour"
    "mark reminder 3 done"  /  "cancel the reminder about rent"

Time phrases are parsed by ``dateparser`` and recurrence ("every ...") by
``recurrent`` + ``dateutil`` (``pip install -e ".[reminders]"``). Without those
packages a small built-in parser still handles "in N units", "at H[:MM]
[am|pm]" and "tomorrow"; anything unparsed is stored with no due time.
"""

from __future__ import annotations

import dataclasses
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from .base import Tool, ToolResult, function_spec
from .fuzzy import normalize, score

_DATEPARSER_LOADED = False
dateparser = None
search_dates = None
_RECURRENT_LOADED = False
rrulestr = None
RecurringEvent = None


def _ensure_dateparser() -> None:
    global _DATEPARSER_LOADED, dateparser, search_dates
    if _DATEPARSER_LOADED:
        return
    _DATEPARSER_LOADED = True
    try:
        import dateparser as _dp
        from dateparser.search import search_dates as _sd
        dateparser, search_dates = _dp, _sd
    except ImportError:  # pragma: no cover - optional dependency
        pass


def _ensure_recurrent() -> None:
    global _RECURRENT_LOADED, rrulestr, RecurringEvent
    if _RECURRENT_LOADED:
        return
    _RECURRENT_LOADED = True
    try:
        from dateutil.rrule import rrulestr as _rr
        from recurrent.event_parser import RecurringEvent as _re
        rrulestr, RecurringEvent = _rr, _re
    except ImportError:  # pragma: no cover - optional dependency
        pass

_CREATE_RE = re.compile(
    r"^\s*(?:remind me(?:\s+to)?|set(?:\s+up)?\s+(?:a\s+)?reminder(?:\s+to)?|reminder:?)\s+(?P<body>.+)$",
    re.IGNORECASE,
)
_LIST_RE = re.compile(
    r"^\s*(?:list|show|what(?:'s| is| are)?)\s+(?:my\s+)?reminders?\s*\??\s*$"
    r"|^\s*my\s+reminders?\s*$",
    re.IGNORECASE,
)
_DONE_ID_RE = re.compile(
    r"^\s*(?:(?:delete|cancel|remove|complete|finish|clear|dismiss)\s+(?:the\s+|my\s+)?reminder\s+"
    r"(?:#|number\s+)?(?P<id>\d+)"
    r"|(?:mark\s+)?reminder\s+(?:#|number\s+)?(?P<id2>\d+)\s+(?:is\s+|as\s+)?(?:done|complete|finished))"
    r"\s*[.!]?\s*$",
    re.IGNORECASE,
)
_DONE_VERBS = r"(?:delete|cancel|remove|complete|finish|clear|dismiss|drop|forget(?:\s+about)?|get\s+rid\s+of)"
_DONE_TEXT_RE = re.compile(
    r"^\s*(?:(?:you\s+can|please)\s+)?" + _DONE_VERBS + r"\s+(?:the\s+|my\s+)?reminder\s+"
    r"(?:about|to|for|on)\s+(?P<q>.+?)\s*[.!]?\s*$",
    re.IGNORECASE,
)
# "I already paid the electricity bill, you can drop that reminder": the thing is named first.
# The model tended to answer "Reminder removed" without removing it.
_DONE_SAID_RE = re.compile(
    r"^\s*i(?:'ve|\s+have)?\s+(?:already\s+|just\s+)?(?:\w+)\s+(?P<q>.+?)\s*(?:[,.;:-]\s*|\s+)"
    r"(?:so\s+)?(?:(?:you\s+can|please|so\s+you\s+can)\s+)?" + _DONE_VERBS
    + r"\s+(?:that|the|this|my)\s+reminder(?:\s+now)?\s*[.!]?\s*$",
    re.IGNORECASE,
)
_SNOOZE_RE = re.compile(
    r"^\s*snooze(?:\s+(?:that|it|this|the\s+reminder|reminder\s+(?:#|number\s+)?(?P<id>\d+)))?"
    r"(?:\s+(?:for|by)\s+(?P<dur>.+?))?\s*[.!]?\s*$",
    re.IGNORECASE,
)

# -- built-in fallback parser (used when dateparser isn't installed) --------------
_REL_RE = re.compile(r"\bin\s+(\d+)\s+(second|minute|min|hour|day|week)s?\b", re.IGNORECASE)
_AT_RE = re.compile(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.IGNORECASE)
_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)
_TODAY_RE = re.compile(r"\btoday\b", re.IGNORECASE)
_UNIT_SECONDS = {"second": 1, "minute": 60, "min": 60, "hour": 3600, "day": 86400, "week": 604800}

# -- dateparser helpers -----------------------------------------------------------
# A date match must contain one of these, or it is a false positive ("may", "sat").
_DATE_CUE = re.compile(
    r"\d|tomorrow|today|tonight|noon|midnight|morning|afternoon|evening|night|next|week|month"
    r"|hour|minute|second|day\b|monday|tuesday|wednesday|thursday|friday|saturday|sunday",
    re.IGNORECASE)
# With one of these the phrase names a time of day (or an offset from now);
# without, it is a bare date and Nandi defaults to 9 am.
_CLOCK_CUE = re.compile(
    r"\d\s*[ap]\.?m|\d:\d|noon|midnight|morning|afternoon|evening|night|\bin\b|hour|minute|second|\bmin",
    re.IGNORECASE)
_BARE_AT = re.compile(r"\bat\s+(\d{1,2})(?::(\d{2}))?(?!\s*[ap]\.?m\b|\d|:)", re.IGNORECASE)
_REWRITES = [
    (re.compile(r"\b(?:an|one|1)\s+hour\s+and\s+a\s+half\b", re.IGNORECASE), "90 minutes"),
    (re.compile(r"\bhalf\s+an\s+hour\b", re.IGNORECASE), "30 minutes"),
    (re.compile(r"\ba\s+couple\s+of\b", re.IGNORECASE), "2"),
    (re.compile(r"\bevery\s+morning\b", re.IGNORECASE), "every day at 8am"),
    (re.compile(r"\bevery\s+evening\b", re.IGNORECASE), "every day at 6pm"),
    (re.compile(r"\bevery\s+night\b", re.IGNORECASE), "every day at 9pm"),
]
_RECUR_CUE = re.compile(r"\b(?:every|each|daily|weekly|monthly|hourly|yearly|annually)\b", re.IGNORECASE)


@dataclass
class When:
    due: datetime | None      # next (or only) time to fire
    text: str                 # the reminder with the time phrase removed
    rrule: str | None = None  # "DTSTART:...\nRRULE:..." for recurring reminders
    repeat: str | None = None  # spoken form of the recurrence ("every day at 9am")


def _clean(text: str) -> str:
    return re.sub(r"\s{2,}", " ", text).strip(" ,.")


def _settings(now: datetime) -> dict:
    return {"PREFER_DATES_FROM": "future", "RELATIVE_BASE": now, "RETURN_AS_TIMEZONE_AWARE": False}


_OTHER_DAY = re.compile(
    r"tomorrow|next|monday|tuesday|wednesday|thursday|friday|saturday|sunday|\bon\s+the\b|\d(?:st|nd|rd|th)\b",
    re.IGNORECASE)


def _resolve_bare_hour(m: re.Match, now: datetime, other_day: bool) -> str:
    """"at 7" has no am/pm (dateparser reads it as July). For today, take
    whichever of 7 am / 7 pm comes next; for another day, assume waking hours."""
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if not 1 <= hour <= 12 or minute > 59:
        return m.group(0)
    if other_day:
        return f"at {hour}:{minute:02d} {'am' if 7 <= hour <= 11 else 'pm'}"
    for h24, suffix in ((hour % 12, "am"), (hour % 12 + 12, "pm")):
        if now.replace(hour=h24, minute=minute, second=0, microsecond=0) > now:
            return f"at {hour}:{minute:02d} {suffix}"
    return f"at {hour}:{minute:02d} am"


def _prepare(text: str, now: datetime) -> str:
    for pattern, replacement in _REWRITES:
        text = pattern.sub(replacement, text)
    other_day = bool(_OTHER_DAY.search(text))
    return _BARE_AT.sub(lambda m: _resolve_bare_hour(m, now, other_day), text)


def next_occurrence(rrule: str, after: datetime) -> datetime | None:
    """Next time a stored recurrence fires after ``after``."""
    _ensure_recurrent()
    if rrulestr is None:
        return None
    try:
        return rrulestr(rrule).after(after)
    except (ValueError, TypeError):
        return None


def _recurrence_rule(phrase: str, now: datetime) -> str | None:
    _ensure_recurrent()
    if RecurringEvent is None:
        return None
    event = RecurringEvent(now_date=now)
    try:
        rule = event.parse(phrase)
    except Exception:  # noqa: BLE001 - a parser hiccup means "not recurring"
        return None
    if event.is_recurring and isinstance(rule, str) and rule.startswith("RRULE"):
        return rule
    return None


def _parse_recurrence(text: str, now: datetime) -> When | None:
    _ensure_recurrent()
    m = _RECUR_CUE.search(text)
    if m is None or RecurringEvent is None:
        return None
    phrase = text[m.start():]
    rule = _recurrence_rule(phrase, now)
    if rule is None:
        return None
    # Trim words off the end that aren't part of the recurrence
    # ("every weekday at 8:30am check email" -> "every weekday at 8:30am").
    words = phrase.split()
    keep = len(words)
    while keep > 1 and _recurrence_rule(" ".join(words[:keep - 1]), now) == rule:
        keep -= 1
    repeat, rest = " ".join(words[:keep]), " ".join(words[keep:])
    if "BYHOUR" not in rule and not re.search(r"FREQ=(?:HOURLY|MINUTELY|SECONDLY)", rule):
        rule += ";BYHOUR=9;BYMINUTE=0"  # "every month on the 1st" -> at 9 am
    start = now.replace(second=0, microsecond=0)
    full = f"DTSTART:{start:%Y%m%dT%H%M%S}\n{rule}"
    due = next_occurrence(full, now)
    if due is None:
        return None
    what = _clean(f"{text[:m.start()]} {rest}")
    return When(due, what or _clean(text), full, _clean(repeat))


def _parse_date(text: str, now: datetime) -> When:
    settings = _settings(now)
    try:
        found = search_dates(text, languages=["en"], settings=settings) or []
    except Exception:  # noqa: BLE001 - never let a parser bug lose the reminder
        found = []
    for phrase, when in found:
        if not _DATE_CUE.search(phrase):
            continue
        start = text.find(phrase)
        tail = text[start:] if start >= 0 else phrase
        if tail != phrase:  # "next friday at 4pm": the search may stop early
            longer = dateparser.parse(tail, languages=["en"], settings=settings)
            if longer is not None:
                phrase, when = tail, longer
        if not _CLOCK_CUE.search(phrase):  # a bare date ("tomorrow", "on the 25th") -> 9 am
            when = when.replace(hour=9, minute=0, second=0, microsecond=0)
        cleaned = _clean(text.replace(phrase, " ", 1))
        return When(when if when > now else None, cleaned)
    return When(None, _clean(text))


def _parse_basic(body: str, now: datetime) -> When:
    """Standard-library fallback: "in N units", "at H[:MM] [am|pm]", "tomorrow"."""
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
        if 0 <= minute <= 59:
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
    return When(due, _clean(text))


def parse_when(body: str, now: datetime | None = None) -> When:
    """Split a reminder into what and when (one-off or recurring)."""
    now = now or datetime.now()
    _ensure_dateparser()
    if dateparser is None:
        return _parse_basic(body, now)
    text = _prepare(body, now)
    when = _parse_recurrence(text, now) or _parse_date(text, now)
    # Time said first ("in two minutes to drink water") leaves a dangling "to".
    if when.text.lower().startswith("to ") and not body.lstrip().lower().startswith("to "):
        when = dataclasses.replace(when, text=when.text[3:].strip())
    return when


def parse_schedule(when: str, now: datetime | None = None) -> When | None:
    """Parse just the schedule. Reject a partial parse or lost repetition."""
    parsed = parse_when("task " + when, now)
    if not parsed.due or parsed.text != "task" or (when.startswith("every ") and not parsed.rrule):
        return None
    return parsed


def _parse_due(body: str, now: datetime | None = None) -> tuple[float | None, str]:
    """Return (due_timestamp or None, reminder_text_with_time_phrase_removed)."""
    when = parse_when(body, now)
    return (when.due.timestamp() if when.due else None, when.text)


def parse_duration(text: str, now: datetime | None = None) -> timedelta | None:
    """"30 minutes" / "an hour" -> timedelta (for snoozing)."""
    now = now or datetime.now()
    when = parse_when("x in " + re.sub(r"^\s*in\s+", "", text.strip(), flags=re.IGNORECASE), now)
    return (when.due - now) if when.due and when.due > now else None


class ReminderStore:
    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS reminders (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        text          TEXT NOT NULL,
        due_ts        REAL,
        created_ts    REAL NOT NULL,
        done          INTEGER NOT NULL DEFAULT 0,
        fired         INTEGER NOT NULL DEFAULT 0,
        rrule         TEXT,
        repeat        TEXT,
        last_fired_ts REAL
    );
    """
    _COLUMNS = "id, text, due_ts, rrule, repeat, last_fired_ts"
    # Columns added after the first release: name -> definition.
    _MIGRATIONS = {"fired": "INTEGER NOT NULL DEFAULT 0", "rrule": "TEXT", "repeat": "TEXT",
                   "last_fired_ts": "REAL"}

    def __init__(self, db_path):
        from pathlib import Path
        self._lock = threading.Lock()
        db_str = str(db_path)
        if db_str != ":memory:":
            Path(db_str).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_str, timeout=10, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        with self._conn:
            self._conn.executescript(self._SCHEMA)
            cols = {row[1] for row in self._conn.execute("PRAGMA table_info(reminders)")}
            for name, definition in self._MIGRATIONS.items():
                if name not in cols:
                    self._conn.execute(f"ALTER TABLE reminders ADD COLUMN {name} {definition}")

    def add(self, text: str, due_ts: float | None, rrule: str | None = None,
            repeat: str | None = None) -> int:
        from ..redact import redact
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO reminders (text, due_ts, created_ts, rrule, repeat) VALUES (?, ?, ?, ?, ?)",
                (redact(text), due_ts, time.time(), rrule, repeat),
            )
            return int(cur.lastrowid)

    def schedule_untimed(self, rid: int, due_ts: float) -> bool:
        """Only an open, unscheduled reminder can receive a follow-up time."""
        with self._lock, self._conn:
            return self._conn.execute(
                "UPDATE reminders SET due_ts=? WHERE id=? AND done=0 AND fired=0 "
                "AND due_ts IS NULL AND rrule IS NULL", (due_ts, rid)).rowcount == 1

    def get(self, rid: int) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                f"SELECT {self._COLUMNS} FROM reminders WHERE id = ? AND done = 0", (rid,)).fetchone()

    def pending(self) -> list[sqlite3.Row]:
        """Reminders still to come (fired one-offs have left the list)."""
        with self._lock:
            return self._conn.execute(
                f"SELECT {self._COLUMNS} FROM reminders WHERE done = 0 AND fired = 0 "
                "ORDER BY (due_ts IS NULL), due_ts ASC"
            ).fetchall()

    def open_reminders(self) -> list[sqlite3.Row]:
        """Everything not marked done, including one-offs that already fired."""
        with self._lock:
            return self._conn.execute(
                f"SELECT {self._COLUMNS} FROM reminders WHERE done = 0 ORDER BY id DESC").fetchall()

    def awaiting_review(self, now_ts: float) -> list[sqlite3.Row]:
        """Recent one-offs with no recorded completion. Snoozing clears the fired flag."""
        with self._lock:
            return self._conn.execute(
                f"SELECT {self._COLUMNS} FROM reminders WHERE done=0 AND fired=1 "
                "AND (rrule IS NULL OR rrule='') AND last_fired_ts BETWEEN ? AND ? "
                "ORDER BY last_fired_ts DESC, id DESC LIMIT 3", (now_ts - 86400, now_ts - 1800)).fetchall()

    def due_now(self, now_ts: float) -> list[sqlite3.Row]:
        """Reminders whose time has arrived and that haven't fired yet."""
        with self._lock:
            return self._conn.execute(
                f"SELECT {self._COLUMNS} FROM reminders "
                "WHERE done = 0 AND fired = 0 AND due_ts IS NOT NULL AND due_ts <= ? "
                "ORDER BY due_ts ASC",
                (now_ts,),
            ).fetchall()

    def mark_fired(self, rid: int, now_ts: float | None = None) -> bool:
        """Claim a reminder for firing. False if it was already claimed, e.g. by
        another Nandi process polling the same database. A recurring reminder is
        moved on to its next occurrence instead of being retired."""
        now_ts = now_ts if now_ts is not None else time.time()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT due_ts, rrule FROM reminders WHERE id = ? AND done = 0 AND fired = 0",
                    (rid,)).fetchone()
                if row is None:
                    self._conn.rollback()
                    return False
                nxt = next_occurrence(row["rrule"], datetime.fromtimestamp(now_ts)) if row["rrule"] else None
                if nxt is not None:
                    cur = self._conn.execute(
                        "UPDATE reminders SET due_ts = ?, last_fired_ts = ? WHERE id = ? AND due_ts = ?",
                        (nxt.timestamp(), now_ts, rid, row["due_ts"]))
                else:
                    cur = self._conn.execute(
                        "UPDATE reminders SET fired = 1, last_fired_ts = ? WHERE id = ? AND fired = 0",
                        (now_ts, rid))
                self._conn.commit()
                return cur.rowcount == 1
            except Exception:
                self._conn.rollback()
                raise

    def last_fired(self) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                f"SELECT {self._COLUMNS} FROM reminders WHERE done = 0 AND last_fired_ts IS NOT NULL "
                "ORDER BY last_fired_ts DESC LIMIT 1").fetchone()

    def snooze(self, rid: int, due_ts: float) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE reminders SET due_ts = ?, fired = 0 WHERE id = ? AND done = 0", (due_ts, rid))
            return cur.rowcount == 1

    def complete(self, rid: int) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("UPDATE reminders SET done = 1 WHERE id = ? AND done = 0", (rid,))
            return cur.rowcount == 1

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _fmt(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%a %d %b %H:%M")


class RemindersTool(Tool):
    name = "reminders"
    description = "Create, list, snooze and complete reminders."
    confirm_action = None  # safe: writes only to Nandi's own DB

    def __init__(self, store: ReminderStore, default_snooze_minutes: int = 10):
        self.store = store
        self.default_snooze = timedelta(minutes=default_snooze_minutes)

    def match(self, text: str) -> dict | None:
        if _LIST_RE.match(text):
            return {"op": "list"}
        m = _DONE_ID_RE.match(text)
        if m:
            return {"op": "done", "id": int(m.group("id") or m.group("id2"))}
        m = _DONE_TEXT_RE.match(text) or _DONE_SAID_RE.match(text)
        if m:
            return {"op": "done", "query": m.group("q").strip()}
        m = _SNOOZE_RE.match(text)
        if m:
            args: dict = {"op": "snooze"}
            if m.group("id"):
                args["id"] = int(m.group("id"))
            if m.group("dur"):
                args["duration"] = m.group("dur").strip()
            return args
        m = _CREATE_RE.match(text)
        if m:
            return {"op": "create", "body": m.group("body").strip()}
        return None

    def functions(self) -> list[dict]:
        return [function_spec(
            "reminders",
            "Set a reminder (one-off or repeating), list the pending reminders, mark one done "
            "(also cancels/deletes it), or snooze one.",
            {
                "action": {"type": "string", "enum": ["set", "list", "done", "snooze"]},
                "text": {"type": "string",
                         "description": "What to remind about (set), or words from the reminder to mark done."},
                "when": {"type": "string",
                         "description": "When, like 'in 20 minutes', 'tomorrow at 9am', 'next friday at 4pm', "
                                        "or repeating: 'every day at 8am', 'every monday at 9am' (set only)."},
                "id": {"type": "integer", "description": "Reminder number (done/snooze)."},
                "duration": {"type": "string",
                             "description": "How long to snooze, like '15 minutes' (snooze only; default 10 minutes)."},
            },
            ["action"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        action = str(arguments.get("action", "set")).lower()
        text = str(arguments.get("text", "") or "").strip()
        try:
            rid = int(arguments["id"]) if arguments.get("id") not in (None, "") else None
        except (TypeError, ValueError):
            rid = None
        if action == "list":
            return {"op": "list"}
        if action in ("done", "complete", "cancel", "delete"):
            if rid is not None:
                return {"op": "done", "id": rid}
            return {"op": "done", "query": text} if text else None
        if action == "snooze":
            args: dict = {"op": "snooze"}
            if rid is not None:
                args["id"] = rid
            if arguments.get("duration"):
                args["duration"] = str(arguments["duration"]).strip()
            return args
        when = str(arguments.get("when", "") or "").strip()
        if not text:
            # Nothing to remind about: small models send this when they mean "list"
            # (harmless and read-only); a time with no text is a mistake.
            return None if when else {"op": "list"}
        # "20 minutes" / "20 minutes from now" -> "in 20 minutes" for the parser.
        when = re.sub(r"\s+from\s+now$", "", when, flags=re.IGNORECASE)
        if re.match(r"^\d+\s+\w+", when):
            when = "in " + when
        return {"op": "create", "body": f"{text} {when}".strip()}

    def validate(self, args: dict) -> ToolResult | None:
        if args.get("op") != "create" or not args.get("when") or "task" not in args:
            return None
        if "confirmed_clock" in args:
            if args["confirmed_clock"] <= time.time():
                return ToolResult(False, "That time has passed. Please repeat the reminder with a future time.")
            return None
        schedule = args["when"]
        parsed = parse_schedule(schedule)
        if parsed is None:
            return ToolResult(False, "I couldn't confirm the time. Please repeat the reminder.")
        # A bare clock time must not roll forward to tomorrow while waiting for "yes".
        if not parsed.repeat and not schedule.startswith("in "):
            args["confirmed_clock"] = parsed.due.timestamp()
        return None

    def describe(self, args: dict) -> str:
        op = args.get("op")
        if op == "create":
            from ..voice.hindi_text import pronunciation
            if "confirmed_clock" in args:
                return f"remind you to {pronunciation(args['task'])} on {_fmt(args['confirmed_clock'])}"
            if "task" in args:
                return f"set a reminder for {pronunciation(args['body'])}"
            return f"set a reminder for {args['body']}"
        if op == "schedule":
            return f"set reminder #{args['id']} for {_fmt(args['due_ts'])}"
        if op == "done":
            return f"complete reminder {args.get('id') or args.get('query')}"
        if op == "snooze":
            return f"snooze reminder {args.get('id') or 'last fired'} for {args.get('duration', '10 minutes')}"
        return "list reminders"

    def schedule_follow_up(self, rid: int, text: str) -> dict | None:
        if not re.match(r"^(?:in|at|on|tomorrow|today|next)\b", text.strip(), re.I):
            return None
        when = parse_when(text)
        if when.due and not when.text and not when.rrule:
            return {"op": "schedule", "id": rid, "due_ts": when.due.timestamp()}
        return None

    def run(self, args: dict) -> ToolResult:
        op = args.get("op")
        if op == "schedule":
            rid, due = args["id"], args["due_ts"]
            if not self.store.schedule_untimed(rid, due):
                return ToolResult(False, f"Reminder #{rid} changed. I didn't update it.")
            return ToolResult(True, f"Reminder #{rid} set for {_fmt(due)}.", {"id": rid, "due_ts": due})
        if op == "list":
            return self._list()
        if op == "done":
            return self._done(args)
        if op == "snooze":
            return self._snooze(args)
        if "task" in args and "when" in args:
            if "confirmed_clock" in args:
                if failure := self.validate(args):
                    return failure
                return self._save(When(datetime.fromtimestamp(args["confirmed_clock"]), args["task"]))
            parsed = parse_schedule(args["when"]) if args["when"] else When(None, args["task"])
            if parsed is None:
                return ToolResult(False, "I couldn't confirm the time. Please repeat the reminder.")
            return self._save(dataclasses.replace(parsed, text=args["task"]))
        return self._create(args["body"])

    def _create(self, body: str) -> ToolResult:
        when = parse_when(body)
        return self._save(dataclasses.replace(when, text=when.text or body.strip()))

    def _save(self, when: When) -> ToolResult:
        text = when.text
        due_ts = when.due.timestamp() if when.due else None
        rid = self.store.add(text, due_ts, when.rrule, when.repeat)
        note = ""
        if when.repeat:
            note = f", {when.repeat} (next: {_fmt(due_ts)})"
        elif due_ts:
            note = " for " + _fmt(due_ts)
        return ToolResult(True, f"Reminder #{rid} set: \"{text}\"{note}.",
                          {"id": rid, "due_ts": due_ts, "repeat": when.repeat})

    def _list(self) -> ToolResult:
        rows = self.store.pending()
        if not rows:
            return ToolResult(True, "You have no reminders.")
        lines = ["Your reminders:"]
        for r in rows:
            when = _fmt(r["due_ts"]) if r["due_ts"] else "no time"
            if r["repeat"]:
                when = f"{r['repeat']}, next {when}"
            lines.append(f"  #{r['id']} {r['text']} ({when})")
        return ToolResult(True, "\n".join(lines), {"count": len(rows)})

    def _find(self, query: str) -> sqlite3.Row | None:
        q = normalize(query)
        best, best_score = None, 70.0
        for row in self.store.open_reminders():
            s = score(q, normalize(row["text"]))
            if s > best_score:
                best, best_score = row, s
        return best

    def _done(self, args: dict) -> ToolResult:
        if "id" in args:
            row = self.store.get(args["id"])
            if row is None:
                return ToolResult(False, f"There's no open reminder #{args['id']}.")
        else:
            row = self._find(args["query"])
            if row is None:
                return ToolResult(False, f"I couldn't find a reminder about \"{args['query']}\".")
        self.store.complete(row["id"])
        return ToolResult(True, f"Done. I've cleared reminder #{row['id']}: \"{row['text']}\".",
                          {"id": row["id"]})

    def _snooze(self, args: dict) -> ToolResult:
        row = self.store.get(args["id"]) if "id" in args else self.store.last_fired()
        if row is None:
            return ToolResult(False, f"There's no open reminder #{args['id']}." if "id" in args
                              else "No reminder has gone off yet, so there's nothing to snooze.")
        delta = self.default_snooze
        if args.get("duration"):
            delta = parse_duration(args["duration"])
            if delta is None:
                return ToolResult(False, f"I didn't understand how long \"{args['duration']}\" is.")
        due_ts = time.time() + delta.total_seconds()
        self.store.snooze(row["id"], due_ts)
        return ToolResult(True, f"Snoozed \"{row['text']}\" until {_fmt(due_ts)}.",
                          {"id": row["id"], "due_ts": due_ts})
