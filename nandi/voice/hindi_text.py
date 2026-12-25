"""Approximate Roman pronunciation for the English voice and cross-script name checks.

Never replace the stored spelling with a transliteration or use it to select a contact.
"""
from __future__ import annotations

import re
import unicodedata

_LETTERS = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
                    "k kh g gh ng ch chh j jh ny t th d dh n t th d dh n p ph b bh m y r l v sh sh s h".split(),
                    strict=True))
_VOWELS = dict(zip("अआइईउऊऋएऐओऔऑ", "a aa i ee u oo ri e ai o au o".split(), strict=True))
_SIGNS = dict(zip("ािीुूृेैोौॉ", "aa i ee u oo ri e ai o au o".split(), strict=True))
_SIGNS["्"] = ""
_LOANS = {"मम्मी": "Mummy", "लियो": "Leo", "लीओ": "Leo",
          "फोन": "phone", "फ़ोन": "phone", "कॉल": "call", "ईमेल": "email",
          "मैसेज": "message", "मीटिंग": "meeting", "बिल": "bill", "ऑफिस": "office"}


def _word(match: re.Match) -> str:
    word = unicodedata.normalize("NFC", match[0])
    if word in _LOANS:
        return _LOANS[word]
    result = []
    for i, ch in enumerate(word):
        if ch in _LETTERS:
            result.append(_LETTERS[ch])
            nxt = word[i + 1:i + 2]
            if nxt and nxt not in _SIGNS and nxt != "़":
                result.append("a")
        elif ch in _SIGNS:
            result.append(_SIGNS[ch])
        elif ch in _VOWELS:
            result.append(_VOWELS[ch])
        elif ch in ("ं", "ँ"):
            result.append("n")
        elif ch == "़" and result:
            result[-1] = {"ph": "f", "j": "z", "k": "q", "d": "r", "dh": "rh"}.get(result[-1], result[-1])
        elif ch == "ः":
            result.append("h")
        else:
            result.append(ch)
    return "".join(result)


def pronunciation(text: str) -> str:
    return re.sub(r"[\u0900-\u0963]+", _word, text.translate(str.maketrans("०१२३४५६७८९", "0123456789")))


def name_key(name: str) -> str:
    """Conservative comparison. A disagreement asks for a repeat, never a fuzzy replacement."""
    return re.sub(r"aa|ee|oo", lambda m: {"aa": "a", "ee": "i", "oo": "u"}[m[0]],
                  pronunciation(name).casefold())
