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


def _covered(word: str, words: set[str]) -> bool:
    """A spoken word is in a name when one of its words matches it, allowing a slip
    ("crome" ~ "chrome")."""
    if word in words:
        return True
    if _fuzz is not None:
        return any(_fuzz.ratio(word, w) >= 80 for w in words)
    return any(difflib.SequenceMatcher(None, word, w).ratio() >= 0.8 for w in words)


def score(query: str, candidate: str, cover_query: bool = True) -> float:
    """0-100 similarity of two (already normalized) names.

    With ``cover_query`` (finding something to open), a name that leaves out words you said
    scores lower: "news" is not a good match for "news channel", and "chrome and open news
    in chrome" is not a request for the News app. Deny lists pass ``cover_query=False``, so
    "steam client" still counts as "steam"."""
    if not query or not candidate:
        return 0.0
    if query == candidate or query.replace(" ", "") == candidate.replace(" ", ""):
        return 100.0
    q_words, c_words = set(query.split()), set(candidate.split())
    if _fuzz is not None:
        # token_set_ratio rewards "chrome" ~ "google chrome"; ratio guards against
        # very short queries matching inside long names.
        token_set = _fuzz.token_set_ratio(query, candidate) * 0.95
        ratio = float(_fuzz.ratio(query, candidate))
    else:
        overlap = 100.0 * len(q_words & c_words) / len(q_words) if q_words else 0.0
        token_set = overlap * 0.95 if q_words <= c_words else overlap * 0.7
        ratio = 100.0 * difflib.SequenceMatcher(None, query, candidate).ratio()
    if cover_query and q_words:
        coverage = sum(_covered(w, c_words) for w in q_words) / len(q_words)
        token_set *= 0.4 + 0.6 * coverage
    return max(token_set, ratio)


def best_match(query: str, candidates, cutoff: float = 80.0,
               cover_query: bool = True) -> tuple[str, float] | None:
    """Best (candidate, score) for ``query`` at or above ``cutoff``. Ties go to
    the shorter candidate ("spotify" over "spotify widget")."""
    q = normalize(query)
    best: tuple[str, float] | None = None
    for cand in candidates:
        s = score(q, normalize(cand), cover_query=cover_query)
        if s < cutoff:
            continue
        if best is None or s > best[1] or (s == best[1] and len(cand) < len(best[0])):
            best = (cand, s)
    return best
