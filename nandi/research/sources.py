"""What the research agent watches, and how it spots something new.

* **Nandi's own packages** (``[research] packages = "auto"``: every dependency in
  pyproject.toml that is installed). For each one PyPI says whether a newer release is
  out; when it is, the release notes since your version come from the project's GitHub
  releases feed. The finding notes which of Nandi's files import the package.
* **Feeds** (``[research] feeds``): any RSS or Atom feed, such as Ollama's or Aider's
  GitHub releases. New entries become findings.

Everything fetched here is untrusted text from the internet; it is only ever summarised
by the local model and shown to you, never acted on.
"""

from __future__ import annotations

import calendar
import html
import importlib.metadata as md
import re
import time
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..logging_setup import get_logger
from .fetch import Fetcher, OnlinePolicyError

log = get_logger("nandi.research.sources")

MAX_NOTES_CHARS = 4000
_GITHUB_REPO = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+)", re.IGNORECASE)
_VERSION_IN = re.compile(r"v?(\d+(?:\.\d+)+(?:[.-]?(?:a|b|rc|post|dev)\.?\d+)?)", re.IGNORECASE)


@dataclass
class Finding:
    """One new thing found online."""
    key: str                      # unique: "pypi:<name>:<version>" or "feed:<entry id>"
    kind: str                     # package | feed
    title: str
    url: str
    content: str = ""             # release notes / entry text (untrusted), trimmed
    published: float | None = None
    package: str | None = None
    installed: str | None = None
    latest: str | None = None
    allowed_by_pyproject: bool = True   # does pyproject's version range admit `latest`?
    requirement: str = ""         # the pyproject requirement, e.g. "livekit>=1.0,<2"
    used_in: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def to_text(markup: str, limit: int = MAX_NOTES_CHARS) -> str:
    """Release-note HTML or Markdown -> plain text, trimmed."""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", markup or "", flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>|</(p|li|h\d|div|tr)>", "\n", text, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " [...]"


# -- packages -----------------------------------------------------------------------


def pyproject_requirements(pyproject: Path) -> dict[str, str]:
    """{normalized name: requirement string} for every dependency, extras included."""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    data = tomllib.loads(Path(pyproject).read_text(encoding="utf-8"))
    project = data.get("project", {})
    own = canonicalize_name(project.get("name", ""))
    reqs: dict[str, str] = {}
    specs = list(project.get("dependencies", []))
    for group in (project.get("optional-dependencies") or {}).values():
        specs += group
    for spec in specs:
        try:
            req = Requirement(spec)
        except Exception:  # noqa: BLE001 - an odd line shouldn't stop the watch
            continue
        name = canonicalize_name(req.name)
        if name == own or (req.marker is not None and not req.marker.evaluate()):
            continue
        reqs.setdefault(name, spec)
    return reqs


def installed_version(name: str) -> str | None:
    try:
        return md.version(name)
    except md.PackageNotFoundError:
        return None


def files_using(name: str, code_root: Path) -> list[str]:
    """Nandi's files that import the package (relative paths)."""
    try:
        modules = [m for m, dists in md.packages_distributions().items()
                   if any(d.lower().replace("_", "-") == name for d in dists)]
    except Exception:  # noqa: BLE001
        modules = []
    modules = modules or [name.replace("-", "_")]
    pattern = re.compile(r"^\s*(?:from|import)\s+(?:%s)\b" % "|".join(map(re.escape, modules)), re.M)
    hits = []
    for path in sorted((code_root / "nandi").rglob("*.py")):
        try:
            if pattern.search(path.read_text(encoding="utf-8", errors="replace")):
                hits.append(path.relative_to(code_root).as_posix())
        except OSError:
            continue
    return hits


def _github_repo(info: dict) -> tuple[str, str] | None:
    urls = list((info.get("project_urls") or {}).values()) + [info.get("home_page") or ""]
    for url in urls:
        m = _GITHUB_REPO.match(url or "")
        if m:
            return m.group(1), m.group(2).removesuffix(".git")
    return None


def _entry_version(entry) -> str | None:
    for text in (entry.get("title", ""), entry.get("link", "").rsplit("/", 1)[-1]):
        m = _VERSION_IN.search(text or "")
        if m:
            return m.group(1)
    return None


def _entry_text(entry) -> str:
    content = entry.get("content") or []
    body = content[0].get("value", "") if content else entry.get("summary", "")
    return to_text(body, MAX_NOTES_CHARS)


def release_notes(fetcher: Fetcher, repo: tuple[str, str], installed: str, latest: str) -> str:
    """Notes of the GitHub releases after ``installed`` up to ``latest``, newest first."""
    import feedparser
    from packaging.version import InvalidVersion, Version

    feed = feedparser.parse(fetcher.get(f"https://github.com/{repo[0]}/{repo[1]}/releases.atom"))
    low, high = Version(installed), Version(latest)
    parts = []
    for entry in feed.entries:
        v = _entry_version(entry)
        try:
            if v is None or not (low < Version(v) <= high):
                continue
        except InvalidVersion:
            continue
        parts.append(f"## {entry.get('title', v)}\n{_entry_text(entry)}")
    return to_text("\n\n".join(parts), MAX_NOTES_CHARS) if parts else ""


def check_packages(fetcher: Fetcher, requirements: dict[str, str], code_root: Path,
                   include_prereleases: bool = False) -> list[Finding]:
    from packaging.requirements import Requirement
    from packaging.version import InvalidVersion, Version

    findings = []
    for name, spec in sorted(requirements.items()):
        installed = installed_version(name)
        if installed is None:
            continue                       # not installed here: nothing to upgrade
        try:
            data = fetcher.get_json(f"https://pypi.org/pypi/{name}/json")
            have = Version(installed)
            candidates = []
            for v, files in (data.get("releases") or {}).items():
                try:
                    pv = Version(v)
                except InvalidVersion:
                    continue
                if files and not all(f.get("yanked") for f in files) and pv > have and (
                        include_prereleases or have.is_prerelease or not pv.is_prerelease):
                    candidates.append(pv)
            if not candidates:
                continue
            latest = str(max(candidates))
        except OnlinePolicyError:
            raise
        except Exception as exc:  # noqa: BLE001 - one package failing mustn't stop the rest
            log.info("could not check %s: %s", name, exc)
            continue
        info = data.get("info") or {}
        repo = _github_repo(info)
        notes = ""
        if repo is not None:
            try:
                notes = release_notes(fetcher, repo, installed, latest)
            except OnlinePolicyError:
                log.info("not fetching %s release notes: github.com isn't an allowed host", name)
            except Exception as exc:  # noqa: BLE001
                log.info("no release notes for %s: %s", name, exc)
        if not notes:
            notes = f"(No release notes found.) Project summary: {info.get('summary', '')}"
        upload = next((f.get("upload_time_iso_8601") for f in data["releases"].get(latest, [])), None)
        findings.append(Finding(
            key=f"pypi:{name}:{latest}", kind="package",
            title=f"{name} {latest} is out (Nandi has {installed})",
            url=(f"https://github.com/{repo[0]}/{repo[1]}/releases" if repo
                 else f"https://pypi.org/project/{name}/{latest}/"),
            content=notes, published=_iso_ts(upload), package=name, installed=installed,
            latest=latest, allowed_by_pyproject=Requirement(spec).specifier.contains(
                latest, prereleases=True),
            requirement=spec, used_in=files_using(name, code_root)))
    return findings


def _iso_ts(text: str | None) -> float | None:
    if not text:
        return None
    try:
        return time.mktime(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except ValueError:
        return None


# -- feeds ----------------------------------------------------------------------------


def _is_prerelease(entry) -> bool:
    from packaging.version import InvalidVersion, Version

    v = _entry_version(entry)
    try:
        return v is not None and Version(v).is_prerelease
    except InvalidVersion:
        return False


def check_feeds(fetcher: Fetcher, feeds: list[str], max_age_days: float = 30,
                per_feed: int = 5, now: float | None = None,
                include_prereleases: bool = False) -> list[Finding]:
    """Recent entries of each feed (at most ``per_feed``, none older than ``max_age_days``;
    release candidates and betas skipped unless asked for)."""
    import feedparser

    now = time.time() if now is None else now
    findings = []
    for url in feeds:
        try:
            feed = feedparser.parse(fetcher.get(url))
        except OnlinePolicyError as exc:
            log.warning("feed skipped: %s", exc)
            continue
        except Exception as exc:  # noqa: BLE001
            log.info("could not read feed %s: %s", url, exc)
            continue
        source = feed.feed.get("title") or url
        entries = [e for e in feed.entries if include_prereleases or not _is_prerelease(e)]
        for entry in entries[:per_feed]:
            stamp = entry.get("published_parsed") or entry.get("updated_parsed")
            published = calendar.timegm(stamp) if stamp else None
            if published is not None and now - published > max_age_days * 86400:
                continue
            ident = entry.get("id") or entry.get("link") or entry.get("title")
            if not ident:
                continue
            findings.append(Finding(
                key=f"feed:{ident}", kind="feed",
                title=f"{source}: {entry.get('title', '(untitled)')}",
                url=entry.get("link", url), content=_entry_text(entry), published=published))
    return findings
