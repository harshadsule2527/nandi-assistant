"""Phase 6 self-improvement: the benchmark verdict, the decision rules, trials (with a fake
shell standing in for uv, git, pytest and the benchmark), switchover and undo, probation,
learning from corrections, the daily cycle, and the supervised restart."""

import json
import sqlite3
import sys
import time
import tomllib
from pathlib import Path

import pytest

from nandi.config import EXTRA_CONFIG_ENV, Config
from nandi.improve import adopt as adopt_mod
from nandi.improve import cases as cases_mod
from nandi.improve import restart as restart_mod
from nandi.improve.adopt import Switcher, mark_rollback, other_runtimes, stage
from nandi.improve.bench import BenchResult, Verdict, compare, run_memory
from nandi.improve.candidates import (from_explore, major_bump, package_candidate,
                                    setting_candidate)
from nandi.improve.cycle import Cycle, cycle_message
from nandi.improve.policy import ADOPT, PROPOSE, REJECT, decide
from nandi.improve.store import Candidate, ImproveStore, Trial
from nandi.improve.trial import TrialRunner, lock_packages, nested, parse_freeze, patch_files
from nandi.improve.watch import LiveStats, check_probation, regression

pytest.importorskip("packaging")
pytest.importorskip("tomlkit")

DAY = 86400.0


def _bench(**metrics) -> BenchResult:
    return BenchResult(metrics=metrics)


def _config(tmp_path, **improve) -> Config:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True, exist_ok=True)
    return Config({"improve": {"db_path": str(tmp_path / "improve.db"),
                               "trial_dir": str(tmp_path / "trials"), "level": 1, **improve},
                   "snapshots": {"enabled": False},
                   "memory": {"db_path": str(tmp_path / "nandi.db")}}, home)


# ---- the verdict ------------------------------------------------------------------------

def test_compare_ignores_noise_and_flags_real_changes():
    before = _bench(**{"tools.pass_pct": 95.0, "reply.first_ms": 1000.0, "stt.wer": 0.10})
    noise = _bench(**{"tools.pass_pct": 93.0, "reply.first_ms": 1100.0, "stt.wer": 0.11})
    assert compare(before, noise).ok and not compare(before, noise).improvements

    worse = _bench(**{"tools.pass_pct": 90.0, "reply.first_ms": 1400.0, "stt.wer": 0.05})
    v = compare(before, worse)
    assert {c.metric for c in v.regressions} == {"tools.pass_pct", "reply.first_ms"}
    assert [c.metric for c in v.improvements] == ["stt.wer"] and v.improved("quality")
    assert not v.ok


def test_compare_counts_a_metric_that_stopped_working_as_broken():
    v = compare(_bench(**{"tools.pass_pct": 95.0, "stt.wer": 0.1}), _bench(**{"tools.pass_pct": 95.0}))
    assert v.missing == ["stt.wer"] and not v.ok
    assert any("could not be measured" in line for line in v.lines())
    assert Verdict.from_dict(v.as_dict()).missing == ["stt.wer"]


# ---- the decision -----------------------------------------------------------------------

def _verdict(**changes) -> Verdict:
    base = {"tools.pass_pct": 90.0, "reply.first_ms": 1000.0}
    return compare(_bench(**base), _bench(**{**base, **changes}))


def test_decide_follows_the_autonomy_levels():
    pkg = package_candidate("widget", "1.0.0", "1.1.0")
    same = _verdict()
    assert decide(pkg, same, True, 1)[0] == ADOPT
    assert decide(pkg, same, True, 0)[0] == PROPOSE
    assert decide(pkg, same, False, 2) == (REJECT, "the tests failed with it")
    assert decide(pkg, _verdict(**{"tools.pass_pct": 80.0}), True, 2)[0] == REJECT
    assert decide(pkg, _verdict(**{"reply.first_ms": 2000.0}), True, 2)[0] == "retry"

    code = Candidate(key="code:diagnosis:1", kind="code", origin="diagnosis", title="fix")
    assert decide(code, same, True, 1)[0] == PROPOSE
    assert decide(code, same, True, 2)[0] == ADOPT


def test_decide_keeps_big_or_untrusted_changes_for_the_owner():
    major = package_candidate("widget", "1.4.0", "2.0.0")
    assert major.owner_reason and decide(major, _verdict(), True, 2)[0] == PROPOSE
    ranged = package_candidate("widget", "1.0.0", "1.1.0", "widget<1.1", allowed=False)
    assert "rules out" in ranged.owner_reason
    web = Candidate(key="code:x", kind="code", origin="research", title="x", from_web=True)
    assert decide(web, _verdict(), True, 2) == (PROPOSE, "it was written from text fetched online")
    assert major_bump("0.3.1", "0.4.0") and not major_bump("1.2.0", "1.9.3")


def test_decide_on_settings_needs_a_measured_gain(tmp_path):
    cfg = _config(tmp_path)
    s = setting_candidate(cfg, "models.ollama.model", "qwen3:8b", "discovery")
    assert decide(s, _verdict(), None, 1) == (REJECT, "no measurable gain")
    assert decide(s, _verdict(**{"tools.pass_pct": 96.0}), None, 1)[0] == ADOPT
    faster = decide(s, _verdict(**{"reply.first_ms": 600.0}), None, 1)
    assert faster[0] == PROPOSE and "only faster" in faster[1]
    other = setting_candidate(cfg, "voice.vad_stop_secs", 0.4, "explore")
    assert other.owner_reason and decide(other, _verdict(**{"tools.pass_pct": 96.0}), None, 2)[0] == PROPOSE


def test_explore_lists_skip_the_current_value(tmp_path):
    cfg = Config({"improve": {"explore": {"memory.ltm.top_k": [4, 6]}},
                  "memory": {"ltm": {"top_k": 4}}}, tmp_path)
    found = from_explore(cfg)
    assert [c.spec["value"] for c in found] == [6] and found[0].spec["from"] == 4
    assert found[0].owner_reason is None


# ---- parsing helpers ----------------------------------------------------------------------

def _lock(packages: dict[str, tuple[str, str]]) -> str:
    out = "version = 1\n"
    for name, (version, uploaded) in packages.items():
        out += (f'\n[[package]]\nname = "{name}"\nversion = "{version}"\n'
                f'sdist = {{ url = "https://x/{name}.tar.gz", upload-time = "{uploaded}" }}\n')
    return out


def test_lock_freeze_and_patch_parsing(tmp_path):
    (tmp_path / "uv.lock").write_text(_lock({"Widget_Lib": ("1.0", "2025-01-02T03:04:05.000Z")}))
    pk = lock_packages(tmp_path / "uv.lock")
    assert pk["widget-lib"]["version"] == "1.0" and pk["widget-lib"]["released"] > 1.7e9
    assert parse_freeze("-e file:///G:/Nandi\nWidget_Lib==1.0\nfoo @ https://x\n") == {"widget-lib": "1.0"}
    diff = "--- a/nandi/x.py\n+++ b/nandi/x.py\n@@\n--- /dev/null\n+++ b/tests/new.py\n"
    assert patch_files(diff) == ["nandi/x.py", "tests/new.py"]
    assert nested("a.b.c", 1) == {"a": {"b": {"c": 1}}}


def test_config_extra_overlay(tmp_path, monkeypatch):
    from nandi.config import load_config

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "nandi.toml").write_text('[models.ollama]\nmodel = "a"\n')
    extra = tmp_path / "extra.toml"
    extra.write_text('[models.ollama]\nmodel = "b"\n')
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.setenv(EXTRA_CONFIG_ENV, str(extra))
    assert load_config().get("models", "ollama", "model") == "b"


def test_memory_bench_runs_on_the_hashing_embedder(tmp_path):
    result = BenchResult()
    run_memory(Config({"memory": {"ltm": {"embedder": "hashing"}}}, tmp_path), result)
    assert 0 <= result.metrics["memory.recall_pct"] <= 100
    assert result.samples["memory.recall_pct"] == 10


# ---- trials, with a fake shell ----------------------------------------------------------

class FakeShell:
    """Stands in for uv, git, pytest and `nandi bench`. ``bench`` maps (overlay, upgraded,
    cwd) to metrics."""

    def __init__(self, bench, new_lock: str = "", tests_ok: bool = True, apply_ok: bool = True,
                 live_freeze: str = "widget==1.0.0\nhelper==2.0\n"):
        self.bench, self.new_lock, self.tests_ok, self.apply_ok = bench, new_lock, tests_ok, apply_ok
        self.live_freeze = live_freeze
        self.upgraded = False
        self.calls: list[list[str]] = []

    def __call__(self, cmd, cwd, env, timeout):
        self.calls.append(cmd)
        if cmd[:2] == ["uv", "lock"]:
            (Path(cwd) / "uv.lock").write_text(self.new_lock)
            return 0, "Updated widget"
        if cmd[:3] == ["uv", "pip", "freeze"]:
            venv = "venv" in cmd[-1]
            if venv and self.upgraded:
                return 0, "widget==1.1.0\nhelper==2.1\n"
            return 0, self.live_freeze
        if cmd[:2] == ["uv", "venv"]:
            Path(cmd[2]).mkdir(parents=True, exist_ok=True)
            return 0, ""
        if cmd[:3] == ["uv", "pip", "sync"]:
            return 0, ""
        if cmd[:3] == ["uv", "pip", "install"]:
            self.upgraded = True
            return 0, ""
        if "bench" in cmd:
            out = Path(cmd[cmd.index("--json") + 1])
            overlay = tomllib.loads(Path(env[EXTRA_CONFIG_ENV]).read_text())
            assert overlay["observability"]["enabled"] is False   # trials never touch live telemetry
            assert env["NANDI_HOME"]
            _bench(**self.bench(overlay, self.upgraded, Path(cwd))).save(out)
            return 0, ""
        if "pytest" in cmd:
            return (0, "ok") if self.tests_ok else (1, "1 failed")
        if cmd[:2] == ["git", "diff"]:
            return 0, "--- a/nandi/x.py\n+++ b/nandi/x.py\n@@ -1 +1 @@\n-a\n+b\n"
        if cmd[:2] == ["git", "ls-files"]:
            return 0, "nandi/x.py\0"
        if cmd[:2] == ["git", "apply"]:
            return (0, "") if self.apply_ok else (1, "patch does not apply")
        raise AssertionError(f"unexpected command {cmd}")


def _code_root(tmp_path, released="2025-01-01T00:00:00Z") -> Path:
    root = tmp_path / "code"
    (root / "nandi").mkdir(parents=True)
    (root / "nandi" / "x.py").write_text("a\n")
    (root / "pyproject.toml").write_text('[project]\nname = "nandi-assistant"\n')
    (root / "uv.lock").write_text(_lock({"widget": ("1.0.0", released), "helper": ("2.0", released)}))
    return root


def _runner(tmp_path, cfg, shell, code_root, now=None, **kw) -> TrialRunner:
    return TrialRunner(cfg, runner=shell, python="live-python", uv="uv", code_root=code_root,
                       trial_dir=tmp_path / "trials", clock=lambda: now or time.time(), **kw)


def _pkg(cid=1) -> Candidate:
    c = package_candidate("widget", "1.0.0", "1.1.0")
    c.id = cid
    return c


def test_package_trial_upgrades_in_its_own_venv_and_adopts(tmp_path):
    cfg = _config(tmp_path)
    code = _code_root(tmp_path)
    old = "2025-06-01T00:00:00Z"
    shell = FakeShell(lambda o, up, cwd: {"tools.pass_pct": 95.0, "reply.first_ms": 900.0},
                      new_lock=_lock({"widget": ("1.1.0", old), "helper": ("2.1", old)}))
    trial = _runner(tmp_path, cfg, shell, code).run(_pkg())
    assert trial.decision == ADOPT and trial.tests_ok is True
    assert trial.changes["packages"] == {"install": {"widget": "1.1.0", "helper": "2.1"},
                                         "uninstall": []}
    assert trial.pre["packages"] == {"widget": "1.0.0", "helper": "2.0"}
    installs = [c for c in shell.calls if c[:3] == ["uv", "pip", "install"]]
    assert "widget==1.1.0" in installs[0] and "helper==2.1" in installs[0]
    assert all("live-python" not in c for c in installs)         # never Nandi's own venv
    assert not (Path(trial.workdir) / "venv").exists()            # cleaned up
    assert (Path(trial.workdir) / "trial.log").read_text().count("$ ") >= 8


def test_package_trial_waits_for_young_releases(tmp_path):
    cfg = _config(tmp_path, min_release_age_days=7)
    code = _code_root(tmp_path)
    now = time.time()
    young = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 2 * DAY))
    shell = FakeShell(lambda *a: {"tools.pass_pct": 95.0},
                      new_lock=_lock({"widget": ("1.1.0", young), "helper": ("2.0", "2025-01-01T00:00:00Z")}))
    trial = _runner(tmp_path, cfg, shell, code, now=now).run(_pkg())
    assert trial.decision == "wait" and "too new" in trial.reason
    assert trial.retry_at == pytest.approx(now + 5 * DAY, abs=5)
    assert not any(c[:3] == ["uv", "pip", "install"] for c in shell.calls)


def test_package_trial_rejects_on_failing_tests_or_regressions(tmp_path):
    cfg = _config(tmp_path)
    old = "2025-06-01T00:00:00Z"
    lock = _lock({"widget": ("1.1.0", old), "helper": ("2.0", old)})
    failing = FakeShell(lambda *a: {"tools.pass_pct": 95.0}, new_lock=lock, tests_ok=False)
    trial = _runner(tmp_path, cfg, failing, _code_root(tmp_path)).run(_pkg())
    assert (trial.decision, trial.reason) == (REJECT, "the tests failed with it")

    slower = lambda: FakeShell(lambda o, up, cwd: {"tools.pass_pct": 95.0,  # noqa: E731
                                                   "reply.first_ms": 2000.0 if up else 900.0},
                               new_lock=lock)
    trial = _runner(tmp_path / "b", cfg, slower(), _code_root(tmp_path / "b")).run(_pkg())
    assert trial.decision == "retry" and "time to first words" in trial.reason   # timing is noisy
    again = _pkg()
    again.attempts = 1
    trial = _runner(tmp_path / "c", cfg, slower(), _code_root(tmp_path / "c")).run(again)
    assert trial.decision == REJECT and "time to first words" in trial.reason


def test_trial_without_a_baseline_is_retried_not_judged(tmp_path):
    cfg = _config(tmp_path)
    shell = FakeShell(lambda *a: {}, new_lock=_lock({"widget": ("1.1.0", "2025-06-01T00:00:00Z")}))
    trial = _runner(tmp_path, cfg, shell, _code_root(tmp_path)).run(_pkg())
    assert trial.decision == "error" and "couldn't measure" in trial.reason


def test_setting_trial_uses_an_overlay_and_never_touches_config(tmp_path):
    cfg = _config(tmp_path)
    code = _code_root(tmp_path)
    local = Path(cfg.root) / "config" / "nandi.local.toml"
    local.write_text("# mine\n")

    def bench(overlay, up, cwd):
        model = overlay.get("models", {}).get("ollama", {}).get("model")
        return {"tools.pass_pct": 97.0 if model == "better:7b" else 92.0}

    shell = FakeShell(bench)
    runner = _runner(tmp_path, cfg, shell, code)
    runner._rewarm = lambda: None
    c = setting_candidate(cfg, "models.ollama.model", "better:7b", "discovery")
    c.id = 3
    trial = runner.run(c)
    assert trial.decision == ADOPT and trial.tests_ok is None
    assert trial.changes == {"setting": {"key": "models.ollama.model", "value": "better:7b"}}
    assert local.read_text() == "# mine\n"


def test_code_trial_rejects_a_patch_that_no_longer_applies(tmp_path):
    cfg = _config(tmp_path, level=2)
    shell = FakeShell(lambda *a: {"tools.pass_pct": 95.0}, apply_ok=False)
    c = Candidate(key="code:diagnosis:1", kind="code", origin="diagnosis", title="fix",
                  spec={"base": "abc", "branch": "nandi/fix"}, id=4)
    trial = _runner(tmp_path, cfg, shell, _code_root(tmp_path), level=2).run(c)
    assert trial.decision == REJECT and "doesn't apply" in trial.reason


@pytest.mark.parametrize("key,missing", [
    ("voice.stt.model", "stt.wer"), ("memory.ltm.top_k", "memory.recall_pct"),
    ("voice.voice_wake_threshold", "wake.margin"),
])
def test_unmeasured_setting_never_auto_adopts(tmp_path, key, missing):
    cfg = _config(tmp_path, level=2, tunable=[key])
    c = setting_candidate(cfg, key, 5, "explore")
    trial = Trial(1, "", "")
    runner = _runner(tmp_path, cfg, FakeShell(lambda *a: {}), _code_root(tmp_path))
    runner._judge(c, trial, _bench(**{"tools.pass_pct": 80}), _bench(**{"tools.pass_pct": 95}))
    assert trial.decision == PROPOSE and missing in trial.reason
    assert missing + " (before)" in trial.verdict["unmeasured"]
    assert missing + " (after)" in trial.verdict["unmeasured"]


def test_trial_stops_when_the_owner_starts_talking(tmp_path):
    cfg = _config(tmp_path)
    c = setting_candidate(cfg, "memory.ltm.top_k", 6, "explore")
    c.id = 5
    shell = FakeShell(lambda *a: {"tools.pass_pct": 95.0})
    trial = _runner(tmp_path, cfg, shell, _code_root(tmp_path), keep_going=lambda: False).run(c)
    assert trial.decision == "wait" and "talking" in trial.reason and trial.stopped
    assert sum("bench" in cmd for cmd in shell.calls) == 1


# ---- switchover and undo ----------------------------------------------------------------

def _staged(cfg, store, trial: Trial, c: Candidate):
    c.id = store.add_candidate(c)
    trial.candidate_id = c.id
    trial.id = store.add_trial(trial)
    return stage(cfg, store, c, trial, "test")


def test_setting_adoption_keeps_comments_and_undoes_exactly(tmp_path):
    cfg = _config(tmp_path)
    store = ImproveStore(tmp_path / "improve.db")
    local = Path(cfg.root) / "config" / "nandi.local.toml"
    local.write_text("# my overrides\n[voice]\nengine = \"pipecat\"\n")
    c = setting_candidate(cfg, "models.ollama.model", "better:7b", "discovery")
    t = Trial(0, ADOPT, "better", changes={"setting": {"key": "models.ollama.model", "value": "better:7b"}},
              pre={"python": "live", "files": {"config/nandi.local.toml": adopt_mod.sha256(local)}})
    a = _staged(cfg, store, t, c)
    result = Switcher(cfg, store, runner=FakeShell(lambda *x: {})).switch(wait_secs=0)
    assert result.applied == [c.title] and store.candidate(c.id).status == "adopted"
    text = local.read_text()
    assert "# my overrides" in text and tomllib.loads(text)["models"]["ollama"]["model"] == "better:7b"
    assert store.adoption(a.id).probation_until > time.time()

    mark_rollback(store, store.adoption(a.id), "made things worse")
    result = Switcher(cfg, store, runner=FakeShell(lambda *x: {})).switch(wait_secs=0)
    assert result.rolled_back and local.read_text() == "# my overrides\n[voice]\nengine = \"pipecat\"\n"
    assert store.candidate(c.id).status == "rolled_back"
    store.close()


def test_package_adoption_installs_pins_and_undoes_on_failure(tmp_path):
    cfg = _config(tmp_path)
    code = _code_root(tmp_path)
    store = ImproveStore(tmp_path / "improve.db")
    new_lock = tmp_path / "new.lock"
    new_lock.write_text("new lock")
    c = _pkg(cid=None)
    t = Trial(0, ADOPT, "ok", changes={"packages": {"install": {"widget": "1.1.0"}, "uninstall": []},
                                       "files": {"uv.lock": str(new_lock)}},
              pre={"python": "live", "files": {"uv.lock": adopt_mod.sha256(code / "uv.lock")},
                   "packages": {"widget": "1.0.0"}})
    _staged(cfg, store, t, c)
    old_lock = (code / "uv.lock").read_text()

    class Breaks(FakeShell):
        def __call__(self, cmd, cwd, env, timeout):
            if cmd[:3] == ["uv", "pip", "install"] and "widget==1.1.0" in cmd:
                self.calls.append(cmd)
                return 1, "disk full"
            return super().__call__(cmd, cwd, env, timeout)

    shell = Breaks(lambda *x: {}, live_freeze="widget==1.0.0\n")
    result = Switcher(cfg, store, runner=shell, code_root=code).switch(wait_secs=0)
    assert result.failed and "disk full" in result.failed[0]
    assert (code / "uv.lock").read_text() == old_lock                  # file put back
    assert ["uv", "pip", "install", "--python", "live", "--no-deps", "widget==1.0.0"] in shell.calls
    assert store.candidate(c.id).status == "rejected"
    store.close()


def test_switchover_skips_a_change_when_nandi_changed_since_its_trial(tmp_path):
    cfg = _config(tmp_path)
    code = _code_root(tmp_path)
    store = ImproveStore(tmp_path / "improve.db")
    c = _pkg(cid=None)
    t = Trial(0, ADOPT, "ok", changes={"packages": {"install": {"widget": "1.1.0"}, "uninstall": []}},
              pre={"python": "live", "files": {}, "packages": {"widget": "1.0.0"}})
    _staged(cfg, store, t, c)
    shell = FakeShell(lambda *x: {}, live_freeze="widget==1.0.5\n")   # you upgraded it yourself
    result = Switcher(cfg, store, runner=shell, code_root=code).switch(wait_secs=0)
    assert result.stale and store.candidate(c.id).status == "stale"
    assert not any(cmd[:3] == ["uv", "pip", "install"] for cmd in shell.calls)
    store.close()


def test_switchover_waits_while_another_nandi_runs(tmp_path):
    filelock = pytest.importorskip("filelock")
    cfg = _config(tmp_path)
    store = ImproveStore(tmp_path / "improve.db")
    run_dir = Path(cfg.root) / "data" / "run"
    run_dir.mkdir(parents=True)
    held = filelock.FileLock(str(run_dir / "nandi-424242.lock"))
    held.acquire()
    try:
        assert other_runtimes(cfg) == [424242]
        c = setting_candidate(cfg, "memory.ltm.top_k", 6, "explore")
        _staged(cfg, store, Trial(0, ADOPT, "x", changes={"setting": {"key": "memory.ltm.top_k",
                                                                      "value": 6}},
                                  pre={"files": {}}), c)
        result = Switcher(cfg, store).switch(wait_secs=0)
        assert "waiting for Nandi to stop" in result.waiting and not result.applied
    finally:
        held.release()
    assert other_runtimes(cfg) == [] and not (run_dir / "nandi-424242.lock").exists()
    store.close()


# ---- probation ----------------------------------------------------------------------------

def test_regression_rules():
    before = LiveStats(turns=40, errors=1, first_p50=900.0)
    assert regression(before, LiveStats(20, 1, 950.0)) is None
    assert "errors went" in regression(before, LiveStats(20, 5, 900.0))
    assert "slower" in regression(before, LiveStats(20, 0, 1400.0))


def test_probation_undoes_a_change_that_made_real_use_worse(tmp_path):
    from nandi.observability.store import SpanRecord, TelemetryStore

    cfg = _config(tmp_path, probation_min_turns=3, probation_hours=24)
    store = ImproveStore(tmp_path / "improve.db")
    telemetry = TelemetryStore(tmp_path / "t.db")
    now = time.time()
    applied = now - 3600

    def turns(start, n, ok, first):
        telemetry.add_spans([SpanRecord(f"t{start}{i}", "s", None, "nandi.turn", "nandi", start + i, 500, ok,
                                        None if ok else "boom", {"nandi.first_chunk_ms": first})
                             for i in range(n)])

    turns(applied - DAY, 10, True, 900)
    turns(applied + 60, 5, False, 900)
    c = setting_candidate(cfg, "memory.ltm.top_k", 6, "explore")
    c.id = store.add_candidate(c)
    t = Trial(c.id, ADOPT, "x")
    t.id = store.add_trial(t)
    aid = store.add_adoption(adopt_mod.Adoption(c.id, t.id, "applied", applied_ts=applied,
                                                probation_until=applied + DAY))
    told = []
    out = check_probation(cfg, store, telemetry, now=now,
                          notify=lambda title, text, spoken=None: told.append(text))
    assert out and "errors went" in out[0]
    assert store.adoption(aid).status == "rollback_pending" and told
    telemetry.close()
    store.close()


def test_probation_keeps_a_change_after_enough_good_use(tmp_path):
    from nandi.observability.store import SpanRecord, TelemetryStore

    cfg = _config(tmp_path, probation_min_turns=3, probation_hours=1)
    store = ImproveStore(tmp_path / "improve.db")
    telemetry = TelemetryStore(tmp_path / "t.db")
    now = time.time()
    applied = now - 2 * 3600
    telemetry.add_spans([SpanRecord(f"x{i}", "s", None, "nandi.turn", "nandi", applied + 60 + i, 400, True,
                                    None, {"nandi.first_chunk_ms": 800}) for i in range(5)])
    c = setting_candidate(cfg, "memory.ltm.top_k", 6, "explore")
    c.id = store.add_candidate(c)
    t = Trial(c.id, ADOPT, "x")
    t.id = store.add_trial(t)
    aid = store.add_adoption(adopt_mod.Adoption(c.id, t.id, "applied", applied_ts=applied,
                                                probation_until=applied + 3600))
    assert check_probation(cfg, store, telemetry, now=now) == [f"kept {c.title}"]
    assert store.adoption(aid).status == "kept" and store.candidate(c.id).status == "kept"
    telemetry.close()
    store.close()


# ---- learning from your corrections -------------------------------------------------------

def test_corrections_become_cases_to_review_and_then_eval_cases(tmp_path):
    cfg = Config({"memory": {"db_path": str(tmp_path / "nandi.db")},
                  "bench": {"own_cases": str(tmp_path / "own.jsonl")}}, tmp_path)
    conn = sqlite3.connect(tmp_path / "nandi.db")
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session TEXT, role TEXT, "
                 "content TEXT, ts REAL)")
    rows = [("default", "user", "open my budget", 1.0), ("default", "assistant", "Opening Notepad.", 2.0),
            ("default", "user", "no, I meant the budget spreadsheet", 3.0),
            ("default", "user", "thanks", 4.0), ("default", "assistant", "You're welcome.", 5.0),
            ("bench-1", "user", "hi", 6.0), ("bench-1", "assistant", "hey", 7.0),
            ("bench-1", "user", "no that's wrong", 8.0)]
    conn.executemany("INSERT INTO messages (session, role, content, ts) VALUES (?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()
    store = ImproveStore(tmp_path / "improve.db")
    assert cases_mod.mine(cfg, store) == 1
    assert cases_mod.mine(cfg, store) == 0                   # seen already
    case = store.cases()[0]
    assert (case.say, case.did) == ("open my budget", "Opening Notepad.")
    cases_mod.add_case(cfg, store, case, "open_file", {"name": "budget"})
    line = json.loads((tmp_path / "own.jsonl").read_text().splitlines()[0])
    assert line == {"id": f"own-{case.id}", "category": "own", "say": "open my budget",
                    "tool": "open_file", "args": {"name": "budget"}}
    assert store.cases() == []
    store.close()


# ---- the cycle ----------------------------------------------------------------------------

class _Trials:
    def __init__(self, decisions):
        self.decisions = list(decisions)

    def __call__(self):
        outer = self

        class _Run:
            def run(self, c):
                decision = outer.decisions.pop(0)
                t = Trial(c.id, decision, f"because {decision}")
                if decision == ADOPT and c.kind == "setting":
                    t.changes = {"setting": {"key": c.spec["key"], "value": c.spec["value"]}}
                return t
        return _Run()


def test_cycle_records_decisions_and_backs_off_on_errors(tmp_path, monkeypatch):
    from nandi.improve import candidates

    cfg = _config(tmp_path, max_trials_per_run=3, discover_local_models=False)
    monkeypatch.setattr(candidates, "from_research", lambda config: [])
    monkeypatch.setattr(cases_mod, "mine", lambda config, store: 0)
    monkeypatch.setattr(candidates, "from_explore", lambda config: [
        setting_candidate(config, "memory.ltm.top_k", v, "explore") for v in (3, 5, 6)])
    store = ImproveStore(tmp_path / "improve.db")
    report = Cycle(cfg, store, trial_factory=_Trials([ADOPT, PROPOSE, "error"])).run()
    statuses = [store.candidate(c.id).status for c, _ in report.tried]
    assert statuses == ["staged", "proposed", "error"] and report.new_candidates == 3
    errored = store.candidate(report.tried[2][0].id)
    assert errored.next_try > time.time() + 3600
    assert store.adoptions(("staged",))
    text, spoken = cycle_message(report, supervised=False)
    assert "Adopting" in text and "next time Nandi starts" in text and "Ready for your OK" in text

    again = Cycle(cfg, store, trial_factory=_Trials([])).run()   # nothing due: error backs off
    assert again.tried == [] and again.new_candidates == 0
    store.close()


# ---- supervised restart --------------------------------------------------------------------

def test_supervisor_switches_over_and_restarts_on_request():
    from nandi.health.supervisor import supervise

    codes, envs, starts = [restart_mod.RESTART_EXIT, 0], [], []

    class _Proc:
        def __init__(self, code):
            self.code, self.stderr = code, None

        def wait(self, timeout=None):
            return self.code

    def popen(cmd, **kw):
        envs.append(kw["env"])
        return _Proc(codes.pop(0))

    assert supervise(["serve"], popen=popen, sleep=lambda s: None,
                     before_start=lambda: starts.append(1)) == 0
    assert len(starts) == 2 and envs[0][restart_mod.SUPERVISED_ENV] == "1"


def test_entry_point_exits_with_restart_code_when_asked(monkeypatch):
    from nandi import __main__ as entry

    def fake_main(argv):
        restart_mod._requested.set()
        raise KeyboardInterrupt

    monkeypatch.setattr(entry, "_main", fake_main)
    try:
        assert entry.main([]) == restart_mod.RESTART_EXIT
    finally:
        restart_mod._requested.clear()


def test_unsupervised_nandi_never_restarts_itself(monkeypatch):
    monkeypatch.delenv(restart_mod.SUPERVISED_ENV, raising=False)
    assert restart_mod.request_restart("adopting") is False and not restart_mod.restart_requested()


if sys.platform != "win32":  # pragma: no cover - the venv path differs off Windows
    def test_venv_python_path(tmp_path):
        from nandi.improve.trial import venv_python
        assert venv_python(tmp_path).name == "python"


def test_idle_supervised_nandi_restarts_only_when_the_switch_can_happen(tmp_path, monkeypatch):
    from nandi.improve import watch

    cfg = _config(tmp_path)
    store = ImproveStore(tmp_path / "improve.db")
    asked = []
    monkeypatch.setattr(restart_mod, "request_restart", lambda reason: asked.append(reason) or True)
    monkeypatch.setenv(restart_mod.SUPERVISED_ENV, "1")
    assert watch.maybe_restart(cfg, store, None) is False            # nothing waiting
    c = setting_candidate(cfg, "memory.ltm.top_k", 6, "explore")
    _staged(cfg, store, Trial(0, ADOPT, "x", changes={"setting": {"key": "memory.ltm.top_k",
                                                                  "value": 6}}), c)
    monkeypatch.setattr(watch, "other_runtimes", lambda config: [999])
    assert watch.maybe_restart(cfg, store, None) is False            # a chat would block it
    monkeypatch.setattr(watch, "other_runtimes", lambda config: [])
    assert watch.maybe_restart(cfg, store, None) is True and asked == ["adopting an improvement"]
    store.close()


# ---- stopping part-way, interrupted trials, quiet-moment runs ------------------------------

def test_a_step_stopped_part_way_is_tried_again_not_judged(tmp_path):
    from nandi.improve.proc import STOPPED_RC

    cfg = _config(tmp_path)
    inner = FakeShell(lambda *a: {"tools.pass_pct": 95.0},
                      new_lock=_lock({"widget": ("1.1.0", "2025-06-01T00:00:00Z")}))

    def shell(cmd, cwd, env, timeout):     # you start talking while the tests run
        return (STOPPED_RC, "[stopped]") if "pytest" in cmd else inner(cmd, cwd, env, timeout)

    trial = _runner(tmp_path, cfg, shell, _code_root(tmp_path)).run(_pkg())
    assert trial.decision == "wait" and "tried again later" in trial.reason and trial.stopped
    assert not (Path(trial.workdir) / "venv").exists()


def test_store_upgrades_old_runs_and_recovers_interrupted_trials(tmp_path):
    path = tmp_path / "improve.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
                "trials INTEGER NOT NULL, note TEXT NOT NULL)")
    old.execute("INSERT INTO runs (ts, trials, note) VALUES (1.0, 1, '')")
    old.commit()
    old.close()
    store = ImproveStore(path)
    assert store.last_run()["kind"] == "daily"
    store.add_run(0, "", kind="mistakes")
    assert store.last_run()["ts"] == 1.0 and store.last_run("mistakes") is not None
    assert store.last_run(None)["kind"] == "mistakes"

    cid = store.add_candidate(_pkg())
    store.update_candidate(cid, status="trialing", next_try=time.time() + DAY)
    assert store.recover_interrupted() == 1
    c = store.candidate(cid)
    assert c.status == "waiting" and c in store.due(time.time())
    store.close()


def test_quiet_moment_run_works_only_on_mistakes(tmp_path, monkeypatch):
    from nandi.improve import candidates
    from nandi.improve.cycle import MISTAKES

    cfg = _config(tmp_path, level=2, max_trials_per_run=3)
    store = ImproveStore(tmp_path / "improve.db")
    swap = setting_candidate(cfg, "models.ollama.model", "small:3b", "discovery")
    store.add_candidate(swap)
    fix = Candidate(key="code:diagnosis:7", kind="code", origin="diagnosis", title="fix: crash",
                    spec={"task": "t", "diagnosis": 7, "base": "abc", "branch": "nandi/fix"})
    monkeypatch.setattr(candidates, "from_diagnoses", lambda telemetry: [fix])
    monkeypatch.setattr(candidates, "gather", lambda *a, **k: pytest.fail("daily sources in a quiet-moment run"))
    monkeypatch.setattr(cases_mod, "mine", lambda config, store: 0)

    report = Cycle(cfg, store, trial_factory=_Trials([REJECT])).run(MISTAKES)
    assert [c.key for c, _ in report.tried] == ["code:diagnosis:7"]
    assert store.candidate_by_key(swap.key).status == "new"   # model swaps wait for the daily run
    assert store.last_run("mistakes")["trials"] == 1 and store.last_run("daily") is None

    nothing = Cycle(cfg, store, trial_factory=_Trials([])).run(MISTAKES)
    assert nothing.tried == []
    assert len([r for r in store._conn.execute("SELECT * FROM runs")]) == 1   # no empty records

    monkeypatch.setattr(cases_mod, "mine", lambda config, store: 2)   # corrections: worth a record
    assert Cycle(cfg, store, trial_factory=_Trials([])).run(MISTAKES).new_cases == 2
    assert len([r for r in store._conn.execute("SELECT * FROM runs")]) == 2
    store.close()


def test_quiet_moment_runs_keep_their_gap_and_never_count_as_the_daily_run(tmp_path, monkeypatch):
    from nandi.improve import cycle
    from nandi.improve.cycle import DAILY, MISTAKES, CycleReport, run_scheduled

    class Idle:
        def operation_stats(self, *a, **k):
            return []

    ran = []
    monkeypatch.setattr(cycle.Cycle, "run", lambda self, mode=DAILY: ran.append(mode) or CycleReport())
    cfg = _config(tmp_path, mistake_gap_mins=60, daily_at="00:00")
    store = ImproveStore(tmp_path / "improve.db")
    store.add_run(1, "", kind=MISTAKES)
    store.close()
    assert run_scheduled(cfg, telemetry=Idle(), mode=MISTAKES) is None and ran == []
    assert run_scheduled(cfg, telemetry=Idle(), mode=DAILY) is not None and ran == [DAILY]
    later = time.time() + 2 * 3600
    assert run_scheduled(cfg, telemetry=Idle(), mode=MISTAKES, now=later) is not None
    assert ran == [DAILY, MISTAKES]


def test_a_run_you_stopped_by_talking_does_not_use_up_the_day(tmp_path, monkeypatch):
    """Talking to Nandi during the daily trial used to count as that day's run, so on days you
    used Nandi nothing finished. Now the next quiet moment runs again, with the next candidate."""
    from nandi.improve import candidates, cycle
    from nandi.improve.cycle import DAILY, STOPPED, run_scheduled

    cfg = _config(tmp_path, max_trials_per_run=3, discover_local_models=False, daily_at="00:00")
    monkeypatch.setattr(candidates, "from_research", lambda config: [])
    monkeypatch.setattr(cases_mod, "mine", lambda config, store: 0)
    monkeypatch.setattr(candidates, "from_explore", lambda config: [
        setting_candidate(config, "memory.ltm.top_k", v, "explore") for v in (3, 5)])

    class _Stopping:
        def run(self, c):
            t = Trial(c.id, "wait", "stopped part-way (you started talking to Nandi)")
            t.stopped = True
            return t

    store = ImproveStore(tmp_path / "improve.db")
    stopped = Cycle(cfg, store, trial_factory=lambda: _Stopping()).run()
    assert stopped.stopped and len(stopped.tried) == 1       # no second trial while you talk
    assert store.last_run(DAILY) is None
    assert store.last_run(None)["kind"] == DAILY + STOPPED
    first = stopped.tried[0][0]
    assert store.candidate(first.id).status == "waiting"
    store.close()

    class Idle:
        def operation_stats(self, *a, **k):
            return []

    # The next quiet moment the same day runs again: the stopped one waits, the next is tried.
    monkeypatch.setattr(cycle.Cycle, "_trial_runner", lambda self: _Trials([PROPOSE])())
    report = run_scheduled(cfg, telemetry=Idle(), mode=DAILY)
    assert report is not None and not report.stopped
    assert [c.id for c, _ in report.tried] != [first.id] and len(report.tried) == 1
    assert run_scheduled(cfg, telemetry=Idle(), mode=DAILY) is None   # now the day is done
