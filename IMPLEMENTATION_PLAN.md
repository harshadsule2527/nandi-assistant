# Nandi — Voice-First Personal AI Assistant

> A Jarvis-style, voice-first personal assistant with an orchestrator + specialist-agent
> architecture. Local-first by design: every model runs on this machine, none cloud or paid.

Status: **Phases 1–4 and 6 built (open items are unticked below; Phase 6's online model
discovery to do); Phase 5 deferred**
Last updated: 2026-12-14

---

## 1. Vision & guiding principles

Nandi is a voice-first assistant that helps with day-to-day tasks and can control the user's
PC (apps, files, commands) within scoped permissions. Chat is a fallback; **voice is the
primary interface**.

**Principles (these override feature ambitions when they conflict):**

1. **Local-first.** By default nothing leaves the machine. Voice, reasoning, and memory all
   run locally, with no cloud or paid models (see §4.2). Internet access and the research
   agent go online only when you turn them on.
2. **Lean before clever.** Start with one router + a few tools. Promote a tool to a full
   "agent" only when it genuinely needs multi-step reasoning. Over-agenting is the main
   failure mode of projects like this.
3. **Safety is built in, not bolted on.** Destructive or outward-facing actions require
   confirmation. Permissions are deny-by-default. Everything the assistant does is logged.
4. **Deterministic recovery; proven, reversible self-modification.** Auto-recover from
   *known* failures automatically. Nandi may change itself only when tests and benchmarks prove
   the change, it is within the autonomy level the owner chose, and it can be rolled back
   (Phase 6). Framework switches, major versions and code written from web content always
   need human approval.
5. **Client/service split from day one.** Voice I/O is a thin client talking to a local
   service, so "desktop now, server later" needs no rewrite.

---

## 2. Hardware reality (decided)

| Item            | Decision                                                        |
|-----------------|-----------------------------------------------------------------|
| GPU VRAM        | **6 GB dedicated** (ignore the 21.9 GB "shared" figure — slow)  |
| Control scope   | Full PC: apps, files, commands (scoped + gated)                 |
| Privacy model   | **Local only**: no cloud or paid models                         |
| Deployment      | Desktop now; designed to move to a home server later            |
| Local model cfg | **Lean resident model + bigger local model on demand**          |

**What 6 GB means in practice:**
- A **7B model at 4-bit** (~4.5 GB) is the resident local brain. Fast, good for voice chat,
  routing, tool use, light coding.
- **STT and TTS run on CPU** to leave the GPU free for the LLM.
- Heavy multi-file reasoning/coding is **not fast locally** at this VRAM — it uses the bigger
  local model, only when asked.

---

## 3. High-level architecture

```
┌──────────────────────────────────────────────────────────────┐
│  VOICE I/O CLIENT  (thin; can later run on other devices)      │
│  STT → wake phrase / your voice → [service] → Streaming TTS    │
│  + barge-in (interrupt) + text-chat fallback                   │
└───────────────┬────────────────────────────────────────────────┘
                │ (local socket / HTTP to the service)
┌───────────────▼────────────────────────────────────────────────┐
│  NANDI CORE SERVICE                                                │
│                                                                  │
│  ┌────────────────────────────────────────────────────────┐    │
│  │ ORCHESTRATOR (router)                                    │    │
│  │  • pick model (everyday or heavy, both local)            │    │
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
│  MODEL LAYER (pluggable): local 7B (resident) │ local 30B        │
│                 coder model (on demand); offline mock fallback   │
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
| Stage      | Choice                                        | Runs on | Notes |
|------------|-----------------------------------------------|---------|-------|
| Wake       | "Hey Nandi" matched in the transcript; or the owner's voice (CAM++) | CPU | No wake-word model yet. |
| STT        | Parakeet TDT 0.6B v2 (sherpa-onnx)            | **CPU** | Hotword "Nandi"; faster-whisper optional. |
| TTS        | Pocket TTS                                    | **CPU** | Kokoro or Piper optional. |
| Turn-taking | Silero VAD + Smart Turn (Pipecat)            | CPU     | Waits out mid-sentence pauses. |
| Barge-in   | WebRTC echo cancellation                      | CPU     | User can cut Nandi off mid-sentence. |

Target: **< 800 ms to first spoken word**, via streaming at every stage.

### 4.2 Model layer (pluggable backend)
- **Resident local:** Qwen2.5-7B-Instruct (Q4_K_M) via **Ollama** or `llama.cpp`. Handles
  routing, chat, tool use, light coding.
- **On-demand local:** `qwen3-coder:30b` with CPU offload, for "think hard" turns, diagnosis
  and coding. Slow, so used only when asked.
- **No cloud models:** Nandi runs only local models; no cloud or paid model path, not even
  opt-in (decided 2026-12-10; the unbuilt cloud stub was removed).

### 4.3 Orchestrator
- Python. Receives transcript + context, classifies intent, selects a `ModelBackend`, routes
  to a tool/agent, enforces the permission + confirmation layer, manages conversation state.

### 4.4 Tools & System/Ops
- Scoped command runner (allow-listed dirs/apps), file ops, calendar, app launch/control.
- **Every destructive / outward-facing action** (delete, overwrite, bulk ops, send) requires
  explicit confirmation and is logged.

### 4.5 Memory
- **Vector store:** fastembed embeddings searched with `sqlite-vec` inside SQLite, for
  semantic long-term memory.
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
- Nandi's standard rule holds: the assistant will not place real trades on the user's behalf
  without the user's explicit go-live decision; this module is the user's own software acting
  under limits the user set.

---

## 5. Security model (full PC control)

- **Deny-by-default permissions.** Nandi operates only inside allow-listed directories and an
  allow-listed set of apps/commands. Everything else is refused.
- **Confirmation gates.** Delete, overwrite, mass file ops, running arbitrary commands, and
  anything outward-facing require a spoken/typed "yes".
- **Prompt-injection defense.** Content Nandi *reads* (files, future emails/web) is data, never
  commands. Instructions embedded in read content are surfaced to the user, not executed.
- **Full audit log.** Every command/action recorded with timestamp and outcome.
- **Rollback.** Known-good snapshots so self-healing can restore rather than improvise.

---

## 6. Repository layout

See [Layout](README.md#layout) in the README. The code graph (`graphify update .`, see
[Code graph](README.md#code-graph)) shows how the modules connect.

---

## 7. Phased roadmap

### Phase 1 — "It feels like Jarvis" (MVP)
- [x] Project scaffold, config, logging.
- [x] Core service + thin client split (local HTTP, token-protected).
- [x] Voice loop: Whisper (CPU) → local model (Ollama) → Piper (CPU), on **Pipecat**
      (replaced the hand-rolled loop; Silero VAD for turn-taking). Now Parakeet and Pocket
      TTS (§4.1).
- [ ] Streaming + barge-in for low latency. *Streaming is in. Barge-in on speakers via
      WebRTC echo cancellation (livekit's prebuilt module), replacing the half-duplex mute
      (kept as fallback); an interrupted answer stops the model. First version ran the
      canceller in Pipecat's audio filters: a standalone test on the laptop speakers removed
      24–29 dB of echo, but in the first live session (2026-12-02) Nandi heard its own first
      words about 1 s into 4 replies and answered them. Now Nandi drives the mic and speakers
      itself (sounddevice callbacks feed the canceller in step with the sound card,
      `nandi/voice/aec_transport.py`); verified in simulation and on the real devices (no gaps,
      no errors). Still to do: `nandi echo-check` (after `--no-aec` shows the mic hears the
      speakers) and a live session on speakers, then tick.*
- [ ] Wake word. *Works by matching "hey nandi" in the transcript; a trained wake-word model
      (so speech recognition doesn't run on all speech) is still to do. Confirmed live
      2026-12-14 in the owner's voice, after the rename to Nandi: "Hey Nandi" was transcribed
      correctly and woke it.*
- [ ] Wake on the owner's voice, in any words ("are you there", "suno", "kidhar ho").
      *Built: speaker recognition (CAM++ via sherpa-onnx, `nandi/voice/speaker.py`), one-time
      `nandi voice-enroll`, checked against each segment while asleep
      (`nandi/voice/voice_wake.py`); instant reply to call phrases; "go to sleep" pauses it
      until a wake phrase. Verified end to end with synthetic voices through the real
      pipeline: the enrolled voice scored 0.74 and woke Nandi, another voice scored 0.32 and was
      ignored. Still to do: enroll the real voice, check `voice-enroll --check` scores
      (own voice vs. TV or another person), a live session, then tick. Live session
      2026-12-14 (voice enrolled): speech apparently not meant for Nandi scored 0.69-0.82 as
      the owner and woke it several times, while the owner's "Hey Nandi" scored 0.61, so one
      threshold can't separate them. The owner turned voice wake off (`voice_wake = "off"` in
      `config/nandi.local.toml`). Don't tick until the scores separate.*
- [x] Orchestrator with basic intent routing (phrase patterns, then model function calling).
- [x] `ModelBackend` interface (local implementations only).
- [x] Memory: SQLite conversation history + semantic long-term memory
      (**fastembed + sqlite-vec** instead of Chroma: no server, no VRAM).
- [x] Safe tools: reminders (natural dates, recurring, snooze), file lookup, calendar read,
      remember / recall / forget.
- [x] Permission + confirmation layer.
- [x] Text-chat fallback.
- [x] Tool-calling eval set (`python -m nandi eval`) to choose models and catch regressions.
**Done when:** you can hold a spoken conversation, get answers, set reminders, and it
remembers context — fully offline.

### Phase 2 — Control + heavier brains
- [x] PC-control tools (app launch, open file, write document, scoped command runner,
      file ops) behind confirmation.
- [x] System controls (2026-12-15, `nandi/tools/system_control.py`): volume and mute (Core
      Audio via pycaw), play / pause / next / previous / "what's playing" (Windows media
      session via pywinrt, media keys as the fallback), screen brightness
      (screen-brightness-control) and locking the PC, on the fast path with whole-sentence
      patterns (spoken numbers via text2num, a few Hinglish phrasings) and as model
      functions. Local APIs only; no confirmation except `lock_pc` if you add it. Idea taken
      from OpenUltron's "instant commands", which skip the model the same way. Lesson: the
      7B model is sensitive to the order of the function list; the tool sits just before
      the memory tools because other positions cost unrelated eval cases (see
      `build_registry`). Check `nandi eval` with and without a new tool before adding one.
- [x] Screen reading (2026-12-15, `nandi/tools/screen_read.py`): "what's on my screen?" —
      an in-memory screenshot (mss) of the active monitor, answered by a local vision model
      (`qwen3-vl:4b-instruct` on Ollama, all on the GPU, 4k context). It swaps with the 7B
      on the 6 GB GPU (~10–14 s first look, 1–3 s follow-ups) and re-warms the 7B after
      (the heavy model's re-warm). Its answer ends the turn (`Tool.answers_directly`), so
      screen text never feeds a web search in the same turn; slow tools now say something
      first (`Tool.heads_up`). Idea from OpenUltron's local `read_screen`. Eval placement
      mattered again: it sits right after the web tools. "For future reference, ..." and
      "..., keep that in mind" became memory fast-path phrasings, because the 7B stopped
      choosing `remember` for them reliably as tools were added.
- [x] App usage (2026-12-15, `nandi/usage/`, `nandi/tools/app_usage.py`, `nandi usage`):
      "what apps did I use today?", "how long was I on Chrome yesterday?". A background job
      (owning process only) looks at the app in front every 5 s and adds the time to
      `data/app_usage.db`: app names from the program's own version info, never window
      titles. Not counted: idle over 2 min (unless media plays), the lock screen / desktop /
      Start, gaps (sleep, another process taking over), ignored apps. Kept 90 days. Idea
      from OpenUltron's usage tracker, kept local. Eval placement: right after screen
      reading (next to the system controls, "show me which programs are running" went 0/3).
- [x] Desktop clicks (2026-12-15, `nandi/tools/desktop_click.py`, `nandi/windows.py`):
      "click Save", "click the Downloads link in Chrome", "what can I click?". Windows UI
      Automation (`uiautomation`): one cached FindAll per window (~0.1 s; Chrome 0.15 s),
      then the control's own Invoke / Toggle / Select / Expand, so the pointer never moves.
      Safety: a click on Delete / Send / Buy / Install / OK / Yes / Allow ... always asks
      (`click_risky`, outside `require_for`, like MCP calls); the question names the control
      actually found; "yes" re-checks and clicks nothing if the window changed; never in
      password managers, Windows' credential prompts or `[apps] deny`. The orchestrator now
      validates before deciding whether to ask, so a tool can find its target first. Web-view
      apps (WhatsApp, Claude) expose only unnamed panes: Nandi says so. A vision-model
      fallback (find the label on a screenshot) would cover them; not built. Idea from
      OpenUltron's desktop_click. Eval: the tool made the 7B "remove" a reminder in words
      only ("I already paid X, you can drop that reminder"); that is now a reminders fast
      path.
- [x] Secret redaction (2026-12-15, `nandi/redact.py`): keys, tokens, passwords and private
      keys become `[REDACTED]` in the console and file logs, the audit log, conversation
      memory, long-term memory and telemetry spans; "remember my password is ..." is refused;
      web searches / news / page reads with a secret aren't sent. Provider patterns from
      detect-secrets (its quick-scan mode flags every word and returns only prefixes, so its
      patterns are used directly, keeping the name before a value readable); Nandi's own
      rules for current OpenAI / Anthropic / Google keys, whole JWTs, private key blocks,
      secrets said in words and long random tokens (hex left alone: git hashes, trace ids).
      Idea from OpenUltron's analytics redaction. Not retroactive; STT training turns are
      left as said.
- [x] Coding agent (Aider in an isolated git worktree; never merges or pushes).
- [x] On-demand heavy model path (local). *`[models.heavy]` (`qwen3-coder:30b`, chosen after
      benchmarking on the target laptop: ~28 s cold load, ~15 tok/s vs the 7B's ~23). Used
      only when asked ("think hard", "take your time", "use the big model") and for
      diagnosis; spoken heads-up first; falls back to the 7B if not pulled or it fails to
      load; re-warms the 7B after it unloads. Ollama `:cloud` models refused for it.*
- [x] ~~Opt-in cloud model for the heavy path.~~ *Dropped 2026-12-10: Nandi stays fully local,
      no paid or online models; the stub was removed.*
- [x] Expanded permissions config + audit log coverage.
- [x] Spoken reminders and coding-job results in the Pipecat voice path (plus a Windows
      toast, so they are seen when Nandi's window is not in front).
- [x] MCP client, so new tools come from existing servers behind the same permission gate.
      *Official `mcp` SDK on a background event loop; stdio and streamable-HTTP servers from
      `[mcp.servers.*]` in permissions.toml. Deny-by-default (`allow` lists), every call
      confirmed unless `no_confirm` (destructive tools always), audited as
      `mcp:<server>:<tool>`, results labelled as data. `nandi mcp` lists tools; health check +
      watchdog reconnect; tool list follows reconnects.*

### Phase 3 — Self-healing
- [x] Full observability (traces/metrics). *OpenTelemetry spans for turns, model calls
      (time to first token), tools and memory recall, plus Pipecat's voice spans, stored in a
      local SQLite file (`data/telemetry.db`, no collector, nothing sent out). Metrics are
      computed from the spans; JSON logs carry trace ids. `nandi status`, `GET /status`.*
- [x] Health checks + watchdog (auto-restart dead components). *Checks: Ollama + model,
      DB integrity, disk, failed-turn rate, latency. Watchdog restarts the reminder notifier
      (dead or hung) and a local Ollama, with backoff and a crash-loop limit.
      `nandi supervise <command>` restarts a crashed Nandi process.*
- [x] Known-good snapshots + rollback. *Config files + a consistent SQLite backup of Nandi's
      DB + the git commit, taken after healthy checks (daily, or when config changed).
      `nandi supervise` rolls config back to known-good on a crash loop after a config edit
      (never permissions.toml or data). Data restore is manual and confirmed
      (`nandi snapshot restore`); every restore is itself snapshotted, so it can be undone.
      Code is never rolled back automatically (approval-gated).*
- [x] LLM failure-diagnosis from logs → proposes fix; code changes approval-gated. *Runs on
      a newly failing check and on a supervisor crash loop (one notification with cause and
      fix), or `nandi diagnose`. Known failures answered by a deterministic playbook (works with
      Ollama down); the rest by the local model with structured output over an evidence
      bundle (log errors + tracebacks, failed spans, source at the failing lines, config
      changes, crash stderr). Local backend only; log text treated as data. Code fixes run only
      via `nandi diagnose fix <id>` after approval, as a coding-agent job on its own branch.*
- [x] Scheduler runs health checks at configured times. *APScheduler: interval plus
      crontab-style `[health] cron` times; notifies on failure and recovery.*

### Phase 4 — Self-learning (research agent)
- [x] Decide online policy (this component needs internet — explicit, manual enable).
      *Off until `[research] enabled = true`; the only component that goes online. HTTPS GET
      to `allowed_hosts` only (pypi.org, github.com), redirects elsewhere refused, generic
      User-Agent, no cookies or personal data, size cap and timeout (`nandi/research/fetch.py`).
      Every request logged; every run in the audit log with the URLs fetched. Judging is local
      (Ollama `:cloud` refused).*
- [x] Research agent monitors sources → summarizes relevant improvements. *Every pyproject
      dependency on PyPI (yanked and pre-releases skipped) with GitHub release notes since the
      installed version, plus RSS/Atom feeds (Ollama, Aider). Each new finding is judged once by
      the local model with structured output (relevant, importance, summary, impact for Nandi's
      files, steps, code change), fetched text treated as untrusted. Daily from `daily_at`,
      only when nobody has talked to Nandi for `idle_mins`; catches up a missed day; one run
      across processes (file lock + last run). Live test 2026-12-03: 34 pages, 21 findings;
      top ones mcp 2.3.0 (major, outside pyproject's range) and pipecat-ai 1.17.0. The 30B
      judged far better than the 7B (which invented files), so `model = "heavy"` is the default.*
- [x] Produces reviewable proposals/PRs. **Never** silent self-edits. *Proposals in
      `data/research.db`; `nandi research list | show | apply | done | dismiss`. Upgrade
      commands are written by Nandi, never taken from the model or the page. `apply` shows the
      exact task, needs your yes, and runs the coding agent on its own branch (never merged or
      pushed, audited). Package upgrades must be installed first. Code changes are kept only for
      relevant medium or high findings.*

### Phase 5 — Trading agent (crypto, autonomous within limits)
*Deferred (2026-12-03): the owner is building a separate trading application. Later, Nandi
will use that application (e.g. as an MCP server behind Nandi's permission gate) rather than
trade by itself; the items below then apply to that integration.*
- [ ] Pick exchange; wire adapter in **testnet/paper mode only**.
- [ ] Market-data feed + feature/signal layer.
- [ ] **Risk manager** (position/loss/exposure caps) + kill switch — build before any LLM decisions.
- [ ] LLM decision module whose output must pass the risk manager.
- [ ] Backtesting engine; validate before paper.
- [ ] Full audit log; run paper for a defined period.
- [ ] Live mode behind an explicit, manual user toggle (not before paper results are reviewed).

### Phase 6 — Self-improvement (closed loop)
*Added 2026-12-03. Goal: once built, Nandi improves its own speed and quality by itself:
Phase 4 learns what is new, Phase 3's safety net protects, and this phase closes the loop:
**try → prove → adopt → watch → roll back if worse**. A change is adopted only when
measurements show it is no worse anywhere and better somewhere, and only within the
autonomy level the owner chose. Order: after Phase 2's cloud item, before the §10 fixes.*

- [x] **Benchmark suite** (`nandi bench`), the measure of "better". *`nandi/improve/bench.py`:
      tools (the eval plus the owner's reviewed cases: pass rate, decision time), reply (five
      prompts: first words and full reply), stt (the owner's clips from `nandi stt record`
      through Whisper as configured: word error rate with `jiwer`, time per audio second), wake
      (owner clips and `data/bench/others/` against the voice profile: lowest owner score, gap
      to other voices), memory (ten facts and questions: recall). The model is asked at
      temperature 0 so runs repeat; each metric has a noise tolerance. Instead of one stored
      baseline, every trial measures before and after back to back on the same machine, so
      load and model state cancel out. Speed still swings with other load on the PC (a run
      during the test suite was 30-55% slower), so a change that was only slower is measured
      again in a later run before it is rejected. Reply speed is measured through the
      orchestrator, not the full voice pipeline. Live check 2026-12-03: 81 s per run; tools
      95.7% on qwen2.5:7b in both runs of a trial (repeatable).*
- [x] **Trial runner.** *`nandi/improve/trial.py`. Package: `uv lock --upgrade-package
      name==version` on a scratch copy of pyproject/uv.lock, then a new venv identical to
      Nandi's (`uv pip sync` of its exact versions), benchmarked, upgraded, tested, benchmarked.
      Setting: Nandi's own venv with a config overlay (`NANDI_CONFIG_EXTRA`); the owner's files are
      never touched. Code: a copy of the tree as it is (uncommitted changes included), patched
      with the coding agent's branch diff. Trials write no telemetry (it would skew probation),
      log every command to `trial.log`, and stop when the owner starts talking; a run stopped
      that way is recorded as `daily-stopped` and doesn't count as the day's run, so the next
      quiet moment runs again (fixed 2026-12-15: an interrupted trial had used up the day, and
      only one trial finished between 12-03 and 12-15). Live check
      2026-12-03: dateparser 1.5.0 -> 1.5.1 tried end to end in 340 s (venv, tests, two
      benchmarks): adopt; qwen2.5:3b as the everyday model in 181 s: first words 1384 -> 850 ms
      but tools no better, so proposed, not adopted. A real switchover and undo on a throwaway
      venv put dateparser and uv.lock forward and back exactly.*
- [x] **Autonomy levels** (`[improve] level`, default 1). *`nandi/improve/policy.py`. Level 1
      adopts package updates in range when tests pass and nothing got worse (no gain needed:
      their value is fixes the benchmark can't see), and settings only with a quality gain; a
      setting that is only faster is proposed, because the benchmark can't yet judge a
      smaller model's conversation. Level 2 adds code fixes for diagnosed failures (the coding
      agent writes them on its own branch). Owner-only at any level: major or out-of-range
      versions, settings outside `[improve] tunable`, code from web content.*
- [x] **Supply-chain guard.** *Every package an upgrade changes in `uv.lock` must be older than
      `min_release_age_days` (from the lock's upload times), checked before the trial, since a
      trial already runs the package's code. Simpler and more exact than `exclude-newer`,
      which would also force downgrades of current packages. Every adoption and undo is audited.*
- [x] **Adopt safely.** *`nandi/improve/adopt.py`. A switch happens only while no Nandi process
      runs (each holds a lock file in `data/run/`): Windows locks a running program's files.
      Under `nandi supervise`, an idle Nandi exits with code 75 and the supervisor switches before
      restarting it; otherwise at the next start or `nandi improve switchover`. The live state
      must still match the trial, then a snapshot, then every replaced file and package version
      is recorded; a failed step undoes everything. Nandi never commits: changes show as
      uncommitted. The owner is told what changed, with the numbers.*
- [x] **Watch and auto-rollback.** *`nandi/improve/watch.py`: for `probation_hours` real
      conversations (telemetry `nandi.turn`) are compared with `baseline_days` before; errors up
      10 points or first words 30% slower undoes the change at the next switch, and it is
      never tried again. A crash loop under the supervisor undoes the change in probation
      first. Wake and STT failures in live use aren't tracked yet (no telemetry for them).*
- [ ] **Discover, not only upgrade.** *Partly: chat models already pulled in Ollama that fit
      `max_model_gb` and support tools become candidates (nothing is downloaded), and any
      setting values listed in `[improve.explore]` (a Whisper size, a persona, a memory model)
      are tried. Still to do: searching online (Ollama library, Hugging Face) for new speech,
      voice and speaker models.*
- [x] **Learn from its own use.** *`nandi/improve/cases.py`: a request followed by a correction
      ("no, I meant...") is saved for review; `nandi improve review` asks what Nandi should have
      done, and the answer joins `data/evals/own_cases.jsonl`, which every benchmark (so every
      trial) includes as its own measure. Prompt variants are tried by listing `app.persona`
      values in `[improve.explore]`. Failed turns alone aren't mined: the span doesn't keep the
      request text.*
- [x] Docs, commands in the README, and tests. *`tests/test_improve.py` (29): verdict and
      tolerances, decision rules, trials through a fake shell (package, too-new release,
      failing tests, regression, no baseline, setting overlay, patch that no longer applies,
      owner talking), switchover and undo (comments kept, failure undone, stale state, another
      Nandi running), probation (regression undone, good change kept), corrections to cases, the
      cycle and its back-off, the supervised restart.*
- [x] **One start for everything.** *`nandi start` runs supervised Pipecat voice (`--no-voice`:
      the service) and `nandi autostart on` puts `nandi start` in the Windows Startup folder
      (`nandi/health/autostart.py`, no admin rights; until 2026-12-15 the shortcut ran
      `nandi voice` unsupervised, and `autostart status` now flags such a shortcut). Chat starts the same background features
      as voice. Several Nandi processes can run at once; one owns the shared jobs (health,
      diagnosis, research, self-improvement, probation) through `data/run/background.lock`
      and another takes over when it exits (`nandi/health/owner.py`); a second voice or
      `nandi start` exits cleanly instead of answering twice.*
- [x] **Mistakes worked on at the next quiet moment.** *`nandi/health/idle.py`: what failed
      while you talked (failed spans, ERROR log lines since the last diagnosis) gets one
      diagnosis once nobody has talked to Nandi for `[diagnosis] idle_mins`; then the cycle's
      `mistakes` run mines corrections and, at level 2, writes and tries the proposed fix
      (`[improve] mistake_gap_mins`; daily sources wait for the daily run). Trial steps and
      coding jobs run through `nandi/improve/proc.py`: stopped with their process tree within a
      second of you talking or Nandi exiting, recorded as "wait", and a trial left "trialing"
      by a Nandi that stopped is tried again. Tests: `tests/test_background.py` (13) and 4 more
      in `tests/test_improve.py`.*

### Later — "server" evolution
- [ ] Move core service to a home server; desktop/phone/room-mics become clients.

---

## 8. Honest risks & limits

- **6 GB VRAM caps local intelligence.** Daily tasks and light coding are great locally; hard
  multi-file reasoning is slow on the heavy model, and only a GPU upgrade changes that.
- **Latency vs quality trade-off** in voice — streaming everywhere is essential.
- **Full PC control is a real attack surface** — the security model in §5 is non-negotiable.
- **"Self-learning" is the most over-hyped feature.** Nandi adopts only what it can prove by
  measurement, within the owner's chosen level, with automatic rollback; big changes stay
  proposals. A change is only as good as the benchmark that judged it, so the benchmark must
  cover what matters (speed, understanding, wake, tools) and grow from real failures.
- **Model swap latency** — loading the heavy model on demand costs a few seconds on first hit.
- **Autonomous crypto trading is the highest-risk component by far.** LLMs have no proven edge
  on price; most "AI trading agent" results online are overfit, cherry-picked, or grift. Real
  money can be lost fast. Mitigated (not eliminated) by the caged risk manager, kill switch,
  and a long mandatory paper-trading period. Treat profitability as unproven until your own
  audit log says otherwise.

---

## 9. Open items to revisit later (not blocking Phase 1)
- Whether to train a wake-word model (openWakeWord), so recognition needn't run on all speech.
- ~~Research agent's online policy (Phase 4).~~ Decided: see Phase 4.
- GPU upgrade decision for stronger local coding.
- Crypto exchange choice for the trading agent (Binance vs Coinbase vs Kraken) + which has the
  best paper/testnet sandbox.
- Trading strategy/signal design and the exact risk-limit values (Phase 5).
```

---

## 10. Issues from live sessions — fix after all phases are built

Decided 2026-12-03: finish every phase first, then come back to these.

- [ ] **Fully multilingual voice: understand and speak any language** (the goal is any
      language, not only Hindi). The recogniser (Parakeet now, Whisper `base.en` then) is
      English-only. In the 2026-12-03 session,
      Hindi came out as made-up English ("How do you feel about your children's children?"),
      so Nandi answered nonsense. Needs a multilingual Whisper with language detection, replies
      in the language spoken, a TTS voice for each language (Piper has many, e.g. `hi_IN`), and
      a check of how well the local model writes each language.
- [x] **Internet access for news and current affairs.** Nandi had no web access, so it
      answered "I can't fetch real-time news" (2026-12-03: "global news", "US markets"; again
      2026-12-04: "give me some current affairs"). *Built 2026-12-04 (`nandi/tools/web.py`,
      `[web]`, off until you turn it on): news headlines from Google News RSS (`feedparser`)
      straight from phrases like "what's the news"; web search for the model (`ddgs`, no key);
      reading a page's main text (`trafilatura`) through a fetcher that allows only public
      http(s) addresses, re-checks every redirect, caps size and time, and logs each URL.
      Plus `open_website` (always on): a site in the default browser or a named one and
      profile. The same session also showed the fuzzy matcher scoring a short name highly
      when its words were a subset of what was said ("news channel" opened a game file
      `news.sii`; "Chrome and open News Channel in Chrome" opened the News app); names now
      have to cover the words spoken (deny lists stay lenient). Live check: the 7B answered
      "who won the latest Test" and "gold price today" from memory with invented sources, so
      questions about recent things are now searched before it answers (with dated news), and
      the resident model runs at an 8192 context (a search plus a page overflowed 4096).*
- [x] **Stuck on the offline fallback after Ollama came back.** 2026-12-04: Nandi started right
      after boot, before Ollama; the watchdog started Ollama (answering 28 s later), but the
      backend was chosen once at start, so every reply stayed "[mock] …". *Fixed: Nandi starts a
      local Ollama that isn't running and waits for it (`start_if_down`, `start_wait_secs`);
      `nandi.models.failover` answers from the fallback only while Ollama is down, checks every
      `retry_secs` (10 s), switches back and re-warms the model. Live: switched 9.5 s after
      Ollama answered, next reply 0.4 s.*
- [x] **Slow writing: part of the 7B on the CPU.** Ollama's free-memory estimate (5.0 of 6 GB,
      minus a 457 MB margin) left 5 of 29 layers on the CPU: 26 tokens/s. *Fixed 2026-12-04:
      `[models.ollama] num_gpu = 99` (resident model only; back to Ollama's split for the
      session if a load runs out of GPU memory). 58 tokens/s, 4.65 GB on the GPU, 1.2 GB free.*
- [ ] **Answers with the actual number or result.** Recent-question answers are grounded but
      thin: headlines say gold "fell", not the price. Next: read the top fresh article (or a
      keyless data source for weather/prices) before answering, within the voice time budget.
- [ ] **A sentence cut in two by a pause.** "I want you to give me some global news" [pause]
      "various countries": Nandi replied after the pause, the rest of the sentence interrupted
      it, and the two halves were answered as separate requests. The interrupted reply was
      also saved to history although it was never heard. Fix: join a fragment that interrupts
      a reply not yet spoken to the request before it, and save only what was said.
- [ ] Still to verify on the laptop speakers: `nandi echo-check` (barge-in, Phase 1), and the
      voice-wake scores against the TV or another person (`nandi voice-enroll --check`).
- [ ] **Voice wake is triggered by other talk** (2026-12-14, see Phase 1). Off for now. Needs
      a better enrolment or a second signal before turning it back on.
