"""Child processes of self-improvement (trial venvs, tests, benchmarks, coding jobs) that stop
when they should.

A trial's steps take minutes each. Run with ``stoppable_runner``, a step is stopped within a
second of you starting to talk to Nandi (``stopped()`` turns true), rather than at the end of
the step. When Nandi itself exits (``stop_children``), every running step is stopped with its
whole process tree: on Windows a child outlives its parent, so a benchmark would otherwise
keep loading models after Nandi has gone.
"""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from ..logging_setup import get_logger

log = get_logger("nandi.improve.proc")

STOPPED_RC = -2
_SHUTDOWN = threading.Event()
_active: set[subprocess.Popen] = set()
_active_lock = threading.Lock()


def shutting_down() -> bool:
    """True once this Nandi process has started to exit."""
    return _SHUTDOWN.is_set()


def reset_shutdown() -> None:
    """Clear the module shutdown flag (for tests or controlled in-process restarts)."""
    _SHUTDOWN.clear()


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=30)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        if proc.poll() is None:
            proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        log.warning("a stopped self-improvement step didn't exit", extra={"pid": proc.pid})


def stop_children() -> None:
    """Nandi is exiting: stop every running step, and start no more."""
    with _active_lock:
        _SHUTDOWN.set()
        procs = list(_active)
    for proc in procs:
        _kill_tree(proc)


def stoppable_runner(stopped: Callable[[], bool], poll_secs: float = 1.0):
    """A ``Runner`` (cmd, cwd, env, timeout) -> (rc, output) whose command is stopped, with
    its children, when ``stopped()`` or Nandi exits. A stopped command returns ``STOPPED_RC``."""

    def run(cmd: list[str], cwd: Path, env: dict, timeout: float) -> tuple[int, str]:
        if shutting_down() or stopped():
            return STOPPED_RC, "[not started: Nandi is busy or exiting]"
        extra = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                 else {"start_new_session": True})
        # Output goes to a file, not a pipe: nothing to drain while we wait.
        with tempfile.TemporaryFile() as out:
            with _active_lock:
                if shutting_down() or stopped():
                    return STOPPED_RC, "[not started: Nandi is busy or exiting]"
                proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=out,
                                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **extra)
                _active.add(proc)
            note, rc = "", None
            deadline = time.monotonic() + timeout
            try:
                while rc is None:
                    try:
                        rc = proc.wait(timeout=poll_secs)
                    except subprocess.TimeoutExpired:
                        if shutting_down() or stopped():
                            _kill_tree(proc)
                            rc, note = STOPPED_RC, "\n[stopped: you started talking to Nandi, or Nandi exited]"
                        elif time.monotonic() > deadline:
                            _kill_tree(proc)
                            rc, note = 124, f"\n[timed out after {timeout:.0f}s]"
            finally:
                with _active_lock:
                    _active.discard(proc)
            if rc != STOPPED_RC and shutting_down():
                rc, note = STOPPED_RC, "\n[stopped: Nandi exited]"   # killed by stop_children
            out.seek(0)
            text = out.read().decode("utf-8", errors="replace")
        return rc, text + note

    run.real = True   # runs real commands (the coding agent still checks Aider is there)
    return run
