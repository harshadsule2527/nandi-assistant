from nandi import app
from nandi.config import load_config
from nandi.models.mock_backend import MockBackend


def test_session_checkpoint_survives_restart_and_never_runs_the_note(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["memory"]["ltm"]["enabled"] = False
    (tmp_path / "config/permissions.toml").write_text(
        '[confirmation]\nrequire_for = ["overwrite", "delete"]\n')
    monkeypatch.setattr(MockBackend, "generate", lambda *_a, **_k: (_ for _ in ()).throw(
        AssertionError("should not call the model")))
    orch = app.build_orchestrator(config)
    try:
        assert "No checkpoint" in orch.handle("where did we leave off?", "a")
        assert "Should I" in orch.handle("save my place: remind me to call at 5 pm", "a")
        assert not orch.memory.checkpoint("a")
        assert "Saved" in orch.handle("yes", "a")
        assert not list(next(t.store for t in orch.registry.tools if t.name == "reminders").pending())
        assert "No checkpoint" in orch.handle("where were we?", "b")
    finally:
        orch.close()
    orch = app.build_orchestrator(config)
    try:
        assert "call at 5 pm" in orch.handle("Hum kahan ruke the?", "a")
        assert "Should I" in orch.handle("save my place, check the budget", "a")
        orch.handle("no", "a")
        assert "call at 5 pm" in orch.handle("where did we leave off?", "a")
        assert "Should I" in orch.handle("clear my checkpoint", "a")
        assert "cleared" in orch.handle("yes", "a")
        assert not orch.memory.checkpoint("a")
    finally:
        orch.close()
