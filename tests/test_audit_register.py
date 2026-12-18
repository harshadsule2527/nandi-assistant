"""The defect register (IMPLEMENTATION_PLAN.md 11.3) covers every documented function.

The register groups rows (e.g. "`snapshot create/restore`", "Phase 5: crypto trading (7 items)"),
so the check is on group coverage: every README command's first word, and every plan phase
that has checklist items, must appear in a register row that has a verdict and a non-empty
reason. Spec: .kiro/specs/system-audit-voice-fix, task 2.3 (requirement 2.1).
"""
from __future__ import annotations

import re
from pathlib import Path

from nandi.system_audit import VERDICTS, nandi_args, parse_readme_commands

ROOT = Path(__file__).resolve().parent.parent


def _register_rows() -> list[list[str]]:
    plan = (ROOT / "IMPLEMENTATION_PLAN.md").read_text(encoding="utf-8")
    start = plan.index("### 11.3 Defect register")
    rows = []
    for line in plan[start:].splitlines():
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    # drop table header rows
    return [r for r in rows if r[0].lower() not in ("id", "function", "function (plan item)")]


def _verdicts(cell: str) -> set[str]:
    return {v for v in VERDICTS if v in cell.lower()}


def _has_verdict_and_reason(row: list[str]) -> bool:
    return bool(_verdicts(row[-2])) and bool(row[-1].strip(" -—"))


def _command_key(cmd: str) -> str:
    args = nandi_args(cmd)
    if args:
        return args[0]
    return "pytest" if "pytest" in cmd else cmd.split()[0]


def _plan_groups() -> set[str]:
    """Phase (or section) names that hold checklist items in the plan."""
    groups: set[str] = set()
    heading = ""
    for line in (ROOT / "IMPLEMENTATION_PLAN.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            heading = line
        elif re.match(r"\s*[-*] \[[ xX~]\]", line):
            m = re.search(r"Phase (\d+)", heading)
            if m:
                groups.add(f"Phase {m.group(1)}")
            elif "Later" in heading:
                groups.add("Phase 8")
            elif re.match(r"## 10\.", heading):
                groups.add("§10")
    return groups


def test_register_rows_all_have_verdict_and_reason():
    rows = _register_rows()
    assert rows, "no register rows found"
    bad = [r[0] for r in rows if not _has_verdict_and_reason(r)]
    assert not bad, f"register rows without a verdict or reason: {bad}"


def test_every_readme_command_is_in_the_register():
    readme = (ROOT / "README.md").read_text(encoding="utf-8", errors="replace")
    commands = parse_readme_commands(readme)
    assert commands
    covered: set[str] = set()
    for row in _register_rows():
        if not _has_verdict_and_reason(row):
            continue
        for token in re.findall(r"`([^`]+)`", row[1] if re.match(r"[A-Z]-\d+$", row[0]) else row[0]):
            covered.add(token.split()[0])
    missing = sorted({_command_key(c) for c, _, _ in commands} - covered)
    assert not missing, f"README commands not in the register: {missing}"


def test_every_plan_phase_with_checklist_items_is_in_the_register():
    groups = _plan_groups()
    assert groups
    first_cells = [r[0] for r in _register_rows() if _has_verdict_and_reason(r)]
    missing = sorted(g for g in groups if not any(c.startswith(g + ":") or c.startswith(g + " ") for c in first_cells))
    assert not missing, f"plan groups not in the register: {missing}"
