"""Self-healing (Phase 3): health checks, watchdog, process supervisor.

* ``checks``: probes of Ollama, the database, disk, and turn error rate /
  latency read from the traces.
* ``monitor``: runs the checks, records them, announces failures and recoveries.
* ``watchdog``: restarts dead components (notifier thread, local Ollama) with
  backoff and a crash-loop limit.
* ``supervisor``: ``leo supervise`` restarts a crashed Leo process.
* ``runtime``: schedules all of it inside ``leo serve`` / ``leo voice``.
"""

from __future__ import annotations

from .checks import FAIL, OK, WARN, CheckResult, HealthCheck, build_checks, worst
from .monitor import HealthMonitor, HealthReport
from .runtime import SelfHealing, start_self_healing
from .watchdog import Watchdog

__all__ = [
    "FAIL", "OK", "WARN", "CheckResult", "HealthCheck", "HealthMonitor", "HealthReport",
    "SelfHealing", "Watchdog", "build_checks", "start_self_healing", "worst",
]
