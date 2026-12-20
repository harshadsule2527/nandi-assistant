"""Pre-publish check: scan tracked files and git history for things that must not go public.

Looks for secrets, personal Windows paths, audio files and unresolved TODO(owner) markers.
Stdlib only. Exit codes: 0 clean, 1 findings, 2 git unavailable.

Why a built-in pattern list: nandi/redact.py needs detect-secrets and also flags
high-entropy strings, which would drown a publish check in false positives.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".m4a")
TODO_FILES = ("LICENSE", "CODE_OF_CONDUCT.md", "SECURITY.md", "README.md")
# The scanner and its tests contain the patterns on purpose.
SELF_FILES = {"scripts/prepublish_check.py"}
SELF_PREFIXES = ("tests/test_prepublish",)
# Content allow-list (exact repo-relative paths). Added 2026-12: the first real-repo run flagged
# these two files only because they hold deliberate fake secrets and path examples: nandi/redact.py
# defines the redaction patterns and tests/test_redact.py feeds them sample secrets to prove they
# are masked. Keep this list short; never add a file that could hold a real secret.
ALLOWLIST = {"nandi/redact.py", "tests/test_redact.py"}

SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})")),
    ("slack-token", re.compile(r"\bxox[abpors]-[A-Za-z0-9-]{10,}")),
    ("stripe-key", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("private-key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")),
    ("password", re.compile(r"""(?i)\bpass(?:word|wd)?\s*[:=]\s*["']?([^\s"'<>{}$%]{4,})""")),
]
PLACEHOLDER = re.compile(r"(?i)^(?:x+|\*+|\.+|changeme|example|password|secret|todo|none|null|true|false|your.*|<.*)$")
# Dots or an ellipsis character, optionally followed by closing punctuation from prose such as
# "`password = ...`;" (README.md:837 was flagged because the value captured was "...`;").
ELLIPSIS_VALUE = re.compile(r"(?:\.{2,}|\u2026)[`;,.)\]]*")
USER_PATH = re.compile(r"[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)([^\\/\s\"'<>%*{}$|:]+)")
NOT_A_NAME = {"public", "default", "all users", "default user", "user", "username", "name",
              "you", "your_name", "yourname", "me", "<user>", "<name>"}
ELLIPSIS = "..."


@dataclass(frozen=True)
class Finding:
    kind: str       # secret:<type>, personal-path, audio-file, todo-owner
    path: str
    line: int       # 0 when not tied to a line
    excerpt: str    # first 4 chars of the match, rest hidden

    @property
    def is_secret(self) -> bool:
        return self.kind.startswith("secret")


class GitUnavailable(RuntimeError):
    pass


def _redact(text: str) -> str:
    return text[:4] + ELLIPSIS


def _git(repo: Path, *args: str) -> bytes:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    except (OSError, ValueError) as exc:
        raise GitUnavailable(str(exc)) from exc
    if proc.returncode != 0:
        raise GitUnavailable(proc.stderr.decode("utf-8", "replace").strip() or "git failed")
    return proc.stdout


def _skip(path: str) -> bool:
    p = path.replace("\\", "/")
    return p in SELF_FILES or p in ALLOWLIST or p.startswith(SELF_PREFIXES)


def _scan_line(text: str, path: str, lineno: int) -> list[Finding]:
    out: list[Finding] = []
    for name, pat in SECRET_PATTERNS:
        for m in pat.finditer(text):
            value = m.group(1) if m.groups() else m.group(0)
            if name == "password" and (PLACEHOLDER.match(value) or ELLIPSIS_VALUE.fullmatch(value)):
                continue
            out.append(Finding(f"secret:{name}", path, lineno, _redact(value)))
    for m in USER_PATH.finditer(text):
        if m.group(1).lower() not in NOT_A_NAME:
            out.append(Finding("personal-path", path, lineno, _redact(m.group(0))))
    return out


def scan(repo: str | Path = ".") -> list[Finding]:
    """Return all findings for the repository at `repo`. Raises GitUnavailable."""
    repo = Path(repo)
    found: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()

    def add(f: Finding, dedupe: bool = False) -> None:
        key = (f.kind, f.path, f.excerpt)
        if dedupe and key in seen:
            return
        seen.add(key)
        found.append(f)

    tracked = [p for p in _git(repo, "ls-files", "-z").decode("utf-8", "replace").split("\0") if p]
    for rel in tracked:
        if rel.lower().endswith(AUDIO_EXTS):
            add(Finding("audio-file", rel, 0, _redact(Path(rel).name)))
        if _skip(rel):
            continue
        try:
            data = (repo / rel).read_bytes()
        except OSError:
            continue
        if b"\0" in data[:8192]:
            continue  # binary
        text = data.decode("utf-8", "replace")
        for n, line in enumerate(text.splitlines(), 1):
            for f in _scan_line(line, rel, n):
                add(f)
            if rel in TODO_FILES and "TODO(owner)" in line:
                add(Finding("todo-owner", rel, n, _redact(line.strip())))

    # History: audio files ever committed.
    names = _git(repo, "log", "--all", "--name-only", "--pretty=format:", "-z").decode("utf-8", "replace")
    for rel in sorted({p.strip("\n") for p in names.split("\0") if p.strip("\n")}):
        if rel.lower().endswith(AUDIO_EXTS):
            add(Finding("audio-file", rel, 0, _redact(Path(rel).name) + " (history)"), dedupe=True)

    # History: added lines in every patch.
    log = _git(repo, "log", "-p", "--all", "--no-color", "--no-ext-diff", "--pretty=format:")
    path, lineno = "", 0
    for raw in log.decode("utf-8", "replace").splitlines():
        if raw.startswith("+++ "):
            path = raw[4:].strip()
            path = path[2:] if path.startswith("b/") else path
        elif raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            lineno = int(m.group(1)) - 1 if m else 0
        elif raw.startswith("+"):
            lineno += 1
            if not path or path == "/dev/null" or _skip(path):
                continue
            for f in _scan_line(raw[1:], path, lineno):
                add(Finding(f.kind, f.path, f.line, f.excerpt), dedupe=True)
        elif not raw.startswith("-"):
            lineno += 1
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check a repo is safe to publish.")
    ap.add_argument("--repo", default=".", help="repository path (default: current directory)")
    args = ap.parse_args(argv)
    try:
        findings = scan(args.repo)
    except GitUnavailable as exc:
        print(f"prepublish_check: cannot run git: {exc}", file=sys.stderr)
        return 2
    for f in findings:
        print(f"{f.kind}\t{f.path}:{f.line}\t{f.excerpt}")
    if not findings:
        print("prepublish_check: clean")
        return 0
    print(f"prepublish_check: {len(findings)} finding(s)")
    if any(f.is_secret for f in findings):
        print("A secret was found. Rotate the secret first; rewriting history does not undo exposure.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
