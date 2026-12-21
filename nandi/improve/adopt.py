"""Adopting a proven change, and undoing it.

**Staging.** A change Nandi (or you) decided to adopt is *staged*: what it needs (the new
uv.lock, the patch) is copied to ``data/improve/adoptions/<id>/``, so the trial folder can go.

**Switchover** (``switchover``). Only while no other Nandi process runs: packages and code
can't be swapped under a running process on Windows. The supervisor does it between runs;
otherwise it happens when Nandi starts, or with ``nandi improve switchover``. For each change:

1. the live state must still be what the trial started from (file hashes, installed
   versions); if not, the change is *stale* and is tried again from scratch later;
2. a snapshot of config and data is taken (``nandi snapshot list`` shows ``pre-adopt``);
3. every file it replaces is copied to ``before/`` and every package version noted;
4. the change is made; if any step fails, everything done so far is undone.

**Undo** (``rollback``) puts back the files from ``before/`` and the package versions, and
the candidate is never tried again. It runs on a probation regression (``watch``), on a
crash loop under the supervisor, or with ``nandi improve rollback <id>``.

Nandi never commits: an adopted change shows up as uncommitted changes in your checkout.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..logging_setup import get_logger
from ..tools.coding_agent import Runner, _subprocess_runner
from .policy import protected_path_reason
from .store import Adoption, Candidate, ImproveStore, Trial
from .trial import _patch_paths, parse_freeze, sha256

log = get_logger("nandi.improve.adopt")

LOCAL_CONFIG = "config/nandi.local.toml"

try:
    from filelock import FileLock, Timeout
except ImportError:  # the "ops" extra isn't installed
    FileLock = None  # type: ignore[assignment,misc]

    class Timeout(Exception):  # type: ignore[no-redef]
        """Never raised without filelock."""


def improve_dir(config) -> Path:
    return config.resolve_path("data/improve")


def open_store(config) -> ImproveStore:
    return ImproveStore(config.resolve_path(config.get("improve", "db_path",
                                                       default="data/improve.db")))


# -- which Nandi processes are running ------------------------------------------------------

_runtime_lock = None


def _run_dir(config) -> Path:
    return config.resolve_path("data/run")


def register_runtime(config) -> None:
    """Mark this process as a running Nandi for as long as it lives (a held file lock)."""
    global _runtime_lock
    if FileLock is None or _runtime_lock is not None:
        return
    d = _run_dir(config)
    d.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(d / f"nandi-{os.getpid()}.lock"), timeout=0)
    try:
        lock.acquire()
        _runtime_lock = lock
    except Timeout:
        log.warning("could not register this Nandi process")


def release_runtime() -> None:
    """Release this process's runtime lock (e.g. before re-execing after a switchover)."""
    global _runtime_lock
    if _runtime_lock is not None:
        try:
            _runtime_lock.release()
        except Exception:  # noqa: BLE001
            pass
        _runtime_lock = None


def other_runtimes(config) -> list[int]:
    """PIDs of other Nandi processes still running (stale records are cleaned up)."""
    if FileLock is None:
        return []
    alive = []
    for f in sorted(_run_dir(config).glob("nandi-*.lock")):
        try:
            pid = int(f.stem.split("-", 1)[1])
        except ValueError:
            continue
        if pid == os.getpid():
            continue
        lock = FileLock(str(f), timeout=0)
        try:
            lock.acquire()
        except Timeout:
            alive.append(pid)
            continue
        lock.release()
        try:
            f.unlink()
        except OSError:
            pass
    return alive


# -- staging --------------------------------------------------------------------------------


def stage(config, store: ImproveStore, c: Candidate, t: Trial, reason: str = "") -> Adoption:
    a = Adoption(candidate_id=int(c.id), trial_id=int(t.id), status="staged", reason=reason)
    a.id = store.add_adoption(a)
    folder = improve_dir(config) / "adoptions" / str(a.id)
    (folder / "new").mkdir(parents=True, exist_ok=True)
    for rel, src in (t.changes.get("files") or {}).items():
        dst = folder / "new" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    if t.changes.get("patch"):
        shutil.copy2(t.changes["patch"], folder / "change.patch")
    a.backup_dir = str(folder)
    store.update_adoption(a.id, backup_dir=a.backup_dir)
    store.update_candidate(int(c.id), status="staged", note=reason)
    return a


def pending(store: ImproveStore) -> list[Adoption]:
    return store.adoptions(("rollback_pending", "staged"))


def mark_rollback(store: ImproveStore, a: Adoption, reason: str) -> None:
    if a.status == "staged":           # never applied: nothing to undo
        store.update_adoption(int(a.id), status="rolled_back", reason=reason, done_ts=time.time())
        store.update_candidate(a.candidate_id, status="rolled_back", note=reason)
        return
    store.update_adoption(int(a.id), status="rollback_pending", reason=reason)


# -- switchover -----------------------------------------------------------------------------


@dataclass
class SwitchResult:
    applied: list[str] = field(default_factory=list)
    rolled_back: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    waiting: str = ""            # why nothing could be done now
    touched_code: list[str] = field(default_factory=list)

    def any(self) -> bool:
        return bool(self.applied or self.rolled_back or self.stale or self.failed)

    def lines(self) -> list[str]:
        out = [f"adopted: {x}" for x in self.applied]
        out += [f"undone: {x}" for x in self.rolled_back]
        out += [f"not adopted, Nandi changed since its trial (tried again later): {x}" for x in self.stale]
        out += [f"failed: {x}" for x in self.failed]
        if self.waiting:
            out.append(self.waiting)
        return out


class Switcher:
    def __init__(self, config, store: ImproveStore, *, runner: Runner | None = None,
                 uv: str | None = None, code_root: Path | None = None, notify=None,
                 clock=time.time):
        self.config = config
        self.store = store
        self.runner = runner or _subprocess_runner
        self.uv = str(uv or config.get("improve", "uv", default="uv"))
        self.code_root = Path(code_root) if code_root else Path(__file__).resolve().parents[2]
        self.live_root = Path(config.root)
        self.notify = notify
        self.clock = clock
        self.probation = float(config.get("improve", "probation_hours", default=24)) * 3600

    def _run(self, cmd: list, cwd: Path | None = None, timeout: float = 1200) -> tuple[int, str]:
        rc, out = self.runner([str(c) for c in cmd], cwd or self.code_root,
                              {**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout)
        log.info("ran %s -> %s", " ".join(str(c) for c in cmd[:6]), rc)
        return rc, out

    def _path(self, rel: str) -> Path:
        """Config lives in Nandi's home; uv.lock and code in the code checkout."""
        return (self.live_root if rel.startswith("config/") else self.code_root) / rel

    # -- checks ---------------------------------------------------------------------------

    def _installed(self, python: str) -> dict[str, str]:
        rc, out = self._run([self.uv, "pip", "freeze", "--python", python])
        if rc != 0:
            raise RuntimeError(f"uv pip freeze failed: {out.strip()[-300:]}")
        return parse_freeze(out)

    def _changed_since_trial(self, t: Trial, patch_path: Path | None = None) -> str | None:
        for rel, digest in (t.pre.get("files") or {}).items():
            if sha256(self._path(rel)) != digest:
                return f"{rel} changed"
        if t.pre.get("packages"):
            installed = self._installed(t.pre["python"])
            for name, version in t.pre["packages"].items():
                if installed.get(name) != version:
                    return f"{name} is now {installed.get(name) or 'not installed'}"
        if t.changes.get("patch"):
            staged_patch = patch_path if (patch_path is not None and patch_path.exists()) else Path(t.changes["patch"])
            if not staged_patch.exists():
                return "the staged code patch is missing"
            rc, out = self._run(["git", "apply", "--check", "--whitespace=nowarn", staged_patch])
            if rc != 0:
                return f"the code change no longer applies: {out.strip()[-200:]}"
        return None

    # -- apply ----------------------------------------------------------------------------

    def _backup(self, folder: Path, rel: str, applied: dict) -> None:
        src = self._path(rel)
        existed = src.exists()
        if existed:
            dst = folder / "before" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        applied.setdefault("files", {})[rel] = existed

    @staticmethod
    def _replace(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".nandi-new")
        tmp.write_bytes(data)
        os.replace(tmp, target)

    def _set_local(self, key: str, value) -> dict:
        """Set ``key`` in ``config/nandi.local.toml`` and return metadata for surgical undo."""
        import tomlkit

        path = self._path(LOCAL_CONFIG)
        doc = tomlkit.parse(path.read_text(encoding="utf-8")) if path.exists() else tomlkit.document()
        node = doc
        parts = key.split(".")
        had_key = True
        old_value = None
        probe = doc
        for part in parts:
            if isinstance(probe, dict) and part in probe:
                probe = probe[part]
            else:
                had_key = False
                break
        if had_key:
            old_value = probe.unwrap() if hasattr(probe, "unwrap") else probe
        for part in parts[:-1]:
            if part not in node:
                node[part] = tomlkit.table()
            node = node[part]
        node[parts[-1]] = value
        self._replace(path, tomlkit.dumps(doc).encode("utf-8"))
        return {"key": key, "had_key": had_key, "old_value": old_value,
                "after_sha": sha256(path)}

    def _revert_local_key(self, meta: dict) -> None:
        """Surgically revert one adopted setting key without clobbering later user edits."""
        import tomlkit

        path = self._path(LOCAL_CONFIG)
        if not path.exists():
            return
        doc = tomlkit.parse(path.read_text(encoding="utf-8"))
        parts = meta["key"].split(".")
        node = doc
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                return
            node = node[part]
        if meta.get("had_key"):
            node[parts[-1]] = meta.get("old_value")
        elif parts[-1] in node:
            del node[parts[-1]]
        self._replace(path, tomlkit.dumps(doc).encode("utf-8"))

    def _packages(self, python: str, install: dict[str, str], uninstall: list[str]) -> None:
        if install:
            rc, out = self._run([self.uv, "pip", "install", "--python", python, "--no-deps",
                                 *[f"{n}=={v}" for n, v in sorted(install.items())]])
            if rc != 0:
                raise RuntimeError(f"installing packages failed: {out.strip()[-400:]}")
        if uninstall:
            rc, out = self._run([self.uv, "pip", "uninstall", "--python", python, *uninstall])
            if rc != 0:
                raise RuntimeError(f"removing packages failed: {out.strip()[-400:]}")

    def apply(self, a: Adoption, result: SwitchResult) -> None:
        c, t = self.store.candidate(a.candidate_id), self.store.trial(a.trial_id)
        folder = Path(a.backup_dir)
        patch_file = folder / "change.patch"
        try:
            why = self._changed_since_trial(t, patch_path=patch_file if patch_file.exists() else None)
        except Exception as exc:  # noqa: BLE001 - transient check failure must not abort other items
            log.exception("pre-adoption check failed for %s", c.key)
            result.failed.append(f"{c.title}: pre-check failed ({exc})")
            return
        if why:
            self.store.update_adoption(int(a.id), status="stale", reason=why, done_ts=self.clock())
            self.store.update_candidate(int(c.id), status="stale", note=why, next_try=self.clock())
            result.stale.append(f"{c.title} ({why})")
            return
        # Defense in depth: re-verify code patches cannot touch protected security/policy files.
        if t.changes.get("patch"):
            raw_patch = (patch_file if patch_file.exists() else Path(t.changes["patch"])).read_text(
                encoding="utf-8", errors="replace")
            touched, deleted = _patch_paths(raw_patch)
            for rel in touched:
                bad = protected_path_reason(rel, deleted=rel in deleted)
                if bad is not None:
                    msg = f"refused by policy: {bad}"
                    self.store.update_adoption(int(a.id), status="failed", reason=msg, done_ts=self.clock())
                    self.store.update_candidate(int(c.id), status="rejected", note=msg)
                    result.failed.append(f"{c.title}: {msg}")
                    self._audit(c, "adopt", False, msg)
                    return
        applied: dict = {"python": t.pre.get("python")}
        try:
            self._snapshot(f"pre-adopt #{c.id}")
            for rel in (t.changes.get("files") or {}):
                self._backup(folder, rel, applied)
                self._replace(self._path(rel), (folder / "new" / rel).read_bytes())
            if t.changes.get("setting"):
                self._backup(folder, LOCAL_CONFIG, applied)
                applied["setting"] = self._set_local(
                    t.changes["setting"]["key"], t.changes["setting"]["value"])
            if t.changes.get("patch"):
                for rel in t.changes.get("files_touched", []):
                    self._backup(folder, rel, applied)
                rc, out = self._run(["git", "apply", "--whitespace=nowarn", patch_file])
                if rc != 0:
                    raise RuntimeError(f"git apply failed: {out.strip()[-300:]}")
                result.touched_code += list(t.changes.get("files_touched", []))
            pk = t.changes.get("packages")
            if pk:
                applied["packages"] = {"restore": {n: v for n, v in t.pre["packages"].items() if v},
                                       "remove": [n for n, v in t.pre["packages"].items() if not v]}
                self._packages(t.pre["python"], pk.get("install", {}), pk.get("uninstall", []))
        except Exception as exc:  # noqa: BLE001 - undo everything done so far
            log.exception("adopting %s failed; undoing", c.key)
            undo_err = self._undo(folder, applied)
            msg = f"{c.title}: {exc}" + (f" (undo also failed: {undo_err})" if undo_err else "")
            self.store.update_adoption(int(a.id), status="failed", reason=str(exc)[:500],
                                       applied=applied, done_ts=self.clock())
            self.store.update_candidate(int(c.id), status="rejected", note=f"adopting failed: {exc}")
            result.failed.append(msg)
            self._audit(c, "adopt", False, msg)
            return
        now = self.clock()
        self.store.update_adoption(int(a.id), status="applied", applied_ts=now,
                                   probation_until=now + self.probation, applied=applied)
        self.store.update_candidate(int(c.id), status="adopted")
        self._research_done(t, c)
        result.applied.append(c.title)
        self._audit(c, "adopt", True, f"adopted ({a.reason or 'approved'})")
        log.warning("adopted %s", c.key, extra={"candidate": c.key, "adoption": a.id})

    # -- undo -----------------------------------------------------------------------------

    def _undo(self, folder: Path, applied: dict) -> str | None:
        errors = []
        pk = applied.get("packages")
        if pk and applied.get("python"):
            try:
                self._packages(applied["python"], pk.get("restore", {}), pk.get("remove", []))
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
        setting_meta = applied.get("setting")
        for rel, existed in (applied.get("files") or {}).items():
            target = self._path(rel)
            try:
                # If nandi.local.toml was edited after adoption, surgically revert only our key
                # so subsequent user edits or other adopted settings are not clobbered.
                if (rel == LOCAL_CONFIG and isinstance(setting_meta, dict)
                        and setting_meta.get("after_sha")
                        and sha256(target) != setting_meta["after_sha"]):
                    self._revert_local_key(setting_meta)
                elif existed:
                    self._replace(target, (folder / "before" / rel).read_bytes())
                elif target.exists():
                    target.unlink()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{rel}: {exc}")
        return "; ".join(errors) or None

    def rollback(self, a: Adoption, result: SwitchResult) -> None:
        c = self.store.candidate(a.candidate_id)
        err = self._undo(Path(a.backup_dir), a.applied)
        if err:
            self.store.update_adoption(int(a.id), status="failed", reason=f"undo failed: {err}")
            result.failed.append(f"undoing {c.title}: {err}")
            self._audit(c, "rollback", False, err)
            return
        self.store.update_adoption(int(a.id), status="rolled_back", done_ts=self.clock())
        self.store.update_candidate(int(c.id), status="rolled_back", note=a.reason)
        result.rolled_back.append(f"{c.title} ({a.reason})" if a.reason else c.title)
        result.touched_code += [r for r in (a.applied.get("files") or {}) if r.endswith(".py")]
        self._audit(c, "rollback", True, a.reason or "undone")
        log.warning("rolled back %s: %s", c.key, a.reason)

    # -- the switch ---------------------------------------------------------------------------

    def switch(self, wait_secs: float = 60, sleep=time.sleep) -> SwitchResult:
        result = SwitchResult()
        todo = pending(self.store)
        if not todo:
            return result
        if FileLock is None:
            result.waiting = 'needs the filelock package (pip install -e ".[ops]")'
            return result
        lock = FileLock(str(improve_dir(self.config) / "switchover.lock"), timeout=0)
        improve_dir(self.config).mkdir(parents=True, exist_ok=True)
        try:
            lock.acquire()
        except Timeout:
            result.waiting = "another Nandi process is switching over"
            return result
        try:
            deadline = time.monotonic() + wait_secs
            others = other_runtimes(self.config)
            while others and time.monotonic() < deadline:
                sleep(2)
                others = other_runtimes(self.config)
            if others:
                result.waiting = (f"waiting for Nandi to stop (process {', '.join(map(str, others))} "
                                  "is running); it happens at the next restart")
                return result
            # Roll back in reverse (LIFO) order so newer adoptions undo before older ones.
            for a in sorted((x for x in todo if x.status == "rollback_pending"),
                            key=lambda x: x.id, reverse=True):
                self.rollback(a, result)
            for a in sorted((x for x in todo if x.status == "staged"), key=lambda x: x.id):
                self.apply(a, result)
        finally:
            lock.release()
        if result.any() and self.notify is not None:
            try:
                self.notify("Nandi improved itself" if result.applied and not result.failed
                            else "Nandi self-improvement", "\n".join(result.lines()),
                            spoken=_spoken(result))
            except Exception:  # noqa: BLE001
                log.exception("switchover notification failed")
        return result

    # -- records ------------------------------------------------------------------------------

    def _snapshot(self, label: str) -> None:
        if not self.config.get("snapshots", "enabled", default=True):
            return
        from ..health.snapshots import SnapshotManager

        SnapshotManager.from_config(self.config).create(label)

    def _research_done(self, t: Trial, c: Candidate) -> None:
        pid = t.changes.get("research_proposal")
        if not pid:
            return
        try:
            from ..research.store import ResearchStore

            rs = ResearchStore(self.config.resolve_path(
                self.config.get("research", "db_path", default="data/research.db")))
            try:
                rs.set_status(int(pid), "done", f"adopted by self-improvement #{c.id}")
            finally:
                rs.close()
        except Exception:  # noqa: BLE001
            log.exception("could not mark research proposal %s done", pid)

    def _audit(self, c: Candidate, what: str, ok: bool, message: str) -> None:
        from ..audit import AuditLog

        try:
            audit = AuditLog(self.config.resolve_path(
                self.config.get("memory", "db_path", default="data/nandi.db")))
            try:
                audit.record("improve", "self_improvement", "self_change",
                             {"candidate": c.key, "action": what}, "ran", ok, message[:1000])
            finally:
                audit.close()
        except Exception:  # noqa: BLE001
            log.exception("could not audit %s", what)


def _spoken(result: SwitchResult) -> str:
    if result.failed:
        return "A change to my own software didn't work, so I put things back. Details are in nandi improve."
    if result.rolled_back:
        return "I undid a change to my own software because it made things worse."
    if result.applied:
        n = len(result.applied)
        return f"I adopted {n} improvement{'s' if n > 1 else ''} to my own software."
    return "A planned change to my software was skipped; I'll try it again later."


def switchover(config, *, notify=None, wait_secs: float = 60, runner: Runner | None = None,
               store: ImproveStore | None = None) -> SwitchResult:
    own = store is None
    store = store or open_store(config)
    try:
        return Switcher(config, store, runner=runner, notify=notify).switch(wait_secs)
    finally:
        if own:
            store.close()


def has_pending(config, *, include_staged: bool = True) -> bool:
    path = config.resolve_path(config.get("improve", "db_path", default="data/improve.db"))
    if not path.exists():
        return False
    store = ImproveStore(path)
    try:
        statuses = ("rollback_pending", "staged") if include_staged else ("rollback_pending",)
        return bool(store.adoptions(statuses))
    finally:
        store.close()


def startup_switchover(config, argv: list[str], notify=None) -> int | None:
    """At the start of a Nandi runtime that isn't supervised: make any waiting switch.
    Returns an exit code when the command was re-run (a change touched code this process
    had already loaded), else None to carry on."""
    enabled = bool(config.get("improve", "enabled", default=False))
    # Even when [improve] is turned off, pending probation rollbacks still execute.
    if not has_pending(config, include_staged=enabled):
        return None
    result = switchover(config, notify=notify, wait_secs=0)
    loaded = {Path(m.__file__).resolve() for m in list(sys.modules.values())
              if getattr(m, "__file__", None)}
    code_root = Path(__file__).resolve().parents[2]
    if any((code_root / rel).resolve() in loaded for rel in result.touched_code):
        import subprocess

        log.warning("a change touched code already loaded; starting Nandi again")
        release_runtime()
        return subprocess.call([sys.executable, "-m", "nandi", *argv])
    return None


def rollback_in_probation(config, reason: str) -> str | None:
    """Supervisor crash loop: undo the most recent adoption still in probation (a crash
    right after a change is most likely the change). Returns what was undone."""
    path = config.resolve_path(config.get("improve", "db_path", default="data/improve.db"))
    if not path.exists():
        return None
    store = ImproveStore(path)
    try:
        recent = store.adoptions(("applied",))
        if not recent:
            return None
        a = recent[0]
        mark_rollback(store, a, reason)
        result = Switcher(config, store).switch(wait_secs=0)
        return "; ".join(result.rolled_back) or None
    finally:
        store.close()
