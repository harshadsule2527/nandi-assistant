"""Smoke tests: the pipeline works end-to-end on the offline mock backend."""

import os
import tempfile

from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator import Orchestrator


def _orch(tmpdb):
    config = load_config()
    return Orchestrator(config, MockBackend(), MemoryStore(tmpdb))


def test_mock_backend_streams():
    chunks = list(MockBackend().generate([]))
    assert "".join(chunks).startswith("[mock]")


def test_orchestrator_roundtrip_and_memory():
    with tempfile.TemporaryDirectory() as d:
        db = os.path.join(d, "t.db")
        orch = _orch(db)
        reply = orch.handle("hello nandi", session="s1")
        assert reply  # got something back
        history = orch.memory.recent("s1", 10)
        roles = [m.role for m in history]
        assert roles == ["user", "assistant"]
        orch.memory.close()
