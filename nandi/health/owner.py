"""Which Nandi process runs the shared background jobs.

Voice, chat, ``serve`` and the notifier each start the background features, and several can
run at once (talking to Nandi while a chat window is open). The health checks, diagnoses,
snapshots, research, self-improvement and probation watch act on shared files and tell you
when something happens, so exactly one process may run them: the first to take the owner
lock (``data/run/background.lock``). The others keep trying, so when the owner exits the next
check in another process takes over. The OS releases the lock if the owner dies.

Each process still runs its own watchdog: it looks after that process's own threads.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from ..logging_setup import get_logger

log = get_logger("nandi.health.owner")

try:
    from filelock import FileLock, Timeout
except ImportError:  # pragma: no cover - filelock is in the ops extra
    FileLock = None  # type: ignore[assignment,misc]
    Timeout = Exception  # type: ignore[assignment,misc]


class BackgroundOwner:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._mutex = threading.Lock()
        self._lock = None
        if FileLock is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Not thread-local: jobs run on the scheduler's worker threads, and the lock taken
            # on one must count as held on the others.
            self._lock = FileLock(str(self.path), timeout=0, thread_local=False)

    @classmethod
    def from_config(cls, config) -> "BackgroundOwner":
        return cls(config.resolve_path("data/run/background.lock"))

    def held(self) -> bool:
        """True when this process runs the shared jobs (taking the lock if it's free)."""
        if self._lock is None:
            return True     # no filelock: one process is all we can assume
        with self._mutex:
            if self._lock.is_locked:
                return True
            try:
                self._lock.acquire()
            except Timeout:
                return False
            log.info("this Nandi process now runs the background jobs")
            return True

    def owns(self) -> bool:
        """True when this process holds the lock now. Unlike ``held`` it never takes the lock,
        so the dashboard heartbeat can report ownership without changing it."""
        if self._lock is None:
            return True
        return bool(self._lock.is_locked)

    def guard(self, fn: Callable[[], object]) -> Callable[[], object]:
        """``fn`` as a job that only runs in the owning process."""
        def run():
            if self.held():
                return fn()
            return None
        return run

    def release(self) -> None:
        with self._mutex:
            if self._lock is not None and self._lock.is_locked:
                self._lock.release(force=True)


_instances: dict[str, object] = {}


def hold_instance(config, name: str) -> bool:
    """Hold ``data/run/<name>.lock`` for the rest of this process's life, so only one Nandi of
    this kind runs (two voices would both answer you). False when another process holds it."""
    if FileLock is None or name in _instances:
        return True
    path = config.resolve_path(f"data/run/{name}.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(path), timeout=0, thread_local=False)
    try:
        lock.acquire()
    except Timeout:
        return False
    _instances[name] = lock
    return True
