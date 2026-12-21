"""Nandi scheduler: timed background jobs.

* ``ReminderNotifier``: fires reminders at their due time (its own light loop,
  so reminders work with no extras installed).
* ``JobScheduler``: interval and crontab-style jobs on APScheduler (``ops``
  extra), used by self-healing for health checks, the watchdog and cleanup.
"""

from __future__ import annotations

from .jobs import JobScheduler, scheduler_available
from .notify import deliver, set_speaker
from .reminder_notifier import ReminderNotifier

__all__ = ["JobScheduler", "ReminderNotifier", "deliver", "scheduler_available", "set_speaker",
           "start_reminder_notifier"]


def start_reminder_notifier(config, tts=None) -> ReminderNotifier:
    """Build a reminder notifier (own DB connection) and start it in the background."""
    from ..tools.reminders import ReminderStore

    store = ReminderStore(config.resolve_path(config.get("memory", "db_path", default="data/nandi.db")))
    poll = int(config.get("reminders", "poll_seconds", default=15))
    notifier = ReminderNotifier(store, poll_seconds=poll, tts=tts, owns_store=True)
    notifier.start()
    return notifier
