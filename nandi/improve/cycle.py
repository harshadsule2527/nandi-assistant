"""The self-improvement cycle, and its place in a running Nandi.

Two kinds of run, both only when nobody has talked to Nandi for ``[improve] idle_mins``
(trials load models and run the tests, which would slow a conversation down), in one Nandi
process (a cross-process lock decides which):

* **daily**, from ``[improve] daily_at``:
  1. scans recent conversations for corrections (``cases``);
  2. collects candidates from every source (``candidates``) and remembers new ones;
  3. tries at most ``max_trials_per_run`` of them (``trial``); level 2 first has the coding
     agent write a fix for a diagnosed failure;
  4. stages what may be adopted, proposes the rest, and tells you.
* **mistakes**, at the next quiet moment after something went wrong (the idle review in
  ``nandi.health.idle`` calls it right after diagnosing): the corrections you made, and at
  level 2 a try at fixing a diagnosed failure. Model swaps, package updates and settings
  wait for the daily run. At most one such run with trials every ``mistake_gap_mins``.

A trial stops within a second of you starting to talk to Nandi, and is tried again later.
A run stopped that way doesn't count as the day's run (or the quiet-moment run): it is
recorded as ``daily-stopped`` (``mistakes-stopped``), and the next quiet moment runs again,
starting with a candidate that is due (the stopped one waits an hour).

Every 15 minutes, separately, adopted changes in probation are checked (``watch``) and a
supervised, idle Nandi restarts when a switch is waiting.
"""

from __future__ import annotations

import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..logging_setup import get_logger
from ..observability import span
from .adopt import open_store, stage
from .proc import shutting_down
from .store import FINAL, Candidate, ImproveStore, Trial

log = get_logger("nandi.improve.cycle")

MAX_ATTEMPTS = 5
DAILY, MISTAKES = "daily", "mistakes"
STOPPED = "-stopped"    # a run's kind suffix when you talking to Nandi stopped it part-way


def improve_enabled(config) -> bool:
    return bool(config.get("improve", "enabled", default=False))


def improve_level(config) -> int:
    return max(0, min(2, int(config.get("improve", "level", default=1))))


@dataclass
class CycleReport:
    new_candidates: int = 0
    new_cases: int = 0
    tried: list[tuple[Candidate, Trial]] = field(default_factory=list)
    note: str = ""
    stopped: bool = False    # stopped part-way: it doesn't count as this mode's run

    def adopted(self) -> list[tuple[Candidate, Trial]]:
        return [(c, t) for c, t in self.tried if t.decision == "adopt"]

    def proposed(self) -> list[tuple[Candidate, Trial]]:
        return [(c, t) for c, t in self.tried if t.decision == "propose"]


class Cycle:
    def __init__(self, config, store: ImproveStore, *, telemetry=None, runner=None,
                 trial_factory=None, keep_going=None, clock=time.time):
        self.config = config
        self.store = store
        self.telemetry = telemetry
        self.runner = runner
        self.level = improve_level(config)
        keep_going = keep_going or (lambda: True)
        self.keep_going = lambda: not shutting_down() and keep_going()
        self.clock = clock
        self.trial_factory = trial_factory or self._trial_runner

    def _trial_runner(self):
        from .trial import TrialRunner

        return TrialRunner(self.config, runner=self.runner, level=self.level,
                           keep_going=self.keep_going, clock=self.clock)

    def run(self, mode: str = DAILY) -> CycleReport:
        """One run: ``DAILY`` (every source) or ``MISTAKES`` (your corrections and, at level 2,
        fixes for diagnosed failures). Call it holding the cycle lock."""
        from . import candidates, cases

        report = CycleReport()
        with span("nandi.improve.cycle", **{"nandi.improve.level": self.level, "nandi.improve.mode": mode}):
            recovered = self.store.recover_interrupted()
            if recovered:
                log.info("trials interrupted by a Nandi that stopped are tried again",
                         extra={"count": recovered})
            try:
                report.new_cases = cases.mine(self.config, self.store)
            except Exception:  # noqa: BLE001
                log.exception("mining your corrections failed")
            if mode == DAILY:
                found = candidates.gather(self.config, self.telemetry, self.level)
            else:
                found = candidates.from_diagnoses(self.telemetry) if self.level >= 2 else []
            for c in found:
                if self.store.add_candidate(c) is not None:
                    report.new_candidates += 1
            limit = max(0, int(self.config.get("improve", "max_trials_per_run", default=1)))
            due = self.store.due(self.clock())
            if mode == MISTAKES:
                due = [c for c in due if c.origin == "diagnosis"]
            # Ones Nandi may adopt first; ones only you may adopt are tried for their evidence.
            due = sorted(due, key=lambda c: (c.owner_reason is not None, c.id))
            for c in due[:limit]:
                if not self.keep_going():
                    report.stopped = True
                    break
                trial = self.try_candidate(c)
                if trial is not None:
                    report.tried.append((c, trial))
                # A trial, or the coding agent writing a fix (no trial then), stopped part-way.
                if (trial is not None and trial.stopped) or (trial is None and not self.keep_going()):
                    report.stopped = True
                    break
            if report.stopped:
                report.note = "stopped: you started talking to Nandi; runs again at the next quiet moment"
            self._prune()
            # An idle-gap run that found nothing to do leaves no record (it runs often). A
            # stopped run is recorded under its own kind, so it isn't taken for this mode's run.
            if mode == DAILY or report.tried or report.new_cases or report.stopped:
                self.store.add_run(len(report.tried), report.note,
                                   kind=mode + STOPPED if report.stopped else mode)
        log.info("improvement cycle", extra={"mode": mode, "new_candidates": report.new_candidates,
                                             "new_cases": report.new_cases,
                                             "stopped": report.stopped,
                                             "tried": [(c.key, t.decision) for c, t in report.tried]})
        return report

    def try_candidate(self, c: Candidate) -> Trial | None:
        self.store.update_candidate(int(c.id), status="trialing", attempts=c.attempts + 1)
        if c.kind == "code" and not c.spec.get("branch"):
            if not self._write_fix(c):
                return None
        trial = self.trial_factory().run(c)
        trial.id = self.store.add_trial(trial)
        self.record(c, trial)
        return trial

    def record(self, c: Candidate, trial: Trial) -> None:
        now = self.clock()
        cid = int(c.id)
        if trial.decision == "adopt":
            stage(self.config, self.store, c, trial, trial.reason)
        elif trial.decision == "propose":
            self.store.update_candidate(cid, status="proposed", note=trial.reason)
        elif trial.decision == "reject":
            self.store.update_candidate(cid, status="rejected", note=trial.reason)
        elif trial.decision == "wait":
            self.store.update_candidate(cid, status="waiting", note=trial.reason,
                                        next_try=trial.retry_at or now + 3600)
        elif trial.decision == "retry":
            self.store.update_candidate(cid, status="waiting", note=trial.reason,
                                        next_try=now + 6 * 3600)
        else:  # error: the trial couldn't run (Ollama down, no network...): back off
            attempts = c.attempts + 1
            if attempts >= MAX_ATTEMPTS:
                self.store.update_candidate(cid, status="rejected",
                                            note=f"gave up after {attempts} failed trials: {trial.reason}")
            else:
                self.store.update_candidate(cid, status="error", note=trial.reason,
                                            next_try=now + min(3 * 86400, 6 * 3600 * attempts))

    def _write_fix(self, c: Candidate) -> bool:
        """Level 2: the coding agent writes the fix on its own branch (never merged). It stops
        if you start talking to Nandi (the 30B model would slow replies) and is tried again."""
        from ..audit import AuditLog
        from ..tools import build_coding_agent, load_permissions
        from ..tools.self_fix import self_repo
        from .proc import stoppable_runner

        perms = load_permissions(self.config)
        repo = self_repo(perms)
        if repo is None:
            self.store.update_candidate(int(c.id), status="proposed",
                                        note="Nandi's repo isn't under [coding.repos], so the coding "
                                             "agent may not change it")
            return False
        tool = build_coding_agent(self.config, perms, background=False,
                                  runner=stoppable_runner(lambda: not self.keep_going()))
        args = {"op": "run", "spoken": repo, "repo": repo, "task": c.spec["task"]}
        invalid = tool.validate(args)
        if invalid is not None:
            self.store.update_candidate(int(c.id), status="error", note=invalid.message,
                                        next_try=self.clock() + 86400)
            return False
        diag = c.spec.get("diagnosis")
        if diag and self.telemetry is not None:
            self.telemetry.set_diagnosis_status(int(diag), "fix_started")
        result = tool.run(args)
        job = tool.last
        if not self.keep_going():
            if diag and self.telemetry is not None:
                self.telemetry.set_diagnosis_status(int(diag), "open")
            self.store.update_candidate(int(c.id), status="waiting", next_try=self.clock() + 3600,
                                        note="the coding agent was stopped (you started talking "
                                             "to Nandi, or Nandi exited); tried again later")
            return False
        made = bool(result.ok and job is not None and "made no changes" not in result.message
                    and "crashed" not in result.message)
        audit = AuditLog(self.config.resolve_path(self.config.get("memory", "db_path",
                                                                  default="data/nandi.db")))
        try:
            audit.record("improve", tool.name, "code_change", {"candidate": c.key, "repo": repo},
                         "ran", made, result.message)
        finally:
            audit.close()
        if diag and self.telemetry is not None:
            self.telemetry.set_diagnosis_status(int(diag), "fix_done" if made else "fix_failed",
                                                job.branch if made and job else None)
        if not made:
            self.store.update_candidate(int(c.id), status="rejected",
                                        note=f"the coding agent made no usable change: {result.message[:300]}")
            return False
        c.spec = {**c.spec, "branch": job.branch, "base": job.base}
        self.store.update_candidate(int(c.id), spec=c.spec)
        return True

    def _prune(self) -> None:
        """Trial folders are only evidence once a decision is recorded: keep the newest few,
        and those of proposals waiting for you (adopting one needs its files)."""
        root = trial_root(self.config)
        if not root.is_dir():
            return
        keep = max(1, int(self.config.get("improve", "keep_trials", default=5)))
        needed = set()
        for c in self.store.candidates(("proposed",), limit=1000):
            trials = self.store.trials_for(int(c.id))
            if trials and trials[0].workdir:
                needed.add(Path(trials[0].workdir).resolve())
        folders = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime,
                         reverse=True)
        for old in folders[keep:]:
            if old.resolve() not in needed:
                shutil.rmtree(old, ignore_errors=True)


# -- messages -------------------------------------------------------------------------------


def cycle_message(report: CycleReport, supervised: bool) -> tuple[str, str] | None:
    lines, spoken = [], []
    for c, t in report.adopted():
        when = ("Nandi restarts to switch as soon as you're not talking to it" if supervised
                else "it takes effect the next time Nandi starts")
        lines.append(f"Adopting: {c.title}. {t.reason}. {when}.")
        spoken.append(f"I tested an improvement to myself, {c.title}, and it passed, so I'll adopt it.")
    for c, t in report.proposed():
        lines.append(f"Ready for your OK: {c.title} ({t.reason}). See: python -m nandi improve show {c.id}")
        spoken.append("I tested a change to myself that needs your OK. The details are in nandi improve.")
    if report.new_cases:
        lines.append(f"{report.new_cases} request(s) you corrected are waiting for review: "
                     "python -m nandi improve cases")
    if not lines:
        return None
    return "\n".join(lines), " ".join(spoken[:2]) or "I have something for you to review in nandi improve."


# -- scheduling ------------------------------------------------------------------------------


def run_scheduled(config, notify=None, now: float | None = None, telemetry=None,
                  force: bool = False, mode: str = DAILY) -> CycleReport | None:
    """One scheduled check: run the cycle when it is due and Nandi is idle. ``DAILY`` is due
    once a day from ``daily_at``; ``MISTAKES`` whenever the last one with something to do
    was at least ``mistake_gap_mins`` ago."""
    from ..observability import telemetry_store
    from ..research.agent import due_since, is_idle
    from .restart import supervised

    now = time.time() if now is None else now
    telemetry = telemetry if telemetry is not None else telemetry_store()
    i = lambda key, default: config.get("improve", key, default=default)  # noqa: E731
    idle = float(i("idle_mins", 15))
    store = open_store(config)
    try:
        lock = _cycle_lock(store)
        if lock is None:
            return None
        try:
            last = store.last_run(mode)
            if not force:
                if mode == DAILY:
                    since = due_since(i("daily_at", "11:00"), now)
                else:
                    since = now - float(i("mistake_gap_mins", 60)) * 60
                if last is not None and last["ts"] >= since:
                    return None
                if not is_idle(telemetry, idle, now):
                    log.info("self-improvement due, waiting until you're not talking to Nandi")
                    return None
            keep_going = (lambda: True) if force else (
                lambda: is_idle(telemetry, min(idle, 2.0), time.time()))
            report = Cycle(config, store, telemetry=telemetry, keep_going=keep_going).run(mode)
        finally:
            lock.release()
    finally:
        store.close()
    message = cycle_message(report, supervised())
    if message is not None and notify is not None:
        notify("Nandi self-improvement", message[0], spoken=message[1])
    return report


def _cycle_lock(store: ImproveStore):
    """The cross-process lock only one cycle (or ``try_now``) holds at a time, acquired; None
    if another process holds it, or filelock is missing."""
    try:
        from filelock import FileLock, Timeout
    except ImportError:
        log.warning('self-improvement needs filelock (pip install -e ".[ops]")')
        return None
    lock = FileLock(str(store.path) + ".lock", timeout=0)
    try:
        lock.acquire()
    except Timeout:
        log.info("self-improvement already running in another Nandi process")
        return None
    return lock


class Busy(RuntimeError):
    """Another Nandi process is running a self-improvement cycle."""


def try_now(config, candidate: Candidate, telemetry=None) -> tuple[Candidate, Trial | None]:
    """Remember ``candidate`` and try it now, as the daily cycle would (benchmark with and
    without it, then adopt, propose or reject it by ``[improve] level``), for a change you
    just made, such as ``nandi stt train``'s tuned speech model. Returns the candidate as
    stored and its trial. Raises ``Busy`` if a cycle is running elsewhere, ``ValueError`` if
    the same change was seen before."""
    from ..observability import telemetry_store

    store = open_store(config)
    try:
        lock = _cycle_lock(store)
        if lock is None:
            raise Busy("another Nandi process is running a self-improvement cycle")
        try:
            cid = store.add_candidate(candidate)
            if cid is None:
                raise ValueError(f"already known: {candidate.key}")
            stored = store.candidate(cid)
            cycle = Cycle(config, store, telemetry=telemetry if telemetry is not None
                          else telemetry_store())
            trial = cycle.try_candidate(stored)
            return store.candidate(cid), trial
        finally:
            lock.release()
    finally:
        store.close()


def watch_tick(config, notify=None, telemetry=None) -> None:
    from ..observability import telemetry_store
    from .watch import check_probation, maybe_restart

    path = config.resolve_path(config.get("improve", "db_path", default="data/improve.db"))
    if not path.exists():
        return
    telemetry = telemetry if telemetry is not None else telemetry_store()
    store = ImproveStore(path)
    try:
        check_probation(config, store, telemetry, notify=notify)
        maybe_restart(config, store, telemetry)
    finally:
        store.close()


def schedule_improve(config, scheduler, notify=None, check_secs: float = 900, guard=None) -> None:
    """The daily cycle (checked every 15 minutes) and the probation watch. ``guard`` wraps the
    jobs so only the Nandi process that owns the shared jobs runs them. The idle-gap runs are
    started by the idle review, right after it diagnoses (``nandi.health.idle``)."""
    guard = guard or (lambda fn: fn)
    if improve_enabled(config):
        scheduler.every("improve", check_secs, guard(lambda: run_scheduled(config, notify)),
                        first_in=600)
    scheduler.every("improve-watch", check_secs, guard(lambda: watch_tick(config, notify)),
                    first_in=120)


def trial_root(config) -> Path:
    return Path(str(config.get("improve", "trial_dir", default="~/.nandi/trials"))).expanduser()


__all__ = ["DAILY", "MISTAKES", "Cycle", "CycleReport", "FINAL", "cycle_message", "improve_enabled", "improve_level",
           "run_scheduled", "schedule_improve", "trial_root", "watch_tick"]
