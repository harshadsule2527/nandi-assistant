"""App usage: which apps you used on this PC, and for how long.

``tracker`` samples the app in front every few seconds and adds the time to a local SQLite
file (``data/app_usage.db``); ``periods`` turns "today", "last week" or "on Monday" into
dates; the ``app_usage`` tool answers "what apps did I use today?" and
"how long was I on Chrome yesterday?"; ``nandi usage`` shows the same in a terminal.

Only app names are recorded, never window titles (they can hold email subjects, chats or
file names), and nothing leaves the PC.
"""

from .periods import Period, parse_period
from .tracker import UsageStore, UsageTracker, UsageSettings

__all__ = ["Period", "parse_period", "UsageStore", "UsageTracker", "UsageSettings"]
