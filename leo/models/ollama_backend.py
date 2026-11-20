"""Local model backend backed by Ollama's HTTP API.

Uses only the standard library (urllib) so Phase 1 needs no pip installs.
Streams responses from POST /api/chat (newline-delimited JSON).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Iterator

from ..logging_setup import get_logger
from .base import Message, ModelBackend, ToolCall
from .hosts import LocalEndpoint

log = get_logger("leo.models.ollama")


class OllamaBackend(ModelBackend):
    name = "ollama"
    supports_tools = True

    def __init__(self, host: str, model: str, temperature: float = 0.7,
                 timeout: float = 120.0, keep_alive: str = "30m", num_predict: int = 0,
                 think: bool | None = None):
        self._endpoint = LocalEndpoint(host)  # "localhost" costs ~2 s per request on Windows
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.keep_alive = keep_alive  # keep the model resident so it doesn't reload each turn
        self.num_predict = num_predict  # cap reply length (tokens); 0 = unlimited
        self.think = think  # None = model default; False disables qwen3 "thinking"

    @property
    def host(self) -> str:
        return self._endpoint.url

    def available(self) -> bool:
        """True if the Ollama server responds on /api/tags."""
        try:
            req = urllib.request.Request(f"{self.host}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=3) as resp:
                return resp.status == 200
        except Exception as exc:  # noqa: BLE001 - availability probe must never raise
            log.debug("Ollama not available: %s", exc)
            return False

    def _payload(self, messages: list[dict], opts: dict) -> dict:
        model = opts.get("model", self.model)
        options = {"temperature": opts.get("temperature", self.temperature)}
        num_predict = opts.get("num_predict", self.num_predict)
        if num_predict and num_predict > 0:
            options["num_predict"] = num_predict
        if opts.get("num_ctx"):
            # Context window. A value other than the loaded one makes Ollama reload the model.
            options["num_ctx"] = int(opts["num_ctx"])
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "keep_alive": opts.get("keep_alive", self.keep_alive),
            "options": options,
        }
        if opts.get("format"):
            payload["format"] = opts["format"]  # "json" or a JSON schema (structured output)
        if self.think is not None:
            payload["think"] = self.think  # qwen3-style reasoning on/off (off = fast replies)
        return payload

    def generate(self, messages: list[Message], **opts) -> Iterator[str]:
        for item in self._stream(self._payload([m.as_dict() for m in messages], opts)):
            if isinstance(item, str):
                yield item

    def generate_with_tools(self, messages: list[dict], tools: list[dict],
                            **opts) -> Iterator[str | ToolCall]:
        payload = self._payload(messages, opts)
        payload["tools"] = tools
        yield from self._stream(payload)

    def _stream(self, payload: dict) -> Iterator[str | ToolCall]:
        model = payload["model"]
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.host}/api/chat",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                for raw in resp:
                    line = raw.decode("utf-8").strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    if obj.get("error"):
                        raise RuntimeError(f"Ollama error: {obj['error']}")
                    msg = obj.get("message", {})
                    chunk = msg.get("content", "")
                    if chunk:
                        yield chunk
                    for call in msg.get("tool_calls") or []:
                        fn = call.get("function", {})
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except ValueError:
                                args = {}
                        yield ToolCall(fn.get("name", ""), args if isinstance(args, dict) else {})
                    if obj.get("done"):
                        break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"Ollama returned {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            msg = (f"Could not reach Ollama at {self.host} ({exc}). "
                   "Install it from https://ollama.com, then run: "
                   f"ollama pull {model}")
            log.error(msg)
            raise RuntimeError(msg) from exc
