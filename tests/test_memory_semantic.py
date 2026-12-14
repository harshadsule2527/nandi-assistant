"""Long-term memory: de-duplication, forgetting, re-embedding, semantic recall."""

import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path

import pytest

from nandi.memory.embeddings import Embedder, FastEmbedEmbedder, HashingEmbedder
from nandi.memory.vector_store import LongTermMemory
from nandi.tools.memory_tools import ForgetTool, RememberTool

_MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "fastembed"


class _OtherEmbedder(HashingEmbedder):
    name = "other"


@pytest.fixture
def db():
    with tempfile.TemporaryDirectory() as d:
        yield os.path.join(d, "m.db")


def test_saving_the_same_fact_twice_keeps_one_copy(db):
    ltm = LongTermMemory(db, HashingEmbedder())
    try:
        first = ltm.add("my car is a blue Honda")
        assert ltm.add("My car is a blue Honda.") == first
        assert ltm.count() == 1
        ltm.add("I prefer tea over coffee")
        assert ltm.count() == 2
    finally:
        ltm.close()


def test_forget_removes_the_best_match_and_says_what_it_was(db):
    ltm = LongTermMemory(db, HashingEmbedder())
    try:
        ltm.add("my car is a blue Honda")
        ltm.add("I prefer tea over coffee")
        forget = ForgetTool(ltm)
        args = forget.match("forget that my car is a blue Honda")
        assert args and forget.validate(args) is None
        res = forget.run(args)
        assert res.ok and "blue Honda" in res.message and ltm.count() == 1
        assert forget.validate({"topic": "quantum chromodynamics"}) is not None
    finally:
        ltm.close()


@pytest.mark.parametrize("text", ["forget it", "forget that", "Forget about it.", "don't forget to call mom"])
def test_conversational_forget_is_not_a_request(text):
    assert ForgetTool(None).match(text) is None


def test_forget_is_claimed_before_remember():
    from nandi.tools import ToolRegistry
    registry = ToolRegistry([ForgetTool(None), RememberTool(None)])
    assert registry.dispatch("forget about my car")[0].name == "forget"
    assert registry.dispatch("remember that my car is red")[0].name == "remember"


def test_switching_embedder_re_embeds_old_memories(db):
    conn = sqlite3.connect(db)   # a database written by the old JSON-vector format
    conn.executescript(LongTermMemory._SCHEMA)
    old = HashingEmbedder()
    conn.execute("INSERT INTO ltm (text, meta, embedder, vec, ts) VALUES (?, '{}', 'hashing', ?, ?)",
                 ("my sister's name is Mia", json.dumps(old.embed("my sister's name is Mia")), time.time()))
    conn.commit()
    conn.close()

    same = LongTermMemory(db, HashingEmbedder())     # same embedder: old JSON rows still searchable
    try:
        assert same.search("sister name", min_score=0.0)[0].text.endswith("Mia")
    finally:
        same.close()

    ltm = LongTermMemory(db, _OtherEmbedder())       # different embedder: re-embedded on start
    try:
        assert ltm.search("my sister's name", min_score=0.0)[0].text.endswith("Mia")
        assert ltm.reindex() == 0
    finally:
        ltm.close()


def test_python_scan_matches_sqlite_vec(db):
    ltm = LongTermMemory(db, HashingEmbedder())
    try:
        for fact in ("my sister's name is Mia", "I prefer tea over coffee", "my car is a blue Honda"):
            ltm.add(fact)
        with_ext = [(h.id, round(h.score, 4)) for h in ltm.search("blue car", k=3, min_score=0.0)]
        ltm._vec = False
        assert [(h.id, round(h.score, 4)) for h in ltm.search("blue car", k=3, min_score=0.0)] == with_ext
    finally:
        ltm.close()


@pytest.mark.skipif(not (FastEmbedEmbedder().available() and _MODEL_DIR.exists()),
                    reason="fastembed model not installed")
def test_semantic_recall_matches_meaning_not_spelling(db):
    ltm = LongTermMemory(db, FastEmbedEmbedder(cache_dir=_MODEL_DIR))
    try:
        ltm.add("my sister's name is Mia")
        ltm.add("I am allergic to peanuts")
        ltm.add("my car is a blue Honda")
        assert ltm.search("which vehicle do I drive")[0].text == "my car is a blue Honda"
        assert ltm.search("can I eat a snickers bar")[0].text == "I am allergic to peanuts"
        assert ltm.search("what is the capital of France") == []      # nothing relevant
        ltm.add("The user's sister is called Mia")                    # a rephrasing, not a new fact
        assert ltm.count() == 3
    finally:
        ltm.close()


def test_embedder_interface_defaults():
    class _E(Embedder):
        def available(self): return True
        def embed(self, text): return [1.0]
    assert _E().embed_query("x") == [1.0]
