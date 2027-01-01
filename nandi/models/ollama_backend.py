"""Local model backend backed by Ollama's HTTP API.

Uses only the standard library (urllib) so Phase 1 needs no pip installs.
Streams responses from POST /api/chat (newline-delimited JSON).
"""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
from typing import Iterator

from ..logging_setup import get_logger
from .. import privacy
from ..observability import set_attributes
from .base import Message, ModelBackend, ToolCall
from .hosts import LocalEndpoint

log = get_logger("nandi.models.ollama")
_ORIG_URLOPEN = urllib.request.urlopen


def is_cloud_model(name: str | None) -> bool:
    """True for Ollama cloud models ("glm-5.3-flash:cloud", "gpt-oss:120b-cloud"): they run
    on Ollama's servers, so prompts sent to them leave this machine."""
    name = (name or "").strip().lower()
    name = name.removesuffix(":latest")
    return name.endswith("-cloud") or (":" in name and name.split(":", 1)[1].endswith("cloud"))


def require_local_model(host: str, model: str) -> None:
    """Check the resolved model, including aliases, before sending any user content."""
    if is_cloud_model(model):
        raise RuntimeError("Cloud models are disabled.")
    if not privacy.active():
        return
    if not privacy.local_url(host):
        raise RuntimeError("Ollama must run on loopback.")
    request = urllib.request.Request(
        host.rstrip("/") + "/api/show", data=json.dumps({"model": model}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=5) as response:
            info = json.load(response)
    except (OSError, ValueError) as exc:
        raise RuntimeError("Could not verify local Ollama model. Check the installed weights.") from exc
    if (not isinstance(info, dict) or info.get("remote_host") or info.get("remote_model")
            or not info.get("model_info")):
        raise RuntimeError("Ollama did not identify local model weights. Request blocked.")


# What Ollama says when a model doesn't fit the memory it was given.
_OUT_OF_MEMORY = re.compile(r"out of memory|cudaMalloc|unable to allocate|failed to allocate"
                            r"|requires more .*memory|insufficient memory", re.IGNORECASE)


class OllamaBackend(ModelBackend):
    name = "ollama"
    supports_tools = True

    def __init__(self, host: str, model: str, temperature: float = 0.7,
                 timeout: float = 120.0, keep_alive: str = "30m", num_predict: int = 0,
                 think: bool | None = None, num_ctx: int = 0, num_gpu: int = 0,
                 sticky_gpu_fallback: bool = True):
        self._endpoint = LocalEndpoint(host)  # "localhost" costs ~2 s per request on Windows
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.keep_alive = keep_alive  # keep the model resident so it doesn't reload each turn
        self.num_predict = num_predict  # cap reply length (tokens); 0 = unlimited
        self.think = think  # None = model default; False disables qwen3 "thinking"
        self.num_ctx = int(num_ctx or 0)  # context window in tokens; 0 = Ollama's default (4096)
        # Layers of THIS model to put on the GPU (99 = all); 0 = Ollama decides. Ollama plans
        # with a cautious free-memory estimate and can leave layers on the CPU that would fit,
        # which more than halves the writing speed. Never applied to another model (the heavy
        # one doesn't fit a small GPU), and dropped for the session if a load runs out of memory
        # (``sticky_gpu_fallback``; False = only for that request, and all on the GPU is tried
        # again next time: the screen-reading model, which is useless at Ollama's split).
        self.num_gpu = int(num_gpu or 0)
        self.sticky_gpu_fallback = sticky_gpu_fallback

    @property
    def host(self) -> str:
        return self._endpoint.url

    def _urlopen(self, req: urllib.request.Request, timeout: float):
        """Open ``req`` without inheriting OS/env HTTP proxies for local Ollama endpoints."""
        if urllib.request.urlopen is not _ORIG_URLOPEN:
            return urllib.request.urlopen(req, timeout=timeout)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=timeout)

    def available(self) -> bool:
        """True if the Ollama server responds on /api/tags."""
        try:
            req = urllib.request.Request(f"{self.host}/api/tags", method="GET")
            with self._urlopen(req, timeout=3) as resp:
                return resp.status == 200
        except Exception as exc:  # noqa: BLE001 - availability probe must never raise
            log.debug("Ollama not available: %s", exc)
            return False

    def _get_json(self, path: str, timeout: float = 3) -> dict:
        with self._urlopen(urllib.request.Request(f"{self.host}{path}", method="GET"),
                           timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    @staticmethod
    def _names(models: list[dict]) -> set[str]:
        out = set()
        for m in models:
            for key in ("name", "model"):
                name = m.get(key)
                if name:
                    out.add(name)
                    if name.endswith(":latest"):
                        out.add(name.removesuffix(":latest"))  # "llama3" == "llama3:latest"
        return out

    def has_model(self, name: str) -> bool:
        """True if ``name`` is pulled on this Ollama server (False if it can't be reached)."""
        try:
            return name in self._names(self._get_json("/api/tags").get("models", []))
        except Exception as exc:  # noqa: BLE001
            log.debug("could not list Ollama models: %s", exc)
            return False

    def loaded_models(self) -> set[str]:
        """Models currently loaded in memory (Ollama's /api/ps)."""
        try:
            return self._names(self._get_json("/api/ps").get("models", []))
        except Exception as exc:  # noqa: BLE001
            log.debug("could not list loaded Ollama models: %s", exc)
            return set()

    def can_reuse_alternate(self, name: str) -> bool:
        """A different context window can force a reload even when the weights are resident."""
        try:
            models = self._get_json("/api/ps", timeout=0.25)["models"]
            if self.model in self._names(models):
                return False
            return any(name in self._names([m]) and m.get("context_length") == self.num_ctx
                       and self.num_ctx > 0 for m in models)
        except (KeyError, TypeError, ValueError, AttributeError, OSError, http.client.HTTPException):
            return False

    def unload(self, name: str, wait_secs: float = 15.0, sleep=time.sleep) -> bool:
        """Unload one model (``keep_alive: 0``) and wait until /api/ps no longer lists it.
        Returns True if it was loaded. Raises if it won't go within ``wait_secs``."""
        if name not in self._names(self._get_json("/api/ps").get("models", [])):
            return False
        body = json.dumps({"model": name, "keep_alive": 0}).encode("utf-8")
        req = urllib.request.Request(f"{self.host}/api/generate", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        with self._urlopen(req, timeout=30) as resp:
            resp.read()
        deadline = time.monotonic() + wait_secs
        while name in self._names(self._get_json("/api/ps").get("models", [])):
            if time.monotonic() > deadline:
                raise RuntimeError(f"Ollama still holds {name} after {wait_secs:.0f} s")
            sleep(0.25)
        return True

    def unload_all(self, wait_secs: float = 15.0, sleep=time.sleep) -> list[str]:
        """Unload every model Ollama holds in memory (``keep_alive: 0``, Ollama's documented
        way), freeing the GPU for something else, such as ``nandi stt train``. Waits until
        /api/ps is empty; returns the names that were loaded. Raises if any won't go."""
        loaded = [m.get("name") or m.get("model") for m in self._get_json("/api/ps").get("models", [])]
        for name in filter(None, loaded):
            body = json.dumps({"model": name, "keep_alive": 0}).encode("utf-8")
            req = urllib.request.Request(f"{self.host}/api/generate", data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
            with self._urlopen(req, timeout=30) as resp:
                resp.read()
        deadline = time.monotonic() + wait_secs
        while self._get_json("/api/ps").get("models"):
            if time.monotonic() > deadline:
                raise RuntimeError(f"Ollama still holds {', '.join(self.loaded_models())} after "
                                   f"{wait_secs:.0f} s")
            sleep(0.5)
        return [n for n in loaded if n]

    def _payload(self, messages: list[dict], opts: dict) -> dict:
        model = opts.get("model", self.model)
        options = {"temperature": opts.get("temperature", self.temperature)}
        num_predict = opts.get("num_predict", self.num_predict)
        if num_predict and num_predict > 0:
            options["num_predict"] = num_predict
        num_ctx = opts.get("num_ctx") or self.num_ctx
        if num_ctx:
            # Context window. A value other than the loaded one makes Ollama reload the model,
            # so every caller of the same model passes the same one.
            options["num_ctx"] = int(num_ctx)
        if self.num_gpu and model == self.model:
            options["num_gpu"] = self.num_gpu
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

    def chat(self, messages: list[dict], **opts) -> Iterator[str]:
        """Stream the reply to raw Ollama chat messages: dicts, so a message can carry
        ``"images": [<base64>]`` for a vision model (see ``nandi.tools.screen_read``)."""
        for item in self._stream(self._payload(messages, opts)):
            if isinstance(item, str):
                yield item

    def generate_with_tools(self, messages: list[dict], tools: list[dict],
                            **opts) -> Iterator[str | ToolCall]:
        payload = self._payload(messages, opts)
        payload["tools"] = tools
        yield from self._stream(payload)

    def _stream(self, payload: dict) -> Iterator[str | ToolCall]:
        """One request; if forcing every layer onto the GPU made the load run out of memory (a
        game or another model holding GPU memory), again with Ollama's own split, and from then
        on without forcing."""
        started = False
        try:
            for item in self._stream_once(payload):
                started = True
                yield item
        except RuntimeError as exc:
            if started or "num_gpu" not in payload["options"] or not _OUT_OF_MEMORY.search(str(exc)):
                raise
            # A failed multimodal request can echo its question or image in the error body.
            detail = "memory limit" if any(m.get("images") for m in payload["messages"]) else str(exc)[:160]
            log.warning("all of %s didn't fit on the GPU (%s): letting Ollama decide how much "
                        "goes on it %s", payload["model"], detail,
                        "for the rest of this session" if self.sticky_gpu_fallback else "this time")
            if self.sticky_gpu_fallback:
                self.num_gpu = 0
            retry = {**payload, "options": {k: v for k, v in payload["options"].items() if k != "num_gpu"}}
            yield from self._stream_once(retry)

    def _stream_once(self, payload: dict) -> Iterator[str | ToolCall]:
        model = payload["model"]
        require_local_model(self.host, model)
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.host}/api/chat",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._urlopen(req, timeout=self.timeout) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError as exc:
                        raise RuntimeError(f"Malformed JSON from Ollama: {line[:160]}") from exc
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
                        _record_usage(obj)
                        break
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read(4096).decode("utf-8", "replace")
            finally:
                exc.close()
            raise RuntimeError(f"Ollama returned {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            msg = (f"Could not reach Ollama at {self.host} ({exc}). "
                   "Install it from https://ollama.com, then run: "
                   f"ollama pull {model}")
            log.error(msg)
            raise RuntimeError(msg) from exc


def _record_usage(done: dict) -> None:
    """Token counts and speed from Ollama's last chunk, on the current ``nandi.model`` span
    (the dashboard's model view). Ollama reports durations in nanoseconds."""
    tokens_in, tokens_out = done.get("prompt_eval_count"), done.get("eval_count")
    eval_ns, load_ns = done.get("eval_duration") or 0, done.get("load_duration") or 0
    attrs = {"nandi.tokens.in": tokens_in, "nandi.tokens.out": tokens_out}
    if tokens_out and eval_ns:
        attrs["nandi.tokens_per_sec"] = round(tokens_out / (eval_ns / 1e9), 1)
    if load_ns:
        attrs["nandi.load_ms"] = round(load_ns / 1e6, 1)
    set_attributes(**attrs)
