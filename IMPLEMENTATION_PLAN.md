# Leo — Voice-First Personal AI Assistant

> A Jarvis-style, voice-first personal assistant with an orchestrator + specialist-agent
> architecture. Local-first by design, with an opt-in cloud seam for heavy reasoning.

Status: **Phases 1–3 built (Phase 2's opt-in cloud model still a stub); Phase 4 not started**
Last updated: 2026-12-02

---

## 1. Vision & guiding principles

Leo is a voice-first assistant that helps with day-to-day tasks and can control the user's
PC (apps, files, commands) within scoped permissions. Chat is a fallback; **voice is the
primary interface**.

**Principles (these override feature ambitions when they conflict):**

1. **Local-first.** By default nothing leaves the machine. Voice, reasoning, and memory all
   run locally. The one exception is an explicit, opt-in cloud route (see §4.2).
2. **Lean before clever.** Start with one router + a few tools. Promote a tool to a full
   "agent" only when it genuinely needs multi-step reasoning. Over-agenting is the main
   failure mode of projects like this.
3. **Safety is built in, not bolted on.** Destructive or outward-facing actions require
   confirmation. Permissions are deny-by-default. Everything the assistant does is logged.
4. **Deterministic recovery; gated self-modification.** Auto-recover from *known* failures
   automatically. Any change to Leo's own code requires human approval.
5. **Client/service split from day one.** Voice I/O is a thin client talking to a local
   service, so "desktop now, server later" needs no rewrite.

---

## 2. Hardware reality (decided)

| Item            | Decision                                                        |
|-----------------|-----------------------------------------------------------------|
| GPU VRAM        | **6 GB dedicated** (ignore the 21.9 GB "shared" figure — slow)  |
| Control scope   | Full PC: apps, files, commands (scoped + gated)                 |
| Privacy model   | **Local-only by default**, opt-in cloud seam for heavy tasks    |
| Deployment      | Desktop now; designed to move to a home server later            |
| Local model cfg | **Lean local + cloud-for-heavy**                                |

**What 6 GB means in practice:**
- A **7B model at 4-bit** (~4.5 GB) is the resident local brain. Fast, good for voice chat,
  routing, tool use, light coding.
- **STT and TTS run on CPU** to leave the GPU free for the LLM.
- Heavy multi-file reasoning/coding is **not fast locally** at this VRAM — it routes to the
  opt-in cloud model when (and only when) the user allows it.

---

## 3. High-level architecture

```
┌──────────────────────────────────────────────────────────────┐
│  VOICE I/O CLIENT  (thin; can later run on other devices)      │
│  Wake word → Streaming STT → [service] → Streaming TTS         │
│  + barge-in (interrupt) + text-chat fallback                   │
└───────────────┬────────────────────────────────────────────────┘
                │ (local socket / HTTP to the service)
┌───────────────▼────────────────────────────────────────────────┐
│  LEO CORE SERVICE                                                │
│                                                                  │
│  ┌────────────────────────────────────────────────────────┐    │
│  │ ORCHESTRATOR (router)                                    │    │
│  │  • intent classify → pick model (local vs opt-in cloud)  │    │
│  │  • route to a tool or a specialist agent                 │    │
│  │  • hold conversation state                               │    │
│  │  • enforce permissions + confirmation gates              │    │
│  └──┬──────────┬───────────┬───────────┬────────────────────┘    │
│     │          │           │           │                         │
│  ┌──▼──┐   ┌───▼───┐   ┌───▼────┐  ┌───▼──────────┐              │
│  │Tools│   │Coding │   │Research│  │System/Ops    │              │
│  │     │   │agent  │   │agent   │  │agent         │              │
│  └─────┘   └───────┘   └────────┘  └──────────────┘              │
│                                                                  │
│  MODEL LAYER (pluggable): local-7B (resident) │ local-14B (opt,  │
│                 on-demand) │ cloud (opt-in, off by default)      │
│  MEMORY: vector store + structured store                         │
│  OBSERVABILITY: structured logs / metrics / traces               │
│  SCHEDULER: drives self-healing + research checks                │
└──────────────────────────────────────────────────────────────┘
```

- **Self-healing** = System/Ops agent + Scheduler + Observability (auto-restart/rollback for
  known failures; LLM diagnoses from logs; code changes approval-gated).
- **Self-learning** = Research agent → produces reviewable proposals/PRs, never silent
  self-edits (Phase 4).
- **Trading agent** = autonomous crypto bot. The LLM makes decisions, but *inside* a
  deterministic risk manager that can veto or resize any order; a kill switch overrides all.
  Paper-trading first (Phase 5).
- Research and Trading both require internet, so they are **explicitly-online, manually-enabled
  components** — never on by default.

---

## 4. Component decisions (concrete stack)

### 4.1 Voice I/O
| Stage      | Choice                          | Runs on | Notes                                  |
|------------|---------------------------------|---------|----------------------------------------|
| Wake word  | openWakeWord (or Porcupine)     | CPU     | "Hey Leo". Low CPU.                     |
| STT        | faster-whisper (`base`/`small`) | **CPU** | int8; keeps GPU free for the LLM.       |
| TTS        | Piper                           | **CPU** | Fast, offline, good quality.            |
| Barge-in   | Custom VAD + playback interrupt | CPU     | User can cut Leo off mid-sentence.      |

Target: **< 800 ms to first spoken word**, via streaming at every stage.

### 4.2 Model layer (pluggable backend)
- **Resident local:** Qwen2.5-7B-Instruct (Q4_K_M) via **Ollama** or `llama.cpp`. Handles
  routing, chat, tool use, light coding.
- **On-demand local (optional):** a 14B with CPU offload — only if the user later wants fully
  offline heavy tasks and accepts slowness. Off by default.
- **Cloud seam (opt-in, off by default):** a single `ModelBackend` interface so a cloud model
  (e.g. Claude) can be selected **per task** for genuinely hard reasoning. No traffic leaves
  the machine unless the user explicitly enables it for that query.

### 4.3 Orchestrator
- Python. Receives transcript + context, classifies intent, selects a `ModelBackend`, routes
  to a tool/agent, enforces the permission + confirmation layer, manages conversation state.

### 4.4 Tools & System/Ops
- Scoped command runner (allow-listed dirs/apps), file ops, calendar, app launch/control.
- **Every destructive / outward-facing action** (delete, overwrite, bulk ops, send) requires
  explicit confirmation and is logged.

### 4.5 Memory
- **Vector store:** Chroma or Qdrant (local) for semantic long-term memory.
- **Structured store:** SQLite for facts, preferences, permissions, action log.

### 4.6 Observability
- Structured logging (JSON), basic metrics, and action traces. This is the *input* to
  self-healing — build it before Phase 3.
- **Built on OpenTelemetry** (`ops` extra), exporting to a local SQLite store instead of a
  collector, so it stays offline. Metrics are derived from spans. Moving to a home server
  later only means adding an OTLP exporter.

### 4.7 Scheduler
- Local cron-like scheduler to trigger self-healing checks and (Phase 4) research runs at
  configured times. **APScheduler** (interval + crontab triggers, no overlapping runs,
  missed runs collapsed). Reminders keep their own light loop so they need no extras.

### 4.8 Trading agent (crypto, autonomous — online, opt-in)
**Decision:** crypto; LLM decides autonomously *within hard, code-enforced limits*.

Architecture — the LLM is the decision-maker, but it is **caged** by a deterministic layer:

```
  Market data ─► Strategy/Signal ─► LLM decision ─► RISK MANAGER ─► Exchange adapter
   (feed)         (features)        (autonomous)    (veto/resize/     (paper | live)
                                                     reject)
                                         ▲                │
                                    KILL SWITCH  ◄─────────┘ (overrides everything)
```

| Piece            | Choice / rule                                                         |
|------------------|-----------------------------------------------------------------------|
| Exchange adapter | TBD (Binance / Coinbase / Kraken). Testnet/paper mode **required**.   |
| Market data      | Exchange websocket + REST; candles, order book, trades.               |
| LLM decision     | Autonomous, but output is a *proposal* that must pass the risk manager.|
| **Risk manager** | Deterministic. Caps position size, per-trade stop, max daily loss,    |
|                  | total exposure, max open positions, cooldowns. **Can veto or shrink** |
|                  | any order. The LLM cannot bypass it.                                  |
| Kill switch      | Hard stop: flattens positions / halts trading, overrides the LLM.     |
| Backtesting      | Engine to validate strategies on historical data before paper/live.   |
| Audit log        | Every signal, LLM rationale, risk decision, and order recorded.       |

**Hard rules:**
- **Paper/testnet first** for a long, defined period. No real funds until the user explicitly
  flips to live AND the audit log shows acceptable behavior.
- **Live mode is a manual, explicit toggle** — never defaulted, never enabled by the assistant.
- Risk limits live in `config/trading.toml` and are enforced in code, not prompts.
- Leo's standard rule holds: the assistant will not place real trades on the user's behalf
  without the user's explicit go-live decision; this module is the user's own software acting
  under limits the user set.

---

## 5. Security model (full PC control)

- **Deny-by-default permissions.** Leo operates only inside allow-listed directories and an
  allow-listed set of apps/commands. Everything else is refused.
- **Confirmation gates.** Delete, overwrite, mass file ops, running arbitrary commands, and
  anything outward-facing require a spoken/typed "yes".
- **Prompt-injection defense.** Content Leo *reads* (files, future emails/web) is data, never
  commands. Instructions embedded in read content are surfaced to the user, not executed.
- **Full audit log.** Every command/action recorded with timestamp and outcome.
- **Rollback.** Known-good snapshots so self-healing can restore rather than improvise.

---

## 6. Suggested repository layout

```
Leo_Assistant/
├─ IMPLEMENTATION_PLAN.md        # this file
├─ README.md
├─ pyproject.toml / requirements.txt
├─ config/
│  ├─ leo.toml                   # models, permissions, schedules, paths
│  └─ permissions.toml           # allow-listed dirs/apps/commands
├─ leo/
│  ├─ core/                      # service entrypoint, state, config
│  ├─ orchestrator/              # router, intent, permission gate
│  ├─ models/                    # ModelBackend interface + local/cloud impls
│  ├─ voice/                     # wake word, STT, TTS, barge-in
│  ├─ memory/                    # vector + structured stores
│  ├─ tools/                     # file/app/calendar/command tools
│  ├─ agents/                    # coding, research, system-ops agents
│  ├─ observability/             # logging, metrics, traces
│  └─ scheduler/                 # cron-like jobs
├─ clients/
│  └─ desktop/                   # thin voice/chat client
└─ tests/
```

---

## 7. Phased roadmap

### Phase 1 — "It feels like Jarvis" (MVP)
- [x] Project scaffold, config, logging.
- [x] Core service + thin client split (local HTTP, token-protected).
- [x] Voice loop: Whisper (CPU) → local model (Ollama) → Piper (CPU), on **Pipecat**
      (replaced the hand-rolled loop; Silero VAD for turn-taking).
- [ ] Streaming + barge-in for low latency. *Streaming is in. Barge-in only works with
      headphones: on speakers the mic is muted while Leo talks (no echo cancellation yet).*
- [ ] Wake word. *Works by matching "hey leo" in the transcript; a trained wake-word model
      (so Whisper doesn't run on all speech) is still to do.*
- [x] Orchestrator with basic intent routing (phrase patterns, then model function calling).
- [x] `ModelBackend` interface (local impl now; cloud stub).
- [x] Memory: SQLite conversation history + semantic long-term memory
      (**fastembed + sqlite-vec** instead of Chroma: no server, no VRAM).
- [x] Safe tools: reminders (natural dates, recurring, snooze), file lookup, calendar read,
      remember / recall / forget.
- [x] Permission + confirmation layer.
- [x] Text-chat fallback.
- [x] Tool-calling eval set (`python -m leo eval`) to choose models and catch regressions.
**Done when:** you can hold a spoken conversation, get answers, set reminders, and it
remembers context — fully offline.

### Phase 2 — Control + heavier brains
- [x] PC-control tools (app launch, open file, write document, scoped command runner,
      file ops) behind confirmation.
- [x] Coding agent (Aider in an isolated git worktree; never merges or pushes).
- [x] On-demand heavy model path (local). *`[models.heavy]` (`qwen3-coder:30b`, chosen after
      benchmarking on the target laptop: ~28 s cold load, ~15 tok/s vs the 7B's ~23). Used
      only when asked ("think hard", "take your time", "use the big model") and for
      diagnosis; spoken heads-up first; falls back to the 7B if not pulled or it fails to
      load; re-warms the 7B after it unloads. Ollama `:cloud` models refused for it.*
- [ ] Opt-in cloud model (e.g. Claude) for the heavy path, per-request consent. *The cloud
      backend is still a stub; on this hardware it's the only route that is both smarter
      and fast.*
- [x] Expanded permissions config + audit log coverage.
- [x] Spoken reminders and coding-job results in the Pipecat voice path (plus a Windows
      toast, so they are seen when Leo's window is not in front).
- [x] MCP client, so new tools come from existing servers behind the same permission gate.
      *Official `mcp` SDK on a background event loop; stdio and streamable-HTTP servers from
      `[mcp.servers.*]` in permissions.toml. Deny-by-default (`allow` lists), every call
      confirmed unless `no_confirm` (destructive tools always), audited as
      `mcp:<server>:<tool>`, results labelled as data. `leo mcp` lists tools; health check +
      watchdog reconnect; tool list follows reconnects.*

### Phase 3 — Self-healing
- [x] Full observability (traces/metrics). *OpenTelemetry spans for turns, model calls
      (time to first token), tools and memory recall, plus Pipecat's voice spans, stored in a
      local SQLite file (`data/telemetry.db`, no collector, nothing sent out). Metrics are
      computed from the spans; JSON logs carry trace ids. `leo status`, `GET /status`.*
- [x] Health checks + watchdog (auto-restart dead components). *Checks: Ollama + model,
      DB integrity, disk, failed-turn rate, latency. Watchdog restarts the reminder notifier
      (dead or hung) and a local Ollama, with backoff and a crash-loop limit.
      `leo supervise <command>` restarts a crashed Leo process.*
- [x] Known-good snapshots + rollback. *Config files + a consistent SQLite backup of Leo's
      DB + the git commit, taken after healthy checks (daily, or when config changed).
      `leo supervise` rolls config back to known-good on a crash loop after a config edit
      (never permissions.toml or data). Data restore is manual and confirmed
      (`leo snapshot restore`); every restore is itself snapshotted, so it can be undone.
      Code is never rolled back automatically (approval-gated).*
- [x] LLM failure-diagnosis from logs → proposes fix; code changes approval-gated. *Runs on
      a newly failing check and on a supervisor crash loop (one notification with cause and
      fix), or `leo diagnose`. Known failures answered by a deterministic playbook (works with
      Ollama down); the rest by the local model with structured output over an evidence
      bundle (log errors + tracebacks, failed spans, source at the failing lines, config
      changes, crash stderr). Local backend only; log text treated as data. Code fixes run only
      via `leo diagnose fix <id>` after approval, as a coding-agent job on its own branch.*
- [x] Scheduler runs health checks at configured times. *APScheduler: interval plus
      crontab-style `[health] cron` times; notifies on failure and recovery.*

### Phase 4 — Self-learning (research agent)
- [ ] Decide online policy (this component needs internet — explicit, manual enable).
- [ ] Research agent monitors sources → summarizes relevant improvements.
- [ ] Produces reviewable proposals/PRs. **Never** silent self-edits.

### Phase 5 — Trading agent (crypto, autonomous within limits)
- [ ] Pick exchange; wire adapter in **testnet/paper mode only**.
- [ ] Market-data feed + feature/signal layer.
- [ ] **Risk manager** (position/loss/exposure caps) + kill switch — build before any LLM decisions.
- [ ] LLM decision module whose output must pass the risk manager.
- [ ] Backtesting engine; validate before paper.
- [ ] Full audit log; run paper for a defined period.
- [ ] Live mode behind an explicit, manual user toggle (not before paper results are reviewed).

### Later — "server" evolution
- [ ] Move core service to a home server; desktop/phone/room-mics become clients.

---

## 8. Honest risks & limits

- **6 GB VRAM caps local intelligence.** Daily tasks and light coding are great locally; hard
  multi-file reasoning needs the opt-in cloud route or a GPU upgrade.
- **Latency vs quality trade-off** in voice — streaming everywhere is essential.
- **Full PC control is a real attack surface** — the security model in §5 is non-negotiable.
- **"Self-learning" is the most over-hyped feature** — scoped to *propose, human approves*.
- **Model swap latency** — loading the heavy model on demand costs a few seconds on first hit.
- **Autonomous crypto trading is the highest-risk component by far.** LLMs have no proven edge
  on price; most "AI trading agent" results online are overfit, cherry-picked, or grift. Real
  money can be lost fast. Mitigated (not eliminated) by the caged risk manager, kill switch,
  and a long mandatory paper-trading period. Treat profitability as unproven until your own
  audit log says otherwise.

---

## 9. Open items to revisit later (not blocking Phase 1)
- Exact wake-word engine (openWakeWord vs Porcupine licensing).
- Which cloud model for the opt-in heavy path.
- Research agent's online policy (Phase 4).
- GPU upgrade decision for stronger local coding.
- Crypto exchange choice for the trading agent (Binance vs Coinbase vs Kraken) + which has the
  best paper/testnet sandbox.
- Trading strategy/signal design and the exact risk-limit values (Phase 5).
```
