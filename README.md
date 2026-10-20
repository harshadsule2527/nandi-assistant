# Leo

A voice-first, local-first personal AI assistant. See
[IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) for the full architecture and roadmap.

**Status:** Phase 1 scaffold — runnable text core (orchestrator + pluggable model
backend + conversation memory + core service/client split).

---

## Requirements

- **Python 3.11+** (developed on 3.14). The Phase 1 text core uses **only the standard
  library** — no installs needed to run it.
- **Ollama** (optional, for real answers): https://ollama.com. Without it, Leo
  automatically uses an offline **mock backend** so you can still run the whole pipeline.

> Note: voice and vector-DB packages (Phase 1b+) may not have wheels for Python 3.14 yet.
> If their installs fail, use a Python 3.11/3.12 virtual environment for those phases.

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

## Tools (Phase 1)

Leo routes a request to a tool before falling back to the model. Three safe tools ship now
(all read-only or write only to Leo's own data — no confirmation needed):

| Tool          | Say                                            | Notes                                   |
|---------------|------------------------------------------------|-----------------------------------------|
| Reminders     | "remind me to call mom in 10 minutes" / "list my reminders" | Stored locally; a notifier fires them when due (see below). |
| File lookup   | "find file budget.xlsx"                        | Searches **only** dirs in `permissions.toml` (deny-by-default). |
| Calendar read | "what's on my calendar today"                  | Reads a local `.ics` set in `[calendar] ics_path`. |
| Remember      | "remember that my sister's birthday is June 3" | Saves a fact to long-term memory.       |
| Recall        | "what do you know about my sister"             | Retrieves saved facts.                  |

To let file lookup search a folder, edit `config/permissions.toml`:

```toml
[filesystem]
allow_read = ["C:/Users/you/Documents"]
```

Routing is deterministic in Phase 1 (keyword matching) so it works offline; Phase 2 upgrades
to model-driven tool calling. The permission gate and confirmation classes are already wired
for the riskier tools coming then.

### Reminder notifier

Reminders only *alert* you when the notifier is running. It polls the store and, when a
reminder is due, prints it, beeps, shows a Windows toast (if `winotify` is installed), and
speaks it when run with voice.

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
to recall.

The embedder is pluggable, like the model backend:

- **hashing** (default fallback): pure standard library, offline, zero-dependency — so
  long-term memory works before Ollama is installed. Crude but functional.
- **ollama**: real semantic embeddings via a local embedding model, used automatically when
  available: `ollama pull nomic-embed-text`.

Settings live under `[memory.ltm]` in `config/leo.toml` (`embedder`, `top_k`, `min_score`).
Search is brute-force cosine in Python — ample for a personal assistant's volume.

## Core service + client split

```bash
python -m leo serve                     # start the local HTTP service (127.0.0.1:8765)
python -m leo chat --remote http://127.0.0.1:8765
```

This split is what lets voice I/O and other devices become thin clients later
("desktop now, server later").

## Layout

```
leo/
  config.py          # loads config/leo.toml (+ optional leo.local.toml)
  logging_setup.py   # console + JSON file logs (input for self-healing later)
  models/            # ModelBackend interface: ollama | mock | cloud (stub)
  memory/            # short-term (conversation) + long-term (vector) memory + embedders
  orchestrator/      # routing + context assembly + model call  (the brain stem)
  voice/             # wake word / STT / TTS engines + the voice loop (+ console sim)
  service/           # HTTP wrapper around the orchestrator
  client/            # text REPL
config/              # leo.toml, permissions.toml
tests/               # smoke tests (run on the offline mock backend)
```

## Tests

```bash
python -m pytest        # if pytest is installed
```

## Config highlights (`config/leo.toml`)

- `[models] default` / `fallback` — `ollama` or `mock`; falls back automatically.
- `[models.cloud] enabled = false` — opt-in heavy path, **off by default** (local-only).
- `[memory] context_turns` — how many recent turns feed back as context.

Permissions (`config/permissions.toml`) are **deny-by-default**; system tools in Phase 2
will consult this gate.
