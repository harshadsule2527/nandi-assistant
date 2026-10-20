"""Pluggable text embedders for long-term memory.

- HashingEmbedder: pure standard library, offline, zero-dependency. Hashes word
  and character-trigram tokens into a fixed vector. Crude but deterministic and
  always available, so long-term memory works before Ollama is installed.
- OllamaEmbedder: real semantic embeddings via a local Ollama embedding model
  (e.g. nomic-embed-text). Used automatically when available.

All embedders return L2-normalized vectors, so cosine similarity is a dot product.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import urllib.error
import urllib.request
from abc import ABC, abstractmethod

from ..logging_setup import get_logger

log = get_logger("leo.memory.embeddings")

_WORD_RE = re.compile(r"[a-z0-9]+")


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


class Embedder(ABC):
    name: str = "base"

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def embed(self, text: str) -> list[float]: ...


class HashingEmbedder(Embedder):
    name = "hashing"

    def __init__(self, dim: int = 256):
        self.dim = dim

    def available(self) -> bool:
        return True

    @staticmethod
    def _tokens(text: str) -> list[str]:
        words = _WORD_RE.findall(text.lower())
        toks: list[str] = []
        for w in words:
            toks.append(w)
            padded = f"#{w}#"
            for i in range(len(padded) - 2):
                toks.append(padded[i:i + 3])  # character trigrams
        return toks

    def _bucket(self, token: str) -> int:
        digest = hashlib.md5(token.encode("utf-8")).digest()
        return int.from_bytes(digest[:4], "big") % self.dim

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for tok in self._tokens(text):
            vec[self._bucket(tok)] += 1.0
        return _normalize(vec)


class OllamaEmbedder(Embedder):
    name = "ollama"

    def __init__(self, host: str, model: str = "nomic-embed-text", timeout: float = 8.0):
        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout

    def available(self) -> bool:
        """True only if the server is up AND the embed model is actually pulled.

        Checking model presence avoids selecting Ollama embeddings when the model
        isn't installed (which otherwise stalls on a slow load, then times out).
        """
        try:
            req = urllib.request.Request(f"{self.host}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=3) as resp:
                if resp.status != 200:
                    return False
                names = [m.get("name", "") for m in json.loads(resp.read()).get("models", [])]
            return any(n == self.model or n.split(":")[0] == self.model for n in names)
        except Exception:  # noqa: BLE001
            return False

    def embed(self, text: str) -> list[float]:
        payload = json.dumps({"model": self.model, "prompt": text}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.host}/api/embeddings", data=payload,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                obj = json.loads(resp.read())
            return _normalize([float(x) for x in obj.get("embedding", [])])
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError(
                f"Ollama embeddings failed/timed out at {self.host}. Ensure the model "
                f"is pulled (ollama pull {self.model}); on low VRAM prefer embedder=\"hashing\"."
            ) from exc


def build_embedder(config) -> Embedder:
    """Pick an embedder: configured choice, 'auto' prefers Ollama then hashing."""
    choice = config.get("memory", "ltm", "embedder", default="auto")
    host = config.get("models", "ollama", "host", default="http://localhost:11434")
    model = config.get("memory", "ltm", "embed_model", default="nomic-embed-text")

    if choice in ("ollama", "auto"):
        emb = OllamaEmbedder(host, model)
        if emb.available():
            log.info("Using Ollama embedder (%s)", model)
            return emb
        if choice == "ollama":
            log.warning("Ollama embedder requested but unavailable; using hashing embedder.")
    return HashingEmbedder()
