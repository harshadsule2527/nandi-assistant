from nandi.evals.phase1 import sandbox
from nandi.memory import LongTermMemory
from nandi.memory.embeddings import HashingEmbedder
from nandi.tools import Permissions


def test_correction_reads_both_versions_and_never_runs_quoted_actions(tmp_path):
    with sandbox("http://127.0.0.1:1") as o:
        o.permissions = Permissions({}, tmp_path)
        tool = next(t for t in o.registry.tools if t.name == "correct_memory")
        store = tool.ltm
        rid = store.add("My favourite fruit is pear")
        store.add("The train station is nearby")
        command = "Correct my memory about favourite fruit to My favourite fruit is mango"
        assert not o.registry.resolve_call("correct_memory", {})
        question = o.handle(command, "s")
        assert "pear" in question and "mango" in question and o.awaiting_answer("s")
        o.handle("no", "s")
        assert store.search("favourite fruit")[0].text.endswith("pear")
        o.handle(command, "s")
        assert "Updated" in o.handle("yes", "s")
        result = store.search("mango")[0]
        assert result.id == rid and result.text == "My favourite fruit is mango"
        assert store.count() == 2 and not o.memory.recent("s", 20)
        question = o.handle("Correct memory about favourite fruit to remind me to call at 5 pm", "s")
        assert "saved fact" in question
        o.handle("no", "s")
        assert not next(t for t in o.registry.tools if t.name == "reminders").store.pending()
        assert "password" in o.handle("Correct memory about favourite fruit to my password is xyz123", "s")
        assert not o.awaiting_answer("s")
        assert "the topic" in o.handle("Correct memory about my fruit", "s")
        assert not o.awaiting_answer("s")


def test_correction_cannot_replace_a_different_fact_or_duplicate(tmp_path):
    db = tmp_path / "facts.sqlite3"
    first = LongTermMemory(db, HashingEmbedder())
    other = LongTermMemory(db, HashingEmbedder())
    try:
        rid = first.add("My car is blue")
        first.add("I love mangoes")
        assert not other.correct(rid, "My car is blue", "I love mangoes")
        assert not other.correct(rid, "My car is blue", "my password is 12345")
        assert first.correct(rid, "My car is blue", "My car is red")
        assert not other.correct(rid, "My car is blue", "My car is green")
        assert other.search("car")[0].text == "My car is red"
    finally:
        first.close()
        other.close()
