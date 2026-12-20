"""Checks on the public-facing files (license, README, contributing guide, GitHub templates).

They check content that must stay true, not the TODO(owner) placeholders, so they pass
before and after the owner fills those in.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


# --- LICENSE (1.1, 1.2) ----------------------------------------------------------------


def test_license_has_required_notice_and_polyform_title():
    text = _read("LICENSE")
    assert text.splitlines()[0].startswith("Required Notice: Copyright")
    assert "PolyForm Noncommercial License 1.0.0" in text


# --- pyproject (1.3) -------------------------------------------------------------------


def test_pyproject_parses_and_license_file_exists():
    data = tomllib.loads(_read("pyproject.toml"))
    lic = data["project"]["license"]
    name = lic["file"] if isinstance(lic, dict) else lic
    assert (ROOT / name).is_file()


# --- README (1.4, 1.5, 2.1, 4.5, 4.7) --------------------------------------------------


def test_readme_has_required_headings():
    text = _read("README.md")
    headings = {m.group(1).strip() for m in re.finditer(r"^#{1,6}\s+(.+?)\s*$", text, re.M)}
    for name in ("Commercial use", "License", "Contributing", "Documentation", "Project layout"):
        assert name in headings, f"README is missing the '{name}' heading"


def test_readme_says_source_available_and_never_claims_open_source():
    text = _read("README.md")
    assert "source-available" in text
    sentences = re.split(r"(?<=[.!?])\s+|\n\s*\n", text)
    for s in sentences:
        if re.search(r"open[\s-]source", s, re.I):
            assert re.search(r"\b(not|isn't|is not|never|no)\b", s, re.I), (
                f"'open source' used without negation: {s.strip()[:120]!r}"
            )


def _relative_links(rel: str):
    text = _read(rel)
    for m in re.finditer(r"\[[^\]]*\]\(([^)\s]+)\)", text):
        target = m.group(1)
        if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith("#"):
            continue
        yield target.split("#", 1)[0]


@pytest.mark.parametrize("doc", ["README.md", "CONTRIBUTING.md"])
def test_relative_links_resolve(doc):
    for target in _relative_links(doc):
        if target:
            assert (ROOT / target).exists(), f"{doc} links to missing file {target}"


def _span(text: str) -> str:
    start = text.index("## Commands")
    end = text.index("## Starting Nandi")
    return text[start:end]


def test_readme_command_tables_unchanged_since_head():
    try:
        out = subprocess.run(
            ["git", "show", "HEAD:README.md"],
            cwd=ROOT, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git is not available")
    if out.returncode != 0:
        pytest.skip("HEAD:README.md is not available")
    head = out.stdout.decode("utf-8").replace("\r\n", "\n")
    now = _read("README.md").replace("\r\n", "\n")
    h = lambda s: hashlib.sha256(_span(s).encode("utf-8")).hexdigest()  # noqa: E731
    assert h(now) == h(head)


# --- CONTRIBUTING (3.1-3.4) and PR template (3.5) --------------------------------------


def test_contributing_has_cla_statements():
    text = _read("CONTRIBUTING.md").lower()
    assert "keep your copyright" in text or "keeps their copyright" in text
    for word in ("perpetual", "worldwide", "irrevocable", "sublicense", "commercial"):
        assert word in text, f"CLA is missing '{word}'"
    assert "right to submit" in text


def test_pr_template_has_contributor_license_checkbox():
    text = _read(".github/pull_request_template.md")
    lines = [ln for ln in text.splitlines() if re.match(r"\s*- \[ \]", ln)]
    assert any("contributor license" in ln.lower() for ln in lines)


# --- Issue forms (7.1, 7.2) ------------------------------------------------------------


def test_issue_forms_parse_and_bug_report_has_fields():
    yaml = pytest.importorskip("yaml")
    forms = ROOT / ".github" / "ISSUE_TEMPLATE"
    for name in ("bug_report.yml", "feature_request.yml", "config.yml"):
        assert isinstance(yaml.safe_load((forms / name).read_text(encoding="utf-8")), dict)
    bug = yaml.safe_load((forms / "bug_report.yml").read_text(encoding="utf-8"))
    labels = " | ".join(
        item["attributes"]["label"].lower()
        for item in bug["body"]
        if item.get("type") != "markdown"
    )
    for needle in ("operating system", "python", "gpu", "ollama", "nandi version"):
        assert needle in labels, f"bug report has no field for {needle}"
