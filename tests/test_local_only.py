"""Privacy boundaries with synthetic test data. No external service is needed."""

import io
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from nandi import privacy
from nandi.config import load_config
from nandi.models.ollama_backend import OllamaBackend
from nandi.tools import build_registry


def test_policy_overrides_machine_and_trial_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    directory = tmp_path / "config"
    directory.mkdir()
    (directory / "nandi.local.toml").write_text(
        "[web]\nenabled=true\n[research]\nenabled=true\n[mcp]\nenabled=true\n"
        "[stt]\nkeep_turns=true\n[dashboard]\nkeep_request_text=true\n")
    extra = tmp_path / "trial.toml"
    extra.write_text("[privacy]\nlocal_only=false\n[improve]\nenabled=true\n")
    monkeypatch.setenv("NANDI_CONFIG_EXTRA", str(extra))
    config = load_config()
    assert config.get("privacy", "local_only") is True
    for section in ("web", "research", "mcp", "improve"):
        assert config.get(section, "enabled") is False
    assert config.get("dashboard", "keep_request_text") is False
    assert config.get("stt", "keep_turns") is False
    registry = build_registry(config)
    try:
        assert {"clock", "reminders", "morning_brief", "calendar_read"} <= set(registry.names())
        assert not set(registry.names()).intersection({
            "command_runner", "open_website", "browser_session", "coding_agent", "app_launch",
            "desktop_click", "file_ops", "open_file", "write_document", "file_lookup", "web"})
        assert registry.resolve_call("open_website", {"site": "example.com"}) is None
        for text in ("open youtube", "click send", "news today", "open chrome"):
            tool, args = registry.dispatch(text)
            assert tool.name == "local_only" and not tool.run(args).ok
        for text in ("what's next?", "ab kya karna hai"):
            tool, args = registry.dispatch(text)
            assert tool.name == "morning_brief" and args == {"next": True}
    finally:
        for tool in registry.tools:
            if getattr(tool, "store", None):
                tool.store.close()


@pytest.mark.parametrize("url", ["http://example.org", "https://localhost.example.org",
                                 "http://127.0.0.1@elsewhere", "http://localhost:bad",
                                 "file:///local", "http://[::1]/redirect"])
def test_remote_endpoints_rejected_before_startup(url):
    for data in ({"models": {"ollama": {"host": url}}}, {"dashboard": {"service_url": url}}):
        with pytest.raises(privacy.PrivacyError):
            privacy.apply_policy(data)
    with pytest.raises(privacy.PrivacyError):
        privacy.check_command(SimpleNamespace(command="chat", remote=url))


def test_cli_actions_and_opt_out():
    for command, action in [("improve", "run"), ("research", "apply"), ("diagnose", "fix"),
                            ("stt", "train"), ("research", "run")]:
        with pytest.raises(privacy.PrivacyError):
            privacy.check_command(SimpleNamespace(command=command, action=action))
    with pytest.raises(privacy.PrivacyError):
        privacy.check_command(SimpleNamespace(command="serve", host="0.0.0.0"))
    with pytest.raises(privacy.PrivacyError):
        privacy.check_command(SimpleNamespace(command="voice", keep_turns=True))
    for url in ("http://127.0.0.1:8765", "http://localhost", "http://[::1]:8765"):
        assert privacy.local_url(url)
    data = {"privacy": {"local_only": False}, "web": {"enabled": True}}
    privacy.apply_policy(data)
    assert data["web"]["enabled"]
    with pytest.raises(privacy.PrivacyError):
        privacy.apply_policy({"privacy": {"local_only": "false"}})


def test_audit_hook_in_separate_process(tmp_path):
    code = """
import socket, sys
from nandi import privacy
from nandi.config import load_config
privacy.activate(load_config())
with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    s.listen()
    with socket.create_connection(s.getsockname(), timeout=2):
        pass
for event, args in [('socket.getaddrinfo', ('example.invalid', 443)),
                    ('socket.sendto', (None, ('203.0.113.7', 53))),
                    ('socket.connect', (None, ('203.0.113.7', 80))),
                    ('socket.bind', (None, ('0.0.0.0', 80)))]:
    try:
        sys.audit(event, *args)
    except PermissionError:
        continue
    raise AssertionError(event)
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=15,
                   env={**os.environ, "NANDI_HOME": str(tmp_path)})


def test_missing_speech_model_does_not_download(monkeypatch, tmp_path):
    from nandi.voice.asr import ensure_model
    monkeypatch.setattr(privacy, "active", lambda: True)
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: pytest.fail("unexpected download"))
    with pytest.raises(FileNotFoundError, match="Local-only"):
        ensure_model(tmp_path / "sherpa-onnx-missing")


@pytest.mark.parametrize("metadata", [{}, {"remote_host": "remote", "model_info": {"x": 1}},
                                      {"remote_model": "remote", "model_info": {"x": 1}}])
def test_model_alias_requires_local_weights(monkeypatch, metadata):
    backend = OllamaBackend("http://127.0.0.1:11434", "alias")
    monkeypatch.setattr(privacy, "active", lambda: True)
    def inspect(request, timeout):
        assert request.full_url.endswith("/api/show")
        assert json.loads(request.data) == {"model": "alias"}
        return io.BytesIO(json.dumps(metadata).encode())
    monkeypatch.setattr("urllib.request.build_opener", lambda *_: SimpleNamespace(open=inspect))
    with pytest.raises(RuntimeError, match="local model weights"):
        list(backend.chat([{"role": "user", "content": "private"}]))
    with pytest.raises(RuntimeError, match="Cloud models"):
        list(backend.chat([], model="test:cloud"))
