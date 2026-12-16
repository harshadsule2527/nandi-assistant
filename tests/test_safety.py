"""Regression tests for the safety fixes: strict yes/no, command chaining,
the HTTP service gate, and reminders that fire exactly once."""

import json
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from nandi.orchestrator.orchestrator import _yes_no
from nandi.service.server import TOKEN_HEADER, _make_handler, load_or_create_token
from nandi.tools.command_runner import CommandRunnerTool
from nandi.tools.permissions import Permissions
from nandi.tools.reminders import ReminderStore


@pytest.mark.parametrize("text", ["yes", "Yes.", "yeah, go ahead", "Okay!", "ok nandi", "sure, do it",
                                  "yes please", "confirm"])
def test_whole_utterance_yes(text):
    assert _yes_no(text) == "yes"


@pytest.mark.parametrize("text", ["no", "No, thanks.", "cancel", "don't do it", "never mind", "nope stop"])
def test_whole_utterance_no(text):
    assert _yes_no(text) == "no"


@pytest.mark.parametrize("text", ["haan", "Haan ji.", "haan, kar do", "Han.", "Hanji", "theek hai",
                                  "kar do na", "bilkul", "zaroor", "ho", "chalega", "हाँ", "हाँ जी।",
                                  "ठीक है", "कर दो"])
def test_hinglish_yes(text):
    assert _yes_no(text) == "yes"


@pytest.mark.parametrize("text", ["nahi", "Nahin yaar.", "mat karo", "nahi, mat karo", "rehne do", "na",
                                  "ruko", "nako", "cancel karo", "nahi karna", "नहीं", "मत करो",
                                  "रहने दो"])
def test_hinglish_no(text):
    assert _yes_no(text) == "no"


@pytest.mark.parametrize("text", ["ji", "acha", "haan nahi", "kya hai", "ho sakta hai kal",
                                  "haan, aur wo file bhi delete karo", "जी"])
def test_unclear_hinglish_is_not_an_answer(text):
    assert _yes_no(text) is None


@pytest.mark.parametrize("text", ["Okay, what about my reminders instead",
                                  "sure but first tell me what it does",
                                  "yes and also delete the other one", "no wait", "yes no", ""])
def test_anything_else_is_not_an_answer(text):
    assert _yes_no(text) is None


@pytest.mark.parametrize("cmd", ["cmd /c dir &del x.txt", "cmd /c dir&&whoami", "cmd /c dir | more",
                                 "cmd /c dir > out.txt", "cmd /c dir; whoami", "cmd /c dir $(whoami)",
                                 "cmd /c dir `whoami`", "cmd /c dir ^& whoami"])
def test_shell_metacharacters_are_rejected_anywhere(cmd):
    tool = CommandRunnerTool(Permissions({"commands": {"allow": ["cmd /c dir"]}}, Path(".")))
    assert tool.validate({"command": cmd}) is not None


def test_plain_allowed_command_still_validates():
    tool = CommandRunnerTool(Permissions({"commands": {"allow": ["cmd /c dir"]}}, Path(".")))
    assert tool.validate({"command": "cmd /c dir /b"}) is None


class _Cfg:
    def get(self, *keys, default=None):
        return default


class _Orch:
    config = _Cfg()

    class backend:
        name = "fake"

    def __init__(self):
        self.seen = []

    def handle(self, message, session):
        self.seen.append(message)
        return "done"


def _post(port, headers, body=b'{"message": "delete everything"}'):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/chat", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_service_refuses_browsers_and_unauthenticated_callers():
    orch = _Orch()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(orch, "s3cret", {"127.0.0.1", "localhost"}))
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    good = {"Content-Type": "application/json", TOKEN_HEADER: "s3cret"}
    try:
        assert _post(port, {"Content-Type": "application/json"}) == 401            # no token
        assert _post(port, {**good, TOKEN_HEADER: "wrong"}) == 401
        assert _post(port, {**good, "Origin": "https://evil.example"}) == 403       # a web page
        assert _post(port, {**good, "Host": "evil.example"}) == 403                 # DNS rebinding
        assert _post(port, {**good, "Content-Type": "text/plain"}) == 415           # no-preflight form post
        assert orch.seen == []
        assert _post(port, good) == 200
        assert orch.seen == ["delete everything"]
    finally:
        server.shutdown()
        server.server_close()


def test_token_is_created_once_and_reused():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "data" / "service.token"
        token = load_or_create_token(path)
        assert len(token) >= 32 and load_or_create_token(path) == token


def test_reminder_fires_once_and_leaves_the_list():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "nandi.db"
        a, b = ReminderStore(db), ReminderStore(db)   # two Nandi processes on one database
        try:
            rid = a.add("call mom", 1.0)
            assert [r["id"] for r in a.pending()] == [rid]
            assert a.mark_fired(rid) is True
            assert b.mark_fired(rid) is False          # the second process doesn't announce it again
            assert a.pending() == [] and b.due_now(10.0) == []
        finally:
            a.close()
            b.close()
