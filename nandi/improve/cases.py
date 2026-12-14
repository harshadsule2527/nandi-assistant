"""Learning from Nandi's own use: requests you corrected become test cases.

When you tell Nandi it got something wrong ("no, I meant...", "that's not what I asked"),
the request before it is saved as a *case to review*. ``nandi improve cases`` shows each one
with what Nandi did; you say what it should have done (which tool, or just answer), and it is
added to your own eval set (``[bench] own_cases``). From then on every benchmark, so every
trial, is measured against it: a change that fixes it counts as better, one that breaks it
as worse.

Nothing is added without your review: Nandi can't tell by itself what the right answer was.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from ..logging_setup import get_logger
from .bench import own_cases_path
from .store import Case, ImproveStore

log = get_logger("nandi.improve.cases")

CORRECTION = re.compile(
    r"^\s*(?:no\b|nope\b|wrong\b|not\s+that\b|that'?s\s+(?:not|wrong)\b|that\s+is\s+(?:not|wrong)\b"
    r"|i\s+(?:meant|said|asked)\b|you\s+(?:misunderstood|got\s+it\s+wrong)\b"
    r"|that\s+(?:isn'?t|wasn'?t)\s+what\b)", re.IGNORECASE)

OVERLAP_SECS = 3600   # re-read the last hour, in case a correction came after the last scan


def mine(config, store: ImproveStore) -> int:
    """Scan new conversation turns for corrections. Returns how many cases were added."""
    db = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))
    if not Path(db).exists():
        return 0
    since = max(0.0, store.last_case_ts() - OVERLAP_SECS)
    conn = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True, timeout=10)
    try:
        rows = conn.execute("SELECT session, role, content, ts FROM messages WHERE ts >= ? "
                            "ORDER BY session, id", (since,)).fetchall()
    except sqlite3.Error as exc:
        log.info("could not read conversations: %s", exc)
        return 0
    finally:
        conn.close()
    added = 0
    by_session: dict[str, list] = {}
    for session, role, content, ts in rows:
        by_session.setdefault(session, []).append((role, content, ts))
    for session, turns in by_session.items():
        if session.startswith("bench-"):
            continue
        for i in range(2, len(turns)):
            role, content, _ = turns[i]
            if role != "user" or not CORRECTION.match(content or ""):
                continue
            (r1, asked, ts1), (r2, answer, _) = turns[i - 2], turns[i - 1]
            if r1 != "user" or r2 != "assistant" or CORRECTION.match(asked or ""):
                continue
            if store.add_case(Case(session=session, say=asked.strip(), did=answer.strip()[:500],
                                   followup=content.strip()[:300], ts=ts1)):
                added += 1
    return added


def known_tools(config) -> list[str]:
    from ..evals.tool_calls import load_cases

    path = Path(__file__).resolve().parents[2] / "evals" / "tool_calls.jsonl"
    tools = set()
    for c in load_cases(path):
        for t in (c["tool"] if isinstance(c["tool"], list) else [c["tool"]]):
            if t:
                tools.add(t)
    return sorted(tools)


def add_case(config, store: ImproveStore, case: Case, tool: str | None,
             args: dict | None = None) -> Path:
    """Add a reviewed case to your own eval set."""
    path = own_cases_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {"id": f"own-{case.id}", "category": "own", "say": case.say, "tool": tool}
    if args:
        line["args"] = args
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    store.set_case_status(int(case.id), "added")
    return path
