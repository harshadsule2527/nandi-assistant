"""The idle review: what went wrong while you talked to Nandi is worked on at the next quiet
moment, not at tomorrow's run.

While you talk, failures are only recorded (failed spans in telemetry, errors in the logs):
diagnosing loads the bigger model, which would slow the conversation. Every few minutes the
owning Nandi process checks; once nobody has talked to Nandi for ``[diagnosis] idle_mins``:

1. **Diagnose.** Anything that failed since the last diagnosis (a failed turn or tool, an
   error with a traceback) gets one diagnosis covering all of it, and one notification. When
   a traceback points into Nandi's own code, the diagnosis proposes a code change. At most one
   such diagnosis every ``[diagnosis] idle_gap_mins``.
2. **Work on it** (self-improvement on): the improvement cycle's idle-gap run mines the
   corrections you made, and at level 2 has the coding agent write the proposed fix, tries it
   and adopts it if it is proven (``nandi.improve.cycle``).

Health checks still run on their own schedule: a check that starts failing is diagnosed at
once, idle or not, since it may be what stops you talking to Nandi at all.
"""

from __future__ import annotations

import time

from ..logging_setup import get_logger
from .evidence import read_log_events

log = get_logger("nandi.health.idle")

# A failing diagnosis must not set off another one.
_OWN_SPANS = ("nandi.diagnosis",)
_OWN_LOGGERS = ("nandi.diagnosis", "nandi.health.idle")
MAX_LOOKBACK_SECS = 86400


def last_diagnosed(telemetry, now: float) -> float:
    """Trouble after this time hasn't been diagnosed yet."""
    latest = telemetry.diagnoses(limit=1)
    since = latest[0].ts if latest else 0.0
    return max(since, now - MAX_LOOKBACK_SECS)


def new_trouble(config, telemetry, since: float) -> list[str]:
    """Short descriptions of what failed since ``since`` (empty: nothing)."""
    found = [f"{s.name} failed: {(s.error or 'error')[:120]}"
             for s in telemetry.recent_errors(limit=50, since=since)
             if not s.name.startswith(_OWN_SPANS)]
    log_dir = config.resolve_path(config.get("logging", "dir", default="logs"))
    found += [f"{e['logger']}: {e['msg'][:120]}"
              for e in read_log_events(log_dir, since, min_level=40)
              if not str(e.get("logger", "")).startswith(_OWN_LOGGERS)]
    return found


def idle_message(d, trouble: list[str]) -> tuple[str, str]:
    """(written, spoken) notification for a diagnosis made in a quiet moment."""
    from .runtime import diagnosis_message

    text, _ = diagnosis_message(d)
    head = f"While you were talking to Nandi, {len(trouble)} thing(s) went wrong."
    spoken = f"Earlier, something went wrong. {d.summary} I saved a diagnosis."
    return f"{head}\n{text}", spoken


class IdleReview:
    def __init__(self, config, healing, notify=None, telemetry=None, clock=time.time):
        self.config = config
        self.healing = healing
        self.notify = notify
        self.telemetry = telemetry
        self.clock = clock
        self._last_diagnosis = float("-inf")

    def _d(self, key, default):
        return self.config.get("diagnosis", key, default=default)

    def tick(self):
        """One check. Returns the diagnosis it made, if any."""
        from ..improve.cycle import MISTAKES, improve_enabled, run_scheduled
        from ..observability import telemetry_store
        from ..research.agent import is_idle

        telemetry = self.telemetry if self.telemetry is not None else telemetry_store()
        if telemetry is None:
            return None
        now = self.clock()
        if not is_idle(telemetry, float(self._d("idle_mins", 10)), now):
            return None
        diagnosis = None
        if self.healing.diagnoser is not None and self._d("review_when_idle", True):
            diagnosis = self._diagnose(telemetry, now)
        if improve_enabled(self.config):
            # Right after the diagnosis, so a fix it proposed is tried in this same quiet spell.
            run_scheduled(self.config, self.notify, telemetry=telemetry, mode=MISTAKES)
        return diagnosis

    def _diagnose(self, telemetry, now: float):
        if now - self._last_diagnosis < float(self._d("idle_gap_mins", 60)) * 60:
            return None
        since = last_diagnosed(telemetry, now)
        trouble = new_trouble(self.config, telemetry, since)
        if not trouble:
            return None
        self._last_diagnosis = now
        use_model = self.healing.model_allowed()
        log.info("diagnosing what went wrong while you talked to Nandi",
                 extra={"count": len(trouble), "since": since})
        d = self.healing.diagnoser.diagnose(
            f"went wrong while you talked to Nandi: {trouble[0]}"
            + (f" (and {len(trouble) - 1} more)" if len(trouble) > 1 else ""),
            window_secs=now - since + 60, use_model=use_model)
        if d.source == "llm":
            self.healing.model_used()
        if self.notify is not None and d.source != "none":
            text, spoken = idle_message(d, trouble)
            try:
                self.notify("Nandi found a problem", text, spoken=spoken)
            except Exception:  # noqa: BLE001
                log.exception("idle review notification failed")
        return d


def schedule_idle_review(config, scheduler, healing, guard=None, notify=None,
                         check_secs: float = 300) -> IdleReview:
    guard = guard or (lambda fn: fn)
    review = IdleReview(config, healing, notify=notify)
    scheduler.every("idle-review", check_secs, guard(review.tick), first_in=180)
    return review
