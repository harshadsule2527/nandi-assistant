"""``nandi supervise``: keep a Nandi process running, restarting it if it crashes.

    python -m nandi supervise serve
    python -m nandi supervise voice --engine pipecat

Runs ``python -m nandi <args>`` as a child process. A clean exit (code 0, e.g.
you pressed Ctrl+C) or a usage error (code 2) ends supervision; any other exit
is a crash and the child is restarted after a growing delay (1 s, 2 s, 4 s ...
up to ``backoff_max``). A child that crashes ``max_restarts`` times within
``window_secs`` is left down and you are notified, so a broken config doesn't
loop forever.

Before giving up, it tries one known recovery: ``rollback`` (when given)
restores the last known-good config if the config changed since. Most crash
loops right after an edit are a bad edit. The rollback is itself snapshotted,
so it can be undone (``nandi snapshot list`` shows the ``pre-restore`` entry).

Self-improvement (Phase 6): the child runs with ``NANDI_SUPERVISED=1``. When it has a
change to adopt (or undo) and is idle, it exits with ``RESTART_EXIT``; that is not a crash:
``before_start`` makes the switch (packages and code can only be swapped while Nandi is
stopped) and the child is started again straight away. ``before_start`` also runs before
the first start.

The child's stderr is passed through to this console and its last lines are
kept: a crash during startup (a bad config file, a missing package) happens
before logging is set up, so this is the only record of it. When supervision
gives up, ``on_give_up`` gets the exit code and that stderr tail (Nandi runs a
diagnosis with it) and may add a line to the final message.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from ..improve.restart import RESTART_EXIT, SUPERVISED_ENV
from ..logging_setup import get_logger

log = get_logger("nandi.supervisor")

_FINAL_CODES = {0, 2}  # clean exit; argparse usage error (restarting won't help)
CODE_ROOT = Path(__file__).resolve().parents[2]


def project_python(root: Path = CODE_ROOT, current: str | None = None) -> str:
    """The Python to run Nandi with: the project's ``.venv`` when there is one, else this one.

    `nandi start` run from the system Python (3.14 here: no APScheduler, no Pipecat) used to
    start voice with that Python too, and it crash-looped on the missing packages
    (2026-12-16, 4 crashes in 9 s). Nandi's packages live in the venv, so run Nandi there.
    """
    current = current or sys.executable
    venv = root / ".venv"
    venv_python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not venv_python.exists():
        return current
    try:
        if Path(current).resolve().is_relative_to(venv.resolve()):
            return current   # already the venv's (keep its exact path)
    except OSError:
        pass
    return str(venv_python)


def _tee(stream, keep: deque) -> None:
    """Copy the child's stderr to ours, keeping the last lines."""
    out = getattr(sys.stderr, "buffer", None)
    try:
        for raw in iter(stream.readline, b""):
            keep.append(raw.decode("utf-8", "replace").rstrip())
            try:
                if out is not None:
                    out.write(raw)
                    out.flush()
                else:
                    sys.stderr.write(raw.decode("utf-8", "replace"))
            except (OSError, ValueError):
                pass
    except (OSError, ValueError):
        pass


def _tell(notify, title: str, msg: str) -> None:
    print(msg, flush=True)
    if notify is not None:
        try:
            notify(title, msg)
        except Exception:  # noqa: BLE001
            log.exception("supervisor notification failed")


def supervise(args: list[str], max_restarts: int = 5, window_secs: float = 600,
              backoff_max: float = 60, notify: Callable[[str, str], None] | None = None,
              rollback: Callable[[], str | None] | None = None,
              on_give_up: Callable[[int, str], str | None] | None = None,
              before_start: Callable[[], None] | None = None,
              popen=subprocess.Popen, sleep=time.sleep, clock=time.monotonic,
              python: str | None = None) -> int:
    """Run and restart ``python -m nandi <args>``. Returns the final exit code.

    ``rollback`` is tried once when the child crash-loops; it returns a
    description of what it restored, or None if it had nothing to restore.
    ``python`` is the interpreter for the child (default: ``project_python()``).
    """
    python = python or project_python()
    if os.path.normcase(python) != os.path.normcase(sys.executable):
        log.info("running Nandi with the project's Python", extra={"python": python,
                                                                    "launched_with": sys.executable})
    cmd = [python, "-m", "nandi", *args]
    crashes: deque[float] = deque()
    delay = 1.0
    rolled_back: str | None = None
    env = {**os.environ, SUPERVISED_ENV: "1"}
    while True:
        if before_start is not None:
            try:
                before_start()
            except Exception:  # noqa: BLE001 - a failed switch must not keep Nandi down
                log.exception("pre-start step failed")
        started = clock()
        log.info("supervisor starting child", extra={"cmd": cmd})
        proc = popen(cmd, stderr=subprocess.PIPE, env=env)
        stderr_tail: deque[str] = deque(maxlen=60)
        tee = None
        if getattr(proc, "stderr", None) is not None:
            tee = threading.Thread(target=_tee, args=(proc.stderr, stderr_tail),
                                   name="nandi-supervisor-stderr", daemon=True)
            tee.start()
        try:
            code = proc.wait()
        except KeyboardInterrupt:
            # The child shares this console and got the Ctrl+C too; let it shut down.
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                if os.name == "nt" and getattr(proc, "pid", None):
                    try:
                        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                                       capture_output=True, timeout=15)
                    except (OSError, subprocess.SubprocessError):
                        proc.kill()
                else:
                    proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            return 0
        if tee is not None:
            tee.join(timeout=5)
        if code in _FINAL_CODES:
            log.info("child exited", extra={"code": code})
            return code
        if code == RESTART_EXIT:
            log.info("child asked to restart (a change is waiting to switch over)")
            now = clock()
            # Guard against tight restart loops (e.g. a broken switchover) with a short floor.
            if now - started < 5.0:
                sleep(2.0)
            continue

        now = clock()
        if now - started > window_secs:  # it had been running fine: start counting afresh
            crashes.clear()
            delay = 1.0
            rolled_back = None
        crashes.append(now)
        while crashes and now - crashes[0] > window_secs:
            crashes.popleft()
        if len(crashes) > max_restarts:
            if rollback is not None and rolled_back is None:
                try:
                    rolled_back = rollback()
                except Exception:  # noqa: BLE001
                    log.exception("config rollback failed")
                    rolled_back = None
                if rolled_back:
                    log.warning("crash loop: rolled back config (%s)", rolled_back,
                                extra={"code": code})
                    _tell(notify, "Nandi rolled back its config",
                          f"Nandi kept crashing, so I {rolled_back} and restarted it.")
                    crashes.clear()
                    delay = 1.0
                    continue
                rolled_back = rolled_back or ""  # tried once; don't try again
            msg = (f"Nandi ({' '.join(args)}) crashed {len(crashes)} times in "
                   f"{round(window_secs / 60)} min; not restarting. See logs/nandi.log.")
            if rolled_back:
                msg += " Rolling back the config didn't help either."
            log.error(msg, extra={"code": code, "stderr": "\n".join(stderr_tail)[-4000:]})
            if on_give_up is not None:
                try:
                    more = on_give_up(code, "\n".join(stderr_tail))
                except Exception:  # noqa: BLE001
                    log.exception("crash diagnosis failed")
                    more = None
                if more:
                    msg += " " + more
            _tell(notify, "Nandi stopped", msg)
            return code

        log.warning("child crashed (exit %s); restarting in %.0fs", code, delay,
                    extra={"code": code, "crashes": len(crashes)})
        print(f"Nandi exited with code {code}; restarting in {delay:.0f}s...", flush=True)
        try:
            sleep(delay)
        except KeyboardInterrupt:
            return 0
        delay = min(delay * 2, backoff_max)
