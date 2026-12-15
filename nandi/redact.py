"""Secret redaction: passwords, API keys, tokens and private keys never reach Nandi's logs,
audit log, conversation memory or telemetry, and never leave the PC in a web search.

What counts as a secret:

* provider keys and tokens, by their known shapes: AWS, Azure storage, GitHub, GitLab, Slack,
  Stripe, Twilio, SendGrid, Mailchimp, npm, PyPI, Discord, Telegram, IBM, Artifactory,
  Cloudant, Square, private key blocks and passwords in URLs (``user:pass@host``), from
  detect-secrets' detectors; plus current OpenAI (``sk-proj-...``), Anthropic, Google API keys
  and whole JWTs, which its patterns miss or cut short;
* ``password = ...``-style settings (``api_key: ...``, ``db_pass=...``), from detect-secrets'
  keyword detector;
* secrets said in words: "my wifi password is hunter2", "the OTP is 482913", "my PIN is 1234";
* long random tokens: 32+ characters mixing upper case, lower case and digits, with high
  entropy. Pure hex (git hashes, trace ids, UUIDs) is left alone: it's what logs are made of.

Each is replaced by ``[REDACTED]``; the words around it stay, so a log line still says what
happened. ``redact`` is fast (well under a millisecond a line) and never raises: if
detect-secrets isn't installed, Nandi's own patterns still apply.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from typing import Any

MASK = "[REDACTED]"

# Patterns detect-secrets doesn't have, or cuts short.
_OWN = [
    (re.compile(r"\bsk-(?:proj-|svcacct-|admin-|ant-(?:api|admin)\d*-)?[A-Za-z0-9_-]{20,}"), 0),  # OpenAI / Anthropic
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), 0),                                         # Google API key
    (re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}"), 0),                                        # Google OAuth token
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{10,}"), 0),  # whole JWT
    (re.compile(r"\b(?:hf_[A-Za-z0-9]{30,}|glpat-[A-Za-z0-9_-]{20,}|xox[abpors]-[A-Za-z0-9-]{10,})"), 0),
    (re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{16,})"), 1),                         # Authorization: Bearer x
    # A whole private key block (header, body, footer), or to the end if it was cut off.
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?"
                r"(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)"), 0),
]

# Secrets said in words: "my wifi password is hunter2", "the OTP is 482913".
_SPOKEN = re.compile(
    r"(?i)\b(?:password|passcode|passphrase|pass\s*word|pin(?:\s+(?:code|number))?|otp"
    r"|one[- ]time\s+(?:code|password)|verification\s+code|security\s+code|cvv|cvc"
    r"|api\s*key|secret(?:\s+key)?|access\s+(?:key|token)|auth\s+token|token)"
    r"\s*(?:is|was|=|:|-)\s*['\"“]?(?P<value>[^\s'\"”,;]{3,})"
)
# Words that follow "password is" without being one: "my password is wrong".
_NOT_SECRET = {"wrong", "incorrect", "invalid", "expired", "correct", "right", "weak", "strong",
               "too", "not", "the", "my", "your", "a", "an", "same", "different", "saved",
               "changed", "reset", "missing", "required", "empty", "blank", "set", "ready",
               "working", "stored", "case", "short", "long", "fine", "ok", "okay", "it", "that",
               "this", "there", "here", "what", "which", "where", "how", "now", "still", "also",
               "being", "been", "valid", "needed", "secure", "safe", "visible", "hidden"}

_TOKEN = re.compile(r"[A-Za-z0-9_+-]{32,}={0,2}")   # "=" only as padding: NAME=value splits
# 40 characters of base64 with a "/" or "+": an AWS secret access key and its kind.
_B64_40 = re.compile(r"(?<![A-Za-z0-9/+=])(?=[A-Za-z0-9/+]*[/+])[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])")
_HEXISH = re.compile(r"[0-9a-fA-F-]+")


@lru_cache(maxsize=1)
def _library_patterns() -> list[tuple[re.Pattern, int]]:
    """detect-secrets' provider and keyword patterns, as (pattern, group of the secret)."""
    try:
        from detect_secrets.core.plugins.util import get_mapping_from_secret_type_to_class
        from detect_secrets.plugins import keyword
        from detect_secrets.plugins.base import RegexBasedDetector
        from detect_secrets.plugins.basic_auth import BasicAuthDetector
    except ImportError:
        return []
    skip = {"IPPublicDetector", "JwtTokenDetector", "OpenAIDetector"}  # not secret / replaced above
    out: list[tuple[re.Pattern, int]] = []
    for cls in get_mapping_from_secret_type_to_class().values():
        if not issubclass(cls, RegexBasedDetector) or cls.__name__ in skip:
            continue
        for pattern in cls.denylist:
            # Most patterns are the secret itself (group 0); a password in a URL is group 1,
            # so "https://user:" stays readable.
            out.append((pattern, 1 if cls is BasicAuthDetector else 0))
    for pattern, group in keyword.CONFIG_DENYLIST_REGEX_TO_GROUP.items():
        out.append((pattern, group))     # "api_key = value" / "db_pass: value": the value
    return out


def _entropy(s: str) -> float:
    counts = Counter(s)
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _random_token(token: str) -> bool:
    return (not _HEXISH.fullmatch(token)
            and any(c.isupper() for c in token) and any(c.islower() for c in token)
            and any(c.isdigit() for c in token) and _entropy(token) >= 4.3)


_SEPARATED = re.compile(r"[\s:=\"'`]+")


def _value_only(text: str, start: int, end: int) -> tuple[int, int]:
    """Some detect-secrets patterns take in the name before the value ("key: x", "iam_key x"):
    keep the name readable, hide the last piece (the value)."""
    pieces = list(_SEPARATED.finditer(text, start, end))
    if not pieces or pieces[-1].end() >= end:
        return start, end
    value_start = pieces[-1].end()
    return (value_start, end) if end - value_start >= 8 else (start, end)


def _spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for pattern, group in _OWN:
        for m in pattern.finditer(text):
            start, end = m.span(group)
            if end > start:
                spans.append((start, end))
    for pattern, group in _library_patterns():
        for m in pattern.finditer(text):
            try:
                start, end = m.span(group)
            except IndexError:
                start, end = m.span()
            if group == 0:
                start, end = _value_only(text, start, end)
            if end > start:
                spans.append((start, end))
    for m in _SPOKEN.finditer(text):
        value = m.group("value").rstrip(".!?)")
        if value.lower() not in _NOT_SECRET and value != MASK and not value.startswith("[REDACTED"):
            start = m.start("value")
            spans.append((start, start + len(value)))
    for rx in (_TOKEN, _B64_40):
        for m in rx.finditer(text):
            if _random_token(m.group().rstrip("=")):
                spans.append(m.span())
    return spans


def find_secrets(text: str) -> list[str]:
    """The secrets in ``text`` (for tests and for refusing to send or keep them)."""
    if not text:
        return []
    return [text[a:b] for a, b in _merge(_spans(text))]


def _merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def has_secret(text: str) -> bool:
    return bool(text) and bool(_spans(text))


def redact(text: str) -> str:
    """``text`` with every secret replaced by ``[REDACTED]``. Never raises."""
    if not text or not isinstance(text, str):
        return text
    try:
        spans = _merge(_spans(text))
    except Exception:  # noqa: BLE001 - redaction must never break logging or a turn
        return text
    if not spans:
        return text
    out, last = [], 0
    for a, b in spans:
        out.append(text[last:a])
        out.append(MASK)
        last = b
    out.append(text[last:])
    return "".join(out)


def redact_value(value: Any) -> Any:
    """Strings redacted, dicts / lists / tuples walked, anything else unchanged."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(redact_value(v) for v in value)
    return value
