"""Text chat client (the chat fallback; voice becomes the primary client).

Default mode runs the orchestrator in-process and streams the reply as it is
produced. With ``--remote URL`` it instead calls a running Nandi service.
"""

from __future__ import annotations

import json
import sys
import urllib.request

from ..app import build_orchestrator
from ..config import load_config
from ..logging_setup import get_logger

log = get_logger("nandi.client")

_BANNER = """\
Nandi (text mode).  Commands: /exit  /clear  /help
"""


def _print_help() -> None:
    print("  /exit   quit")
    print("  /clear  forget this session's conversation")
    print("  /help   show this help")


def _run_in_process(session: str) -> None:
    config = load_config()
    orch = build_orchestrator(config)
    memory = orch.memory
    # Load the model while you type, so the first reply isn't a cold start (as voice and serve do).
    orch.start_warmup()

    print(_BANNER)
    status = getattr(orch.backend, "wait_for_startup", None)
    backend = "starting local Ollama" if status and not status(0) else orch.backend.name
    print(f"[backend: {backend}]  [tools: {', '.join(orch.registry.names())}]  [session: {session}]\n")
    try:
        while True:
            try:
                user = input("you> ").lstrip("﻿").strip()
            except (EOFError, KeyboardInterrupt):  # Ctrl+Z / Ctrl+C quits cleanly
                print()
                break
            if not user:
                continue
            if user.lower() in ("/exit", "/quit", "exit", "quit", "bye", "bye."):
                break
            if user == "/help":
                _print_help()
                continue
            if user == "/clear":
                n = memory.clear(session)
                print(f"[cleared {n} messages]\n")
                continue

            print("nandi> ", end="", flush=True)
            try:
                for chunk in orch.handle_stream(user, session):
                    sys.stdout.write(chunk)
                    sys.stdout.flush()
            except KeyboardInterrupt:  # Ctrl+C during a reply stops just that reply
                print("\n[stopped]")
            except Exception as exc:  # noqa: BLE001
                print(f"\n[error] {exc}")
            print("\n")
    finally:
        orch.close()
        print("bye.")


def _run_remote(url: str, session: str) -> None:
    from ..service.server import TOKEN_HEADER, client_token

    url = url.rstrip("/")
    token = client_token(load_config())
    if not token:
        print("[no service token found: start `nandi serve` on this machine first, "
              "or set NANDI_TOKEN to the server's data/service.token]\n")
    print(_BANNER)
    print(f"[remote: {url}]  [session: {session}]\n")
    while True:
        try:
            user = input("you> ").lstrip("﻿").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user:
            continue
        if user.lower() in ("/exit", "/quit", "exit", "quit", "bye", "bye."):
            break
        if user == "/help":
            _print_help()
            continue
        if user == "/clear":
            print("[/clear is only available in local chat; start a new --session instead]\n")
            continue
        payload = json.dumps({"message": user, "session": session}).encode("utf-8")
        req = urllib.request.Request(f"{url}/chat", data=payload,
                                     headers={"Content-Type": "application/json",
                                              TOKEN_HEADER: token}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                obj = json.loads(resp.read())
            print(f"nandi> {obj.get('reply', '')}\n")
        except Exception as exc:  # noqa: BLE001
            print(f"[error] {exc}\n")
    print("bye.")


def run_text_chat(session: str, remote: str | None = None) -> None:
    if remote:
        _run_remote(remote, session)
    else:
        _run_in_process(session)
