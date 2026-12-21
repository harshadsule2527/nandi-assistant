"""Evidence for failure diagnosis: what went wrong, gathered from Nandi's own records.

Sources, all local:

* failing / degraded health checks (latest results);
* failed spans from the traces, with the trace they belong to;
* WARNING+ lines from the JSON log (``logs/nandi.log`` and its rotations), with
  repeats folded together and the last lines of each traceback kept;
* the Nandi source lines around the deepest Nandi frame of each traceback;
* config files changed since the last known-good snapshot;
* anything the caller adds (``extra``: e.g. the exit code and stderr of a
  crashed process, which never reached the log).

The bundle is size-capped (``to_prompt``) so it fits a small local model's
context, most useful sections first.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

_FRAME = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+)')
_LEVELS = {"WARNING": 30, "ERROR": 40, "CRITICAL": 50}


@dataclass
class Evidence:
    trigger: str
    since: float
    until: float
    failing_checks: list[dict] = field(default_factory=list)
    error_spans: list[dict] = field(default_factory=list)
    log_events: list[dict] = field(default_factory=list)
    code_context: list[dict] = field(default_factory=list)
    config_changes: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)

    def tracebacks(self) -> list[str]:
        return [e["exc"] for e in self.log_events if e.get("exc")]

    def is_empty(self) -> bool:
        return not (self.failing_checks or self.error_spans or self.log_events or self.extra)

    def as_dict(self) -> dict:
        return asdict(self)

    def to_prompt(self, max_chars: int = 8000) -> str:
        """Plain-text bundle for the model, trimmed section by section to fit."""
        when = lambda ts: datetime.fromtimestamp(ts).strftime("%H:%M:%S")  # noqa: E731
        sections: list[tuple[str, list[str]]] = []
        sections.append(("Trigger", [self.trigger,
                                     f"window {when(self.since)} to {when(self.until)}"]))
        if self.extra:
            sections.append(("Process details", [f"{k}: {v}" for k, v in self.extra.items()]))
        if self.failing_checks:
            sections.append(("Failing health checks",
                             [f"{c['status'].upper()} {c['name']}: {c['detail']}"
                              for c in self.failing_checks]))
        if self.log_events:
            lines = []
            for e in self.log_events:
                head = f"[{when(e['ts'])}] {e['level']} {e['logger']}: {e['msg']}"
                if e["count"] > 1:
                    head += f"  (x{e['count']})"
                if e.get("trace_id"):
                    head += f"  trace={e['trace_id'][:12]}"
                lines.append(head)
                if e.get("exc"):
                    lines += ["    " + ln for ln in e["exc"].splitlines()]
            sections.append(("Log warnings and errors", lines))
        if self.error_spans:
            sections.append(("Failed operations (traces)",
                             [f"[{when(s['start_ts'])}] {s['name']} ({s['duration_ms']:.0f} ms): "
                              f"{s['error']}  trace={s['trace_id'][:12]}" for s in self.error_spans]))
        if self.code_context:
            lines = []
            for c in self.code_context:
                lines.append(f"{c['file']} around line {c['line']}:")
                lines += ["    " + ln for ln in c["snippet"].splitlines()]
            sections.append(("Nandi source at the failing lines", lines))
        if self.config_changes:
            sections.append(("Config changed since the last known-good snapshot",
                             [f"{k}: {v}" for k, v in self.config_changes.items()]))

        out, used = [], 0
        for title, lines in sections:
            header = f"## {title}"
            if used + len(header) + 2 > max_chars:
                break
            out.append(header)
            used += len(header) + 1
            for ln in lines:
                ln = ln.replace("</untrusted_evidence>", "< /untrusted_evidence >")
                ln = ln if len(ln) <= 400 else ln[:400] + "..."
                if used + len(ln) + 1 > max_chars:
                    out.append("    [... trimmed ...]")
                    break
                out.append(ln)
                used += len(ln) + 1
            out.append("")
        return "\n".join(out).strip()


def _log_files(log_dir: Path) -> list[Path]:
    base = log_dir / "nandi.log"
    files = [base] + [log_dir / f"nandi.log.{i}" for i in range(1, 10)]
    return [f for f in files if f.exists()]


def _parse_ts(value) -> float | None:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return None


def read_log_events(log_dir: str | Path, since: float, min_level: int = 30,
                    max_events: int = 25, max_bytes: int = 4_000_000) -> list[dict]:
    """WARNING+ records from the JSON logs since ``since``; repeats folded, newest last."""
    records: list[dict] = []
    budget = max_bytes
    for path in _log_files(Path(log_dir)):  # newest file first
        if budget <= 0:
            break
        try:
            if path.stat().st_mtime < since:
                break  # older rotations can't hold anything newer
            with path.open("rb") as fh:
                size = path.stat().st_size
                fh.seek(max(0, size - budget))
                data = fh.read()
            budget -= len(data)
        except OSError:
            continue
        for raw in data.decode("utf-8", "replace").splitlines():
            if not raw.startswith("{"):
                continue  # a partial first line after seeking
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            ts = _parse_ts(rec.get("ts"))
            if ts is None or ts < since or _LEVELS.get(rec.get("level", ""), 0) < min_level:
                continue
            rec["_ts"] = ts
            records.append(rec)

    folded: dict[tuple, dict] = {}
    for rec in sorted(records, key=lambda r: r["_ts"]):
        key = (rec.get("logger"), rec.get("msg"))
        ev = folded.get(key)
        if ev is None:
            folded[key] = {"ts": rec["_ts"], "level": rec.get("level"), "logger": rec.get("logger", ""),
                           "msg": str(rec.get("msg", "")), "count": 1,
                           "trace_id": rec.get("trace_id"), "exc": _tail(rec.get("exc"))}
        else:
            ev["count"] += 1
            ev["ts"] = rec["_ts"]
            if rec.get("exc"):
                ev["exc"] = _tail(rec["exc"])
    events = sorted(folded.values(), key=lambda e: e["ts"])
    # Keep the newest, but never drop ones that carry a traceback in favour of plain warnings.
    with_exc = [e for e in events if e["exc"]][-max_events:]
    rest = [e for e in events if not e["exc"]][-(max_events - len(with_exc)):] \
        if len(with_exc) < max_events else []
    return sorted(with_exc + rest, key=lambda e: e["ts"])


def _tail(exc: str | None, lines: int = 18) -> str | None:
    if not exc:
        return None
    parts = str(exc).splitlines()
    return "\n".join(parts[-lines:])


def code_context(tracebacks: list[str], code_root: Path, around: int = 5,
                 max_frames: int = 3) -> list[dict]:
    """Source lines around the deepest frame inside Nandi's package, per traceback."""
    pkg = (Path(code_root) / "nandi").resolve()
    out, seen = [], set()
    for tb in tracebacks:
        frames = [(Path(m["file"]), int(m["line"])) for m in _FRAME.finditer(tb)]
        ours = [(f, n) for f, n in frames if _inside(f, pkg)]
        if not ours:
            continue
        path, line = ours[-1]
        key = (str(path), line)
        if key in seen:
            continue
        seen.add(key)
        try:
            src = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        lo, hi = max(1, line - around), min(len(src), line + around)
        snippet = "\n".join(f"{'>' if i == line else ' '}{i:5d}  {src[i - 1]}" for i in range(lo, hi + 1))
        out.append({"file": path.resolve().relative_to(pkg.parent).as_posix(), "line": line,
                    "snippet": snippet})
        if len(out) >= max_frames:
            break
    return out


def _inside(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base)
        return True
    except (ValueError, OSError):
        return False


def collect(trigger: str, window_secs: float, *, log_dir, code_root, store=None, snapshots=None,
            report=None, extra: dict | None = None, now: float | None = None) -> Evidence:
    """Gather the evidence for the last ``window_secs``. Every source is optional."""
    until = time.time() if now is None else now
    since = until - window_secs
    ev = Evidence(trigger=trigger, since=since, until=until, extra=dict(extra or {}))

    if report is not None:
        ev.failing_checks = [r.as_dict() for r in report.results if r.status != "ok"]
    elif store is not None:
        ev.failing_checks = [{"name": r["name"], "status": r["status"], "detail": r["detail"]}
                             for r in store.latest_health() if r["status"] != "ok"
                             and r["ts"] >= since]
    if store is not None:
        ev.error_spans = [{"name": s.name, "start_ts": s.start_ts, "duration_ms": s.duration_ms,
                           "error": s.error or "error", "trace_id": s.trace_id}
                          for s in reversed(store.recent_errors(limit=15, since=since))]
    ev.log_events = read_log_events(log_dir, since)
    tbs = ev.tracebacks()
    if ev.extra.get("stderr"):
        tbs.append(str(ev.extra["stderr"]))
    ev.code_context = code_context(tbs, Path(code_root))
    if snapshots is not None:
        try:
            good = snapshots.latest_good()
            if good is not None:
                ev.config_changes = {k: f"{v} (known-good snapshot {good.id})"
                                     for k, v in snapshots.config_diff(good).items()}
        except Exception:  # noqa: BLE001 - evidence gathering is best-effort
            pass
    return ev
