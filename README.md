# Leo

A voice-first, local-first personal AI assistant. See
[IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) for the full architecture and roadmap.

**Status:** Phase 1 (voice-first assistant) and Phase 2 (PC control, coding agent) are built.
Not started: the cloud model path, self-healing (Phase 3), the research agent (Phase 4) and
trading (Phase 5).

---

## Requirements

- **Python 3.11+.** The text core uses **only the standard library**, so `python -m leo chat`
  runs with no installs. For everything else use a **Python 3.12 virtual environment**
  (pyaudio, which voice needs, has no 3.14 wheel):

  ```bash
  uv venv --python 3.12
  uv pip install -e ".[all]"
  ```

  Or install features one at a time: `.[pipecat]` (voice), `.[memory]`, `.[reminders]`,
  `.[control]`. Each feature falls back to a simpler built-in version when its extra is missing.
- **Ollama** (optional, for real answers): https://ollama.com. Without it, Leo
  automatically uses an offline **mock backend** so you can still run the whole pipeline.

## Run it now (no installs)

```bash
python -m leo chat
```

You'll get the mock backend until Ollama is set up. Try typing a message; use `/help`,
`/clear`, `/exit`.

## Get real answers (Ollama)

```bash
# 1. Install Ollama from https://ollama.com, then pull the resident model:
ollama pull qwen2.5:7b-instruct

# 2. Chat (Leo auto-detects the running Ollama server):
python -m leo chat
```

Model and host are configurable in [config/leo.toml](config/leo.toml).

## Voice (Phase 1b)

Leo's primary interface. The loop is **wake word → speech-to-text → orchestrator →
text-to-speech**, and it always runs: anything not yet installed falls back to a console
("sim") stage so you can exercise the flow with no microphone or models.

```bash
# Console mode — works right now, no installs, no mic:
python -m leo voice --sim

# Check which real engines are ready:
python -m leo voice --check

# Full voice (after installing the stack + models below):
python -m leo voice
```

**To enable real voice:**

```bash
# 1. Install the audio/ML stack (all have Python 3.14 Windows wheels):
pip install -e ".[voice]"

# 2. Wake word + STT models download automatically on first run.
#    TTS needs a Piper voice — download a .onnx (+ .onnx.json) from
#    https://github.com/rhasspy/piper/releases and set its path in config:
#       [voice.tts] voice_path = "C:/path/to/en_US-amy-medium.onnx"
```

Engines (all local/offline): **openWakeWord** (wake word), **faster-whisper** (STT, runs on
CPU to keep the GPU free for the LLM), **Piper** (TTS).

**Honest notes:**
- The default wake phrase is **"hey_jarvis"** (a pretrained openWakeWord model). A custom
  **"hey leo"** phrase needs a small trained model — a later task.
- STT and TTS run on **CPU** by design (6 GB VRAM is reserved for the model).
- Real mic/model behaviour (and exact Piper API across versions) is finalized on *your*
  machine the first time you run `python -m leo voice` — the sim path is what's verified here.

### Speed

How fast Leo answers depends mostly on how fast the GPU generates text. Two things matter:

- **Laptop power mode.** On Balanced or a quiet/silent vendor profile, the GPU is capped
  well below its full power (an RTX 3060 Laptop measured 30 W and about 7 tokens/s on the
  7b model). Use the vendor's Performance profile and Windows "Best performance" power
  mode while plugged in. Check with `nvidia-smi` while Leo is answering.
- **Model size.** `qwen2.5:3b` generates about twice as fast as `qwen2.5:7b-instruct` and
  scores a little lower on tool calling (`python -m leo eval`).

Leo already connects to Ollama on `127.0.0.1` even when the config says `localhost`
(`localhost` costs about two seconds per request on Windows), and warms the model with the
real tool prompt at start so the first turn is not slower than the rest.

### Heavy model ("think hard")

Ordinary turns use the resident model. For a harder question, start or end it with
"think hard", "take your time" or "use the big model":

```text
think hard about whether I should switch jobs
take your time and explain this error message: ...
use the big model to draft a cover letter for a data analyst role
what's the best way to back up 2 TB of photos, think carefully
```

Leo says "Let me think about that properly…" straight away, then answers with
`[models.heavy] model` (default `qwen3-coder:30b`, local on the same Ollama, so nothing leaves
the machine). It's slower, so it's only used when asked. Measured on an RTX 3060 Laptop (6 GB)
with 32 GB RAM: about 30 s before the first words when it isn't loaded (it loads from disk),
then about 15 tokens/s against the 7B's 23. Two minutes after the last heavy turn it unloads
and Leo reloads the 7B, so ordinary turns are quick again. If the heavy model isn't pulled,
or fails to start, Leo says so and answers with the 7B. Failure diagnoses use it too
(`[diagnosis] model = "heavy"`). Ollama `:cloud` models are refused as the heavy or diagnosis
model, since they run on Ollama's servers; `leo health` warns if one is your chat model.

```bash
ollama pull qwen3-coder:30b   # if it isn't pulled yet (~19 GB)
```

In voice mode the terminal prints `[listening]` when the wake phrase opens a conversation
and `[asleep - say "Hey Leo" to wake me]` when `[voice] wake_timeout_secs` of silence
closes it.

## Tools (Phase 1)

Leo routes a request to a tool before falling back to the model. Three safe tools ship now
(all read-only or write only to Leo's own data — no confirmation needed):

| Tool          | Say                                            | Notes                                   |
|---------------|------------------------------------------------|-----------------------------------------|
| Reminders     | "remind me to call mom in 10 minutes" / "remind me to take vitamins every day at 9am" / "list my reminders" / "snooze for 30 minutes" / "mark reminder 3 done" / "cancel the reminder about rent" | Stored locally; a notifier fires them when due (see below). Understands dates like "next friday at 4"; repeating reminders reschedule themselves. |
| File lookup   | "find file budget.xlsx"                        | Searches **only** dirs in `permissions.toml` (deny-by-default). |
| Calendar read | "what's on my calendar today"                  | Reads a local `.ics` set in `[calendar] ics_path`. |
| Remember      | "remember that my sister's birthday is June 3" | Saves a fact to long-term memory.       |
| Recall        | "what do you know about my sister"             | Retrieves saved facts.                  |
| Forget        | "forget that my car is a blue Honda"           | Deletes the best-matching fact and says which one. |

To let file lookup search a folder, edit `config/permissions.toml`:

```toml
[filesystem]
allow_read = ["C:/Users/you/Documents"]
```

Routing is deterministic (keyword matching) so it works offline and the model can never
trigger a tool on its own — only what *you* say can.

## PC control (Phase 2)

| Tool           | Say                                              | Gate (`config/permissions.toml`)          |
|----------------|--------------------------------------------------|-------------------------------------------|
| App launch     | "open notepad" / "launch calculator"             | Only names in `[apps.allow]`              |
| Command runner | "run command git status" / "execute ipconfig"    | Only prefixes in `[commands] allow`; **always confirmed** |
| File ops       | "create folder drafts", "copy a.txt to archive", "move / rename a.txt to b.txt", "delete old.txt" | Only inside `[filesystem] allow_write`; move & delete **confirmed** |

```toml
[filesystem]
allow_write = ["C:/Users/you/Documents/Leo"]   # relative paths you say resolve here

[apps.allow]
chrome = "C:/Program Files/Google/Chrome/Application/chrome.exe"

[commands]
allow = ["git status", "ipconfig"]             # whole-word prefixes: not "git push"
```

**Confirmation:** for any action class in `[confirmation] require_for`, Leo asks *"Should I
…? Say yes or no."* Answer yes/no (typed or spoken); saying anything else drops the action,
and it expires after `[tools] confirm_timeout_secs` (default 60s).

**Safety rules enforced in code:** nothing is overwritten (copy/move refuse an existing
destination); delete sends to the **Recycle Bin** (needs `pip install -e ".[control]"`);
commands run without a shell, so pipes/redirects/`&&` are rejected; an allowed root folder
can't itself be moved or deleted.

**Audit log:** every tool action — asked, confirmed, cancelled, refused, run or failed — is
recorded in the `audit_log` table of `data/leo.db` (and the JSON log).

## Coding agent (Phase 2)

Leo hands coding tasks to [Aider](https://aider.chat) rather than reinventing a code-editing
agent. Aider edits files, commits each change, and — with the repo's `test_cmd` — runs the
tests after every edit and tries to fix failures.

```bash
uv tool install --python 3.12 aider-chat   # Aider, isolated from Leo's environments
ollama pull qwen3-coder:30b                # ~19 GB; 30B MoE, ~3B active -> runs on 6 GB VRAM + RAM
```

| Say                                                   | What happens                                  |
|-------------------------------------------------------|-----------------------------------------------|
| "code in leo: add a test for the reminder time parser" | Asks to confirm, then runs in the background and announces the result |
| "how's the coding job" / "coding status"              | Progress of the running job, or the last result |

**Safety envelope:** only repos under `[coding.repos]` in `permissions.toml`; each job runs on a
**new `leo/…` branch in its own git worktree** (under `[coding] worktree_dir`), so your checkout
and uncommitted work are never touched; **nothing is merged or pushed** — review the branch and
`git merge` it yourself. Jobs start from the repo's last commit. A job that changes nothing
cleans up its branch. Aider's full output is saved next to the worktree as `*.aider.log`.

**Model:** `[coding] model` uses Aider's naming. `ollama_chat/qwen3-coder:30b` is local and
free; `groq/<model>` or `openrouter/<model>` use a cloud provider (opt-in: set that provider's
API key in your environment, and your code leaves the machine).

### Reminder notifier

Reminders only *alert* you when the notifier is running. It polls the store and, when a
reminder is due, prints it, beeps, shows a Windows toast (`winotify`, part of the
`reminders` extra), and speaks it when a voice loop is running. Finished coding jobs are
announced the same way.

```bash
python -m leo notifier            # always-on; Ctrl+C to stop
python -m leo notifier --speak    # also speak reminders aloud (needs a Piper voice)
```

It also starts automatically inside `python -m leo serve` and `python -m leo voice`, so a
running Leo fires reminders on its own. Poll interval: `[reminders] poll_seconds`.

## Long-term memory

Facts you tell Leo to remember persist across sessions in a small SQLite **vector store**,
and relevant ones are automatically pulled into context on each chat turn (so Leo can use
them without you asking). Say *"remember that ..."* to save, *"what do you know about ..."*
to recall, *"forget that ..."* to delete.

Recall matches on **meaning**: after "remember that I'm allergic to peanuts", asking "can I
eat a snickers bar" finds it. Saving a fact that rephrases an existing one replaces it
instead of piling up duplicates.

The embedder is pluggable (`[memory.ltm] embedder` in `config/leo.toml`):

- **auto** (default): a small embedding model (bge-small, about 70 MB) run on the **CPU** by
  `fastembed`, with `sqlite-vec` doing the search inside SQLite. It takes a few milliseconds
  per lookup and uses no VRAM. Needs `pip install -e ".[memory]"`; the model downloads once
  into `models/fastembed` and loads from disk after that.
- **hashing**: pure standard library, used automatically when the extra isn't installed.
  Matches on spelling only.
- **ollama**: an Ollama embedding model (`ollama pull nomic-embed-text`); competes for VRAM.

Switching embedders is safe: existing facts are re-embedded on the next start.

## Tool-calling evals

`evals/tool_calls.jsonl` holds 70 things a user might say and the tool Leo should pick
(or none). The eval asks Leo what it *would* do and scores it. Nothing is executed: the
tools see only a throwaway folder and a fixed list of apps.

```bash
python -m leo eval                                        # the configured model
python -m leo eval --models qwen2.5:3b,qwen3:4b-instruct  # compare models
python -m leo eval --category reminders --show-passes
```

It reports the pass rate, how often the right tool was chosen, and response time, and saves
per-case results under `evals/results/`. Run it before changing the model, the agent prompt
or a tool description, and add a case whenever Leo gets something wrong.

## Core service + client split

```bash
python -m leo serve                     # start the local HTTP service (127.0.0.1:8765)
python -m leo chat --remote http://127.0.0.1:8765
```

`/chat` can act on your PC, so it needs the service token in an `X-Leo-Token` header. The
token is generated on first `serve` into `data/service.token`; `leo chat --remote` on the same
machine reads it automatically, and from another machine you set `LEO_TOKEN`. Requests from
web pages (any `Origin` header) are refused.

This split is what lets voice I/O and other devices become thin clients later
("desktop now, server later").

`GET /status` (same token) returns the latest health report and the last hour's metrics.

## MCP tools

Leo can use tools from [MCP](https://modelcontextprotocol.io) servers (files, time, web pages,
GitHub, calendars...), with the same rules as its own tools. Needs the `mcp` extra
(`uv pip install -e ".[mcp]"`, included in `.[all]`).

1. Add a server under `[mcp.servers.<name>]` in `config/permissions.toml` (examples are in
   that file). Starting a server runs a program, which is why it lives there.
2. Run `python -m leo mcp`. It starts the servers and lists every tool with what Leo may do.
3. Name the tools Leo may use in `allow`, and the ones that may run without asking in
   `no_confirm`. Restart Leo.

Deny-by-default: no server runs unless listed, the model only sees allowed tools, and every
call asks "Should I use <server>'s <tool> with ...?" unless the tool is in `no_confirm`.
A tool the server marks destructive always asks. Calls are in the audit log as
`mcp:<server>:<tool>`. What a server returns is labelled as data, and Leo's model is told
never to follow instructions inside tool results. A server's own output goes to
`logs/mcp-<name>.log`; `leo health` reports whether servers are answering, and the watchdog
reconnects one that stops. Some servers reach the internet (fetch, search, GitHub); enabling
one is your decision. Small local models choose tools less reliably from long lists, so keep
`allow` lists short.

## Self-healing (Phase 3)

Needs the `ops` extra (`uv pip install -e ".[ops]"`, included in `.[all]`). Without it Leo runs
as before, just without tracing or scheduled checks.

```bash
python -m leo health                          # run the health checks now (exit code 1 if any fail)
python -m leo status                          # last health results, metrics, recent errors (last hour)
python -m leo status --window 1440            # ...over the last day
python -m leo supervise serve                 # run the service and restart it if it crashes
python -m leo supervise voice --engine pipecat
python -m leo snapshot list                   # known-good snapshots of config + data
python -m leo snapshot create                 # health check, then snapshot now
python -m leo snapshot show <id>              # what it holds, what changed since
python -m leo snapshot restore <id>           # put it back (asks first; --only config|data)
python -m leo diagnose                        # what's wrong and how to fix it, now
python -m leo diagnose list                   # past diagnoses
python -m leo diagnose show <id>              # cause, fix steps, the evidence it used
python -m leo diagnose fix <id>               # hand a proposed code fix to the coding agent (asks first)
```

- **Traces and metrics.** Every turn, model call (with time to first token), tool run and
  memory recall is an OpenTelemetry span, stored in `data/telemetry.db`. Nothing is sent
  anywhere. With the Pipecat voice engine, Pipecat's own STT/TTS/turn spans land there too.
  Metrics (count, error rate, p50/p95 latency per operation) are computed from the spans, and
  JSON log lines carry the `trace_id` of the span they were written in.
- **Health checks.** Ollama up with the model pulled, every config file parses, database
  integrity and writability, free disk, share of failed turns, p95 time to first word.
  `leo serve`, `leo voice` and `leo notifier` run them every 5 minutes (and at any
  `[health] cron` times), keep the results, and tell you when a check starts failing (with a
  diagnosis, see below) and when it recovers.
- **Watchdog.** Every 30 s it restarts dead components: the reminder notifier thread
  (also when it hangs), and a local Ollama that stopped answering (`ollama serve`). Restarts
  back off, and a component that keeps dying is left down and you are told.
- **Supervisor.** `leo supervise <command>` restarts a crashed Leo process with backoff, and
  stops (and tells you) if it crash-loops. A clean exit (Ctrl+C) ends it. Before giving up it
  restores the last known-good config if the config changed since (see below), and retries.
- **Snapshots and rollback.** A snapshot holds `config/*.toml` and a consistent copy of
  `data/leo.db` (conversations, memories, reminders, audit log), plus the git commit Leo was
  running. One is taken after a health run with no failing check, at most daily, and sooner
  when the config changed, so a config edit that works becomes the new known-good state.
  The newest 10 are kept in `data/snapshots/`. Every restore first snapshots the current
  state (`pre-restore ...`), so it can be undone. What Leo does on its own is limited:
  automatic rollback only ever restores config, never `permissions.toml` (that could re-grant
  access you removed) and never data (that would lose newer conversations). If the database
  check fails, the notification names the snapshot and the command to restore it. Code is
  never rolled back: `snapshot show` gives the commit if you want to `git checkout` it.
- **Diagnosis.** When a check starts failing, or `leo supervise` gives up on a crash loop, Leo
  works out the likely cause and sends one notification with the cause and the fix. Known
  problems (Ollama down, model not pulled, bad config, damaged database, low disk) are
  answered by fixed rules, so this works even when the model is the thing that's down.
  Anything else goes to the local model with the evidence: warning and error log lines with
  their tracebacks, failed traces, the Leo source lines involved, config changed since the
  last known-good snapshot, and a crashed process's stderr. Log text is passed as data the
  model must not take instructions from, only a local backend is ever used, and automatic
  model diagnoses run at most every 30 minutes. Leo never applies a fix: when a traceback
  points into Leo's code the diagnosis may propose a code change, and `leo diagnose fix <id>`
  shows the exact task, asks you, then runs it as a coding-agent job on its own branch
  (nothing merged; recorded in the audit log).

Settings live in `[observability]`, `[health]`, `[watchdog]`, `[snapshots]` and
`[diagnosis]` in `config/leo.toml`.

## Layout

```
leo/
  config.py          # loads config/leo.toml (+ optional leo.local.toml)
  logging_setup.py   # console + JSON file logs (with trace ids)
  models/            # ModelBackend interface: ollama | mock | cloud (stub)
  memory/            # short-term (conversation) + long-term (vector) memory + embedders
  orchestrator/      # routing + confirmation flow + context assembly + model call
  tools/             # reminders, files, calendar, memory, app launch, commands, file ops, coding agent
  evals/             # tool-calling eval runner (cases live in evals/tool_calls.jsonl)
  audit.py           # action audit log (SQLite)
  observability/     # OpenTelemetry tracing into a local SQLite store; metrics from spans
  health/            # health checks, monitor, watchdog, `leo supervise`, `leo health/status`
  scheduler/         # reminder notifier, notifications, APScheduler jobs
  mcp_client/        # MCP servers' tools behind the permission gate; `leo mcp`
  voice/             # wake word / STT / TTS engines + the voice loop (+ console sim)
  service/           # HTTP wrapper around the orchestrator
  client/            # text REPL
config/              # leo.toml, permissions.toml
evals/               # eval cases
tests/               # unit tests (run offline, on mock/scripted backends)
```

## Tests

```bash
python -m pytest        # needs pip install -e ".[dev]"
```

## Config highlights (`config/leo.toml`)

- `[models] default` / `fallback` — `ollama` or `mock`; falls back automatically.
- `[models.heavy]` — the bigger local model for "think hard" turns and diagnosis, how long it
  stays loaded, its context size.
- `[models.cloud] enabled = false` — opt-in cloud path, **off by default** (local-only; not
  built yet).
- `[memory] context_turns` — how many recent turns feed back as context.

- `[tools]` — confirmation timeout, command timeout and working directory.
- `[observability]` / `[health]` / `[watchdog]` / `[snapshots]` / `[diagnosis]` — tracing
  retention, check interval and thresholds, restart limits, snapshot retention and automatic
  config rollback, and which model diagnoses failures and how often.

Permissions (`config/permissions.toml`) are **deny-by-default**; the PC-control tools
consult this gate.
