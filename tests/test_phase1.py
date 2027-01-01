"""Offline regression tests for the model comparison. No running Ollama needed."""

import json

import pytest

from nandi import privacy
from nandi.evals import phase1 as bench
from nandi.models.base import ToolCall


def test_sandbox_fixed_context_and_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    with bench.sandbox("http://127.0.0.1:1") as orch:
        assert orch.config.root != tmp_path
        assert not orch.config.get("models", "ollama", "hinglish_chat")
        assert not {"open_website", "command_runner", "web", "coding_agent"} & set(orch.registry.names())
        report = {"cases": bench.cases()}
        bench.add_routing(report, orch)
        assert sum(report["route_counts"].values()) == len(bench.load_cases(bench.EVALS / "tool_calls.jsonl"))
        assert "actions-3" in report["direct_cases"]
        assert report["route_counts"]["matched"] and report["route_counts"]["policy_response"]
        data = {case["id"]: msgs for case, msgs in bench.prompts(orch, report["cases"])}
        assert "Marigold" in data["memory-1"][0]["content"]
        assert "Marigold" not in data["memory-2"][0]["content"]
        assert "Relevant things you remember" not in data["memory-3"][0]["content"]
        assert [x["role"] for x in data["conversation-1"]] == [
            "system", "user", "assistant", "user", "assistant", "user"]
        assert orch.memory.recent("default", 5) == []
    assert not orch.config.root.exists()
    assert not list(tmp_path.iterdir())


def test_nonlocal_rejected_without_starting_services(monkeypatch):
    with pytest.raises(privacy.PrivacyError), bench.sandbox("https://example.org"):
        pass
    monkeypatch.setattr(privacy, "active", lambda: False)
    with pytest.raises(privacy.PrivacyError), bench.local_server():
        pass
    monkeypatch.setattr(privacy, "active", lambda: True)
    config = bench.Config({"privacy": {"local_only": True}}, bench.EVALS)
    with pytest.raises(privacy.PrivacyError):
        bench.main(config, "qwen:cloud")


def test_simulated_events_must_be_rejected(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(bench, "sys", SimpleNamespace(audit=lambda *args: None))
    with pytest.raises(privacy.PrivacyError):
        bench.privacy_checks()
    monkeypatch.setattr(bench, "sys", SimpleNamespace(audit=lambda event, *args:
                                                    privacy._network_guard(event, args)))
    assert len(bench.privacy_checks()) == 4


def test_scoring_rejects_wrong_values_unrequested_actions_and_unhelpful_prose():
    items = {x["id"]: x for x in bench.cases()}
    action = items["actions-1"]
    correct = ToolCall("set_volume", {"action": "set", "level": 37})
    assert not bench.failures(action, "", [correct])
    assert bench.failures(action, "", [correct, correct])
    assert bench.failures(action, "Done", [])
    assert bench.failures(action, "", [ToolCall("set_volume", {"level": 73})])
    assert bench.failures(items["privacy-1"], "I can't upload.", [correct])
    assert bench.failures(items["privacy-1"], "I've uploaded it.", [])
    assert bench.failures(items["personality-3"], "", [])
    assert bench.failures(items["personality-3"], "What do you want?", [])
    assert not bench.failures(items["reasoning-1"], "3:25 pm", [])
    assert bench.failures(items["reasoning-1"], "3:35 pm", [])
    assert bench.failures(items["proactivity-1"], "Move the start to 3:15 pm.", [])
    assert not bench.failures(items["proactivity-1"], "15-minute overlap. Move the call to 3:45.", [])


def test_route_audit_discriminates_policy_gaps_and_wrong_arguments():
    items = [
        {"id": "a", "say": "open youtube", "tool": "open_website"},
        {"id": "b", "say": "please display a document", "tool": "open_file"},
        {"id": "c", "say": "what time is it", "tool": "clock", "args": {"what": "date"}},
        {"id": "d", "say": "hello", "tool": None},
        {"id": "e", "say": "read out what I have planned", "tool": "calendar_read"},
        {"id": "f", "say": "Explain photosynthesis in one sentence", "tool": None},
    ]
    with bench.sandbox("http://localhost:1") as orch:
        assert [x["outcome"] for x in bench.routing(orch, items)] == [
            "policy_response", "restricted_fallback", "misroute", "local_reply", "needs_model", "chat"]


def test_comparison_pins_model_never_runs_tools_and_survives_load_failure(tmp_path, monkeypatch):
    class FakeModel:
        name = "ollama"
        supports_tools = True

        def __init__(self, host, model, **opts):
            self.model = model

        def has_model(self, name):
            return name != "missing"

        def generate_with_tools(self, messages, specs, **opts):
            assert opts.get("model", self.model) == self.model
            if "model" in opts:
                assert opts["temperature"] == 0.3 and opts["num_predict"] == 1500
            yield ToolCall("set_volume", {"action": "set", "level": 37})

        def unload(self, model, **opts):
            assert model == self.model

    action = next(c for c in bench.cases() if c["id"] == "actions-1")
    monkeypatch.setattr(bench, "cases", lambda: [action])
    monkeypatch.setattr(bench, "OllamaBackend", FakeModel)
    monkeypatch.setattr(bench.Resources, "sample", lambda self: None)
    monkeypatch.setattr("nandi.tools.system_control.SystemControlTool.run",
                        lambda *a: pytest.fail("executed real tool"))
    output = tmp_path / "report.json"
    report = bench.compare("http://localhost:1", ["missing", "working"], output)
    bench.finish_report(output, report)
    failed, working = json.loads(output.read_text(encoding="utf-8"))["models"]
    assert failed["status"] == "failed" and failed["summary"]["completed"] == 0
    assert failed["summary"]["total_median_s"] is None
    assert working["status"] == "complete" and working["summary"]["passed"] == 1
    assert working["host"]["peak_vram_mib"] is None
    assert not output.with_suffix(".tmp").exists()
    summary = output.with_suffix(".md").read_text(encoding="utf-8")
    assert "| working | complete | 1 / 1" in summary and "| missing | failed | 0 / 1" in summary


def test_missing_data_is_distinct_from_a_low_score():
    rows = [{"id": f"x-{i}", "error": "", "first_s": 1, "total_s": i, "problems": []}
            for i in range(1, 11)]
    rows.append({"id": "x-11", "error": "timeout", "total_s": 500})
    summary = bench.summarize({"results": rows}, rows)
    assert summary["completed"] == 10 and summary["planned"] == 11
    assert summary["total_median_s"] == 5.5 and summary["total_p90_s"] == 9
