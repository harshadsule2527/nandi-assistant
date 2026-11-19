"""Leo scheduler: timed background jobs.

Phase 1b ships the reminder notifier. Later phases reuse this for self-healing
health checks and research runs.
"""

from __future__ import annotations

from .notify import deliver, set_speaker
from .reminder_notifier import ReminderNotifier

__all__ = ["ReminderNotifier", "deliver", "set_speaker", "start_reminder_notifier"]


def start_reminder_notifier(config, tts=None) -> ReminderNotifier:
    """Build a reminder notifier (own DB connection) and start it in the background."""
    from ..tools.reminders import ReminderStore

    store = ReminderStore(config.resolve_path(config.get("memory", "db_path", default="data/leo.db")))
    poll = int(config.get("reminders", "poll_seconds", default=15))
    notifier = ReminderNotifier(store, poll_seconds=poll, tts=tts)
    notifier.start()
    return notifier
