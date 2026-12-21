"""Self-healing (Phase 3): health checks, watchdog, process supervisor.

* ``checks``: probes of Ollama, the database, disk, and turn error rate /
  latency read from the traces.
* ``monitor``: runs the checks, records them, announces failures and recoveries.
* ``watchdog``: restarts dead components (notifier thread, local Ollama) with
  backoff and a crash-loop limit.
* ``supervisor``: ``nandi supervise`` restarts a crashed Nandi process.
* ``runtime``: schedules all of it inside ``nandi serve`` / ``nandi voice``.
"""

from __future__ import annotations

from .checks import FAIL, OK, WARN, CheckResult, HealthCheck, build_checks, worst
from .monitor import HealthMonitor, HealthReport
from .watchdog import Watchdog

__all__ = [
    "FAIL", "OK", "WARN", "CheckResult", "HealthCheck", "HealthMonitor", "HealthReport",
    "SelfHealing", "Watchdog", "build_checks", "start_self_healing", "worst",
]


def __getattr__(name: str):
    if name in ("SelfHealing", "start_self_healing"):
        from . import runtime

        return getattr(runtime, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
