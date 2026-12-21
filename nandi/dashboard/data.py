"""Read-only queries behind the dashboard (Phase 7, D3).

Everything comes from the local stores Nandi already writes:

* ``data/telemetry.db``: spans, span-start events, state changes, logs, process heartbeats,
  capabilities, resource samples, health checks and diagnoses;
* ``data/nandi.db``: the audit log of tool actions.

Connections are opened with ``PRAGMA query_only``, so the dashboard can never change Nandi's
data, and a missing or locked file is reported as such (``store: "missing"`` / ``"locked"``)
instead of failing: the dashboard must keep working when Nandi doesn't (rule 3).
Everything returned passes through ``nandi.redact`` once more on the way out (rule 5).

The window payload has the shape the approved mockup draws (``data/design/dashboard-mockup``):
``spans``, ``health``, ``logs``, ``audit``, ``diagnoses``, plus what only a live view has:
``running`` (spans started and not yet finished), ``events`` and ``processes``.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from ..redact import redact_value

# Spans that would drown the view: Pipecat's whole-session span.
_HIDDEN_SPANS = ("conversation",)
# INFO logs from chatty libraries stay out of the activity view (kept in the logs table).
_NOISY_LOGGERS = ("apscheduler", "pocket_tts", "nandi.research.fetch", "httpx", "urllib3")
# Attributes the views use; others are shown only in a trace's detail.
_VIEW_ATTRS = {
    "transcript", "text", "metrics.audio_seconds", "metrics.ttfb", "settings.model",
    "gen_ai.request.model", "tts.interrupted", "settings.voice",
    "nandi.intent", "nandi.tool", "nandi.tool.ok", "nandi.model", "nandi.backend", "nandi.heavy",
    "nandi.heavy_fallback", "nandi.first_chunk_ms", "nandi.chunks", "nandi.cancelled",
    "nandi.interrupted", "nandi.agent.steps", "nandi.agent.claim_retry", "nandi.input_chars",
    "nandi.memory.hits", "nandi.with_tools", "nandi.session", "nandi.request",
    "nandi.tokens.in", "nandi.tokens.out", "nandi.tokens_per_sec", "nandi.load_ms",
    "nandi.health.status", "nandi.health.not_ok", "nandi.trigger", "nandi.diagnosis.source",
    "nandi.research.feeds", "nandi.research.packages", "nandi.research.found",
    "nandi.research.proposals", "nandi.research.finding", "nandi.improve.level",
    "nandi.improve.mode", "turn.number", "turn.was_interrupted",
}
# A heartbeat older than this many intervals means the process is not responding.
STALE_BEATS = 3


class Stores:
    """Lazily opened, read-only connections to Nandi's two databases."""

    def __init__(self, telemetry_path: str | Path, main_path: str | Path | None = None):
        self.telemetry_path = Path(telemetry_path)
        self.main_path = Path(main_path) if main_path else None

    def _open(self, path: Path | None) -> sqlite3.Connection | None:
        if path is None or not path.exists():
            return None
        conn = sqlite3.connect(str(path), timeout=2, check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")    # this connection can never write
            conn.execute("PRAGMA busy_timeout = 2000")
            return conn
        except Exception:
            conn.close()
            raise

    def telemetry(self) -> sqlite3.Connection | None:
        return self._open(self.telemetry_path)

    def main(self) -> sqlite3.Connection | None:
        return self._open(self.main_path)


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _span(r: sqlite3.Row, all_attrs: bool = False) -> dict:
    attrs = json.loads(r["attributes"] or "{}")
    if not all_attrs:
        attrs = {k: v for k, v in attrs.items() if k in _VIEW_ATTRS}
    return {"trace": r["trace_id"], "id": r["span_id"], "parent": r["parent_id"], "name": r["name"],
            "service": r["service"], "start": r["start_ts"], "dur": r["duration_ms"],
            "ok": bool(r["ok"]), "error": r["error"], "attrs": attrs}


def annotate(spans: list[dict]) -> None:
    """What the views need that a span doesn't say on its own (done in place):

    * ``addressed`` on speech recognition: said to Nandi (inside an awake turn, or the wake
      word itself), or only overheard while it waited for its name;
    * ``reply_to`` on speech output: the turn it answers. The first speech that starts while
      (or within 3 s after) a turn runs is its reply; other speech is an announcement (a
      notification read aloud). A bare "Yes" is the wake acknowledgement (``wake_ack``).
    """
    turn_spans = {s["id"]: s for s in spans if s["name"] == "turn"}
    for s in spans:
        if s["name"] == "stt":
            text = (s["attrs"].get("transcript") or "").lower()
            parent = turn_spans.get(s["parent"])
            waiting = parent is not None and parent["attrs"].get("turn.number") == 1
            s["addressed"] = (not waiting) or "nandi" in text
    tts = [s for s in spans if s["name"] == "tts"]
    for s in tts:
        s["reply_to"] = None
        if (s["attrs"].get("text") or "").strip().rstrip("?") == "Yes":
            s["wake_ack"] = True
    for t in sorted((s for s in spans if s["name"] == "nandi.turn"), key=lambda s: s["start"]):
        for s in tts:
            if s["reply_to"] is None and not s.get("wake_ack") and \
                    t["start"] <= s["start"] <= t["start"] + t["dur"] / 1000 + 3:
                s["reply_to"] = t["trace"]
                break


def pid_alive(pid: int) -> bool | None:
    """Whether a process with this id runs on this PC (None: can't tell)."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        return bool(psutil.pid_exists(int(pid)))
    except Exception:  # noqa: BLE001
        return None


def processes(conn: sqlite3.Connection, now: float, alive=pid_alive) -> list[dict]:
    """Each Nandi process with its state: running, not responding (heartbeat stale, process
    still there) or stopped. A process that was killed or crashed never writes its stop
    time, so a stale one whose process is gone from this PC is stopped, not "not responding"
    (2026-12-16: a voice killed at 11:24 still said "not responding" at 17:05)."""
    if "processes" not in _tables(conn):
        return []
    import socket

    here = socket.gethostname()
    out = []
    for r in conn.execute("SELECT * FROM processes WHERE stopped_ts IS NULL OR stopped_ts > ? "
                          "ORDER BY started_ts DESC LIMIT 50", (now - 86400,)):
        if r["stopped_ts"] is not None:
            state = "stopped"
        elif now - r["heartbeat_ts"] > STALE_BEATS * r["heartbeat_secs"]:
            gone = r["host"] == here and alive(r["pid"]) is False
            state = "stopped" if gone else "not responding"
        else:
            state = "running"
        out.append({"id": r["id"], "pid": r["pid"], "service": r["service"], "command": r["command"],
                    "version": r["version"], "started": r["started_ts"], "heartbeat": r["heartbeat_ts"],
                    "heartbeat_secs": r["heartbeat_secs"], "owner": bool(r["owner"]),
                    "dropped": r["dropped"], "stopped": r["stopped_ts"], "state": state})
    return out


def running(conn: sqlite3.Connection, now: float, live_ids: set[int], lookback: float = 3600) -> list[dict]:
    """Spans started and not finished yet, in processes that are still alive (a process that
    died mid-span leaves a start with no end; it is not shown as running)."""
    if "events" not in _tables(conn) or not live_ids:
        return []
    marks = ",".join("?" * len(live_ids))
    rows = conn.execute(
        f"SELECT e.* FROM events e WHERE e.kind = 'span.start' AND e.ts >= ? AND e.process_id IN ({marks}) "
        "AND e.name NOT IN ('conversation') AND NOT EXISTS (SELECT 1 FROM spans s "
        "WHERE s.trace_id = e.trace_id AND s.span_id = e.span_id) ORDER BY e.ts",
        (now - lookback, *live_ids)).fetchall()
    out = []
    for r in rows:
        attrs = json.loads(r["details"] or "{}")
        out.append({"trace": r["trace_id"], "id": r["span_id"], "parent": r["parent_id"],
                    "name": r["name"], "service": r["service"], "start": r["ts"], "dur": None,
                    "ok": True, "error": None, "running": True, "process": r["process_id"],
                    "attrs": {k: v for k, v in attrs.items() if k in _VIEW_ATTRS}})
    return out


def window(stores: Stores, start: float, end: float, now: float | None = None) -> dict:
    """Everything the Now view draws for ``start``..``end`` (unix seconds)."""
    now = time.time() if now is None else now
    out = {"window": {"start": start, "end": end}, "now": now, "store": "ok", "spans": [],
           "running": [], "health": [], "logs": [], "audit": [], "events": [], "diagnoses": [],
           "processes": [], "schema": 0}
    try:
        conn = stores.telemetry()
    except sqlite3.Error:
        conn = None
    if conn is None:
        out["store"] = "missing"
    else:
        try:
            tables = _tables(conn)
            out["schema"] = conn.execute("PRAGMA user_version").fetchone()[0]
            hidden = ",".join("?" * len(_HIDDEN_SPANS))
            out["spans"] = [_span(r) for r in conn.execute(
                f"SELECT * FROM spans WHERE start_ts < ? AND start_ts >= ? "
                f"AND start_ts + duration_ms / 1000.0 > ? "
                f"AND name NOT IN ({hidden}) ORDER BY start_ts LIMIT 5000",
                (end, start - 86400, start, *_HIDDEN_SPANS))]
            annotate(out["spans"])
            out["processes"] = processes(conn, now)
            live = {p["id"] for p in out["processes"] if p["state"] == "running"}
            out["running"] = running(conn, now, live)
            if "health_checks" in tables:
                # One interval before the window too, so its first moments have a status.
                out["health"] = [dict(ts=r["ts"], name=r["name"], status=r["status"], detail=r["detail"],
                                      ms=r["duration_ms"]) for r in conn.execute(
                    "SELECT * FROM health_checks WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT 2000",
                    (start - 330, end))]
            if "logs" in tables:
                noisy = " AND ".join("logger NOT LIKE ?" for _ in _NOISY_LOGGERS)
                out["logs"] = [dict(id=r["id"], ts=r["ts"], level=r["level"], logger=r["logger"],
                                    msg=r["message"][:300], trace=r["trace_id"],
                                    exc=(r["exception"] or "")[:1500] or None, service=r["service"])
                               for r in conn.execute(
                    f"SELECT * FROM logs WHERE ts BETWEEN ? AND ? AND (levelno >= 30 OR ({noisy})) "
                    "ORDER BY ts LIMIT 2000", (start, end, *(f"{n}%" for n in _NOISY_LOGGERS)))]
            if "events" in tables:
                out["events"] = [_event(r) for r in conn.execute(
                    "SELECT * FROM events WHERE ts BETWEEN ? AND ? AND kind != 'span.start' "
                    "ORDER BY ts LIMIT 2000", (start, end))]
            if "diagnoses" in tables:
                out["diagnoses"] = [_diagnosis(r) for r in conn.execute(
                    "SELECT * FROM diagnoses WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT 200",
                    (start, end + 3600))]
        except sqlite3.OperationalError as exc:
            out["store"] = "locked" if "locked" in str(exc) else "error"
            out["store_error"] = str(exc)[:200]
        finally:
            conn.close()
    out["audit"] = audit(stores, start, end)
    return redact_value(out)


def summary(stores: Stores, now: float | None = None) -> dict:
    """The home page's readouts: today's requests (by hour, failed, typical time to the first
    word) and the latest resource samples (models in Ollama with their GPU memory, CPU, RAM).

    An interruption (you talked over Nandi) is not a failure: those turns carry
    ``nandi.cancelled`` and were counted as failed before 2026-12-16.
    """
    now = time.time() if now is None else now
    lt = time.localtime(now)
    day = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    out: dict = {"store": "ok", "day_start": day, "now": now, "hour": lt.tm_hour, "requests": 0, "failed": 0,
                 "interrupted": 0, "by_hour": [0] * 24, "failed_by_hour": [0] * 24,
                 "first_word_p50_ms": None, "first_word_p90_ms": None, "models": [], "system": {},
                 "voice_outcome": None}
    try:
        conn = stores.telemetry()
    except sqlite3.Error:
        conn = None
    if conn is None:
        out["store"] = "missing"
        return out
    try:
        firsts = []
        for r in conn.execute(
                "SELECT start_ts, ok, json_extract(attributes, '$.\"nandi.first_chunk_ms\"') AS fc, "
                "json_extract(attributes, '$.\"nandi.cancelled\"') AS cancelled, error FROM spans "
                "WHERE name = 'nandi.turn' AND start_ts >= ? AND start_ts <= ?", (day, now)):
            hour = time.localtime(r["start_ts"]).tm_hour
            out["requests"] += 1
            out["by_hour"][hour] += 1
            interrupted = bool(r["cancelled"]) or str(r["error"] or "").startswith("TurnInterrupted")
            if interrupted:
                out["interrupted"] += 1
            elif not r["ok"]:
                out["failed"] += 1
                out["failed_by_hour"][hour] += 1
            if r["fc"] is not None:
                firsts.append(float(r["fc"]))
        if firsts:
            firsts.sort()
            out["first_word_p50_ms"] = firsts[len(firsts) // 2]
            out["first_word_p90_ms"] = firsts[min(len(firsts) - 1, int(len(firsts) * 0.9))]
        # Why Nandi did or didn't answer the latest speech (voice/diagnostics.py). None = never
        # reported, which the page shows as Unknown.
        r = conn.execute("SELECT ts, details FROM events WHERE kind = 'voice.outcome' "
                         "ORDER BY id DESC LIMIT 1").fetchone()
        if r is not None:
            det = json.loads(r["details"] or "{}") or {}
            if isinstance(det, dict) and det.get("kind"):
                out["voice_outcome"] = {"kind": det["kind"], "ts": r["ts"],
                                        **{k: det.get(k) for k in ("vad_ms", "rms", "transcript_len", "score")
                                           if det.get(k) is not None}}
        if "resources" in _tables(conn):
            last = conn.execute("SELECT MAX(ts) FROM resources WHERE kind = 'ollama_loaded'").fetchone()[0]
            if last is not None and now - last < 600:
                out["models_ts"] = last
                out["models"] = [dict(name=r["name"], vram_mb=r["value"], **json.loads(r["details"] or "{}"))
                                 for r in conn.execute(
                    "SELECT name, value, details FROM resources WHERE kind = 'ollama_model_vram_mb' "
                    "AND ts = ?", (last,))]
            for kind in ("system_cpu_percent", "system_ram_percent", "gpu_mem_percent", "gpu_util_percent"):
                r = conn.execute("SELECT ts, value FROM resources WHERE kind = ? ORDER BY ts DESC LIMIT 1",
                                 (kind,)).fetchone()
                if r is not None and now - r["ts"] < 600:
                    out["system"][kind] = r["value"]
    except sqlite3.OperationalError as exc:
        out["store"] = "locked" if "locked" in str(exc) else "error"
    finally:
        conn.close()
    return redact_value(out)


def audit(stores: Stores, start: float, end: float) -> list[dict]:
    try:
        conn = stores.main()
    except sqlite3.Error:
        return []
    if conn is None:
        return []
    try:
        if "audit_log" not in _tables(conn):
            return []
        return [dict(r) for r in conn.execute(
            "SELECT ts, session, tool, action, status, ok, message FROM audit_log "
            "WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT 2000", (start, end))]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _event(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "ts": r["ts"], "kind": r["kind"], "service": r["service"],
            "trace": r["trace_id"], "span": r["span_id"], "name": r["name"], "status": r["status"],
            "summary": r["summary"], "details": json.loads(r["details"] or "null")}


def _diagnosis(r: sqlite3.Row) -> dict:
    d = dict(r)
    for key in ("fix_steps", "evidence"):
        try:
            d[key] = json.loads(d[key] or "null")
        except ValueError:
            pass
    return d


def _escape_like(val: str) -> str:
    return val.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _store_err(exc: sqlite3.Error) -> str:
    return "locked" if "locked" in str(exc).lower() else "error"


def trace(stores: Stores, trace_id: str) -> dict:
    """One trace in full: every span with all its attributes, its log lines and its events."""
    try:
        conn = stores.telemetry()
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "spans": [], "logs": [], "events": []}
    if conn is None:
        return {"store": "missing", "spans": [], "logs": [], "events": []}
    try:
        tables = _tables(conn)
        spans = [_span(r, all_attrs=True) for r in conn.execute(
            "SELECT * FROM spans WHERE trace_id = ? ORDER BY start_ts", (trace_id,))]
        logs = []
        if "logs" in tables:
            logs = [dict(id=r["id"], ts=r["ts"], level=r["level"], logger=r["logger"], msg=r["message"],
                         span=r["span_id"], exc=r["exception"]) for r in conn.execute(
                "SELECT * FROM logs WHERE trace_id = ? ORDER BY ts LIMIT 500", (trace_id,))]
        events = []
        if "events" in tables:
            events = [_event(r) for r in conn.execute(
                "SELECT * FROM events WHERE trace_id = ? ORDER BY ts LIMIT 500", (trace_id,))]
        return redact_value({"store": "ok", "trace": trace_id, "spans": spans, "logs": logs,
                             "events": events})
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "trace": trace_id, "spans": [], "logs": [], "events": []}
    finally:
        conn.close()


def diagnosis(stores: Stores, diag_id: int) -> dict | None:
    try:
        conn = stores.telemetry()
    except sqlite3.Error:
        return None
    if conn is None:
        return None
    try:
        r = conn.execute("SELECT * FROM diagnoses WHERE id = ?", (diag_id,)).fetchone()
        return redact_value(_diagnosis(r)) if r else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def capabilities(stores: Stores, window_secs: float = 7 * 86400, now: float | None = None) -> dict:
    """Each capability with its status and numbers over the window.

    Status, as the plan defines it: *Executing* (a run started and not finished), *Failed*
    (its last run failed), *Disabled*, *Idle* (otherwise), *Never used* (no runs in the window).
    """
    now = time.time() if now is None else now
    try:
        conn = stores.telemetry()
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "capabilities": []}
    if conn is None:
        return {"store": "missing", "capabilities": []}
    try:
        tables = _tables(conn)
        caps = [dict(r) for r in conn.execute("SELECT * FROM capabilities ORDER BY name")] \
            if "capabilities" in tables else []
        runs: dict[str, list] = {}
        for r in conn.execute(
                "SELECT json_extract(attributes, '$.\"nandi.tool\"') AS tool, start_ts, duration_ms, ok, "
                "error, trace_id FROM spans WHERE name = 'nandi.tool' AND start_ts >= ? "
                "ORDER BY start_ts LIMIT 10000",
                (now - window_secs,)):
            runs.setdefault(r["tool"], []).append(r)
        live = {p["id"] for p in processes(conn, now) if p["state"] == "running"}
        executing = {s["attrs"].get("nandi.tool") for s in running(conn, now, live)
                     if s["name"] == "nandi.tool"}
        out = []
        for c in caps:
            c["functions"] = json.loads(c["functions"] or "[]")
            rs = runs.get(c["name"], [])
            durs = sorted(r["duration_ms"] for r in rs)
            last = rs[-1] if rs else None
            if not c["enabled"]:
                status = "Disabled"
            elif c["name"] in executing:
                status = "Executing"
            elif last is not None and not last["ok"]:
                status = "Failed"
            elif rs:
                status = "Idle"
            else:
                status = "Never used"
            c.update(status=status, runs=len(rs), failures=sum(1 for r in rs if not r["ok"]),
                     success_rate=(sum(1 for r in rs if r["ok"]) / len(rs)) if rs else None,
                     avg_ms=(sum(durs) / len(durs)) if durs else None,
                     p95_ms=durs[min(len(durs) - 1, int(0.95 * len(durs)))] if durs else None,
                     last_run=last["start_ts"] if last else None,
                     last_error=last["error"] if last is not None and not last["ok"] else None,
                     last_trace=last["trace_id"] if last else None)
            out.append(c)
        return redact_value({"store": "ok", "window_secs": window_secs, "capabilities": out})
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "capabilities": []}
    finally:
        conn.close()


def services(stores: Stores, now: float | None = None, interval_secs: float = 300,
             history_secs: float = 86400) -> dict:
    """Each health check as a service: its latest state and uptime over ``history_secs``.

    *Online* (OK), *Degraded* (WARN), *Offline* (FAIL), *Unknown* (no result newer than two
    check intervals): never healthy by default.
    """
    now = time.time() if now is None else now
    try:
        conn = stores.telemetry()
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "services": []}
    if conn is None:
        return {"store": "missing", "services": []}
    try:
        if "health_checks" not in _tables(conn):
            return {"store": "ok", "services": []}
        rows = conn.execute("SELECT * FROM health_checks WHERE ts >= ? ORDER BY ts LIMIT 5000",
                            (now - history_secs,)).fetchall()
        latest = {r["name"]: r for r in conn.execute(
            "SELECT h.* FROM health_checks h JOIN (SELECT name, MAX(id) AS id FROM health_checks "
            "GROUP BY name) l ON l.id = h.id")}
        by_name: dict[str, list] = {}
        for r in rows:
            by_name.setdefault(r["name"], []).append(r)
        out = []
        for name, r in sorted(latest.items()):
            stale = now - r["ts"] > 2 * interval_secs
            state = "Unknown" if stale else {"ok": "Online", "warn": "Degraded",
                                             "fail": "Offline"}.get(str(r["status"]).lower(), "Unknown")
            hist = by_name.get(name, [])
            ok = sum(1 for h in hist if str(h["status"]).lower() == "ok")
            fails = [h for h in hist if str(h["status"]).lower() == "fail"]
            oks = [h for h in hist if str(h["status"]).lower() == "ok"]
            out.append({"name": name, "state": state, "status": r["status"], "detail": r["detail"],
                        "ms": r["duration_ms"], "checked": r["ts"], "stale": stale,
                        "uptime": (ok / len(hist)) if hist else None, "samples": len(hist),
                        "last_ok": oks[-1]["ts"] if oks else None,
                        "last_fail": fails[-1]["ts"] if fails else None,
                        "last_fail_detail": fails[-1]["detail"] if fails else None})
        return redact_value({"store": "ok", "services": out, "interval_secs": interval_secs})
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "services": []}
    finally:
        conn.close()


def service_history(stores: Stores, name: str, now: float | None = None,
                    history_secs: float = 86400) -> dict:
    """Every result of one health check over ``history_secs``, oldest first (a service's page)."""
    now = time.time() if now is None else now
    try:
        conn = stores.telemetry()
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "name": name, "history": []}
    if conn is None:
        return {"store": "missing", "name": name, "history": []}
    try:
        if "health_checks" not in _tables(conn):
            return {"store": "ok", "name": name, "history": []}
        rows = [dict(ts=r["ts"], status=r["status"], detail=r["detail"], ms=r["duration_ms"])
                for r in conn.execute("SELECT * FROM health_checks WHERE name = ? AND ts >= ? "
                                      "ORDER BY ts LIMIT 5000",
                                      (name, now - history_secs))]
        return redact_value({"store": "ok", "name": name, "history": rows, "since": now - history_secs})
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "name": name, "history": []}
    finally:
        conn.close()


def logs(stores: Stores, *, since: float | None = None, until: float | None = None,
         level: int = 0, logger: str | None = None, trace_id: str | None = None,
         text: str | None = None, limit: int = 300) -> dict:
    try:
        conn = stores.telemetry()
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "logs": []}
    if conn is None:
        return {"store": "missing", "logs": []}
    try:
        if "logs" not in _tables(conn):
            return {"store": "ok", "logs": []}
        sql, params = "SELECT * FROM logs WHERE levelno >= ?", [int(level)]
        if since is not None:
            sql += " AND ts >= ?"
            params.append(since)
        if until is not None:
            sql += " AND ts <= ?"
            params.append(until)
        if logger:
            sql += " AND logger LIKE ? ESCAPE '\\'"
            params.append(f"{_escape_like(logger)}%")
        if trace_id:
            sql += " AND trace_id = ?"
            params.append(trace_id)
        if text:
            sql += " AND message LIKE ? ESCAPE '\\'"
            params.append(f"%{_escape_like(text)}%")
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(2000, int(limit))))
        rows = [dict(id=r["id"], ts=r["ts"], level=r["level"], logger=r["logger"], msg=r["message"],
                     trace=r["trace_id"], span=r["span_id"], exc=r["exception"], service=r["service"])
                for r in conn.execute(sql, params)]
        return redact_value({"store": "ok", "logs": rows})
    except sqlite3.Error as exc:
        return {"store": _store_err(exc), "logs": []}
    finally:
        conn.close()


# -- the live tail -----------------------------------------------------------------------------

CURSOR_KEYS = ("e", "s", "h", "l")   # events, spans (rowid), health checks, logs


def parse_cursor(text: str | None) -> dict[str, int] | None:
    """``"e:12,s:40,h:3,l:99"`` -> {"e": 12, ...}; None when absent or malformed."""
    if not text:
        return None
    out = {}
    try:
        for part in text.split(","):
            key, val = part.split(":", 1)
            if key in CURSOR_KEYS:
                out[key] = int(val)
    except ValueError:
        return None
    return out if set(out) == set(CURSOR_KEYS) else None


def format_cursor(cur: dict[str, int]) -> str:
    return ",".join(f"{k}:{cur[k]}" for k in CURSOR_KEYS)


def head_cursor(stores: Stores) -> dict[str, int]:
    """The newest row of each table now: a stream starting here sends only what comes next."""
    cur = {k: 0 for k in CURSOR_KEYS}
    try:
        conn = stores.telemetry()
    except sqlite3.Error:
        return cur
    if conn is None:
        return cur
    try:
        tables = _tables(conn)
        for key, sql, table in (("e", "SELECT MAX(id) FROM events", "events"),
                                ("s", "SELECT MAX(rowid) FROM spans", "spans"),
                                ("h", "SELECT MAX(id) FROM health_checks", "health_checks"),
                                ("l", "SELECT MAX(id) FROM logs", "logs")):
            if table in tables:
                cur[key] = conn.execute(sql).fetchone()[0] or 0
        return cur
    except sqlite3.Error:
        return cur
    finally:
        conn.close()


def tail(stores: Stores, cur: dict[str, int], now: float | None = None, limit: int = 500) -> tuple[dict, dict]:
    """New rows after ``cur``: (batch, new cursor). The batch has the window payload's keys."""
    now = time.time() if now is None else now
    batch = {"spans": [], "starts": [], "events": [], "health": [], "logs": [], "processes": []}
    new = dict(cur)
    try:
        conn = stores.telemetry()
    except sqlite3.Error as exc:
        batch["store"] = _store_err(exc)
        return batch, new
    if conn is None:
        batch["store"] = "missing"
        return batch, new
    try:
        tables = _tables(conn)
        if "spans" in tables:
            rows = conn.execute("SELECT rowid AS rid, * FROM spans WHERE rowid > ? ORDER BY rowid LIMIT ?",
                                (cur["s"], limit)).fetchall()
            batch["spans"] = [_span(r) for r in rows if r["name"] not in _HIDDEN_SPANS]
            if rows:
                new["s"] = rows[-1]["rid"]
        if "events" in tables:
            rows = conn.execute("SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?",
                                (cur["e"], limit)).fetchall()
            for r in rows:
                if r["kind"] == "span.start":
                    if r["name"] in _HIDDEN_SPANS:
                        continue
                    attrs = json.loads(r["details"] or "{}")
                    batch["starts"].append({"trace": r["trace_id"], "id": r["span_id"],
                                            "parent": r["parent_id"], "name": r["name"],
                                            "service": r["service"], "start": r["ts"], "dur": None,
                                            "ok": True, "error": None, "running": True,
                                            "process": r["process_id"], "attrs": {k: v for k, v in attrs.items() if k in _VIEW_ATTRS}})
                else:
                    batch["events"].append(_event(r))
            if rows:
                new["e"] = rows[-1]["id"]
        if "health_checks" in tables:
            rows = conn.execute("SELECT * FROM health_checks WHERE id > ? ORDER BY id LIMIT ?",
                                (cur["h"], limit)).fetchall()
            batch["health"] = [dict(ts=r["ts"], name=r["name"], status=r["status"], detail=r["detail"],
                                    ms=r["duration_ms"]) for r in rows]
            if rows:
                new["h"] = rows[-1]["id"]
        if "logs" in tables:
            rows = conn.execute("SELECT * FROM logs WHERE id > ? ORDER BY id LIMIT ?",
                                (cur["l"], limit)).fetchall()
            batch["logs"] = [dict(id=r["id"], ts=r["ts"], level=r["level"], logger=r["logger"],
                                  msg=r["message"][:300], trace=r["trace_id"],
                                  exc=(r["exception"] or "")[:1500] or None, service=r["service"])
                             for r in rows
                             if r["levelno"] >= 30 or not r["logger"].startswith(_NOISY_LOGGERS)]
            if rows:
                new["l"] = rows[-1]["id"]
        batch["processes"] = processes(conn, now)
    except sqlite3.Error as exc:
        batch["store"] = _store_err(exc)
        return redact_value(batch), cur
    finally:
        conn.close()
    batch["store"] = "ok"
    return redact_value(batch), new
