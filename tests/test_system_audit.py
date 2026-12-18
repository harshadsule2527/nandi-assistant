from pathlib import Path

from nandi.system_audit import (
    VERDICTS, build_register, nandi_args, overlay_toml, parse_plan_checklist,
    parse_readme_commands, to_markdown,
)

README = """# Title
## Starting Nandi
| Command | What it does |
|---|---|
| `.venv\\Scripts\\python -m nandi version` | Print the version. |
| `.venv\\Scripts\\python -m nandi start` | Start Nandi. |
| `.venv\\Scripts\\python -m nandi snapshot show <id>` | One snapshot. |
| `uv venv --python 3.12` then `x` | Create venv. |
| Say | What happens |
| "open notepad" | not a command |
"""
PLAN = "- [x] Done thing.\n- [ ] Open *thing*.\ntext\n"


def test_parse_readme_commands_keeps_only_command_rows():
    rows = parse_readme_commands(README)
    assert [r[0] for r in rows] == [
        ".venv\\Scripts\\python -m nandi version",
        ".venv\\Scripts\\python -m nandi start",
        ".venv\\Scripts\\python -m nandi snapshot show <id>",
        "uv venv --python 3.12",
    ]
    assert rows[0][2] == "starting-nandi"


def test_parse_plan_checklist():
    assert parse_plan_checklist(PLAN) == [("Done thing.", True, 1), ("Open thing.", False, 2)]


def test_nandi_args():
    assert nandi_args(".venv\\Scripts\\python -m nandi usage --clear") == ["usage", "--clear"]
    assert nandi_args("uv venv") is None


def test_overlay_turns_off_improve_and_research():
    t = overlay_toml()
    assert 'default = "mock"' in t and t.count("enabled = false") == 2


def test_register_lists_all_without_acting(tmp_path: Path):
    (tmp_path / "README.md").write_text(README, encoding="utf-8")
    (tmp_path / "IMPLEMENTATION_PLAN.md").write_text(PLAN, encoding="utf-8")
    rows = build_register(tmp_path, run=False)
    assert len(rows) == 6
    assert all(r.verdict in VERDICTS and r.observed for r in rows)
    by = {r.function: r for r in rows}
    assert by["python -m nandi start"].verdict == "manual"
    assert by["python -m nandi snapshot show <id>"].verdict == "not-testable"
    assert [r.id for r in rows] == [f"D-{i:03d}" for i in range(1, 7)]
    md = to_markdown(rows)
    assert md.startswith("| id | function | source |") and "6 documented functions" in md
