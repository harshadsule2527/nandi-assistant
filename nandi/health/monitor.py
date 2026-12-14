"""Runs health checks, records the results, and speaks up when something breaks.

Notifications go out only on changes: a check that starts failing, and a
failing check that recovers. A check stuck in "fail" is reported once, not
every run. "warn" is logged but not announced (it is not worth interrupting
you for a slow turn).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..logging_setup import get_logger
from ..observability import span
from .checks import FAIL, OK, CheckResult, HealthCheck, worst

log = get_logger("nandi.health")


@dataclass
class HealthReport:
    ts: float
    status: str
    results: list[CheckResult] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"ts": self.ts, "status": self.status, "checks": [r.as_dict() for r in self.results]}


class HealthMonitor:
    def __init__(self, checks: list[HealthCheck], store=None,
                 notify: Callable[[str, str], None] | None = None, announce: bool = True,
                 on_failure: Callable[[list[CheckResult]], bool] | None = None):
        """``announce=False`` skips the change log lines and notifications (a
        one-off ``nandi health`` run prints its results itself).

        ``on_failure`` gets the checks that just started failing; when it returns
        True it has taken over telling you (self-healing runs a diagnosis and
        sends one notification with the cause and fix instead of a bare alert).
        """
        self.checks = checks
        self.store = store
        self.notify = notify
        self.announce = announce
        self.on_failure = on_failure
        self._last: dict[str, str] = {}
        self._lock = threading.Lock()  # scheduled and on-demand runs never overlap
        self.last_report: HealthReport | None = None

    def run(self) -> HealthReport:
        with self._lock, span("nandi.health") as sp:
            ts = time.time()
            results = [self._run_one(c) for c in self.checks]
            report = HealthReport(ts=ts, status=worst(r.status for r in results), results=results)
            sp.set_attribute("nandi.health.status", report.status)
            bad = [r.name for r in results if r.status != OK]
            if bad:
                sp.set_attribute("nandi.health.not_ok", ",".join(bad))
            if self.store is not None:
                try:
                    self.store.add_health(ts, results)
                except Exception:  # noqa: BLE001 - recording must not stop the checks
                    log.exception("could not record health results")
            self.last_report = report  # before announcing: the failure hook reads it
            if self.announce:
                self._announce_changes(results)
            return report

    def _run_one(self, check: HealthCheck) -> CheckResult:
        started = time.perf_counter()
        try:
            status, detail = check.run()
        except Exception as exc:  # noqa: BLE001 - a broken check is itself a failure
            log.exception("health check %s crashed", check.name)
            status, detail = FAIL, f"check crashed: {type(exc).__name__}: {exc}"
        return CheckResult(check.name, status, detail, (time.perf_counter() - started) * 1000)

    def _announce_changes(self, results: list[CheckResult]) -> None:
        newly_failed: list[CheckResult] = []
        for r in results:
            before = self._last.get(r.name)
            self._last[r.name] = r.status
            if r.status == before:
                continue
            extra = {"check": r.name, "status": r.status, "previous": before, "detail": r.detail}
            if r.status == FAIL:
                log.error("health check failing: %s: %s", r.name, r.detail, extra=extra)
                newly_failed.append(r)
            elif before == FAIL:
                log.warning("health check recovered: %s: %s", r.name, r.detail, extra=extra)
                self._notify("Nandi recovered", f"{r.name}: {r.detail}")
            elif r.status != OK:
                log.warning("health check degraded: %s: %s", r.name, r.detail, extra=extra)
        if not newly_failed:
            return
        handled = False
        if self.on_failure is not None:
            try:
                handled = bool(self.on_failure(newly_failed))
            except Exception:  # noqa: BLE001 - fall back to a plain alert
                log.exception("failure handler crashed")
        if not handled:
            for r in newly_failed:
                self._notify("Nandi health problem", f"{r.name}: {r.detail}")

    def _notify(self, title: str, text: str) -> None:
        if self.notify is None:
            return
        try:
            self.notify(title, text)
        except Exception:  # noqa: BLE001
            log.exception("health notification failed")
