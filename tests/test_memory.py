"""Tests for long-term (vector) memory: embedder, store, and memory tools."""

import math
import os
import tempfile

from nandi.memory.embeddings import HashingEmbedder
from nandi.memory.vector_store import LongTermMemory
from nandi.tools.memory_tools import RecallTool, RememberTool


def test_hashing_embedder_deterministic_and_normalized():
    e = HashingEmbedder(dim=64)
    v1 = e.embed("my sister's birthday is in June")
    v2 = e.embed("my sister's birthday is in June")
    assert v1 == v2
    assert abs(math.sqrt(sum(x * x for x in v1)) - 1.0) < 1e-6


def test_ltm_add_and_semantic_search():
    with tempfile.TemporaryDirectory() as d:
        ltm = LongTermMemory(os.path.join(d, "m.db"), HashingEmbedder(dim=256))
        try:
            ltm.add("my sister's name is Mia")
            ltm.add("I prefer tea over coffee")
            hits = ltm.search("what is my sister called", k=2, min_score=0.0)
            assert hits and "Mia" in hits[0].text   # most relevant fact ranks first
        finally:
            ltm.close()


def test_remember_and_recall_tools():
    with tempfile.TemporaryDirectory() as d:
        ltm = LongTermMemory(os.path.join(d, "m.db"), HashingEmbedder(dim=256))
        try:
            remember = RememberTool(ltm)
            res = remember.run(remember.match("remember that my car is a blue Honda"))
            assert res.ok and ltm.count() == 1

            recall = RecallTool(ltm, min_score=0.0)
            out = recall.run(recall.match("what do you know about my car"))
            assert "Honda" in out.message
        finally:
            ltm.close()
