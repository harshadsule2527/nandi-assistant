"""Preservation tests for the system-audit-voice-fix spec (task 1.4).

They pin behaviour that must not change while the voice fixes land, and they pass on the
code as it stands. Each one names the requirement it guards (bugfix.md, 3.x). Where an
older test file already covers the same point in more depth, this file checks the
behaviour from the angle the voice fix could disturb it.
"""

import asyncio
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

import pytest

from nandi.audit import AuditLog
from nandi.config import Config, load_config
from nandi.memory import MemoryStore
from nandi.models.heavy import HeavyModel
from nandi.models.mock_backend import MockBackend
from nandi.models.ollama_backend import is_cloud_model
from nandi.orchestrator import Orchestrator
from nandi.tools import ToolRegistry
from nandi.tools.command_runner import CommandRunnerTool
from nandi.tools.permissions import Permissions

ROOT = Path(__file__).resolve().parent.parent


# ---- 3.2: TV, other people and background speech never wake Nandi ----------------------

def _transcript(text, user=""):
    from pipecat.frames.frames import TranscriptionFrame
    return TranscriptionFrame(text, user, "2026-12-02T00:00:00")


def test_tv_speech_does_not_wake_the_plain_phrase_gate():
    """Requirement 3.2: with voice_wake off, only the spoken phrase wakes Nandi."""
    pytest.importorskip("pipecat")
    from pipecat.turns.types import ProcessFrameResult
    from pipecat.utils.asyncio.task_manager import TaskManager

    from nandi.voice.voice_wake import VoiceWakeStrategy

    async def scenario():
        gate = VoiceWakeStrategy(phrases=["hey nandi"], timeout=30, voice=False)
        await gate.setup(types.SimpleNamespace(task_manager=TaskManager()))
        turns = []

        @gate.event_handler("on_user_turn_started")
        def _turn(_s, params):
            turns.append(params)

        @gate.event_handler("on_reset_aggregation")
        def _reset(_s):
            pass

        for line in ("Ambassador markers may shock a ball", "what's on tv tonight",
                     "and the weather for tomorrow is rain"):
            assert await gate.process_frame(_transcript(line)) == ProcessFrameResult.STOP
        assert turns == [] and not gate.awake
        await gate.process_frame(_transcript("hey nandi"))     # the phrase still wakes it
        assert len(turns) == 1 and gate.awake
        await gate.cleanup()

    asyncio.run(scenario())


def test_tv_voice_is_dropped_while_awake_for_you():
    """Requirement 3.2: voice_follow_ups = "yours" keeps other voices out once awake."""
    pytest.importorskip("pipecat")
    np = pytest.importorskip("numpy")
    from nandi.voice.stt_pipecat import OwnerCheck
    from nandi.voice_pipecat import _owner_follow_ups

    base = load_config()
    assert _owner_follow_ups(base) is True                      # the default is "yours"

    class Verifier:
        def __init__(self, value):
            self.value = value

        def score(self, audio):
            return self.value

    def run(check, text):
        async def go():
            frame = _transcript(text)
            keep = await check.apply(frame, check.start(np.zeros(16000, dtype=np.int16).tobytes()))
            return keep
        return asyncio.run(go())

    check = OwnerCheck(Verifier(0.55), 0.68, only_owner=lambda: True)
    assert run(check, "Ambassador markers may shock a ball") is False
    check.verifier = Verifier(0.8)
    assert run(check, "open notepad") is True


# ---- 3.3: confirmation gate and audit log ----------------------------------------------

def test_a_command_waits_for_yes_and_both_steps_are_audited():
    perms = Permissions({"confirmation": {"require_for": ["run_command"]},
                         "commands": {"allow": [f'"{sys.executable}" -c']}}, Path("."))
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp / "m.db"),
                            registry=ToolRegistry([CommandRunnerTool(perms)]),
                            permissions=perms, audit=AuditLog(tmp / "a.db"))
        try:
            cmd = f'"{sys.executable}" -c "print(6*7)"'
            assert orch.handle(f"run command {cmd}", "s").startswith("Should I run the command")
            assert [r["status"] for r in orch.audit.recent()] == ["awaiting_confirmation"]
            assert "42" in orch.handle("yes", "s")
            assert [r["status"] for r in orch.audit.recent()] == ["ran", "awaiting_confirmation"]
            orch.handle(f"run command {cmd}", "s")
            assert orch.handle("no", "s") == "Okay, cancelled."
            assert orch.audit.recent()[0]["status"] != "ran"        # the refused one never ran
        finally:
            orch.memory.close()
            orch.audit.close()


# ---- 3.4: local models only -------------------------------------------------------------

def test_ollama_cloud_models_are_refused():
    assert is_cloud_model("glm-5.3-flash:cloud") and is_cloud_model("gpt-oss:120b-cloud")
    assert not is_cloud_model("qwen2.5:7b-instruct") and not is_cloud_model("qwen3-coder:30b")

    class Ollama(MockBackend):
        name = "ollama"
        model = "qwen2.5:7b-instruct"

    cfg = Config({"models": {"heavy": {"model": "glm-5.3-flash:cloud"}}}, load_config().root)
    assert HeavyModel.from_config(cfg, Ollama()) is None


# ---- 3.8: chat runs on the standard library alone ---------------------------------------

def test_text_chat_core_runs_with_no_optional_packages():
    """A child interpreter that cannot import any third-party package still answers a turn."""
    code = r"""
import importlib.abc, sys, tempfile, os
STDLIB = set(sys.stdlib_module_names) | {"nandi", "__main__"}

class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top not in STDLIB and not top.startswith("_") and top not in ("encodings",):
            raise ImportError("blocked optional package: " + name)
        return None

sys.meta_path.insert(0, Block())
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator import Orchestrator
import nandi.client
with tempfile.TemporaryDirectory() as d:
    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(os.path.join(d, "t.db")))
    assert orch.handle("hello nandi", "s1")
    orch.memory.close()
print("stdlib-ok")
"""
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                         text=True, timeout=90)
    assert out.returncode == 0 and "stdlib-ok" in out.stdout, out.stderr[-1500:]


# ---- 3.7: the dashboard says Unknown when it cannot tell ---------------------------------

def test_dashboard_shows_unknown_for_stale_health_and_missing_store(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("sse_starlette")
    from fastapi.testclient import TestClient

    from nandi.dashboard import data
    from nandi.dashboard.server import create_app
    from nandi.observability import TelemetryStore

    port, code = 8766, "the-code"

    def client(stores):
        c = TestClient(create_app(stores, code, port=port, poll=0.05),
                       base_url=f"http://127.0.0.1:{port}")
        assert c.get(f"/?code={code}", follow_redirects=False).status_code == 303
        return c

    store = TelemetryStore(tmp_path / "telemetry.db")
    try:
        row = type("R", (), dict(name="disk", status="ok", detail="disk ok", duration_ms=1.0))()
        store.add_health(time.time() - 3600, [row])                # an hour old: stale
        stores = data.Stores(store.path, tmp_path / "nandi.db")
        services = {s["name"]: s for s in client(stores).get("/api/services").json()["services"]}
        assert services["disk"]["state"] == "Unknown"
    finally:
        store.close()

    missing = client(data.Stores(tmp_path / "none.db", tmp_path / "none2.db"))
    assert missing.get("/api/services").json()["store"] == "missing"
    assert not (tmp_path / "none.db").exists()                     # a reader never makes one


# ---- 3.9: nandi mic on|off|status --------------------------------------------------------

def test_mic_commands_set_and_report_the_mute(tmp_path, capsys):
    pytest.importorskip("numpy")
    from nandi.voice import control

    class Cfg:
        def resolve_path(self, p):
            return tmp_path / p

        def get(self, *keys, default=None):
            return default

    cfg = Cfg()
    assert control.mic_command(cfg, "off") == 0                    # voice not running: next start
    assert "muted" in capsys.readouterr().out
    assert control.MuteStore(control.mute_file(cfg)).read()["muted"] is True
    assert control.mic_command(cfg, "status") == 0
    assert "muted" in capsys.readouterr().out
    assert control.mic_command(cfg, "on") == 0
    assert control.MuteStore(control.mute_file(cfg)).read()["muted"] is False
    assert control.mic_command(cfg, "status") == 0
    assert "microphone on" in capsys.readouterr().out


def test_the_meter_mute_zeroes_the_level_and_survives_restart(tmp_path):
    pytest.importorskip("numpy")
    from nandi.voice.control import MuteStore, VoiceMeter

    meter = VoiceMeter(MuteStore(tmp_path / "mic_muted.json"))
    meter.mic(0.9)
    state = meter.set_muted(True, by="dashboard")
    assert state["muted"] and state["mic"] == 0.0
    assert VoiceMeter(MuteStore(tmp_path / "mic_muted.json")).muted


# ---- 3.10: an interrupted turn is interrupted, not an error -------------------------------

def test_interrupted_turn_is_not_recorded_as_an_error(tmp_path):
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    from nandi.observability import TelemetryStore
    from nandi.observability.tracing import SQLiteSpanExporter, install_provider
    from nandi.orchestrator import TurnInterrupted

    store = TelemetryStore(tmp_path / "telemetry.db")
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SQLiteSpanExporter(store)))
    install_provider(provider)
    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp_path / "m.db"))
    try:
        with pytest.raises(TurnInterrupted):
            list(orch.handle_stream("hello", "s1", cancelled=lambda: True))
        tids = {r["trace_id"] for r in store._conn.execute("SELECT trace_id FROM spans")}
        turn = next(s for t in tids for s in store.trace(t) if s.name == "nandi.turn")
        assert turn.ok and turn.error is None
        assert turn.attributes["nandi.interrupted"] is True
    finally:
        orch.memory.close()
        install_provider(None)
        store.close()
