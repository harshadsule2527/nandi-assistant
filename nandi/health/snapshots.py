"""Known-good snapshots and rollback.

A snapshot captures the state that can go bad without a code change:

* **config**: every ``config/*.toml`` (nandi.toml, nandi.local.toml, permissions.toml);
* **data**: Nandi's SQLite database (conversations, long-term memory, reminders,
  audit log), copied with SQLite's online backup API, so it is consistent even
  while Nandi is running.

It also records the git commit Nandi was running. Code is never rolled back by
Nandi: a code change is approval-gated, so the commit is there for you to
``git checkout`` if you decide to.

A snapshot is **known-good** when it was taken right after a health run with
no failing check. Self-healing takes one automatically after a healthy run, at
most every ``[snapshots] min_interval_hours``, and sooner when the config
changed (so a config edit that works becomes the new known-good state).

Restoring always takes a ``pre-restore`` snapshot of the current state first,
so every rollback can itself be undone. Layout on disk::

    data/snapshots/<id>/manifest.json
    data/snapshots/<id>/config/nandi.toml ...
    data/snapshots/<id>/data/nandi.db
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..logging_setup import get_logger
from ..observability import span

try:
    from filelock import FileLock, Timeout
except ImportError:  # the "ops" extra isn't installed: no cross-process lock
    FileLock = None  # type: ignore[assignment,misc]

    class Timeout(Exception):  # type: ignore[no-redef]
        """Never raised without filelock."""

log = get_logger("nandi.snapshots")

# Never restored automatically: rolling it back could re-grant access you removed.
PERMISSIONS_FILE = "config/permissions.toml"
_MANIFEST = "manifest.json"
_PARTIAL = ".partial"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


@dataclass
class Snapshot:
    id: str
    path: Path
    created: float
    label: str                 # auto | manual | pre-restore | ...
    healthy: bool
    health_status: str | None
    git: dict | None
    files: dict[str, str] = field(default_factory=dict)       # config rel path -> sha256
    databases: dict[str, int] = field(default_factory=dict)   # db rel path -> size in bytes

    @property
    def when(self) -> str:
        return datetime.fromtimestamp(self.created).strftime("%Y-%m-%d %H:%M:%S")


class SnapshotManager:
    def __init__(self, root: Path, snapshot_dir: Path, db_paths: list[Path], keep: int = 10,
                 min_interval_hours: float = 24, code_root: Path | None = None):
        """``root`` holds config/ and data/ (``NANDI_HOME``); ``code_root`` is where
        Nandi's code lives, for the git commit (defaults to this package's repo)."""
        self.root = Path(root)
        self.code_root = Path(code_root) if code_root else Path(__file__).resolve().parents[2]
        self.dir = Path(snapshot_dir)
        self.db_paths = [Path(p) for p in db_paths]
        self.keep = max(2, int(keep))
        self.min_interval = float(min_interval_hours) * 3600

    @classmethod
    def from_config(cls, config) -> "SnapshotManager":
        s = lambda key, default: config.get("snapshots", key, default=default)  # noqa: E731
        db = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))
        return cls(config.root, config.resolve_path(s("dir", "data/snapshots")), [db],
                   keep=int(s("keep", 10)), min_interval_hours=float(s("min_interval_hours", 24)))

    # -- what is tracked ------------------------------------------------------------

    def _rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:  # outside the project (absolute db_path): keyed by its name
            return f"external/{path.name}"

    def config_files(self) -> dict[str, Path]:
        cfg = self.root / "config"
        return {f"config/{p.name}": p for p in sorted(cfg.glob("*.toml"))} if cfg.is_dir() else {}

    def current_config_hashes(self) -> dict[str, str]:
        return {rel: _sha256(p) for rel, p in self.config_files().items()}

    # -- create ------------------------------------------------------------------

    def _lock(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        if FileLock is None:
            from contextlib import nullcontext
            return nullcontext()
        return FileLock(str(self.dir / ".lock"), timeout=120)

    def create(self, label: str = "manual", health_status: str | None = None) -> Snapshot:
        """Take a snapshot now. ``health_status`` is the status of the health run
        it follows ("ok"/"warn" make it known-good; None means not checked)."""
        with self._lock():
            return self._create(label, health_status)

    def _create(self, label: str, health_status: str | None, prune: bool = True) -> Snapshot:
        with span("nandi.snapshot.create", **{"nandi.label": label}):
            created = time.time()
            base = datetime.fromtimestamp(created).strftime("%Y%m%d-%H%M%S")
            sid, n = base, 1
            while (self.dir / sid).exists() or (self.dir / (sid + _PARTIAL)).exists():
                n += 1
                sid = f"{base}-{n}"
            work = self.dir / (sid + _PARTIAL)
            (work / "config").mkdir(parents=True)
            (work / "data").mkdir()
            try:
                files = {}
                for rel, src in self.config_files().items():
                    dst = work / rel
                    shutil.copy2(src, dst)
                    files[rel] = _sha256(dst)
                databases = {}
                for db in self.db_paths:
                    if db.exists():
                        dst = work / "data" / db.name
                        try:
                            _backup_sqlite(db, dst)
                        except sqlite3.DatabaseError:
                            # If the live DB is corrupt (e.g. during pre-restore), preserve its raw bytes
                            # rather than aborting disaster recovery.
                            log.warning("SQLite online backup failed for %s; copying raw file instead", db)
                            shutil.copy2(db, dst)
                        databases[self._rel(db)] = dst.stat().st_size
                healthy = health_status in ("ok", "warn")
                manifest = {
                    "id": sid, "created": created, "label": label, "healthy": healthy,
                    "health_status": health_status, "git": _git_state(self.code_root),
                    "files": files, "databases": databases,
                }
                (work / _MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
                os.replace(work, self.dir / sid)  # complete or absent, never half-written
            except BaseException:
                shutil.rmtree(work, ignore_errors=True)
                raise
            snap = self._load(self.dir / sid)
            log.info("snapshot created", extra={"snapshot": sid, "label": label, "healthy": healthy})
            if prune:
                self._prune()
            return snap

    def after_health(self, report) -> Snapshot | None:
        """Called after each scheduled health run: snapshot a healthy state when
        the last known-good one is old or the config has changed since."""
        if report is None or report.status not in ("ok", "warn"):
            return None
        try:
            with self._lock():
                good = self.latest_good()
                due = good is None or time.time() - good.created >= self.min_interval
                changed = good is not None and self._changed_config(good)
                if not (due or changed):
                    return None
                return self._create("auto", report.status)
        except Timeout:
            log.info("another Nandi process is taking a snapshot; skipping")
            return None

    # -- read ------------------------------------------------------------------------

    def _load(self, path: Path) -> Snapshot:
        m = json.loads((path / _MANIFEST).read_text(encoding="utf-8"))
        return Snapshot(id=m["id"], path=path, created=m["created"], label=m.get("label", "?"),
                        healthy=bool(m.get("healthy")), health_status=m.get("health_status"),
                        git=m.get("git"), files=m.get("files", {}), databases=m.get("databases", {}))

    def snapshots(self) -> list[Snapshot]:
        """All complete snapshots, newest first."""
        if not self.dir.is_dir():
            return []
        out = []
        for p in self.dir.iterdir():
            if p.is_dir() and not p.name.endswith(_PARTIAL) and (p / _MANIFEST).exists():
                try:
                    out.append(self._load(p))
                except (OSError, ValueError, KeyError):
                    log.warning("ignoring unreadable snapshot %s", p.name)
        return sorted(out, key=lambda s: s.created, reverse=True)

    def get(self, sid: str) -> Snapshot:
        if not sid or sid != Path(sid).name or sid.startswith(".") or sid.endswith(_PARTIAL):
            raise KeyError(f"no snapshot {sid!r}")
        path = self.dir / sid
        if not (path / _MANIFEST).exists():
            raise KeyError(f"no snapshot {sid!r}")
        return self._load(path)

    def latest_good(self) -> Snapshot | None:
        return next((s for s in self.snapshots() if s.healthy), None)

    def config_diff(self, snap: Snapshot) -> dict[str, str]:
        """rel path -> "changed" | "added since" | "removed since", vs the current config."""
        now = self.current_config_hashes()
        diff = {}
        for rel in sorted(set(now) | set(snap.files)):
            if rel not in snap.files:
                diff[rel] = "added since"
            elif rel not in now:
                diff[rel] = "removed since"
            elif now[rel] != snap.files[rel]:
                diff[rel] = "changed"
        return diff

    def _changed_config(self, snap: Snapshot) -> bool:
        return bool(self.config_diff(snap))

    # -- restore ---------------------------------------------------------------------

    def restore(self, sid: str, config: bool = True, data: bool = True,
                include_permissions: bool = True) -> tuple[Snapshot, list[str]]:
        """Put a snapshot back. Takes a pre-restore snapshot first. Returns
        (that pre-restore snapshot, the paths that were restored)."""
        snap = self.get(sid)
        with self._lock(), span("nandi.snapshot.restore", **{"nandi.snapshot": sid}):
            # No pruning until the restore is done: it could remove the snapshot being restored.
            before = self._create(f"pre-restore {sid}", None, prune=False)
            restored: list[str] = []
            if config:
                restored += self._restore_config(snap, include_permissions)
            if data:
                for rel in snap.databases:
                    target = self._db_for(rel)
                    if target is None:
                        log.warning("snapshot %s has %s, which Nandi no longer uses; skipped", sid, rel)
                        continue
                    _restore_sqlite(snap.path / "data" / Path(rel).name, target)
                    restored.append(rel)
            log.warning("restored snapshot %s", sid, extra={"snapshot": sid, "restored": restored,
                                                             "undo_with": before.id})
            self._prune()
            return before, restored

    def _db_for(self, rel: str) -> Path | None:
        return next((p for p in self.db_paths if self._rel(p) == rel), None)

    def _restore_config(self, snap: Snapshot, include_permissions: bool) -> list[str]:
        restored = []
        current = self.config_files()
        for rel in sorted(set(current) | set(snap.files)):
            if rel == PERMISSIONS_FILE and not include_permissions:
                continue
            target = self.root / rel
            if rel in snap.files:
                if rel in current and _sha256(target) == snap.files[rel]:
                    continue
                tmp = target.with_suffix(target.suffix + ".restoring")
                shutil.copy2(snap.path / rel, tmp)
                os.replace(tmp, target)
            else:  # added after the snapshot (e.g. a new nandi.local.toml): remove it
                target.unlink()
            restored.append(rel)
        return restored

    def rollback_config(self) -> tuple[Snapshot, list[str]] | None:
        """Automatic recovery: restore the last known-good config if it differs
        from the current one. Never touches permissions.toml or data. Returns
        (snapshot restored, files restored), or None when there was nothing to do."""
        good = self.latest_good()
        if good is None:
            log.warning("config rollback wanted, but there is no known-good snapshot")
            return None
        diff = {k: v for k, v in self.config_diff(good).items() if k != PERMISSIONS_FILE}
        if not diff:
            return None  # config matches the known-good state: it isn't the cause
        _before, restored = self.restore(good.id, config=True, data=False, include_permissions=False)
        return (good, restored) if restored else None

    # -- retention -------------------------------------------------------------------

    def _prune(self) -> None:
        snaps = self.snapshots()
        good = next((s for s in snaps if s.healthy), None)
        for s in snaps[self.keep:]:
            if good is not None and s.id == good.id:
                continue  # always keep the newest known-good state
            shutil.rmtree(s.path, ignore_errors=True)
            log.info("snapshot pruned", extra={"snapshot": s.id})
        # Leftovers of a snapshot interrupted mid-copy.
        for p in self.dir.glob(f"*{_PARTIAL}"):
            if time.time() - p.stat().st_mtime > 3600:
                shutil.rmtree(p, ignore_errors=True)


def _backup_sqlite(src: Path, dst: Path) -> None:
    """Consistent copy of a live SQLite DB (online backup API: safe while
    other connections read and write it)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        target = sqlite3.connect(str(dst), timeout=30)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _restore_sqlite(src: Path, dst: Path) -> None:
    """Restore ``src`` into ``dst``. Uses SQLite online backup for live healthy DBs; falls back
    to atomic file replacement (cleaning stale -wal/-shm sidecars) when ``dst`` is corrupt."""
    try:
        _backup_sqlite(src, dst)
    except sqlite3.DatabaseError:
        log.warning("destination DB %s is corrupt; replacing atomically from snapshot", dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".restoring")
        try:
            _backup_sqlite(src, tmp)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(dst) + suffix)
                try:
                    if sidecar.exists():
                        sidecar.unlink()
                except OSError:
                    pass
            os.replace(tmp, dst)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass


def _git_state(root: Path) -> dict | None:
    """Commit and dirty flag of the code Nandi runs, or None outside git."""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=10)
        if commit.returncode != 0:
            return None
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        return {"commit": commit.stdout.strip(), "dirty": bool(status.stdout.strip())}
    except (OSError, subprocess.SubprocessError):
        return None
