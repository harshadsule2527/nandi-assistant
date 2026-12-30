"""Optional CPU similarity scores for already approved, redacted document passages."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re
import threading

from .. import privacy
from ..memory.embeddings import FastEmbedEmbedder
from ..redact import MASK


_MODEL = "BAAI/bge-small-en-v1.5"
# Bound cold inference on a voice turn. Keep whole files and search the rest lexically.
_MAX_PASSAGES = 512
_MAX_CHARS = 96_000
_FALLBACK = " Semantic search unavailable. Used keywords only."


def _candidates(sources):
    texts = {}
    remaining = _MAX_CHARS
    skipped = 0
    for _, units in sorted(sources, key=lambda item: len(item[1])):
        new = dict.fromkeys(text for _, text in units
                            if text not in texts and MASK not in text and re.search("[a-zA-Z]{2}", text))
        size = sum(map(len, new))
        if size > remaining or len(texts) + len(new) > _MAX_PASSAGES:
            skipped += 1
            continue
        texts.update(new)
        remaining -= size
    return list(texts), skipped


class DocumentSearch:
    """One in-memory vector cache per assistant. No document text, queries or database writes."""

    def __init__(self, config, embedder=None):
        self.enabled = (config.get("privacy", "local_only") is True
                        and config.get("documents", "semantic_search", default=True) is True)
        self.cache_dir = config.resolve_path("models/fastembed")
        # Never delegate document text to a configured Ollama, plugin or hashing embedder.
        if (type(embedder) is FastEmbedEmbedder and embedder.model == _MODEL
                and embedder.cache_dir and Path(embedder.cache_dir) == self.cache_dir):
            self.encoder = embedder
        else:
            self.encoder = FastEmbedEmbedder(model=_MODEL, cache_dir=self.cache_dir)
        self._lock = threading.Lock()
        self._key = None
        self._vectors = ()

    def clear(self):
        with self._lock:
            self._key = None
            self._vectors = ()

    def scores(self, session, revision, query, sources):
        # FastEmbed's local_files_only branch requires the process network guard.
        if not self.enabled or not privacy.active() or not sources:
            return {}, ""
        if not re.search("[a-zA-Z]{2}", query) or re.search(r"[\u0900-\u097f]", query):
            return {}, ""
        texts, skipped = _candidates(sources)
        notice = (f" Used keywords only for {skipped} large or additional "
                  f"file{'s' if skipped != 1 else ''}." if skipped else "")
        if not texts:
            return {}, notice
        try:
            if not any(self.cache_dir.glob("models--*")):
                return {}, _FALLBACK
            key = (session, revision, tuple(hashlib.sha256(t.encode()).digest() for t in texts))
            with self._lock:
                q = self.encoder.embed_query(query)
                vectors = self._vectors if key == self._key else tuple(self.encoder.embed_passages(texts))
                # FastEmbed returns L2-normalized vectors. Never cache a malformed batch.
                scores = {text: math.fsum(a * float(b) for a, b in zip(q, vector, strict=True))
                          for text, vector in zip(texts, vectors, strict=True)}
                if not q or not all(math.isfinite(s) and abs(s) <= 1.001 for s in scores.values()):
                    return {}, _FALLBACK
                self._vectors, self._key = vectors, key
            return scores, notice
        except Exception:
            # Optional model dependencies and inference can fail. Errors may contain private text.
            return {}, _FALLBACK
