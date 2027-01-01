"""The tool-calling eval: scoring, the sandbox, and that nothing is executed."""

import tempfile
from pathlib import Path

from nandi.config import load_config
from nandi.evals.tool_calls import args_match, format_report, load_cases, run_eval, sandbox_orchestrator
from nandi.models.base import ModelBackend, ToolCall

CASES = Path(__file__).resolve().parents[1] / "evals" / "tool_calls.jsonl"


class _Scripted(ModelBackend):
    """Answers each model-routed request with a canned call (or plain text)."""

    name = "scripted"
    model = "scripted"
    supports_tools = True

    def __init__(self, replies: dict):
        self.replies = replies

    def available(self):
        return True

    def generate(self, messages, **opts):
        yield "hi"

    def generate_with_tools(self, messages, tools, **opts):
        yield self.replies.get(messages[-1]["content"], "Just an answer, no tool needed here.")


def _close(orch):
    orch.memory.close()
    for tool in orch.registry.tools:
        for attr in ("store", "ltm"):
            handle = getattr(tool, attr, None)
            if handle is not None:
                handle.close()


def test_args_are_matched_loosely():
    assert args_match({"op": "create", "body": "call mom"}, {"op": "create", "body": "Call Mom in 10 minutes"})
    assert args_match({"op": ["move", "copy"]}, {"op": "copy"})
    assert args_match({"id": 2}, {"id": 2}) and not args_match({"id": 2}, {"id": 3})
    assert not args_match({"body": "dentist"}, {"body": "call mom"})
    assert not args_match({"body": "x"}, None) and args_match(None, None)


def test_preview_clock_web_modes_and_blank_answer(tmp_path):
    for enabled in (False, True):
        orch = sandbox_orchestrator(load_config(), _Scripted({"tell me a joke": "", "suggest weekend plans": ""}),
                                    tmp_path / str(enabled), web_enabled=enabled)
        try:
            assert orch.preview("what time is it").tool == "clock"
            specs = {f["function"]["name"] for f in orch.registry.function_specs()}
            assert ("web_search" in specs) == enabled
            assert orch.preview("tell me a joke").route == "chat"
            assert not orch.preview("suggest weekend plans").valid
        finally:
            _close(orch)


def test_case_file_is_valid_and_covers_every_tool():
    cases = load_cases(CASES)
    assert len(cases) >= 60 and len({c["id"] for c in cases}) == len(cases)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        orch = sandbox_orchestrator(load_config(), _Scripted({}), Path(d))
        try:
            known = set(orch.registry.names())
        finally:
            _close(orch)
    wanted = set()
    for case in cases:
        wanted.update(t for t in (case["tool"] if isinstance(case["tool"], list) else [case["tool"]]) if t)
    assert wanted <= known, f"cases name unknown tools: {wanted - known}"
    assert known - wanted == set(), f"tools with no eval case: {known - wanted}"


def test_eval_scores_fast_path_model_calls_and_mistakes_without_running_anything():
    cases = [
        {"id": "a", "category": "apps", "say": "open notepad", "tool": "app_launch", "args": {"app": "notepad"}},
        {"id": "b", "category": "file_ops", "say": "get rid of temp.log", "tool": "file_ops",
         "args": {"op": "delete", "src": "temp.log"}},
        {"id": "c", "category": "chat", "say": "tell me a joke", "tool": None},
        {"id": "d", "category": "chat", "say": "what is love", "tool": None},
        {"id": "e", "category": "commands", "say": "what's my ip", "tool": "command_runner",
         "args": {"command": "ipconfig"}},
        {"id": "f", "category": "reminders", "say": "ping me later", "tool": "reminders"},
    ]
    backend = _Scripted({
        "get rid of temp.log": ToolCall("file_operation", {"operation": "delete", "path": "temp.log"}),
        "what is love": ToolCall("remember", {"fact": "love"}),               # wrong: should just answer
        "what's my ip": ToolCall("run_command", {"command": "whoami"}),        # right tool, wrong args
        "ping me later": ToolCall("no_such_function", {}),                     # unusable call
    })
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        tmp = Path(d)
        (tmp / "Nandi").mkdir()
        (tmp / "Nandi" / "temp.log").write_text("keep me")
        orch = sandbox_orchestrator(load_config(), backend, tmp)
        try:
            report = run_eval(orch, cases)
        finally:
            _close(orch)
        assert (tmp / "Nandi" / "temp.log").exists()          # the "delete" was only scored
        assert orch.memory is not None

    by_id = {r.id: r for r in report.results}
    assert by_id["a"].ok and by_id["a"].route == "fast"
    assert by_id["b"].ok and by_id["b"].route == "model"
    assert by_id["c"].ok
    assert not by_id["d"].tool_ok
    assert by_id["e"].tool_ok and not by_id["e"].args_ok
    assert not by_id["f"].ok and "unusable" in by_id["f"].error
    summary = report.summary()
    assert summary["cases"] == 6 and summary["pass_pct"] == 50.0 and summary["fast_path_cases"] == 1
    text = format_report(report)
    assert "FAIL d" in text and "wrong args" in text and "ok   a" not in text
