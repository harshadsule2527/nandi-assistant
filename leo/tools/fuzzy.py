"""Fuzzy name matching for spoken names (apps, files).

Uses rapidfuzz when installed (``pip install -e ".[control]"``) and falls back
to the standard library's difflib otherwise.
"""

from __future__ import annotations

import difflib
import re

try:  # pragma: no cover - exercised implicitly depending on the env
    from rapidfuzz import fuzz as _fuzz
except ImportError:  # pragma: no cover
    _fuzz = None

_NON_WORD = re.compile(r"[^\w\s]+")


def normalize(text: str) -> str:
    """Lower-case, drop punctuation, collapse spaces."""
    return " ".join(_NON_WORD.sub(" ", text.lower()).split())


def score(query: str, candidate: str) -> float:
    """0-100 similarity of two (already normalized) names."""
    if not query or not candidate:
        return 0.0
    if query == candidate or query.replace(" ", "") == candidate.replace(" ", ""):
        return 100.0
    if _fuzz is not None:
        # token_set_ratio rewards "chrome" ~ "google chrome"; ratio guards against
        # very short queries matching inside long names.
        return max(_fuzz.token_set_ratio(query, candidate) * 0.95, _fuzz.ratio(query, candidate))
    q_words, c_words = set(query.split()), set(candidate.split())
    overlap = 100.0 * len(q_words & c_words) / len(q_words) if q_words else 0.0
    ratio = 100.0 * difflib.SequenceMatcher(None, query, candidate).ratio()
    return max(overlap * 0.95 if q_words <= c_words else overlap * 0.7, ratio)


def best_match(query: str, candidates, cutoff: float = 80.0) -> tuple[str, float] | None:
    """Best (candidate, score) for ``query`` at or above ``cutoff``. Ties go to
    the shorter candidate ("spotify" over "spotify widget")."""
    q = normalize(query)
    best: tuple[str, float] | None = None
    for cand in candidates:
        s = score(q, normalize(cand))
        if s < cutoff:
            continue
        if best is None or s > best[1] or (s == best[1] and len(cand) < len(best[0])):
            best = (cand, s)
    return best
