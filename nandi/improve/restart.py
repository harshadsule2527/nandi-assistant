"""Restarting a supervised Nandi so an adopted change (or its undo) can take effect.

Packages and code can only be swapped while Nandi is stopped (Windows locks the files a
running process uses). Under ``nandi supervise``, a Nandi process that is idle and has a change
waiting asks to restart: it shuts down as if you pressed Ctrl+C, exits with
``RESTART_EXIT``, and the supervisor makes the switch before starting it again. Without
the supervisor, the change waits for the next start (or ``nandi improve switchover``).

Standard library only: imported by the entry point before anything else.
"""

from __future__ import annotations

import logging
import os
import signal
import threading

SUPERVISED_ENV = "NANDI_SUPERVISED"
RESTART_EXIT = 75          # EX_TEMPFAIL: "try again", not a crash

_requested = threading.Event()
log = logging.getLogger("nandi.improve.restart")


def supervised() -> bool:
    return os.environ.get(SUPERVISED_ENV) == "1"


def request_restart(reason: str) -> bool:
    """Shut this process down for a restart. False (and nothing happens) when unsupervised."""
    if not supervised() or _requested.is_set():
        return False
    log.warning("restarting to apply a change: %s", reason)
    _requested.set()
    signal.raise_signal(signal.SIGINT)   # the same clean shutdown as Ctrl+C
    return True


def restart_requested() -> bool:
    return _requested.is_set()
