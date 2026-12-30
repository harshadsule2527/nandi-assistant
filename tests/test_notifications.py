"""Notification channels, the loopback address fix, and prompt warm-up."""

from __future__ import annotations

import socket
import tempfile
from pathlib import Path

from nandi.audit import AuditLog
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.base import ModelBackend
from nandi.models.hosts import LocalEndpoint, prefer_ipv4_loopback
from nandi.orchestrator import Orchestrator
from nandi.orchestrator.orchestrator import AGENT_GUIDE
from nandi.scheduler import notify
from nandi.tools import ToolRegistry
from nandi.tools.coding_agent import CodingAgentTool, CodingJob
from nandi.tools.permissions import Permissions
from nandi.tools.write_document import WriteDocumentTool


def _listening_port() -> tuple[socket.socket, int]:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(16)
    return server, server.getsockname()[1]


def _free_port() -> int:
    server, port = _listening_port()
    server.close()
    return port


def test_localhost_becomes_ipv4_loopback_when_something_listens_there():
    server, port = _listening_port()
    try:
        assert prefer_ipv4_loopback(f"http://localhost:{port}") == f"http://127.0.0.1:{port}"
        assert prefer_ipv4_loopback(f"http://LOCALHOST:{port}/v1") == f"http://127.0.0.1:{port}/v1"
        # Anything that isn't plain-http localhost is left exactly as configured.
        assert prefer_ipv4_loopback(f"https://localhost:{port}") == f"https://localhost:{port}"
        assert prefer_ipv4_loopback(f"http://192.168.1.5:{port}") == f"http://192.168.1.5:{port}"
        assert prefer_ipv4_loopback("http://ollama.lan:11434") == "http://ollama.lan:11434"
    finally:
        server.close()


def test_localhost_is_kept_when_nothing_listens_on_ipv4():
    url = f"http://localhost:{_free_port()}"
    assert prefer_ipv4_loopback(url, probe_timeout=0.2) == url


def test_endpoint_settles_once_the_service_comes_up():
    server, port = _listening_port()
    server.close()                                   # service not started yet
    endpoint = LocalEndpoint(f"http://localhost:{port}/")
    assert endpoint.url == f"http://localhost:{port}"
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", port))
    server.listen(16)
    try:
        assert endpoint.url == f"http://127.0.0.1:{port}"
    finally:
        server.close()
    assert endpoint.url == f"http://127.0.0.1:{port}"  # settled: no more probing


def _quiet(monkeypatch):
    monkeypatch.setattr(notify, "_beep", lambda: None)
    monkeypatch.setattr(notify, "_toast", lambda title, text: False)


def test_deliver_speaks_through_the_registered_speaker(monkeypatch, capsys):
    _quiet(monkeypatch)
    said = []
    notify.set_speaker(said.append)
    try:
        notify.deliver("Reminder", "drink water")
        notify.deliver("Coding job", "branch nandi/x, worktree C:\\w", spoken="The coding job is finished.")
    finally:
        notify.set_speaker(None)
    assert said == ["Reminder: drink water", "The coding job is finished."]
    assert "drink water" in capsys.readouterr().out

    notify.deliver("Reminder", "no voice running")   # no speaker: still printed, nothing raised
    assert said == ["Reminder: drink water", "The coding job is finished."]


def test_text_only_skips_speech_and_beep_but_preserves_toast(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(notify, "_beep", lambda: calls.append("beep"))
    monkeypatch.setattr(notify, "_toast", lambda title, text: calls.append((title, text)))
    notify.set_speaker(calls.append)
    try:
        notify.deliver("Check-in", "An open commitment", spoken="")
    finally:
        notify.set_speaker(None)
    assert calls == [("Check-in", "An open commitment")]
    assert "An open commitment" in capsys.readouterr().out


def test_deliver_survives_a_failing_speaker_and_prefers_an_explicit_tts(monkeypatch):
    _quiet(monkeypatch)

    def broken(_text):
        raise RuntimeError("audio device gone")

    class _TTS:
        def __init__(self):
            self.said = []

        def speak(self, text):
            self.said.append(text)

    notify.set_speaker(broken)
    try:
        notify.deliver("Reminder", "stretch")        # must not raise
        tts = _TTS()
        notify.deliver("Reminder", "stretch", tts=tts)
        assert tts.said == ["Reminder: stretch"]
    finally:
        notify.set_speaker(None)


def test_deliver_still_speaks_when_the_console_cannot_show_the_bell(monkeypatch):
    """Output redirected on Windows is cp1252, which has no bell emoji: that
    must not stop the toast and speech channels (it used to raise first)."""
    import io
    import sys

    _quiet(monkeypatch)
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    said = []
    notify.set_speaker(said.append)
    try:
        notify.deliver("Reminder", "call mom")
    finally:
        notify.set_speaker(None)
    assert said == ["Reminder: call mom"]
    sys.stdout.flush()
    assert b"call mom" in raw.getvalue()


def test_coding_job_spoken_summary_has_no_paths_or_git_commands():
    job = CodingJob(repo="nandi", task="t", branch="nandi/fix-x", worktree=Path("C:/w/nandi-fix-x"),
                    base="abc123", started=0.0)
    job.result = ("Coding job in nandi finished in 3 min: 2 commit(s), 1 file changed. It's on branch "
                  "nandi/fix-x (worktree C:/w/nandi-fix-x); nothing was merged. To keep it: git merge nandi/fix-x")
    spoken = CodingAgentTool._spoken(job)
    assert "finished" in spoken and "nothing was merged" in spoken
    assert "nandi/fix-x" not in spoken and "git merge" not in spoken and "C:/" not in spoken

    job.result = "The coding job in nandi made no changes after 2 min."
    assert "without making any changes" in CodingAgentTool._spoken(job)
    job.result = "The coding job in nandi crashed: boom"
    assert "crashed" in CodingAgentTool._spoken(job)


class _RecordingBackend(ModelBackend):
    name = "recording"
    supports_tools = True

    def __init__(self):
        self.tool_calls = []
        self.plain_calls = 0

    def available(self):
        return True

    def generate(self, messages, **opts):
        self.plain_calls += 1
        yield "hi"

    def generate_with_tools(self, messages, tools, **opts):
        self.tool_calls.append((messages, tools, opts))
        yield "hi"


def test_warmup_primes_the_same_prompt_a_real_turn_sends():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        perms = Permissions({"filesystem": {"documents_dir": str(tmp / "docs")}}, tmp)
        backend = _RecordingBackend()
        orch = Orchestrator(load_config(), backend, MemoryStore(tmp / "m.db"),
                            registry=ToolRegistry([WriteDocumentTool(perms)]), permissions=perms,
                            audit=AuditLog(tmp / "a.db"))
        try:
            orch.warmup(extra_system="Speak briefly.")
            orch.handle("tell me a joke", "s", extra_system="Speak briefly.")
            (warm_msgs, warm_tools, warm_opts), (turn_msgs, turn_tools, _) = backend.tool_calls
            # Identical system prompt and tool list => the server's prompt cache is reused.
            assert warm_msgs[0] == turn_msgs[0] and warm_tools == turn_tools
            assert AGENT_GUIDE in warm_msgs[0]["content"] and "Speak briefly." in warm_msgs[0]["content"]
            assert warm_opts["num_predict"] == 1 and backend.plain_calls == 0
            assert orch.memory.recent("s", 10)[0].content == "tell me a joke"  # warm-up left no history
        finally:
            orch.memory.close()
            orch.audit.close()
