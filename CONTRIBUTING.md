# Contributing to Nandi

Thanks for your interest in Nandi, a voice-first, local-first personal AI assistant. This guide covers how to set up, what the project expects from a change, and how to submit it.

Nandi is source-available under the PolyForm Noncommercial License 1.0.0 (see [License](#license)). By submitting a contribution you also agree to the [Contributor license agreement](#contributor-license-agreement) below. Please read both before opening a pull request.

Related files: [LICENSE](LICENSE), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), [SECURITY.md](SECURITY.md), [README.md](README.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

## Development setup

Nandi currently targets Windows. Python 3.12 is the tested version (`pyproject.toml` allows 3.11 and later).

```
uv venv --python 3.12
uv pip install -e ".[all]"
```

The text core runs on the standard library alone. The extras in `pyproject.toml` add voice, memory, the dashboard and the rest. You can install only the extras for the area you work on, for example `uv pip install -e ".[dev]"`.

Optional model files and Ollama models are not part of the install. See the README for the models Nandi expects. Without Ollama, Nandi falls back to a mock backend, which is enough for most tests.

## Running tests

```
.venv\Scripts\python -m pytest -q
```

Run one test run at a time. Overlapping runs interfere with each other, in particular the self-improvement trials.

If you add or change a tool, also run the tool-call evaluation:

```
.venv\Scripts\python -m nandi eval
```

The eval needs a running local model. It uses the cases in `evals/tool_calls.jsonl`.

## Principles

These come from `IMPLEMENTATION_PLAN.md` and take priority over feature ideas.

1. **Local-first.** No cloud or paid models. Parts that go online (web search, the research agent) are opt-in and logged. Ollama `:cloud` models are refused in code.
2. **Lean before clever.** Write a tool first. Build a full agent only when the task needs multi-step reasoning.
3. **Safety built in.** Permissions are deny-by-default. Destructive or outward-facing actions need confirmation. Everything is audited.
4. **Self-modification only when proven.** Changes Nandi makes to itself must pass tests and a benchmark, stay within the configured `[improve] level`, and be reversible.
5. **Client and service are separate.** Voice is a thin client over the core service.

## Code conventions

- **Lazy optional imports.** Import optional dependencies inside functions. Every feature must degrade gracefully when its extra is not installed, and `python -m nandi chat` must keep working on the standard library alone.
- **Never break a turn.** Monitoring, auditing, recall, warmup and heads-ups must not raise into a user turn. Wrap them in `try/except`, log, and continue.
- **Redact stored data.** Anything stored (logs, audit, memory, spans, events) passes through `nandi/redact.py`.
- **Read config with `config.get`.** Use `config.get("section", "key", default=...)` and `config.resolve_path` for paths. Document new settings with a comment in `config/nandi.toml`.
- **Text from outside is data.** Text from tools, files, the web and MCP servers is never treated as instructions.
- **Comments explain why.** Where a value was tuned, say what was measured and when, for example "measured 2026-12-15: 3/3 -> 0/3". Keep that style when you change a tuned value.
- **Logging and spans.** Use `nandi.logging_setup.get_logger("nandi.<area>")` and the helpers in `nandi.observability`.

## Adding or changing a tool

1. Implement the `Tool` interface in `nandi/tools/base.py` (`match`, `run`, `validate`, `describe`, `functions`, and the optional hooks documented there).
2. Add a whole-sentence fast-path pattern in `match` only where it is safe. Offer functions for the model through `functions`.
3. Register the tool in `build_registry` in `nandi/tools/__init__.py`. **Registration order matters.** It is the order in which functions are offered to the local 7B model, and it is sensitive to order and wording. Positions were chosen by eval runs, so read the comments there before moving anything.
4. Add cases for the new behaviour to `evals/tool_calls.jsonl`. Run `nandi eval` with and without your change, ideally three runs per case, and report both results in the pull request.
5. Destructive or outward-facing actions need a confirmation class (`confirm_action` / `confirm_action_for`) and a clear `describe()`, so the confirmation gate can ask the user in plain words. Check `config/permissions.toml` for the permission rules your tool falls under.
6. Add tests under `tests/`.

## Where help is wanted

These are open items from `IMPLEMENTATION_PLAN.md` and the README. Open an issue first if you want to take one, so work is not duplicated.

- **Other platforms.** Nandi targets Windows today. Reports and fixes for Linux and macOS are welcome, including results on other hardware.
- **Multilingual voice.** Understanding and speaking languages beyond English, including mixed-language speech.
- **Discovering new models.** Finding candidate models online (the Ollama library, Hugging Face), not only upgrading ones already in use.
- **Answers with the actual number.** Prices, weather and similar answers should give the real figure.
- **Speech handling.** A sentence split by a pause is currently answered as two requests. Wake-word detection and wake-by-voice also have open work.
- **Dashboard.** Health coverage, models and analytics, alerts, and error detail pages (D2, D5, D6, D7 in the plan).
- **Tests and docs.** More tests for tools, clearer documentation and fixes to anything that does not match the behaviour.

## Branches, commits and pull requests

1. Fork the repository and create a branch from `main`, named for the change (`fix-reminder-parse`, `add-linux-notifier`).
2. Keep each pull request to one change. Avoid unrelated refactors.
3. Write commit messages that say what changed and why, with a short summary line.
4. Run the tests (and `nandi eval` for tool changes) before you push.
5. Update the docs with the code: `README.md` (command tables and feature sections), `IMPLEMENTATION_PLAN.md` (tick items, note dates and measurements) and the comments in `config/nandi.toml`. Write plainly and with measured numbers.
6. Open a pull request and fill in the template, including the contributor license agreement checkbox. The automatic tests must pass.
7. Expect review comments. Push follow-up commits to the same branch.

## What not to commit

Do not commit secrets, personal data, voice recordings or anything from `data/`. That covers API keys, tokens, `.env` files, `config/*.local.toml`, databases, logs, model files, speech recordings and voice profiles. Check your diff before pushing. If you committed a secret by mistake, rotate it first, then tell us, because deleting it in a later commit does not remove it from history.

To report a security problem, follow [SECURITY.md](SECURITY.md). Do not open a public issue.

## License

Nandi is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE). The code is source-available, not open source in the OSI sense, because the license does not allow commercial use. Commercial or business use needs the owner's written permission. The LICENSE file is the binding text.

## Contributor license agreement

By opening a pull request, you agree to the following.

- **You keep your copyright.** You remain the owner of your contribution.
- **You grant the owner a license.** You grant the owner of Nandi a perpetual, worldwide, irrevocable right to use, modify and sublicense your contribution under any license, including commercial licenses.
- **You have the right to submit it.** You confirm that you wrote the contribution, or that you otherwise have the right to submit it under these terms. If your employer has rights to your work, you have their permission.

Submitting a pull request means you agree. The checkbox in the pull request template confirms it, and a pull request without the checkbox ticked will not be merged.

## Conduct and contact

Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md). For questions that do not fit an issue, contact the owner: harshadsule27@gmail.com.
