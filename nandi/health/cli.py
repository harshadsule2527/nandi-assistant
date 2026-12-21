"""``nandi health``, ``nandi status`` and ``nandi snapshot``: self-healing in the terminal."""

from __future__ import annotations

import sys
import time
from datetime import datetime

from ..observability import open_store, telemetry_store
from .checks import FAIL, build_checks
from .monitor import HealthMonitor
from .snapshots import PERMISSIONS_FILE, SnapshotManager

_MARK = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _snapshots(config) -> SnapshotManager | None:
    return SnapshotManager.from_config(config) if config.get("snapshots", "enabled", default=True) else None


def _check(config, snapshots):
    store = telemetry_store()
    return HealthMonitor(build_checks(config, store=store, snapshots=snapshots), store=store,
                         announce=False).run()


def _print_report(report) -> None:
    print(f"Nandi health: {report.status.upper()}")
    for r in report.results:
        print(f"  {_MARK.get(r.status, r.status):4}  {r.name:<12} {r.detail}")


def run_health(config) -> int:
    """Run every check now and print the results. Exit code 1 if any check fails.
    A healthy run also takes a known-good snapshot when one is due."""
    snapshots = _snapshots(config)
    report = _check(config, snapshots)
    _print_report(report)
    if snapshots is not None:
        snap = snapshots.after_health(report)
        if snap is not None:
            print(f"\nSaved known-good snapshot {snap.id}.")
    return 1 if report.status == FAIL else 0


# -- snapshots -------------------------------------------------------------------


def _describe(snap) -> str:
    good = "known-good" if snap.healthy else ("not checked" if snap.health_status is None
                                               else f"health {snap.health_status}")
    git = ""
    if snap.git:
        git = f"  code {snap.git['commit'][:10]}{' +local changes' if snap.git.get('dirty') else ''}"
    return f"{snap.id:<18} {snap.when}  {snap.label:<22} {good:<12}{git}"


def snapshot_list(config) -> int:
    mgr = SnapshotManager.from_config(config)
    snaps = mgr.snapshots()
    if not snaps:
        print("No snapshots yet. Take one with: python -m nandi snapshot create")
        return 0
    for snap in snaps:
        print(_describe(snap))
    return 0


def snapshot_create(config, label: str = "manual") -> int:
    """Health check first, so the snapshot is marked known-good only if it is."""
    mgr = SnapshotManager.from_config(config)
    report = _check(config, mgr)
    _print_report(report)
    snap = mgr.create(label=label, health_status=report.status)
    state = "known-good" if snap.healthy else "NOT known-good (a check is failing)"
    print(f"\nSnapshot {snap.id} saved, {state}.")
    return 0


def snapshot_show(config, sid: str) -> int:
    mgr = SnapshotManager.from_config(config)
    try:
        snap = mgr.get(sid)
    except KeyError as exc:
        print(exc.args[0])
        return 1
    print(_describe(snap))
    print(f"  stored in {snap.path}")
    print("  config: " + (", ".join(sorted(snap.files)) or "none"))
    print("  data:   " + (", ".join(f"{k} ({v / 1024:.0f} KB)" for k, v in snap.databases.items())
                          or "none"))
    diff = mgr.config_diff(snap)
    print("  config since then: " + (", ".join(f"{k} {v}" for k, v in diff.items()) or "unchanged"))
    if snap.git:
        print(f"  code: git commit {snap.git['commit']}"
              f"{' (with uncommitted changes, not captured)' if snap.git.get('dirty') else ''}")
    return 0


def snapshot_restore(config, sid: str, only: str | None = None, yes: bool = False) -> int:
    mgr = SnapshotManager.from_config(config)
    try:
        snap = mgr.get(sid)
    except KeyError as exc:
        print(exc.args[0])
        return 1
    do_config, do_data = only in (None, "config"), only in (None, "data")
    print(f"Restore snapshot {_describe(snap)}")
    if do_config:
        diff = mgr.config_diff(snap)
        print("  config: " + (", ".join(f"{k} ({v})" for k, v in diff.items()) or "already the same"))
        if PERMISSIONS_FILE in diff:
            print(f"  note: this also restores {PERMISSIONS_FILE}, which may re-allow access you removed")
    if do_data and snap.databases:
        print(f"  data: replaces {', '.join(snap.databases)} with the copy from {snap.when}; "
              "conversations, memories and reminders added since then are lost")
    print("  A pre-restore snapshot of the current state is taken first, so this can be undone.")
    if not yes:
        if not sys.stdin.isatty():
            print("Not restoring: confirm with --yes when running non-interactively.")
            return 1
        if input("Type yes to restore: ").strip().lower() != "yes":
            print("Cancelled.")
            return 1
    before, restored = mgr.restore(sid, config=do_config, data=do_data)
    print(f"Restored: {', '.join(restored) or 'nothing (already the same)'}.")
    print(f"Undo with: python -m nandi snapshot restore {before.id}")
    if do_config and any(r.startswith("config/") for r in restored):
        print("Restart Nandi to use the restored config.")
    return 0


def _scoped_store(config):
    """Return ``(store, owned)`` so CLI commands close stores they opened themselves."""
    existing = telemetry_store()
    if existing is not None:
        return existing, False
    return open_store(config), True


def print_status(config, window_mins: float = 60, errors: int = 10) -> int:
    """Latest health, per-operation metrics, and recent errors from the telemetry store."""
    store, owned = _scoped_store(config)
    window = window_mins * 60
    try:
        latest = store.latest_health()
        print("Last health checks:")
        if not latest:
            print("  none recorded yet (run: python -m nandi health)")
        for row in latest:
            print(f"  {_MARK.get(row['status'], row['status']):4}  {row['name']:<12} {row['detail']}"
                  f"  ({_when(row['ts'])})")

        stats = store.operation_stats(window)
        print(f"\nOperations, last {window_mins:g} min:")
        if not stats:
            print("  no traces in this window (is tracing on? pip install -e \".[ops]\")")
        else:
            print(f"  {'operation':<28}{'count':>7}{'errors':>8}{'p50 ms':>10}{'p95 ms':>10}{'max ms':>10}")
            for s in stats:
                print(f"  {s.name[:27]:<28}{s.count:>7}{s.errors:>8}{s.p50_ms:>10.0f}{s.p95_ms:>10.0f}"
                      f"{s.max_ms:>10.0f}")
        first = store.attribute_values("nandi.turn", "nandi.first_chunk_ms", window)
        if first:
            print(f"  time to first word: p50 {store.percentile(first, 0.5):.0f} ms, "
                  f"p95 {store.percentile(first, 0.95):.0f} ms ({len(first)} turns)")

        recent = store.recent_errors(limit=errors, since=time.time() - window)
        print(f"\nRecent errors, last {window_mins:g} min:")
        if not recent:
            print("  none")
        for e in recent:
            print(f"  {_when(e.start_ts)}  {e.name}: {e.error or 'error'}  [trace {e.trace_id[:12]}]")
        return 0
    finally:
        if owned:
            store.close()


# -- diagnosis -------------------------------------------------------------------


def _diag_store(config):
    return telemetry_store() or open_store(config)


def _print_diagnosis(d, full: bool = False) -> None:
    by = {"playbook": "known problem", "llm": f"local model {d.model or ''}".strip(),
          "none": "no diagnosis"}.get(d.source, d.source)
    print(f"Diagnosis #{d.id}  {_when(d.ts)}  ({by}, confidence {d.confidence})")
    print(f"  trigger: {d.trigger}")
    print(f"  {d.summary}")
    if d.cause and d.cause != d.summary:
        print(f"  cause: {d.cause}")
    if d.fix_steps:
        print("  fix:")
        for i, step in enumerate(d.fix_steps, 1):
            print(f"    {i}. {step}")
    if d.code_change:
        print(f"  proposed code change: {d.code_change}")
        if d.status == "open":
            print(f"    (not applied; to have the coding agent try it: python -m nandi diagnose fix {d.id})")
    if d.status != "open":
        print(f"  status: {d.status}{f' ({d.fix_ref})' if d.fix_ref else ''}")
    if full:
        ev = d.evidence or {}
        checks = ev.get("failing_checks") or []
        events = ev.get("log_events") or []
        spans = ev.get("error_spans") or []
        print(f"\n  evidence: {len(checks)} failing checks, {len(events)} log events, "
              f"{len(spans)} failed operations")
        for c in checks:
            print(f"    {c['status'].upper():4}  {c['name']}: {c['detail']}")
        for e in events[-8:]:
            repeat = f"  (x{e['count']})" if e.get("count", 1) > 1 else ""
            print(f"    {_when(e['ts'])}  {e['level']} {e['logger']}: {e['msg']}{repeat}")
            if e.get("exc"):
                print("      " + e["exc"].strip().splitlines()[-1])
        for c in ev.get("code_context") or []:
            print(f"    at {c['file']}:{c['line']}")


def diagnose_run(config, window_mins: float | None = None) -> int:
    from .diagnosis import Diagnoser

    store, owned = _scoped_store(config)
    try:
        snapshots = _snapshots(config)
        report = _check(config, snapshots)
        diagnoser = Diagnoser.from_config(config, store=store, snapshots=snapshots)
        print("Diagnosing (this can take a minute when the local model is asked)...", flush=True)
        d = diagnoser.diagnose("manual (nandi diagnose)", report=report,
                               window_secs=window_mins * 60 if window_mins else None)
        _print_diagnosis(d, full=True)
        return 0
    finally:
        if owned:
            store.close()


def diagnose_list(config) -> int:
    store, owned = _scoped_store(config)
    try:
        rows = store.diagnoses(limit=20)
        if not rows:
            print("No diagnoses yet. Run one with: python -m nandi diagnose")
            return 0
        for d in rows:
            flag = " [code fix proposed]" if d.code_change and d.status == "open" else \
                (f" [{d.status}]" if d.status != "open" else "")
            print(f"#{d.id:<4} {_when(d.ts)}  {d.source:<8} {d.summary[:90]}{flag}")
        return 0
    finally:
        if owned:
            store.close()


def diagnose_show(config, diag_id: int) -> int:
    store, owned = _scoped_store(config)
    try:
        d = store.get_diagnosis(diag_id)
        if d is None:
            print(f"No diagnosis #{diag_id}.")
            return 1
        _print_diagnosis(d, full=True)
        return 0
    finally:
        if owned:
            store.close()


def _fix_task(d) -> str:
    ev = d.evidence or {}
    tb = next((e["exc"] for e in reversed(ev.get("log_events") or []) if e.get("exc")), "")
    where = "; ".join(f"{c['file']}:{c['line']}" for c in ev.get("code_context") or [])
    parts = [f"Fix a bug that Nandi's self-diagnosis found in its own code (diagnosis #{d.id}).",
             f"Problem: {d.summary}", f"Cause: {d.cause}", f"Change to make: {d.code_change}"]
    if where:
        parts.append(f"Failing location: {where}")
    if tb:
        parts.append("Traceback (end):\n" + tb.strip())
    parts.append("Make the smallest change that fixes it. Add or update a test that fails without "
                 "the fix, and keep all existing tests passing. Do not weaken permission checks, "
                 "confirmations or the audit log.")
    return "\n\n".join(parts)


def diagnose_fix(config, diag_id: int, yes: bool = False) -> int:
    """Hand a proposed code change to the coding agent, after you approve it."""
    from ..tools.self_fix import run_self_fix

    store, owned = _scoped_store(config)
    try:
        d = store.get_diagnosis(diag_id)
        if d is None:
            print(f"No diagnosis #{diag_id}.")
            return 1
        if not d.code_change:
            print(f"Diagnosis #{diag_id} doesn't propose a code change; its fix steps are for you:")
            _print_diagnosis(d)
            return 1
        if d.status not in ("open", "fix_failed"):
            print(f"Diagnosis #{diag_id} already has a fix: {d.status} {d.fix_ref or ''}".strip())
            return 1

        result = run_self_fix(config, _fix_task(d), source="diagnose", audit_args={"diagnosis": diag_id},
                              yes=yes, on_start=lambda: store.set_diagnosis_status(diag_id, "fix_started"))
        if result.started:
            store.set_diagnosis_status(diag_id, "fix_done" if result.made_changes else "fix_failed",
                                       result.branch)
        print(result.message)
        return 0 if result.made_changes else 1
    finally:
        if owned:
            store.close()
