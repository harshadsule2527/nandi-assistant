"""Probation: an adopted change is watched in real use, and undone if Nandi got worse.

For ``[improve] probation_hours`` after a switchover, Nandi's real conversations (telemetry
``nandi.turn`` spans) are compared with the ``baseline_days`` before it:

* error rate up by more than 10 points (and at least 2 errors), or
* the median time to the first words up by more than 30 % (and 150 ms)

marks the change for undo, which happens at the next switchover (under the supervisor,
as soon as Nandi is idle). With at least ``probation_min_turns`` conversations in both
periods and the time up, the change is kept. A change you barely used during probation is
kept once three probation periods have passed.

This module also asks a supervised, idle Nandi to restart when a switch is waiting.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..logging_setup import get_logger
from .adopt import mark_rollback, other_runtimes, pending
from .store import Adoption, ImproveStore

log = get_logger("nandi.improve.watch")

ERROR_RATE_RISE = 0.10
LATENCY_RISE = 0.30
LATENCY_FLOOR_MS = 150


@dataclass
class LiveStats:
    turns: int
    errors: int
    first_p50: float | None

    @property
    def error_rate(self) -> float:
        return self.errors / self.turns if self.turns else 0.0


def live_stats(telemetry, start: float, end: float) -> LiveStats:
    window = max(0.0, end - start)
    turn = next((s for s in telemetry.operation_stats(window, now=end, prefix="nandi.turn")
                 if s.name == "nandi.turn"), None)
    firsts = telemetry.attribute_values("nandi.turn", "nandi.first_chunk_ms", window, now=end)
    return LiveStats(turn.count if turn else 0, turn.errors if turn else 0,
                     telemetry.percentile(firsts, 0.5) if firsts else None)


def regression(before: LiveStats, after: LiveStats) -> str | None:
    if after.error_rate > before.error_rate + ERROR_RATE_RISE and after.errors >= 2:
        return (f"errors went from {before.error_rate:.0%} to {after.error_rate:.0%} of "
                "conversations")
    if (before.first_p50 and after.first_p50
            and after.first_p50 > before.first_p50 * (1 + LATENCY_RISE)
            and after.first_p50 - before.first_p50 > LATENCY_FLOOR_MS):
        return (f"replies got slower: first words {before.first_p50:.0f} ms -> "
                f"{after.first_p50:.0f} ms")
    return None


def check_probation(config, store: ImproveStore, telemetry, now: float | None = None,
                    notify=None) -> list[str]:
    """Judge every adoption in probation. Returns what happened, as sentences."""
    if telemetry is None:
        return []
    now = time.time() if now is None else now
    i = lambda key, default: config.get("improve", key, default=default)  # noqa: E731
    baseline = float(i("baseline_days", 3)) * 86400
    min_turns = int(i("probation_min_turns", 10))
    period = float(i("probation_hours", 24)) * 3600
    out = []
    for a in store.adoptions(("applied",)):
        if a.applied_ts is None:
            continue
        c = store.candidate(a.candidate_id)
        before = live_stats(telemetry, a.applied_ts - baseline, a.applied_ts)
        after = live_stats(telemetry, a.applied_ts, now)
        worse = None
        if after.turns >= min_turns:
            if before.turns >= min_turns:
                worse = regression(before, after)
            elif after.error_rate > ERROR_RATE_RISE and after.errors >= 2:
                # Without enough pre-adoption baseline turns, still catch clearly broken post-adoption runs.
                worse = f"errors reached {after.error_rate:.0%} of conversations"
        if worse:
            mark_rollback(store, a, f"after adopting it, {worse}")
            out.append(f"undoing {c.title}: {worse}")
            log.warning("probation failed for %s: %s", c.key, worse)
            if notify is not None:
                notify("Nandi self-improvement", f"{c.title} made Nandi worse ({worse}); "
                       "it will be undone at the next restart.",
                       spoken="A change I made to myself made things worse, so I'm undoing it.")
            continue
        enough = after.turns >= min_turns and now >= (a.probation_until or 0)
        if enough or now >= (a.probation_until or 0) + 2 * period:
            _keep(store, a)
            out.append(f"kept {c.title}")
    return out


def _keep(store: ImproveStore, a: Adoption) -> None:
    store.update_adoption(int(a.id), status="kept", done_ts=time.time())
    store.update_candidate(a.candidate_id, status="kept")


def maybe_restart(config, store: ImproveStore, telemetry, now: float | None = None) -> bool:
    """Ask a supervised, idle Nandi to restart so a waiting switch (or undo) happens."""
    from ..research.agent import is_idle
    from .adopt import FileLock
    from .restart import request_restart, supervised

    if not supervised() or not config.get("improve", "restart_when_idle", default=True):
        return False
    if FileLock is None:
        return False  # switchover cannot run without filelock; don't restart-loop
    waiting = pending(store)
    if not waiting:
        return False
    now = time.time() if now is None else now
    if not is_idle(telemetry, float(config.get("improve", "idle_mins", default=15)), now):
        return False
    if other_runtimes(config):
        # Another Nandi (a chat, a second service) would block the switch: restarting now
        # would only restart again later. It happens when that one is closed.
        return False
    undo = any(a.status == "rollback_pending" for a in waiting)
    return request_restart("undoing a change" if undo else "adopting an improvement")
