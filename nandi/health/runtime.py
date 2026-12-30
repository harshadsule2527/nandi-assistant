"""Wires the background features into a running Nandi process (voice, chat, ``serve``,
``notifier``): however you start Nandi, they all start with it.

Starts one background scheduler that runs:

* the watchdog, every ``[watchdog] interval_secs`` (in every process: it looks after that
  process's own threads);
* and, in the one process that owns the shared jobs (``owner``):
  * the health checks, every ``[health] interval_secs`` and at each ``[health] cron`` time,
    each healthy run followed by a known-good snapshot when one is due, and each newly
    failing check followed by a diagnosis (one notification with the cause and the fix);
  * the idle review: at the next quiet moment after something went wrong while you talked
    to Nandi, a diagnosis of it, and (self-improvement on) a try at fixing it (``idle``);
  * telemetry cleanup, daily (keeps ``[observability] retention_days`` of spans, events,
    logs and resource samples, and ``[dashboard] info_log_days`` of INFO logs);
  * resource samples for the dashboard, every ``[dashboard] resource_secs``: CPU and memory
    of each Nandi process, GPU, and the models Ollama has loaded;
  * the app usage sampler, every ``[usage] interval_secs``, and its daily cleanup;
  * the morning brief at ``[brief] at``, when set;
  * the research agent (Phase 4) and the self-improvement cycle and probation watch
    (Phase 6), when turned on.
"""

from __future__ import annotations

import time

from ..logging_setup import get_logger
from ..observability import telemetry_store
from ..scheduler.jobs import JobScheduler, scheduler_available
from .checks import CheckResult, build_checks
from .diagnosis import Diagnoser
from .monitor import HealthMonitor, HealthReport
from .owner import BackgroundOwner
from .snapshots import SnapshotManager
from .watchdog import McpComponent, OllamaComponent, ThreadComponent, Watchdog, is_local_url

log = get_logger("nandi.health.runtime")


def _notify(title: str, text: str, spoken: str | None = None) -> None:
    from ..scheduler.notify import deliver

    deliver(title, text, spoken=spoken)


def diagnosis_message(d, failing: list[str] | None = None) -> tuple[str, str]:
    """(written, spoken) notification text for a diagnosis."""
    lines = list(failing or [])
    lines.append(d.headline())
    if d.fix_steps:
        lines.append(f"Fix: {d.fix_steps[0]}")
    if d.code_change:
        lines.append(f"A code fix is proposed: python -m nandi diagnose fix {d.id}")
    if d.id is not None:
        lines.append(f"Details: python -m nandi diagnose show {d.id}")
    spoken = f"Something's wrong. {d.summary} I saved a diagnosis with the fix."
    return "\n".join(lines), spoken


class SelfHealing:
    def __init__(self, monitor: HealthMonitor, watchdog: Watchdog, scheduler: JobScheduler | None,
                 snapshots: SnapshotManager | None = None, diagnoser: Diagnoser | None = None,
                 notify=None, model_interval_secs: float = 1800):
        self.monitor = monitor
        self.watchdog = watchdog
        self.scheduler = scheduler
        self.snapshots = snapshots
        self.diagnoser = diagnoser
        self.notify = notify
        self.model_interval = float(model_interval_secs)
        self._last_model_run = float("-inf")
        self.owner: BackgroundOwner | None = None
        self._usage_tracker = None

    def model_allowed(self) -> bool:
        """The model is the slow, GPU-heavy part: at most one model diagnosis per interval."""
        return time.monotonic() - self._last_model_run >= self.model_interval

    def model_used(self) -> None:
        self._last_model_run = time.monotonic()

    def on_health_failure(self, failed: list[CheckResult]) -> bool:
        """Monitor hook: diagnose newly failing checks in the background. Returns
        True when the diagnosis will do the notifying."""
        if self.diagnoser is None:
            return False
        if self.scheduler is not None:
            self.scheduler.once("diagnose", 0.5, lambda: self.diagnose_failure(failed))
        else:
            self.diagnose_failure(failed)
        return True

    def diagnose_failure(self, failed: list[CheckResult]):
        failing = [f"{r.name}: {r.detail}" for r in failed]
        use_model = self.model_allowed()
        report = self.monitor.last_report
        names = {r.name for r in failed}
        if report is None or not names <= {r.name for r in report.results if r.status == "fail"}:
            # Diagnose what we were told about, even if the monitor has moved on since.
            report = HealthReport(ts=time.time(), status="fail", results=list(failed))
        try:
            d = self.diagnoser.diagnose("health check failing: " + ", ".join(r.name for r in failed),
                                        report=report, use_model=use_model)
        except Exception:  # noqa: BLE001 - never lose the alert itself
            log.exception("diagnosis failed")
            if self.notify is not None:
                self.notify("Nandi health problem", "\n".join(failing))
            return None
        if d.source == "llm":
            self.model_used()
        if self.notify is not None:
            text, spoken = diagnosis_message(d, failing)
            try:
                self.notify("Nandi health problem", text, spoken=spoken)
            except Exception:  # noqa: BLE001
                log.exception("diagnosis notification failed")
        return d

    def check(self):
        """One health run, then a known-good snapshot if it was healthy and one is due."""
        report = self.monitor.run()
        if self.snapshots is not None:
            try:
                self.snapshots.after_health(report)
            except Exception:  # noqa: BLE001 - a failed snapshot must not stop the checks
                log.exception("automatic snapshot failed")
        return report

    def stop(self) -> None:
        # Stop running child processes (trials/coding jobs) first so scheduled jobs unwind promptly,
        # then shut down the scheduler before releasing the shared background-owner lock.
        from ..improve.proc import stop_children

        stop_children()
        if self.scheduler is not None:
            self.scheduler.shutdown()
        if self._usage_tracker is not None:
            try:
                self._usage_tracker.store.close()
            except Exception:  # noqa: BLE001
                log.debug("closing usage store failed", exc_info=True)
            self._usage_tracker = None
        if self.owner is not None:
            self.owner.release()


def _components(config, notifier) -> list:
    comps = []
    if notifier is not None:
        comps.append(ThreadComponent("reminder_notifier", notifier))
    w = lambda key, default: config.get("watchdog", key, default=default)  # noqa: E731
    host = str(config.get("models", "ollama", "host", default="http://localhost:11434"))
    uses_ollama = str(config.get("models", "default", default="ollama")).lower() == "ollama"
    if uses_ollama and w("restart_ollama", True) and is_local_url(host):
        comps.append(OllamaComponent(
            host, config.resolve_path(config.get("logging", "dir", default="logs"))))
    try:
        from ..mcp_client.config import servers_from_config
        if servers_from_config(config)[0]:
            comps.append(McpComponent())  # finds this process's MCP manager when it runs
    except Exception:  # noqa: BLE001 - a bad permissions file is reported by the checks
        log.exception("could not read MCP servers for the watchdog")
    return comps


def start_self_healing(config, notifier=None) -> SelfHealing:
    """Build the watchdog + health monitor and schedule them. Never raises:
    self-healing failing to start must not stop Nandi from starting."""
    store = telemetry_store()
    w = lambda key, default: config.get("watchdog", key, default=default)  # noqa: E731
    h = lambda key, default: config.get("health", key, default=default)  # noqa: E731
    notify = _notify if h("notify", True) else None

    watchdog = Watchdog(_components(config, notifier),
                        max_restarts=int(w("max_restarts", 5)),
                        window_secs=float(w("restart_window_mins", 10)) * 60, notify=notify)
    snapshots = (SnapshotManager.from_config(config)
                 if config.get("snapshots", "enabled", default=True) else None)
    d = lambda key, default: config.get("diagnosis", key, default=default)  # noqa: E731
    diagnoser = (Diagnoser.from_config(config, store=store, snapshots=snapshots)
                 if d("enabled", True) else None)
    monitor = HealthMonitor(build_checks(config, store=store, watchdog=watchdog, snapshots=snapshots),
                            store=store, notify=notify)
    healing = SelfHealing(monitor, watchdog, None, snapshots, diagnoser=diagnoser, notify=notify,
                          model_interval_secs=float(d("min_interval_mins", 30)) * 60)
    monitor.on_failure = healing.on_health_failure

    if not scheduler_available():
        log.warning('self-healing is off: APScheduler is not installed (pip install -e ".[ops]")')
        return healing

    try:
        sched = JobScheduler()
        owner = BackgroundOwner.from_config(config)
        owner.held()           # the first Nandi to start owns the shared jobs; others wait their turn
        healing.owner = owner
        from ..observability import set_owner_probe
        set_owner_probe(owner.owns)   # the dashboard shows which process runs the shared jobs
        shared = owner.guard   # jobs only the owning Nandi process runs
        if w("enabled", True):
            sched.every("watchdog", float(w("interval_secs", 30)), watchdog.tick)
        if h("enabled", True):
            # First run shortly after start (the model may still be loading).
            sched.every("health", float(h("interval_secs", 300)), shared(healing.check), first_in=20)
            for i, expr in enumerate(h("cron", []) or []):
                try:
                    sched.cron(f"health-cron-{i}", str(expr), shared(healing.check))
                except ValueError as exc:
                    log.error("bad [health] cron entry %r: %s", expr, exc)
        if store is not None:
            keep = float(config.get("observability", "retention_days", default=30))
            info_keep = float(config.get("dashboard", "info_log_days", default=7))
            prune = shared(lambda: store.prune(span_days=keep, health_days=max(keep, 30),
                                               info_log_days=min(info_keep, keep)))
            sched.cron("telemetry-prune", "17 3 * * *", prune)
            sched.once("telemetry-prune-startup", 60, prune)
            if config.get("dashboard", "enabled", default=True):
                from ..observability.samplers import ResourceSampler
                sampler = ResourceSampler(store, ollama_host=config.get("models", "ollama", "host",
                                                                         default="http://localhost:11434"))
                sched.every("dashboard-resources", float(config.get("dashboard", "resource_secs", default=30)),
                            shared(sampler.sample), first_in=15)
        from ..usage.tracker import schedule_usage
        # App usage: which app is in front, every few seconds (only this owning process
        # counts, so two open Nandis don't double it).
        healing._usage_tracker = schedule_usage(config, sched, shared)
        from ..tools.morning_brief import schedule_brief, schedule_check_in
        # [brief] at = "HH:MM": the morning brief every day at that time.
        schedule_brief(config, sched, shared, _notify)
        schedule_check_in(config, sched, shared, _notify)
        from ..tools.smart_check_in import schedule_smart_check_in
        schedule_smart_check_in(config, sched, shared, _notify, telemetry=store)
        from ..tools.work_context import schedule_idle_pause
        schedule_idle_pause(config, sched, shared)
        from ..tools.plan_jobs import schedule_plan_jobs
        schedule_plan_jobs(config, sched, shared, _notify)
        from .idle import schedule_idle_review
        # Something went wrong while you talked: diagnose it (and, self-improvement on, try
        # a fix) at the next quiet moment, not at tomorrow's run.
        schedule_idle_review(config, sched, healing, shared,
                             _notify if config.get("improve", "notify", default=True) else None)
        from ..research.agent import research_enabled, schedule_research
        if research_enabled(config):
            # Phase 4: the one component allowed online, and only when turned on.
            schedule_research(config, sched,
                              _notify if config.get("research", "notify", default=True) else None,
                              guard=shared)
        from ..improve.cycle import schedule_improve
        # Phase 6: the daily try-prove-adopt cycle (when on) and the probation watch (always:
        # an adopted change is watched, and undone if it made Nandi worse, even if you turn
        # self-improvement off afterwards).
        if not config.get("privacy", "local_only"):
            schedule_improve(config, sched, _notify if config.get("improve", "notify", default=True) else None,
                             guard=shared)
        sched.start()
        healing.scheduler = sched
        log.info("self-healing started", extra={"jobs": sched.job_names(),
                                                "components": [c.name for c in watchdog.components]})
    except Exception:  # noqa: BLE001
        log.exception("self-healing failed to start")
        if healing.owner is not None and healing.scheduler is None:
            healing.owner.release()
    return healing
