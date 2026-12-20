# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem.

Report it privately in one of these ways:

1. Use GitHub private vulnerability reporting: open the repository's **Security** tab, choose **Report a vulnerability**, and fill in the form.
2. Contact the owner directly: `harshadsule27@gmail.com`.

Please include what you found, the steps to reproduce it, the Nandi commit or version, and your Windows and Python versions. Do not include real secrets, tokens or personal recordings in the report.

## Supported versions

Only the latest `main` branch is supported. Fixes are made there; older commits and releases are not patched.

## Areas most relevant to security

Nandi runs on the user's own machine and can act on it (files, apps, commands), so these parts matter most:

- **Permission gate** (`config/permissions.toml`): deny-by-default rules for directories, apps, commands, coding repositories and MCP servers. A way around it is a vulnerability.
- **Confirmation gate** (`[confirmation] require_for` in `config/permissions.toml`): actions such as delete, move, overwrite, run_command and code_change must be confirmed before they run. Running one without confirmation is a vulnerability.
- **Dashboard sign-in code**: the dashboard is opened with a one-time code that the server swaps for a session (`nandi/dashboard/server.py`). Reuse of a code, or access without signing in, is a vulnerability.
- **Service token**: the HTTP service listens on 127.0.0.1:8765 and requires the `X-Nandi-Token` header (`nandi/service/server.py`). Access without the token, or exposure beyond localhost, is a vulnerability.
- **Secret redaction** (`nandi/redact.py`): logs, audit entries, memory, spans and events pass through it. A secret that gets stored in clear text is a vulnerability.

Text from tools, files, the web and MCP servers is treated as data, not instructions. A way to make such text act as an instruction is also in scope.

## What to expect

The owner will acknowledge a report as soon as possible and keep you informed while it is fixed. Nandi is maintained by one person, so response times can vary.
