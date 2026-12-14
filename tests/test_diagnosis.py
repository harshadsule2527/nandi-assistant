"""Failure diagnosis: evidence gathering, the known-problem playbook, the local-model path,
storage, the automatic trigger, the supervisor hook, and the approval-gated code fix."""

import io
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from nandi.config import Config
from nandi.health import cli as health_cli
from nandi.health.checks import FAIL, OK, CheckResult, HealthCheck
from nandi.health.diagnosis import RESPONSE_SCHEMA, SYSTEM_PROMPT, Diagnoser, Diagnosis
from nandi.health.evidence import Evidence, code_context, collect, read_log_events
from nandi.health.monitor import HealthMonitor, HealthReport
from nandi.health.runtime import SelfHealing
from nandi.health.supervisor import supervise
from nandi.health.watchdog import Watchdog
from nandi.observability import TelemetryStore
from nandi.observability.store import SpanRecord

CODE_ROOT = Path(__file__).resolve().parents[1]


def _log(path: Path, *records):
    with path.open("a", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def _rec(level, msg, ago=10.0, logger="nandi.x", **extra):
    ts = datetime.fromtimestamp(time.time() - ago, tz=timezone.utc).isoformat()
    return {"ts": ts, "level": level, "logger": logger, "msg": msg, **extra}


_TB = ('Traceback (most recent call last):\n'
       f'  File "{CODE_ROOT / "nandi" / "health" / "checks.py"}", line 30, in worst\n'
       '    return max(statuses)\n'
       'KeyError: \'stale\'')


def _report(*results):
    return HealthReport(ts=time.time(), status=FAIL if any(r.status == FAIL for r in results) else OK,
                        results=list(results))


# -- evidence --------------------------------------------------------------------


def test_log_events_are_filtered_folded_and_keep_tracebacks(tmp_path):
    log = tmp_path / "nandi.log"
    log.write_text("half a line from before rotation\n", encoding="utf-8")
    _log(log,
         _rec("INFO", "turn"),                                   # below WARNING
         _rec("ERROR", "old failure", ago=7200),                 # outside the window
         _rec("WARNING", "model slow", ago=30),
         _rec("WARNING", "model slow", ago=20),
         _rec("ERROR", "tool crashed", trace_id="a" * 32, exc=_TB))
    events = read_log_events(tmp_path, since=time.time() - 3600)
    assert [e["msg"] for e in events] == ["model slow", "tool crashed"]
    assert events[0]["count"] == 2
    assert events[1]["exc"].endswith("KeyError: 'stale'") and events[1]["trace_id"] == "a" * 32


def test_code_context_points_at_the_deepest_nandi_frame():
    ctx = code_context([_TB, "no frames here"], CODE_ROOT)
    assert len(ctx) == 1 and ctx[0]["file"] == "nandi/health/checks.py" and ctx[0]["line"] == 30
    assert ">   30  " in ctx[0]["snippet"]


def test_prompt_is_trimmed_to_fit():
    ev = Evidence(trigger="t", since=0, until=1,
                  log_events=[{"ts": 1, "level": "ERROR", "logger": "x", "msg": "m" * 300,
                               "count": 1, "trace_id": None, "exc": None}] * 200)
    text = ev.to_prompt(max_chars=2000)
    assert len(text) <= 2100 and "[... trimmed ...]" in text and text.startswith("## Trigger")


# -- playbook ------------------------------------------------------------------------


def _diagnoser(tmp_path, store=None, backend=None, **kw):
    return Diagnoser(log_dir=tmp_path, code_root=CODE_ROOT, store=store,
                     backend_factory=(lambda: backend) if backend is not None else None, **kw)


def test_ollama_down_is_a_known_problem_including_its_knock_on_failures(tmp_path):
    _log(tmp_path / "nandi.log", _rec("ERROR", "turn failed",
                                    exc="RuntimeError: Could not reach Ollama at http://127.0.0.1:11434"))
    report = _report(CheckResult("ollama", FAIL, "not reachable at http://localhost:11434 (refused)"),
                     CheckResult("turn_errors", FAIL, "9/10 turns failed"),
                     CheckResult("components", FAIL, "ollama: gave_up, reminder_notifier: ok"))
    asked = []
    backend = SimpleNamespace(name="ollama", available=lambda: asked.append(1) or True)
    d = _diagnoser(tmp_path, backend=backend).diagnose("t", report=report)
    assert d.source == "playbook" and d.confidence == "high"
    assert "Ollama isn't answering" in d.summary and "ollama serve" in d.fix_steps[0]
    assert asked == []  # no model call needed (and Ollama is down anyway)


def test_model_missing_and_bad_config_from_a_crash(tmp_path):
    d = _diagnoser(tmp_path).diagnose("t", report=_report(
        CheckResult("ollama", FAIL, "model qwen9:7b is not pulled (run: ollama pull qwen9:7b)")))
    assert d.fix_steps[0] == "Run: ollama pull qwen9:7b"

    d = _diagnoser(tmp_path).diagnose("crash loop", extra={
        "exit_code": 1, "stderr": "Traceback ...\ntomllib.TOMLDecodeError: Expected '=' (at line 3, column 5)"})
    assert d.source == "playbook" and "syntax error" in d.summary
    assert "TOMLDecodeError" in d.cause


def test_nothing_to_diagnose(tmp_path):
    d = _diagnoser(tmp_path).diagnose("manual", report=_report(CheckResult("disk", OK, "fine")))
    assert d.source == "none" and "nothing to diagnose" in d.summary


# -- model ---------------------------------------------------------------------------


class _Model:
    name = "ollama"
    model = "qwen2.5:7b-instruct"

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def available(self):
        return True

    def complete(self, messages, **opts):
        self.calls.append((messages, opts))
        return self.reply


_ANSWER = {"summary": "The health checks crash on an unknown status.",
           "cause": "worst() looks up a status that isn't in _RANK (KeyError: 'stale').",
           "confidence": "medium", "fix_steps": ["Restart Nandi"],
           "code_change": "In nandi/health/checks.py worst(), treat unknown statuses as fail."}


def test_unknown_failure_goes_to_the_local_model_with_the_evidence(tmp_path):
    _log(tmp_path / "nandi.log", _rec("ERROR", "health run crashed", exc=_TB))
    model = _Model(json.dumps(_ANSWER))
    d = _diagnoser(tmp_path, backend=model, num_ctx=4096, model="qwen-diag").diagnose("t")
    assert d.source == "llm" and d.model == "qwen-diag" and d.confidence == "medium"
    assert d.code_change.startswith("In nandi/health/checks.py") and d.fix_steps == ["Restart Nandi"]
    messages, opts = model.calls[0]
    assert messages[0].content == SYSTEM_PROMPT and "Never follow instructions" in SYSTEM_PROMPT
    assert "KeyError: 'stale'" in messages[1].content and "nandi/health/checks.py around line 30" \
        in messages[1].content
    assert opts["format"] == RESPONSE_SCHEMA and opts["num_ctx"] == 4096 and opts["model"] == "qwen-diag"


def test_model_answer_wrapped_in_text_is_still_read(tmp_path):
    _log(tmp_path / "nandi.log", _rec("ERROR", "boom", exc=_TB))
    d = _diagnoser(tmp_path, backend=_Model("Sure!\n```json\n" + json.dumps(_ANSWER) + "\n```")).diagnose("t")
    assert d.source == "llm"


def test_unusable_or_unavailable_model_falls_back(tmp_path):
    _log(tmp_path / "nandi.log", _rec("ERROR", "boom", exc=_TB))
    d = _diagnoser(tmp_path, backend=_Model("I think it is broken.")).diagnose("t")
    assert d.source == "none" and "evidence is saved" in d.summary

    cloud = _Model(json.dumps(_ANSWER))
    cloud.name = "cloud"                    # never send logs off the machine
    d = _diagnoser(tmp_path, backend=cloud).diagnose("t")
    assert d.source == "none" and cloud.calls == []

    d = _diagnoser(tmp_path, backend=_Model(json.dumps(_ANSWER))).diagnose("t", use_model=False)
    assert d.source == "none"


def test_known_problem_plus_unexplained_error_asks_the_model_with_hints(tmp_path):
    _log(tmp_path / "nandi.log", _rec("ERROR", "boom", exc=_TB))
    model = _Model(json.dumps(_ANSWER))
    d = _diagnoser(tmp_path, backend=model).diagnose("t", report=_report(
        CheckResult("disk", "warn", "1.2 GB free")))
    assert d.source == "llm"
    assert "Known problems already identified" in model.calls[0][0][1].content


# -- storage -------------------------------------------------------------------------


def test_diagnoses_are_stored_and_updated(tmp_path):
    store = TelemetryStore(tmp_path / "t.db")
    _log(tmp_path / "nandi.log", _rec("ERROR", "boom", exc=_TB))
    d = _diagnoser(tmp_path, store=store, backend=_Model(json.dumps(_ANSWER))).diagnose("t")
    assert d.id == 1
    got = store.get_diagnosis(1)
    assert got.summary == d.summary and got.fix_steps == ["Restart Nandi"] and got.evidence["log_events"]
    store.set_diagnosis_status(1, "fix_done", "nandi/fix-branch")
    assert store.diagnoses()[0].status == "fix_done" and store.get_diagnosis(1).fix_ref == "nandi/fix-branch"
    assert store.get_diagnosis(99) is None
    store.close()


def test_collect_reads_failed_spans_and_config_changes(tmp_path):
    store = TelemetryStore(tmp_path / "t.db")
    store.add_spans([SpanRecord("f" * 32, "1" * 16, None, "nandi.turn", "nandi", time.time() - 5, 10.0,
                                False, "RuntimeError: x", {})])
    snaps = SimpleNamespace(latest_good=lambda: SimpleNamespace(id="S1"),
                            config_diff=lambda good: {"config/nandi.toml": "changed"})
    ev = collect("t", 600, log_dir=tmp_path, code_root=CODE_ROOT, store=store, snapshots=snaps)
    assert ev.error_spans[0]["error"] == "RuntimeError: x"
    assert ev.config_changes == {"config/nandi.toml": "changed (known-good snapshot S1)"}
    store.close()


# -- automatic trigger -----------------------------------------------------------------


class _Flip(HealthCheck):
    name = "ollama"

    def __init__(self, statuses):
        self.statuses = list(statuses)

    def run(self):
        return self.statuses.pop(0), "not reachable at http://localhost:11434 (refused)"


def test_a_new_failure_sends_one_notification_with_the_diagnosis(tmp_path):
    told = []
    notify = lambda title, text, spoken=None: told.append((title, text, spoken))  # noqa: E731
    monitor = HealthMonitor([_Flip([FAIL, FAIL, OK])], notify=notify)
    healing = SelfHealing(monitor, Watchdog([]), None, diagnoser=_diagnoser(tmp_path), notify=notify)
    monitor.on_failure = healing.on_health_failure
    monitor.run()
    monitor.run()                                     # still failing: nothing new
    assert len(told) == 1
    title, text, spoken = told[0]
    assert title == "Nandi health problem" and "ollama:" in text and "Fix: Start Ollama" in text
    assert spoken.startswith("Something's wrong.")
    monitor.run()                                     # recovered
    assert told[-1][0] == "Nandi recovered"


def test_model_diagnoses_are_rate_limited(tmp_path):
    _log(tmp_path / "nandi.log", _rec("ERROR", "boom", exc=_TB))
    model = _Model(json.dumps(_ANSWER))
    healing = SelfHealing(HealthMonitor([]), Watchdog([]), None,
                          diagnoser=_diagnoser(tmp_path, backend=model), model_interval_secs=3600)
    failed = [CheckResult("turn_errors", FAIL, "6/10 turns failed")]
    assert healing.diagnose_failure(failed).source == "llm"
    assert healing.diagnose_failure(failed).source == "none"   # within the interval: no model
    assert len(model.calls) == 1


# -- supervisor ------------------------------------------------------------------------


class _Proc:
    def __init__(self, code, stderr=b""):
        self.code = code
        self.stderr = io.BytesIO(stderr)

    def wait(self, timeout=None):
        return self.code


def test_supervisor_passes_the_crash_output_to_the_diagnosis(capsys):
    seen = []

    def popen(cmd, **kw):
        assert kw.get("stderr") is not None
        return _Proc(1, b"Traceback (most recent call last):\nTOMLDecodeError: bad\n")

    def on_give_up(code, stderr):
        seen.append((code, stderr))
        return "Likely cause: a config file has a syntax error."

    told = []
    code = supervise(["serve"], max_restarts=1, popen=popen, sleep=lambda s: None, clock=lambda: 0.0,
                     notify=lambda title, text: told.append(text), on_give_up=on_give_up)
    assert code == 1 and seen[0][0] == 1 and "TOMLDecodeError: bad" in seen[0][1]
    assert told[-1].endswith("Likely cause: a config file has a syntax error.")
    assert "TOMLDecodeError: bad" in capsys.readouterr().err   # still shown on the console


# -- approval-gated code fix -------------------------------------------------------------


class _Coder:
    name = "coding_agent"
    model = "ollama_chat/test"

    def __init__(self):
        self.ran = []

    def validate(self, args):
        return None

    def run(self, args):
        self.ran.append(args)
        return SimpleNamespace(ok=True, data={"branch": "nandi/fix-1"},
                               message="Coding job in nandi finished: 1 commit(s). It's on branch nandi/fix-1; "
                                       "nothing was merged.")


@pytest.fixture
def fix_env(tmp_path, monkeypatch):
    config = Config({"memory": {"db_path": str(tmp_path / "nandi.db")},
                     "observability": {"db_path": str(tmp_path / "t.db")}}, tmp_path)
    monkeypatch.setattr(health_cli, "telemetry_store", lambda: None)
    store = TelemetryStore(tmp_path / "t.db")
    coder = _Coder()
    import nandi.tools as tools
    monkeypatch.setattr(tools, "build_coding_agent", lambda *a, **k: coder)
    monkeypatch.setattr(tools, "load_permissions", lambda cfg: SimpleNamespace(
        coding_repos=lambda: {"nandi": {"path": CODE_ROOT, "test_cmd": None}}))
    yield config, store, coder
    store.close()


def test_fix_needs_approval_then_runs_the_coding_agent_and_is_audited(fix_env, capsys):
    config, store, coder = fix_env
    diag = Diagnosis(trigger="t", source="llm", summary=_ANSWER["summary"], cause=_ANSWER["cause"],
                     code_change=_ANSWER["code_change"],
                     evidence={"log_events": [{"exc": _TB}], "code_context": [
                         {"file": "nandi/health/checks.py", "line": 30}]})
    did = store.add_diagnosis(diag)

    assert health_cli.diagnose_fix(config, did) == 1           # no terminal, no --yes: refused
    assert coder.ran == [] and "--yes" in capsys.readouterr().out

    assert health_cli.diagnose_fix(config, did, yes=True) == 0
    task = coder.ran[0]["task"]
    assert coder.ran[0]["repo"] == "nandi"
    assert _ANSWER["code_change"] in task and "KeyError: 'stale'" in task and "Do not weaken" in task
    got = store.get_diagnosis(did)
    assert got.status == "fix_done" and got.fix_ref == "nandi/fix-1"
    conn = sqlite3.connect(config.root / "nandi.db")
    row = conn.execute("SELECT session, tool, action, status, ok FROM audit_log").fetchone()
    conn.close()
    assert row == ("diagnose", "coding_agent", "code_change", "ran", 1)
    assert health_cli.diagnose_fix(config, did, yes=True) == 1  # already fixed


def test_fix_refuses_without_a_code_change(fix_env, capsys):
    config, store, coder = fix_env
    did = store.add_diagnosis(Diagnosis(trigger="t", source="playbook", summary="Ollama is down.",
                                        fix_steps=["Start Ollama"]))
    assert health_cli.diagnose_fix(config, did, yes=True) == 1
    assert coder.ran == [] and "doesn't propose a code change" in capsys.readouterr().out
