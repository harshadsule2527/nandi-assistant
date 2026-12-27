"""Keep the test suite away from the Nandi you use.

Every test run gets its own Nandi home (``NANDI_HOME``): a temporary folder holding a copy of
``config/``, with empty ``data/`` and ``logs/``. Anything a test writes through the real
configuration (the log file, telemetry, the memory, research and improvement databases,
snapshots, the "a Nandi is running" lock, kept speech turns) lands there and is deleted
with it.

Without this, a test that runs a CLI command (``nandi.__main__.main``) switched on real
logging and telemetry for the rest of the run: the tests' turns and errors went into
``data/telemetry.db`` and ``logs/nandi.log``, where self-healing diagnosed them as failures
"while you talked to Nandi", ``nandi status`` counted them, and the idle check behind research
and self-improvement took them for you talking.

Read-only assets that config paths name relative to the home (``models/``, ``evals/``) are
linked into the temporary home, so tests that look for them still find them.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# Folders tests may read through the configuration but never write.
_SHARED = ("models", "evals")

_home: Path | None = None
_saved_env: str | None = None
_saved_overlay: str | None = None


def _link_dir(link: Path, target: Path) -> None:
    """A directory link without administrator rights: a junction on Windows."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def pytest_configure(config) -> None:
    """Runs before any test module is imported, so every ``load_config()`` sees the test home."""
    global _home, _saved_env, _saved_overlay
    _saved_env = os.environ.get("NANDI_HOME")
    _home = Path(tempfile.mkdtemp(prefix="nandi-test-home-"))
    defaults = os.environ.get("NANDI_TEST_PROFILE") == "defaults"
    if defaults:
        _saved_overlay = os.environ.pop("NANDI_CONFIG_EXTRA", None)
    shutil.copytree(REPO / "config", _home / "config",
                    ignore=shutil.ignore_patterns("*.local.toml") if defaults else None)
    aliases = {}
    for name in _SHARED:
        if (REPO / name).is_dir():
            try:
                _link_dir(_home / name, REPO / name)
            except PermissionError:
                # Restricted Windows environments may deny both junctions and
                # symlinks. Redirect only these read-only assets in the test home.
                aliases[_home / name] = REPO / name
    if aliases:
        from unittest.mock import patch
        from nandi.config import Config

        original = Config.resolve_path

        def resolve_asset(self, relative):
            path = original(self, relative)
            for link, target in aliases.items():
                if path.is_relative_to(link) and ".." not in path.parts:
                    return target / path.relative_to(link)
            return path

        redirect = patch.object(Config, "resolve_path", resolve_asset)
        redirect.start()
        config.add_cleanup(redirect.stop)
    os.environ["NANDI_HOME"] = str(_home)


def _close_files_in(home: Path) -> None:
    """Close what a CLI test left open in the test home (Windows can't delete open files): the
    log file handler, this process's telemetry store and its "a Nandi is running" lock."""
    import logging

    root = logging.getLogger()
    for handler in list(root.handlers):
        name = getattr(handler, "baseFilename", None)
        if name and Path(name).resolve().is_relative_to(home.resolve()):
            root.removeHandler(handler)
            handler.close()
    try:
        from nandi import observability
        from nandi.observability import tracing
        from nandi.observability.events import stop_events

        stop_events()    # the dashboard event writer, before its store closes
        if tracing._provider is not None:   # flush pending spans before their store closes
            tracing._provider.shutdown()
            tracing.install_provider(None)
        if observability._store is not None:
            observability._store.close()
    except Exception:  # noqa: BLE001 - cleanup only
        pass
    try:
        from nandi.improve import adopt

        if adopt._runtime_lock is not None:
            adopt._runtime_lock.release()
    except Exception:  # noqa: BLE001 - cleanup only
        pass


def pytest_unconfigure(config) -> None:
    if _saved_overlay is not None:
        os.environ["NANDI_CONFIG_EXTRA"] = _saved_overlay
    if _saved_env is None:
        os.environ.pop("NANDI_HOME", None)
    else:
        os.environ["NANDI_HOME"] = _saved_env
    if _home is None:
        return
    _close_files_in(_home)
    # Remove the links first, so deleting the home never follows them into the repo.
    for name in _SHARED:
        link = _home / name
        if link.exists() or link.is_symlink():
            try:
                os.rmdir(link) if os.name == "nt" else link.unlink()
            except OSError:
                return   # a link still there: leave the folder rather than risk the repo's files
    # Files still held open (a log handler, a SQLite store) are left for the OS temp cleanup.
    shutil.rmtree(_home, ignore_errors=True)
