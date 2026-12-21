"""Timed jobs on APScheduler: fixed intervals and crontab-style times.

Used by the self-healing layer (watchdog ticks, health checks, telemetry
cleanup) and, later, research runs. Every job runs at most one instance at a
time, missed runs are collapsed into one (a laptop waking from sleep doesn't
fire a burst of health checks), and an exception in a job is logged without
stopping the schedule.

Needs the ``ops`` extra (``pip install -e ".[ops]"``); ``scheduler_available``
says whether it is installed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable

from ..logging_setup import get_logger

log = get_logger("nandi.scheduler.jobs")

def scheduler_available() -> bool:
    try:
        import apscheduler.schedulers.background  # noqa: F401
        import apscheduler.triggers.cron  # noqa: F401
        return True
    except ImportError:
        return False


class JobScheduler:
    def __init__(self):
        try:
            from apscheduler.schedulers.background import BackgroundScheduler
        except ImportError as exc:
            raise RuntimeError('APScheduler is not installed (pip install -e ".[ops]")') from exc
        self._s = BackgroundScheduler(job_defaults={
            "coalesce": True,          # several missed runs -> one run
            "max_instances": 1,        # never overlap a slow run with the next
            "misfire_grace_time": 300,  # still run a job that's up to 5 min late
        })

    @staticmethod
    def _guard(name: str, fn: Callable[[], object]) -> Callable[[], None]:
        def run() -> None:
            try:
                fn()
            except Exception:  # noqa: BLE001 - a failing job must not stop the schedule
                log.exception("scheduled job %s failed", name)
        return run

    def every(self, name: str, seconds: float, fn: Callable[[], object],
              first_in: float | None = None) -> None:
        """Run ``fn`` every ``seconds``; first run after ``first_in`` seconds (default: one interval)."""
        kwargs = {}
        if first_in is not None:
            kwargs["next_run_time"] = datetime.now().astimezone() + timedelta(seconds=first_in)
        self._s.add_job(self._guard(name, fn), "interval", seconds=max(1.0, float(seconds)),
                        id=name, name=name, replace_existing=True, **kwargs)

    def once(self, name: str, delay: float, fn: Callable[[], object]) -> None:
        """Run ``fn`` once, ``delay`` seconds from now."""
        when = datetime.now().astimezone() + timedelta(seconds=delay)
        self._s.add_job(self._guard(name, fn), "date", run_date=when, id=name, name=name,
                        replace_existing=True)

    def cron(self, name: str, expression: str, fn: Callable[[], object]) -> None:
        """Run ``fn`` at the times a crontab expression names (``"0 9 * * *"`` = 09:00 daily)."""
        from apscheduler.triggers.cron import CronTrigger

        trigger = CronTrigger.from_crontab(expression)  # raises ValueError on a bad expression
        self._s.add_job(self._guard(name, fn), trigger, id=name, name=name, replace_existing=True)

    def job_names(self) -> list[str]:
        return [j.id for j in self._s.get_jobs()]

    def start(self) -> None:
        self._s.start()

    def shutdown(self) -> None:
        if self._s.running:
            self._s.shutdown(wait=False)
