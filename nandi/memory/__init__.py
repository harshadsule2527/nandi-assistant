"""Nandi memory.

Short-term: SQLite conversation history (``MemoryStore``).
Long-term: a small SQLite vector store (``LongTermMemory``) with a pluggable
embedder, for facts/preferences that persist across sessions.
"""

from .embeddings import Embedder, build_embedder
from .store import MemoryStore
from .vector_store import LongTermMemory, MemoryHit

__all__ = ["MemoryStore", "LongTermMemory", "MemoryHit", "Embedder", "build_embedder"]
