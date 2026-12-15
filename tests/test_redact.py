"""Secret redaction: what counts as a secret, what doesn't, and every place it's applied."""

from __future__ import annotations

import json
import logging

import pytest

from nandi.redact import MASK, find_secrets, has_secret, redact, redact_value

# Fake keys in real shapes (none of them work).
SECRETS = [
    ("my openai key is sk-proj-AbCdEf1234567890AbCdEf1234567890AbCd", "sk-proj-AbCdEf1234567890AbCdEf1234567890AbCd"),
    ("OPENAI_API_KEY=sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789", "sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789"),
    ("token ghp_1234567890abcdefghijABCDEFGHIJ123456 for github", "ghp_1234567890abcdefghijABCDEFGHIJ123456"),
    ("aws AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
    ("secret wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"),
    ("slack xoxb-123456789012-1234567890123-AbCdEfGhIjKlMnOpQrStUvWx", "xoxb-123456789012-1234567890123-AbCdEfGhIjKlMnOpQrStUvWx"),
    ("stripe sk_live_51H8abcdefghijklmnopqrstuv", "sk_live_51H8abcdefghijklmnopqrstuv"),
    ("google AIzaSyA1234567890abcdefghijklmnopqrstuv", "AIzaSyA1234567890abcdefghijklmnopqrstuv"),
    ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
     "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"),
    ("postgres://admin:Sup3rS3cret@db.example.com:5432/app", "Sup3rS3cret"),
    ("password = hunter2", "hunter2"),
    ('db_password: "S3cr3t!pass"', "S3cr3t!pass"),
    ("my wifi password is hunter2", "hunter2"),
    ("the OTP is 482913.", "482913"),
    ("my PIN is 4321", "4321"),
    ("hf token hf_abcdefghijklmnopqrstuvwxyzABCDEFGH", "hf_abcdefghijklmnopqrstuvwxyzABCDEFGH"),
]


@pytest.mark.parametrize("text,secret", SECRETS)
def test_secrets_are_redacted_and_the_rest_kept(text, secret):
    out = redact(text)
    assert secret not in out and MASK in out
    assert has_secret(text)
    # The words around it stay: a log line still says what happened.
    assert out.split(MASK)[0] == text.split(secret)[0]


def test_private_key_block_goes_whole():
    text = ("key:\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAA"
            "\nQyNTUxOQAAACDx\n-----END OPENSSH PRIVATE KEY-----\ndone")
    assert redact(text) == f"key:\n{MASK}\ndone"


@pytest.mark.parametrize("text", [
    "remind me to call mom at 5",
    "my password is wrong, how do I reset it?",
    "the token is ready",
    "the git commit is 2b9efb8a1c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f",
    "trace 4bf92f3577b34da6a3ce929d0e0e4736 id 550e8400-e29b-41d4-a716-446655440000",
    "model qwen2.5:7b-instruct-q4_K_M loaded from C:\\Users\\me\\AppData\\Local\\Programs\\Kiro\\Kiro.exe",
    "C:/Users/me/AppData/Local/Temp/claude/s/350611733604/scratchpad/x.py",
    "https://github.com/codeWithNitish01/OpenUltron.git and /usr/lib/python3/dist-packages/abc",
    "what's the weather in Pune",
    "",
])
def test_ordinary_text_is_untouched(text):
    assert redact(text) == text
    assert not has_secret(text)


def test_redact_value_walks_structures_and_never_raises():
    data = {"args": {"text": "password = hunter2", "n": 3}, "list": ["ok", "the OTP is 482913"], "x": None}
    out = redact_value(data)
    assert out == {"args": {"text": f"password = {MASK}", "n": 3}, "list": ["ok", f"the OTP is {MASK}"], "x": None}
    assert redact(None) is None and redact_value(5) == 5


def test_find_secrets():
    assert find_secrets("a sk-proj-AbCdEf1234567890AbCdEf1234567890AbCd b") == ["sk-proj-AbCdEf1234567890AbCdEf1234567890AbCd"]


# -- where it's applied ---------------------------------------------------------------------

def test_log_file_and_console(tmp_path, capsys):
    from nandi.logging_setup import _JsonFormatter, _RedactingFormatter
    rec = logging.makeLogRecord({"name": "t", "levelno": 20, "levelname": "INFO",
                                 "msg": "called with key %s", "args": ("sk-proj-AbCdEf1234567890AbCdEf1234567890AbCd",),
                                 "query": "password is hunter2"})
    line = json.loads(_JsonFormatter().format(rec))
    assert line["msg"] == f"called with key {MASK}" and line["query"] == f"password is {MASK}"
    console = _RedactingFormatter("%(message)s").format(rec)
    assert console == f"called with key {MASK}"


def test_audit_log(tmp_path):
    from nandi.audit import AuditLog
    audit = AuditLog(tmp_path / "a.db")
    try:
        audit.record("s", "write_document", "overwrite", {"text": "api_key = Zx9Qw8Er7Ty6Ui5Op4As3Df2Gh1Jk0Lz"},
                     "ran", True, "Wrote it: password: hunter2")
        row = audit.recent(1)[0]
        assert "Zx9Qw8" not in row["args"] and MASK in row["args"]
        assert row["message"] == f"Wrote it: password: {MASK}"
    finally:
        audit.close()


def test_conversation_memory(tmp_path):
    from nandi.memory import MemoryStore
    mem = MemoryStore(tmp_path / "m.db")
    try:
        mem.add("s", "user", "my github token is ghp_1234567890abcdefghijABCDEFGHIJ123456, set it up")
        assert mem.recent("s", 5)[0].content == f"my github token is {MASK}, set it up"
    finally:
        mem.close()


def test_long_term_memory_refuses_and_never_stores(tmp_path):
    from nandi.memory import LongTermMemory
    from nandi.memory.embeddings import HashingEmbedder
    from nandi.tools.memory_tools import NO_SECRETS, RememberTool
    ltm = LongTermMemory(tmp_path / "ltm.db", HashingEmbedder())
    try:
        tool = RememberTool(ltm)
        args = tool.match("remember that my wifi password is hunter2")
        assert tool.validate(args).message == NO_SECRETS
        assert tool.validate(tool.match("remember that I'm vegetarian")) is None
        ltm.add("the router password is hunter2")            # anything that skips the tool
        assert [h.text for h in ltm.search("router password", k=1, min_score=0)] == [f"the router password is {MASK}"]
    finally:
        ltm.close()


def test_web_never_sends_a_secret():
    from nandi.tools.web import WebSettings, WebTool
    tool = WebTool(WebSettings(enabled=True))
    bad = tool.validate({"op": "search", "query": "error 401 with key sk-proj-AbCdEf1234567890AbCdEf1234567890AbCd"})
    assert bad is not None and "won't send it" in bad.message
    assert tool.validate({"op": "search", "query": "python 401 unauthorized error"}) is None


def test_telemetry_spans():
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from nandi.observability.tracing import SQLiteSpanExporter

    class Store:
        records = []

        def add_spans(self, records):
            self.records.extend(records)

    store = Store()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SQLiteSpanExporter(store)))
    with provider.get_tracer("t").start_as_current_span("x") as sp:
        sp.set_attribute("nandi.query", "the OTP is 482913")
    assert store.records[0].attributes["nandi.query"] == f"the OTP is {MASK}"


def test_without_detect_secrets_nandis_own_patterns_still_apply(monkeypatch):
    import nandi.redact as r
    monkeypatch.setattr(r, "_library_patterns", lambda: [])
    for text in ("my openai key is sk-proj-AbCdEf1234567890AbCdEf1234567890AbCd",
                 "my wifi password is hunter2", "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"):
        assert MASK in r.redact(text)
