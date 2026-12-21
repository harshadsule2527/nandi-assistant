"""Replaceable single-thread worker for Windows COM / UI Automation calls.

COM apartments and UI Automation objects belong to the thread that created them, so calls
run on one worker thread. If a target window or COM server hangs past ``timeout``, the
wedged executor is abandoned and the next call gets a fresh thread instead of queuing
forever behind the hung one.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Callable


class ReplaceableWorker:
    def __init__(self, *, prefix: str, initializer: Callable[[], None],
                 timeout: float = 15.0, preflight: Callable[[], None] | None = None):
        self._prefix = prefix
        self._initializer = initializer
        self._preflight = preflight
        self.timeout = float(timeout)
        self._pool: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()

    def call(self, fn: Callable, *args):
        with self._lock:
            if self._pool is None:
                if self._preflight is not None:
                    self._preflight()
                self._pool = ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix=self._prefix,
                    initializer=self._initializer,
                )
            pool = self._pool
        fut = pool.submit(fn, *args)
        try:
            return fut.result(timeout=self.timeout)
        except FutureTimeout:
            with self._lock:
                if self._pool is pool:
                    self._pool = None
            pool.shutdown(wait=False, cancel_futures=True)
            raise TimeoutError("Windows didn't answer in time") from None

    def close(self) -> None:
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
