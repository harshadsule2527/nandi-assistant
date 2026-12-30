"""Pluggable text embedders for long-term memory.

- FastEmbedEmbedder: real semantic embeddings from a small ONNX model
  (default BAAI/bge-small-en-v1.5, ~70 MB) that runs on the CPU in a few
  milliseconds, so it never competes with the chat model for VRAM. Needs
  ``pip install -e ".[memory]"``; the model is downloaded once into
  ``models/fastembed`` and loaded from disk afterwards.
- HashingEmbedder: pure standard library, offline, zero-dependency. Hashes word
  and character-trigram tokens into a fixed vector. It matches on spelling,
  not meaning, but is always available.
- OllamaEmbedder: embeddings from a local Ollama model (uses VRAM).

All embedders return L2-normalized vectors, so cosine similarity is a dot
product. Similarity scales differ per model, so each embedder carries its own
thresholds: ``recall_floor`` (below this a memory is not relevant) and
``duplicate_floor`` (at or above this two facts say the same thing).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path

from ..logging_setup import get_logger
from ..models.hosts import LocalEndpoint

log = get_logger("nandi.memory.embeddings")

_WORD_RE = re.compile(r"[a-z0-9]+")


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


class Embedder(ABC):
    name: str = "base"
    recall_floor: float = 0.15
    duplicate_floor: float = 0.9

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def embed(self, text: str) -> list[float]:
        """Embed a fact being stored."""

    def embed_query(self, text: str) -> list[float]:
        """Embed a question being looked up (some models treat these differently)."""
        return self.embed(text)


class HashingEmbedder(Embedder):
    name = "hashing"
    recall_floor = 0.15
    duplicate_floor = 0.9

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


class FastEmbedEmbedder(Embedder):
    """Semantic embeddings on the CPU via the ``fastembed`` library."""

    # Calibrated for bge-small-en-v1.5, whose cosine scores sit high: unrelated
    # text scores about 0.40-0.60, a relevant fact 0.66+, a rephrasing 0.90+.
    recall_floor = 0.62
    duplicate_floor = 0.9

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5", cache_dir: str | Path | None = None):
        self.model = model
        self.name = f"fastembed:{model}"
        self.cache_dir = str(cache_dir) if cache_dir else None
        self._engine = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        try:
            import fastembed  # noqa: F401
            return True
        except ImportError:
            return False

    def _load(self):
        from .. import privacy
        with self._lock:
            if self._engine is None:
                from fastembed import TextEmbedding
                kwargs = dict(model_name=self.model, cache_dir=self.cache_dir,
                              providers=["CPUExecutionProvider"])
                cached = bool(self.cache_dir) and any(Path(self.cache_dir).glob("models--*"))
                if privacy.active():
                    self._engine = TextEmbedding(local_files_only=True, **kwargs)
                elif cached:  # already downloaded: load from disk without touching the network
                    try:
                        self._engine = TextEmbedding(local_files_only=True, **kwargs)
                    except Exception:  # noqa: BLE001 - incomplete cache: fetch again below
                        log.warning("cached embedding model unusable; downloading again")
                if self._engine is None:
                    log.info("downloading embedding model %s (one time)", self.model)
                    self._engine = TextEmbedding(**kwargs)
            return self._engine

    def embed(self, text: str) -> list[float]:
        return [float(x) for x in next(iter(self._load().passage_embed([text])))]

    def embed_passages(self, texts: list[str]):
        """Batch local passages without storing them in long-term memory."""
        return self._load().passage_embed(texts, batch_size=16)

    def embed_query(self, text: str) -> list[float]:
        return [float(x) for x in next(iter(self._load().query_embed([text])))]


class OllamaEmbedder(Embedder):
    name = "ollama"
    recall_floor = 0.5
    duplicate_floor = 0.9

    def __init__(self, host: str, model: str = "nomic-embed-text", timeout: float = 8.0):
        self._endpoint = LocalEndpoint(host)
        self.model = model
        self.name = f"ollama:{model}"
        self.timeout = timeout

    @property
    def host(self) -> str:
        return self._endpoint.url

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
        from ..models.ollama_backend import require_local_model
        require_local_model(self.host, self.model)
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
                f"is pulled (ollama pull {self.model}); on low VRAM prefer embedder=\"auto\"."
            ) from exc


def build_embedder(config) -> Embedder:
    """Pick an embedder. ``auto`` = fastembed when installed, else hashing."""
    choice = str(config.get("memory", "ltm", "embedder", default="auto")).lower()

    if choice == "ollama":
        host = config.get("models", "ollama", "host", default="http://localhost:11434")
        emb = OllamaEmbedder(host, config.get("memory", "ltm", "embed_model", default="nomic-embed-text"))
        if emb.available():
            log.info("Using Ollama embedder (%s)", emb.model)
            return emb
        log.warning("Ollama embedder requested but unavailable; falling back.")
        choice = "auto"

    if choice in ("auto", "fastembed"):
        fast = FastEmbedEmbedder(
            model=config.get("memory", "ltm", "fastembed_model", default="BAAI/bge-small-en-v1.5"),
            cache_dir=config.resolve_path("models/fastembed"),
        )
        if fast.available():
            log.info("Using fastembed embedder (%s)", fast.model)
            return fast
        if choice == "fastembed":
            log.warning("fastembed isn't installed (pip install -e \".[memory]\"); using hashing embedder.")
    return HashingEmbedder()
