"""Trying a candidate away from the Nandi you use, and measuring it before and after.

* **package**: ``uv lock --upgrade-package name==version`` in a scratch copy of
  pyproject.toml and uv.lock; every package the lock changes must be older than
  ``[improve] min_release_age_days`` (supply-chain guard). Then a new venv identical to
  Nandi's (``uv pip sync`` of its exact versions) is benchmarked, upgraded, tested and
  benchmarked again.
* **setting**: Nandi's own venv and code, benchmarked with and without the setting (a config
  overlay through ``NANDI_CONFIG_EXTRA``; your config files are not touched).
* **code**: a copy of Nandi's tree (as it is now, uncommitted changes included), benchmarked,
  patched with the coding agent's change, tested and benchmarked again.

Measurements never write into Nandi's data: telemetry is off and logs go to the trial folder.
Everything run is logged in ``<trial folder>/trial.log``.
"""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import sys
import time
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..config import EXTRA_CONFIG_ENV
from ..logging_setup import get_logger
from ..tools.coding_agent import Runner
from .bench import BenchResult, compare
from .policy import decide, protected_path_reason
from .proc import STOPPED_RC, shutting_down, stoppable_runner
from .store import Candidate, Trial

log = get_logger("nandi.improve.trial")

ESSENTIAL_METRIC = "tools.pass_pct"   # without it the trial measured nothing that matters


def required_metrics(candidate: Candidate, trial: Trial) -> set[str]:
    """A quality gain elsewhere cannot stand in for an unmeasured subsystem."""
    key = candidate.spec.get("key", "")
    packages = {candidate.spec.get("package", ""), *trial.changes.get("packages", {}).get("install", {})}
    files = tuple(trial.changes.get("files_touched", ()))
    required = {ESSENTIAL_METRIC}
    if (key.startswith("voice.stt.") or packages & {"faster-whisper", "sherpa-onnx", "pipecat-ai"}
              or any(p.startswith(("nandi/stt/", "nandi/voice/asr", "nandi/voice/stt_", "nandi/voice_pipecat.py",
                                   "nandi/voice/mixed_speech.py", "nandi/hinglish.py"))
                     for p in files)):
        required.update(("stt.wer", "stt.wake_pct", "stt.ms_per_s"))
    if (key.startswith(("voice.voice_wake", "voice.voice_follow_ups")) or "sherpa-onnx" in packages
            or any(p in ("nandi/voice/speaker.py", "nandi/voice/voice_wake.py") for p in files)):
        required.update(("wake.owner_min", "wake.margin"))
    if (key.startswith("memory.") or packages & {"fastembed", "sqlite-vec"}
            or any(p.startswith("nandi/memory/") for p in files)):
        required.add("memory.recall_pct")
    return required


def sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def canonical(name: str) -> str:
    from packaging.utils import canonicalize_name

    return str(canonicalize_name(name))


def parse_freeze(text: str) -> dict[str, str]:
    """``name==version`` lines of ``uv pip freeze`` (editable and URL installs skipped)."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if "==" in line and not line.startswith(("-e", "#")) and " @ " not in line:
            name, version = line.split("==", 1)
            out[canonical(name)] = version.strip()
    return out


def lock_packages(path: Path) -> dict[str, dict]:
    """{name: {"version": v, "versions": {v...}, "released": latest upload time (unix) or None}} from uv.lock.

    Uses the *latest* upload-time across all wheels/sdist and across any duplicate platform
    entries for the same package so a newly uploaded malicious wheel cannot hide behind an
    older sdist or another platform's entry.
    """
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for pkg in data.get("package", []):
        if "version" not in pkg:
            continue
        times = []
        files = list(pkg.get("wheels", []))
        if pkg.get("sdist"):
            files.append(pkg["sdist"])
        for f in files:
            stamp = f.get("upload-time") if isinstance(f, dict) else None
            if stamp:
                times.append(datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp())
        name = canonical(pkg["name"])
        ver = str(pkg["version"])
        rel = max(times) if times else None
        existing = out.get(name)
        if existing is None:
            out[name] = {"version": ver, "versions": {ver}, "released": rel}
        else:
            existing["versions"].add(ver)
            # Keep the newest release timestamp (or None if any entry lacks one).
            if existing["released"] is None or rel is None:
                existing["released"] = None
            else:
                existing["released"] = max(existing["released"], rel)
            existing["version"] = ver
    return out


def nested(key: str, value) -> dict:
    out: dict = value
    for part in reversed(key.split(".")):
        out = {part: out}
    return out


def _toml_dump(data: dict) -> str:
    import tomlkit

    return tomlkit.dumps(data)


class Stopped(Exception):
    """A step was stopped: you started talking to Nandi, or Nandi is exiting."""


@dataclass
class Outcome:
    """What a trial step learned; ``decision`` set means the trial ends here."""
    decision: str | None = None
    reason: str = ""


class TrialRunner:
    def __init__(self, config, *, runner: Runner | None = None, python: str | None = None,
                 uv: str | None = None, code_root: Path | None = None,
                 trial_dir: Path | None = None, level: int | None = None,
                 keep_going: Callable[[], bool] | None = None, clock=time.time):
        i = lambda key, default: config.get("improve", key, default=default)  # noqa: E731
        self.config = config
        # Steps stop within a second of you talking to Nandi, or of Nandi exiting.
        self.runner = runner or stoppable_runner(self._stopped)
        self.python = str(python or i("python", "") or sys.executable)
        self.uv = str(uv or i("uv", "uv"))
        self.code_root = Path(code_root) if code_root else Path(__file__).resolve().parents[2]
        self.live_root = Path(config.root)
        self.trial_dir = Path(trial_dir) if trial_dir else Path(
            str(i("trial_dir", "~/.nandi/trials"))).expanduser()
        self.level = int(i("level", 1) if level is None else level)
        self.min_age = float(i("min_release_age_days", 7)) * 86400
        self.bench_timeout = float(i("bench_timeout_secs", 2400))
        self.test_timeout = float(i("test_timeout_secs", 1800))
        self.keep_going = keep_going or (lambda: True)
        self.clock = clock

    # -- plumbing -----------------------------------------------------------------------

    def _run(self, cmd: list[str], cwd: Path, timeout: float = 600,
             env: dict | None = None) -> tuple[int, str]:
        # Only what this step sets: a Nandi home or config overlay of the caller doesn't leak in.
        inherited = {k: v for k, v in os.environ.items() if k not in (EXTRA_CONFIG_ENV, "NANDI_HOME")}
        env = {**inherited, "PYTHONIOENCODING": "utf-8", **(env or {})}
        start = time.perf_counter()
        rc, out = self.runner([str(c) for c in cmd], cwd, env, timeout)
        with self._log.open("a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"\n$ {' '.join(str(c) for c in cmd)}   (in {cwd}, exit {rc}, "
                     f"{time.perf_counter() - start:.1f}s)\n{out[-20000:]}\n")
        if rc == STOPPED_RC:
            raise Stopped()
        return rc, out

    def _overlay(self, name: str, extra: dict | None = None) -> Path:
        from ..config import _deep_merge

        data = {"observability": {"enabled": False},
                "logging": {"dir": str(self.work / "logs")}}
        if extra:
            data = _deep_merge(data, extra)
        path = self.work / f"{name}.toml"
        path.write_text(_toml_dump(data), encoding="utf-8")
        return path

    def _bench(self, python: str | Path, cwd: Path, name: str,
               setting: dict | None = None) -> BenchResult | None:
        out = self.work / f"{name}.json"
        env = {"NANDI_HOME": str(self.live_root),
               EXTRA_CONFIG_ENV: str(self._overlay(name, setting))}
        rc, _ = self._run([python, "-m", "nandi", "bench", "--json", out, "--quiet"], cwd,
                          self.bench_timeout, env)
        if rc != 0 or not out.exists():
            return None
        return BenchResult.load(out)

    def _tests(self, python: str | Path, cwd: Path) -> bool:
        rc, _ = self._run([python, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"], cwd,
                          self.test_timeout)
        return rc == 0

    def _stopped(self) -> bool:
        return shutting_down() or not self.keep_going()

    # -- a trial ------------------------------------------------------------------------

    def run(self, c: Candidate) -> Trial:
        start = self.clock()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.work = self.trial_dir / f"{c.id}-{stamp}"
        self.work.mkdir(parents=True, exist_ok=True)
        self._log = self.work / "trial.log"
        trial = Trial(candidate_id=int(c.id or 0), decision="error", reason="",
                      workdir=str(self.work))
        log.info("trial started", extra={"candidate": c.key, "workdir": str(self.work)})
        try:
            if c.kind == "package":
                self._package(c, trial)
            elif c.kind == "setting":
                self._setting(c, trial)
            elif c.kind == "code":
                self._code(c, trial)
            else:
                trial.decision, trial.reason = "reject", f"unknown kind {c.kind}"
        except Stopped:
            trial.stopped = True
            trial.decision = "wait"
            trial.reason = ("stopped part-way (you started talking to Nandi, or Nandi exited); "
                            "tried again later")
        except Exception as exc:  # noqa: BLE001 - a broken trial must still be recorded
            log.exception("trial failed", extra={"candidate": c.key})
            trial.decision, trial.reason = "error", f"the trial itself failed: {exc}"
        finally:
            shutil.rmtree(self.work / "venv", ignore_errors=True)   # big; nothing needs it after
        trial.seconds = round(self.clock() - start, 1)
        log.info("trial finished", extra={"candidate": c.key, "decision": trial.decision,
                                          "reason": trial.reason, "seconds": trial.seconds})
        return trial

    @staticmethod
    def _measured(baseline: BenchResult | None, trial: Trial) -> bool:
        """Without a baseline there is nothing to judge by: stop now (tried again later)."""
        if baseline is not None and ESSENTIAL_METRIC in baseline.metrics:
            trial.baseline = baseline.as_dict()
            return True
        why = (baseline.skipped.get("tools") if baseline else None) or "the benchmark didn't run"
        trial.decision, trial.reason = "error", f"couldn't measure Nandi before the change: {why}"
        return False

    def _judge(self, c: Candidate, trial: Trial, baseline: BenchResult | None,
               result: BenchResult | None) -> None:
        if not self._measured(baseline, trial):
            return
        if result is None:
            trial.decision, trial.reason = "reject", "the benchmark didn't run with the change"
            return
        trial.result = result.as_dict()
        verdict = compare(baseline, result)
        trial.verdict = verdict.as_dict()
        trial.decision, trial.reason = decide(c, verdict, trial.tests_ok, self.level)
        required = required_metrics(c, trial)
        gaps = [f"{name} ({stage})" for name in sorted(required)
                for stage, bench in (("before", baseline), ("after", result))
                if not math.isfinite(bench.metrics.get(name, math.nan)) or bench.samples.get(name, 1) <= 0]
        trial.verdict["required"] = sorted(required)
        trial.verdict["unmeasured"] = gaps
        if gaps and trial.decision != "reject":
            trial.decision = "propose"
            trial.reason = "Review required, insufficient measurements for " + ", ".join(gaps)

    def _interrupted(self, trial: Trial) -> bool:
        if self._stopped():
            trial.stopped = True
            trial.decision, trial.reason = "wait", "you started talking to Nandi; tried again later"
            return True
        return False

    # -- package -----------------------------------------------------------------------

    def _package(self, c: Candidate, trial: Trial) -> None:
        name, to = c.spec["package"], c.spec["to"]
        lockdir = self.work / "lock"
        lockdir.mkdir()
        for f in ("pyproject.toml", "uv.lock"):
            shutil.copy2(self.code_root / f, lockdir / f)
        rc, out = self._run([self.uv, "lock", "--upgrade-package", f"{name}=={to}"], lockdir)
        if rc != 0:
            trial.decision = "reject"
            trial.reason = f"uv couldn't fit {name} {to} with Nandi's other packages: {out.strip()[-300:]}"
            return
        old, new = lock_packages(self.code_root / "uv.lock"), lock_packages(lockdir / "uv.lock")
        changed = {
            n: p for n, p in new.items()
            if old.get(n, {}).get("versions") != p["versions"]
            or old.get(n, {}).get("version") != p["version"]
        }

        # Supply-chain guard: nothing published in the last min_release_age_days.
        now = self.clock()
        young = {n: p for n, p in changed.items()
                 if p["released"] is None or now - p["released"] < self.min_age}
        if young:
            known = [p["released"] for p in young.values() if p["released"]]
            trial.decision = "wait"
            trial.reason = ("too new to trust yet: " + ", ".join(
                f"{n} {p['version']}" for n, p in young.items())
                + f" (waits {self.min_age / 86400:.0f} days after release)")
            trial.retry_at = (max(known) + self.min_age) if len(known) == len(young) else now + 86400
            return

        rc, out = self._run([self.uv, "pip", "freeze", "--python", self.python], self.code_root)
        if rc != 0:
            raise RuntimeError(f"uv pip freeze failed: {out[-300:]}")
        before = parse_freeze(out)
        venv = self.work / "venv"
        pins = self.work / "before.txt"
        pins.write_text("\n".join(f"{n}=={v}" for n, v in sorted(before.items())) + "\n",
                        encoding="utf-8")
        for cmd in ([self.uv, "venv", venv, "--python", self.python, "--quiet"],
                    [self.uv, "pip", "sync", "--python", venv_python(venv), pins]):
            rc, out = self._run(cmd, self.code_root, 1200)
            if rc != 0:
                raise RuntimeError(f"couldn't build the trial venv: {out.strip()[-300:]}")
        vpy = venv_python(venv)

        baseline = self._bench(vpy, self.code_root, "before")
        if self._interrupted(trial) or not self._measured(baseline, trial):
            return
        # Install exact locked versions with --no-deps so live PyPI cannot pull unvetted (<7d)
        # transitive dependencies that bypassed the uv.lock release-age check.
        want = [f"{name}=={to}"] + [f"{n}=={p['version']}" for n, p in changed.items()
                                    if (n in before or n not in old) and n != canonical(name)]
        rc, out = self._run([self.uv, "pip", "install", "--python", vpy, "--no-deps", *want],
                            self.code_root, 1200)
        if rc != 0:
            trial.decision, trial.reason = "reject", f"couldn't install it: {out.strip()[-300:]}"
            return
        rc, out = self._run([self.uv, "pip", "freeze", "--python", vpy], self.code_root)
        after = parse_freeze(out)
        install = {n: v for n, v in after.items() if before.get(n) != v}
        uninstall = sorted(n for n in before if n not in after)
        trial.changes = {"packages": {"install": install, "uninstall": uninstall},
                         "files": {"uv.lock": str(lockdir / "uv.lock")},
                         "research_proposal": c.spec.get("research_proposal")}
        trial.pre = {"python": self.python,
                     "files": {"uv.lock": sha256(self.code_root / "uv.lock")},
                     "packages": {n: before.get(n) for n in [*install, *uninstall]}}
        trial.tests_ok = self._tests(vpy, self.code_root)
        if self._interrupted(trial):
            return
        if not trial.tests_ok:
            trial.decision, trial.reason = "reject", "the tests failed with it"
            return
        self._judge(c, trial, baseline, self._bench(vpy, self.code_root, "after"))

    # -- setting ------------------------------------------------------------------------

    def _setting(self, c: Candidate, trial: Trial) -> None:
        key, value = c.spec["key"], c.spec["value"]
        baseline = self._bench(self.python, self.code_root, "before")
        if self._interrupted(trial) or not self._measured(baseline, trial):
            return
        result = self._bench(self.python, self.code_root, "after", nested(key, value))
        local = self.live_root / "config" / "nandi.local.toml"
        trial.changes = {"setting": {"key": key, "value": value}}
        trial.pre = {"python": self.python, "files": {"config/nandi.local.toml": sha256(local)}}
        self._judge(c, trial, baseline, result)
        self._rewarm()

    def _rewarm(self) -> None:
        """A model trial pushed the everyday model out of the GPU: load it back."""
        try:
            from ..improve.bench import _backend
            from ..models.base import Message

            backend = _backend(self.config)
            if backend.available():
                list(backend.generate([Message("user", "hi")], num_predict=1))
        except Exception:  # noqa: BLE001 - only a speed-up for the next turn
            log.info("could not re-warm the everyday model", exc_info=True)

    # -- code -----------------------------------------------------------------------------

    def _copy_tree(self, dest: Path) -> None:
        """Nandi's files as they are now: tracked and untracked, minus what git ignores."""
        rc, out = self._run(["git", "ls-files", "-co", "--exclude-standard", "-z"], self.code_root)
        if rc != 0:
            raise RuntimeError(f"git ls-files failed: {out[-300:]}")
        for rel in filter(None, out.split("\0")):
            src = self.code_root / rel
            if src.is_file():
                (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest / rel)

    def _code(self, c: Candidate, trial: Trial) -> None:
        base, branch = c.spec.get("base"), c.spec.get("branch")
        if not base or not branch:
            trial.decision, trial.reason = "reject", "the coding agent made no change to try"
            return
        patch = self.work / "change.patch"
        rc, out = self._run(["git", "diff", "--binary", base, branch], self.code_root)
        if rc != 0 or not out.strip():
            trial.decision, trial.reason = "reject", f"no usable diff on {branch}"
            return
        patch.write_text(out, encoding="utf-8")
        touched, deleted = _patch_paths(out)
        for rel in touched:
            reason = protected_path_reason(rel, deleted=rel in deleted)
            if reason is not None:
                trial.decision = "reject"
                trial.reason = f"refused by policy: {reason}"
                return
        tree = self.work / "tree"
        self._copy_tree(tree)
        baseline = self._bench(self.python, tree, "before")
        if self._interrupted(trial) or not self._measured(baseline, trial):
            return
        rc, out = self._run(["git", "apply", "--whitespace=nowarn", patch], tree)
        if rc != 0:
            trial.decision = "reject"
            trial.reason = f"the change doesn't apply to Nandi's current code: {out.strip()[-300:]}"
            return
        trial.changes = {"patch": str(patch), "files_touched": touched}
        trial.pre = {"python": self.python,
                     "files": {rel: sha256(self.code_root / rel) for rel in touched}}
        trial.tests_ok = self._tests(self.python, tree)
        if not trial.tests_ok:
            trial.decision, trial.reason = "reject", "the tests failed with it"
            return
        result = self._bench(self.python, tree, "after")
        self._judge(c, trial, baseline, result)


def _unquote_git_path(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = bytes(s[1:-1], "utf-8").decode("unicode_escape")
    return s[2:] if s[:2] in ("a/", "b/") else s


def _patch_paths(diff: str) -> tuple[list[str], set[str]]:
    """Return ``(all_touched_paths, deleted_paths)`` from a unified git diff (handles renames & quotes)."""
    paths: list[str] = []
    deleted: set[str] = set()
    prev_old: str | None = None
    for line in diff.splitlines():
        if line.startswith("--- "):
            raw = line[4:].split("\t", 1)[0].strip()
            if raw == "/dev/null":
                prev_old = None
            else:
                p = _unquote_git_path(raw)
                prev_old = p
                if p not in paths:
                    paths.append(p)
        elif line.startswith("+++ "):
            raw = line[4:].split("\t", 1)[0].strip()
            if raw == "/dev/null":
                if prev_old is not None:
                    deleted.add(prev_old)
            else:
                p = _unquote_git_path(raw)
                if p not in paths:
                    paths.append(p)
            prev_old = None
        elif line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            p = _unquote_git_path(line.split(" ", 2)[2])
            if p not in paths:
                paths.append(p)
            if line.startswith("rename from "):
                deleted.add(p)
    return paths, deleted


def patch_files(diff: str) -> list[str]:
    """Paths a unified diff touches (old and new names, including pure renames)."""
    return _patch_paths(diff)[0]


def iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
