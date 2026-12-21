"""Whether a tried change is adopted by Nandi, proposed to you, or rejected.

Autonomy levels (``[improve] level``):

* **0**: everything is proposed to you, with the numbers.
* **1** (default): Nandi also adopts package updates in pyproject's range (tests pass, nothing
  got worse), and settings that made a quality measure better with nothing worse.
* **2**: Nandi also adopts code fixes for failures it found in its own use (tests pass,
  nothing got worse).

At any level, a change that failed the tests or made something worse is rejected (one that
was only slower is measured again in a later run first: timing is noisy), and
a candidate with an ``owner_reason`` (major or out-of-range versions, settings outside
``[improve] tunable``, code from web content) is only ever proposed.

A setting that only made Nandi faster is proposed rather than adopted: the benchmark can't
yet tell whether, say, a smaller model's conversation got worse.
"""

from __future__ import annotations

from pathlib import PurePosixPath

from .bench import METRICS, Verdict
from .store import Candidate

ADOPT, PROPOSE, REJECT, RETRY = "adopt", "propose", "reject", "retry"

# Security-critical files that autonomous self-improvement may NEVER modify or delete.
PROTECTED_FILES = frozenset({
    "config/permissions.toml",
    "nandi/tools/permissions.py",
    "nandi/audit.py",
    "nandi/redact.py",
    "nandi/improve/policy.py",
    "nandi/improve/adopt.py",
    "nandi/improve/trial.py",
    "nandi/research/fetch.py",
    "scripts/prepublish_check.py",
})
PROTECTED_PREFIXES = (".github/", ".git/")


def protected_path_reason(rel: str, *, deleted: bool = False) -> str | None:
    """Return a refusal reason if ``rel`` may not be modified/deleted by self-improvement."""
    norm = str(rel).replace("\\", "/").lstrip("./")
    p = PurePosixPath(norm)
    if not norm or p.is_absolute() or ".." in p.parts:
        return f"invalid or unsafe path {rel!r}"
    low = norm.lower()
    if low in PROTECTED_FILES or any(low.startswith(pref) for pref in PROTECTED_PREFIXES):
        return f"touches protected security/policy file ({norm})"
    if deleted and (low == "tests" or low.startswith("tests/")):
        return f"deletes test file ({norm})"
    return None


def decide(c: Candidate, verdict: Verdict, tests_ok: bool | None, level: int) -> tuple[str, str]:
    if tests_ok is False:
        return REJECT, "the tests failed with it"
    if not verdict.ok:
        worse = "; ".join(verdict.lines()[:3])
        speed_only = not verdict.missing and all(
            METRICS[ch.metric].kind == "speed" for ch in verdict.regressions)
        if speed_only and c.attempts == 0:
            # Timing varies with whatever else the PC is doing; quality measures don't.
            # Slower once is measured again in a later run; slower twice is rejected.
            return RETRY, f"{worse} (speed varies, so it is measured again later)"
        return REJECT, worse
    gain = verdict.improved("quality")
    if c.kind == "setting" and not verdict.improvements:
        return REJECT, "no measurable gain"
    if c.owner_reason:
        return PROPOSE, c.owner_reason
    if c.from_web:
        return PROPOSE, "it was written from text fetched online"
    if level <= 0:
        return PROPOSE, "level 0: Nandi only proposes"
    if c.kind == "package":
        return ADOPT, "tests pass and nothing got worse"
    if c.kind == "setting":
        if gain:
            return ADOPT, "better on " + ", ".join(ch.text() for ch in verdict.improvements)
        return PROPOSE, ("only faster (" + ", ".join(ch.text() for ch in verdict.improvements)
                         + "); a change that is only faster needs your OK")
    if c.kind == "code":
        if level >= 2 and c.origin == "diagnosis":
            return ADOPT, "it fixes a failure Nandi had; tests pass and nothing got worse"
        return PROPOSE, "code changes are adopted by Nandi only at level 2"
    return PROPOSE, f"unknown kind {c.kind}"
