"""Local-only startup policy. This covers Nandi, not the Windows network stack."""

from __future__ import annotations

import os
import sys
from urllib.parse import urlsplit

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_OFF = (("web", "enabled"), ("research", "enabled"), ("improve", "enabled"),
        ("mcp", "enabled"), ("dashboard", "keep_request_text"), ("stt", "keep_turns"))
_installed = False


class PrivacyError(ValueError):
    """Configuration or command would leave the local-only boundary."""


def local_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return (url.scheme in {"http", "https"} and url.hostname in _LOOPBACK
                and url.username is None and url.port != 0 and url.path in {"", "/"}
                and not url.query and not url.fragment and "\\" not in value)
    except (ValueError, TypeError):
        return False


def apply_policy(data: dict) -> None:
    """Apply after configuration overlays. Only a TOML boolean false opts out."""
    privacy = data.setdefault("privacy", {})
    if not isinstance(privacy, dict) or not isinstance(privacy.get("local_only", True), bool):
        raise PrivacyError("[privacy] local_only must be a boolean")
    if not privacy.setdefault("local_only", True):
        return
    for section, key in _OFF:
        data.setdefault(section, {})[key] = False
    ollama = data.get("models", {}).get("ollama", {})
    for section, url in (("models.ollama.host", ollama.get("host", "http://localhost:11434")),
                         ("dashboard.service_url", data["dashboard"].get(
                             "service_url", "http://127.0.0.1:8765"))):
        if not isinstance(url, str) or not local_url(url):
            raise PrivacyError(f"{section} must be a loopback HTTP(S) origin in local-only mode")
    ics = data.get("calendar", {}).get("ics_path", "")
    if str(ics).strip().replace("\\", "/").startswith("//") or "://" in str(ics):
        raise PrivacyError("calendar.ics_path must be a local file in local-only mode")


def check_command(args) -> None:
    if args.command == "chat" and args.remote and not local_url(args.remote):
        raise PrivacyError("Local-only chat requires a loopback service URL")
    if args.command == "serve" and args.host.lower() not in _LOOPBACK:
        raise PrivacyError("Local-only service must bind to loopback")
    blocked = {"research": {"run", "apply"}, "diagnose": {"fix"},
               "improve": {"run", "adopt", "rollback", "switchover"}, "stt": {"train"}}
    if (getattr(args, "action", None) in blocked.get(args.command, ())
            or getattr(args, "keep_turns", False)):
        raise PrivacyError("That operation is disabled in local-only mode")


def _network_guard(event: str, args: tuple) -> None:
    # Audit hooks run in worker threads as well. Reject hostnames before DNS and
    # check the actual address again on connect, including proxies and redirects.
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"):
        address = args[1]
        if not isinstance(address, tuple):  # local domain sockets or connected sendmsg
            return
        host = address[0]
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
        host = args[0]
    elif event == "socket.getnameinfo":
        host = args[0][0]
    else:
        return
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    if str(host).lower() not in _LOOPBACK:
        raise PermissionError("Nandi local-only mode blocked non-loopback networking")


def activate(config) -> None:
    """Install once for the lifetime of a local-only CLI process, before ML imports."""
    global _installed
    if _installed:
        return
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      TRANSFORMERS_OFFLINE="1", OLLAMA_NO_CLOUD="1",
                      OLLAMA_HOST=config.get("models", "ollama", "host",
                                            default="http://127.0.0.1:11434"),
                      NO_PROXY="localhost,127.0.0.1,::1", UV_OFFLINE="1")
    sys.addaudithook(_network_guard)
    _installed = True


def active() -> bool:
    return _installed


def report(config) -> list[str]:
    local = config.get("privacy", "local_only")
    lines = [f"Local-only mode: {'ON' if local else 'OFF'}",
             f"Python network guard: {'loopback only' if active() else 'inactive'}"]
    lines.extend(f"{section}.{key} = {config.get(section, key)}" for section, key in _OFF)
    lines.append(f"Local app usage tracking: {config.get('usage', 'enabled', default=False)}")
    lines.append("Screen reading: " + ("one confirmation per screenshot"
                 if config.get("vision", "enabled", default=True) else "disabled"))
    lines.append("Local calendar: " + ("configured" if config.get("calendar", "ics_path") else "unset"))
    lines.append("Conversation history, memories, audit records and logs can remain on disk.")
    lines.append("Separate processes, native code and sync folders need their own isolation.")
    return lines
