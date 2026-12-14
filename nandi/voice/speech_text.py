"""Convert model output (which may contain markdown) into clean spoken text.

Uses installed libraries (markdown-it-py + BeautifulSoup) to render markdown and
extract plain text, so TTS never reads out '*', '#', backticks or bullet dashes.
Falls back to a light symbol strip if those libraries are unavailable.
"""

from __future__ import annotations

import re

from ..logging_setup import get_logger

log = get_logger("nandi.voice.speech_text")

_SYMBOLS_RE = re.compile(r"[*_`>#]+")
_WS_RE = re.compile(r"\s+")


def to_speech(text: str) -> str:
    """Return a plain-text, speech-friendly version of (possibly markdown) text."""
    text = (text or "").strip()
    if not text:
        return text
    try:
        from bs4 import BeautifulSoup
        from markdown_it import MarkdownIt

        html = MarkdownIt().render(text)
        plain = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
        return _WS_RE.sub(" ", plain).strip()
    except Exception as exc:  # noqa: BLE001 - never let sanitising break speech
        log.debug("markdown->speech libs unavailable, using fallback: %s", exc)
        return _WS_RE.sub(" ", _SYMBOLS_RE.sub("", text)).strip()
