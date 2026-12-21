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
- **Dashboard (Phase 7, planned):** `nandi dashboard` is its own local process. It reads
  `telemetry.db` (spans plus new events, logs, heartbeats, capabilities and resources
  tables) and pushes updates to the browser over Server-Sent Events, so it keeps working
  when Nandi is down.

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
- [x] Mic recovery (2026-12-15, `nandi/voice/device_recovery.py`, `DeviceAudio.reopen`):
      an unplugged headset, a Bluetooth drop or waking from sleep reopens the mic and
      speakers on the Windows defaults instead of leaving Nandi deaf. Triggers: Core Audio
      device events (pycaw `MMNotificationClient`), or no mic blocks for 3 s / a stream that
      stopped. PortAudio reads the device list once, so a reopen re-initializes it
      (`sd._terminate/_initialize`); reopens are serialized (two at once would reset PortAudio
      under each other). No mic: says so once, retries 2/3/5/10 s. Live: a killed mic
      stream came back in 1.5 s; a reopen takes ~0.7 s. Not covered: the PyAudio fallback
      without echo cancellation. Physical unplugging still to be confirmed by the user.
- [x] Morning brief (2026-12-15, `nandi/tools/morning_brief.py`): "good morning" (before
      noon), "brief me", "what does my day look like": today's calendar, reminders due
      today, yesterday's screen time and, with `[web]` on, the headlines; each part only
      when it has something. `python -m nandi brief`; `[brief] at` delivers it daily as a
      notification. Eval placement (3 runs per case): after calendar_read, nothing got worse.
- [x] Hinglish yes/no (2026-12-15, `_yes_no` in the orchestrator): "haan, kar do",
      "theek hai", "mat karo", "rehne do", Devanagari, Marathi "ho" / "nako". "acha" and
      "ji" alone aren't yes. Limit: the English Parakeet model hears "haan", "nahi", "nako"
      but turns "kar do" / "bilkul" / "theek hai" into English sound-alikes (tested with
      Nandi's own voice); hotwords helped some words and broke "haan", so not used. The
      answers were added to the Hinglish STT training prompts: the fine-tune is the fix.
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

### Phase 7 — Observability dashboard (planned 2026-12-15)

**Goal.** One local page that answers, within seconds of opening it: what is Nandi doing
right now, which capabilities exist and which are running, how well they perform, which
services are up, what failed and why, how long things take, and which models are in use.
It is an operations and debugging tool. It does not replace voice as the primary interface
(§1), and it is not the companion overlay (see "Later").

**Rules for this phase.**
1. **Real data only.** Every number comes from runtime instrumentation or a named data
   source. No mock data and no hard-coded statuses in the dashboard. A service with no
   recent data shows **Unknown** (or **Not instrumented**), never healthy by default.
2. **Monitoring never hurts Nandi.** All new writes go through bounded, non-blocking queues
   (like the existing `BatchSpanProcessor`). When a queue is full, events are dropped and
   counted, never waited on. A failure in monitoring code is logged and swallowed. Measure
   turn latency with and without the new instrumentation, and keep the difference under
   ~5 ms per turn.
3. **The dashboard is its own process.** `nandi dashboard` reads the local stores and keeps
   working when Nandi, Ollama or a dependency is down, so it can show that they are down.
4. **Local and offline.** It binds to `127.0.0.1` only. All frontend libraries are bundled
   (no CDN, no web fonts from the internet). Nothing is sent anywhere (§1, no online or paid
   services).
5. **No secrets.** Everything stored is already redacted by `nandi/redact.py` (logs, audit
   log, memory, spans). The dashboard API also redacts again on the way out. The service
   token is never shown.
6. **Build on what exists.** Reuse the OpenTelemetry spans, `TelemetryStore`, health checks,
   the audit log, diagnoses and the background owner. Extend them; don't rewrite them.

**What already exists (audit 2026-12-15).**
- Traces: OpenTelemetry spans in `data/telemetry.db` for `nandi.turn` (with `nandi.intent`:
  confirm / tool / agent / chat, and the heavy-model flags), `nandi.model` (backend, model,
  `nandi.first_chunk_ms` = time to first token, `nandi.chunks`, `nandi.cancelled`),
  `nandi.tool`, `nandi.memory.recall`, `nandi.http.chat`, the health, diagnosis, snapshot,
  watchdog, improve and research spans, plus Pipecat's STT / TTS / turn spans (metrics on).
- Logs: JSON lines in `logs/nandi.log` with trace and span ids. They rotate at 2 MB × 5,
  which is only a few days of history.
- Audit log (`audit_log` in `data/nandi.db`): every tool action with status, ok and a
  redacted message.
- Health: 8 checks (Ollama + model, database, MCP, config, disk, turn errors, latency,
  watchdog components), stored in `health_checks`, every `[health] interval_secs` (300 s).
- Diagnoses (`diagnoses` table): cause, confidence and fix steps for failures.
- Capabilities: the tool registry (about 19 built-in tools) plus MCP tools.
- Redaction everywhere (`nandi/redact.py`).

**Gaps this phase closes.**
- No "running now" view: spans are stored only when they finish.
- No token counts: Ollama's last chunk has `prompt_eval_count` / `eval_count` /
  `eval_duration`, and Nandi drops them.
- Model fallback (`FailoverBackend`) and mic recovery (`device_recovery`) only write log
  lines, not events.
- Turn spans don't say what was asked (the request text isn't kept), so a trace can't show
  the original request.
- History: spans are kept 7 days and the logs only a few days. A 30-day view needs more.
- Health coverage: nothing checks the vision model, the audio devices, the scheduler jobs
  (usage sampler, morning brief, research, improve), the reminder notifier, the embedding
  model or the voice model files. Outages can take up to 5 minutes to show.
- Liveness: nothing says "this Nandi process is alive" between health runs.
- No live channel: the HTTP service answers whole requests only, and refuses browser pages.

**Architecture (decided).**

```
 Nandi processes (voice / service / notifier)          nandi dashboard (own process)
 ┌──────────────────────────────────────────┐          ┌───────────────────────────────┐
 │ spans (OTel) ─► BatchSpanProcessor ──────┼─► spans  │ FastAPI + uvicorn, 127.0.0.1  │
 │ span starts  ─► event queue ─────────────┼─► events │  read-only SQLite connections │
 │ logs         ─► QueueHandler ────────────┼─► logs   │  tails events/logs by rowid   │
 │ health, failover, mic, alerts ───────────┼─► events │  ─► SSE stream to the browser │
 │ heartbeat (every 10 s) ──────────────────┼─► procs  │  REST for history and detail  │
 │ capability snapshot (at start) ──────────┼─► caps   │  static UI (bundled assets)   │
 └──────────────────────────────────────────┘          └───────────────────────────────┘
                     data/telemetry.db (WAL; several writers, one reader)
```

- **Transport: SQLite as the bus, SSE to the browser.** Nandi already has several
  processes writing `telemetry.db` in WAL mode, so new tables there need no new IPC and
  survive restarts. The dashboard server tails new rows by `rowid` (one indexed query
  about every 0.5 s, on the server only) and pushes them to the browser over Server-Sent
  Events (`sse-starlette`). Event ids are rowids, so a reconnecting browser sends
  `Last-Event-ID` and gets what it missed. The browser reconnects with backoff. If the SSE
  stream is down, the page falls back to refreshing every 15 s and says it's not live. SSE
  instead of WebSockets because the flow is one-way, and SSE has the resume behaviour built
  in.
- **Server:** FastAPI + uvicorn (already installed through `mcp` / Pipecat; add them to a
  new `dashboard` extra). Read-only API: overview, activity, traces/{id}, capabilities and
  their history, services and their history, logs (filters), errors/{id}, models,
  analytics?window=1h|24h|7d|30d, alerts, stream.
- **Access:** `127.0.0.1` only. The `Host` header is checked (as in `nandi/service/server.py`).
  `nandi dashboard` opens the browser with a one-time code, swapped for an `HttpOnly`,
  `SameSite=Strict` session cookie. Only the dashboard's own origin is accepted. The API
  is read-only in this phase, with one exception added in the redesign (2026-12-16):
  `POST /api/chat` passes what the owner types to Nandi's own service (`nandi serve`,
  `[dashboard] service_url`), with the service token read server-side. It needs the session
  cookie, a JSON body and an `X-Nandi-Dashboard` header; every other write is refused.
- **Frontend:** TypeScript, built with Vite. *(Built without Preact: plain TypeScript
  modules render each view, so there is no runtime dependency at all.)* The built files are committed under
  `nandi/dashboard/static/`, so running Nandi never needs Node, only changing the UI does.
  uPlot for the time-series charts in Trends, and hand-drawn SVG / canvas for the Line
  and the Score (see "Design direction"), which no chart library draws. No CSS framework
  and no component kit: Nandi's own design tokens. `nandi dashboard --window` shows it in
  a pywebview window (Edge WebView2) instead of the browser.

**Design direction (owner's rule: nothing ordinary).** The owner rejected a common
dashboard look. This is not the usual template: a sidebar, a row of KPI number cards,
identical rounded panels, a neon accent on black. The design comes from what Nandi is: a
voice assistant whose work is a rhythm of turns (you speak, it hears, thinks, acts,
speaks). Every visual choice below was checked against "would this look the same in any
SaaS dashboard?" and changed if it would. Draft, to be approved on a clickable mockup
before D4 starts.

- **The one bold element: the Line.** A full-width live band across the top of every
  page, the last 15 minutes by default (zoom out to a day). Four lanes, in a turn's
  order: *hear* (STT), *think* (memory recall + model), *act* (tools), *speak* (TTS).
  Each turn draws its real spans as segments in those lanes, so a glance shows what
  Nandi is doing now (the right edge), how long things take (segment widths), gaps,
  and where something failed (a notch in the lane, never a red flood). Lane position is
  the main encoding and each lane is labelled, so colour is never the only cue. This
  replaces the "big numbers on top" hero: the answer to "is Nandi OK?" is the rhythm
  itself, plus one sentence.
- **Health as one sentence, not a grid of tiles.** Under the Line: "Listening. All 11
  services answer. 1 alert: the vision model is missing." Every clause is a link to its
  detail. Unknown is said in words ("the notifier hasn't reported for 12 minutes"),
  never shown as green.
- **Traces as a score.** A turn's detail page reads like a line of music: your words on
  top, Nandi's reply on the bottom, the steps between them on the same four lanes and
  the same time axis as the Line, so the two views read the same way. Expanding a step
  shows its attributes, linked log lines and errors. Not the usual waterfall of grey
  bars.
- **Services as a real map, kept secondary.** Nandi's core in the middle, its real
  dependencies around it (Ollama and its three models, the SQLite stores, MCP servers,
  audio devices, scheduler jobs), drawn from the health data. A connection carries a
  short pulse when it's used. Only one per service, never decorative.
- **Errors as case files.** A failure opens one page with what happened, where (file
  and line), the affected turn, the impact (did you get a reply, was a fallback used),
  and the cause and fix from `diagnoses`. Calm: a critical mark and an icon + label,
  with text in the normal ink.
- **Navigation by asking, not a sidebar.** Five views (Now, Traces, Capabilities,
  Services, Trends) in a thin top bar, plus a command box (`/` or Ctrl+K) that takes an
  execution id, a tool name or "errors today". Keyboard-first.
- **Motion: one moment.** On load the Line draws in once. After that, only the live
  edge moves, and only while Nandi is working. Nothing else animates on its own.
  `prefers-reduced-motion` stops both. Motion otherwise only answers a click (expand,
  open).
- **Colour.** Night `#141B2D` (page), Dusk `#1C2540` (raised areas), Rule `#2C3657`
  (lines), Moon `#E6E9F5` (text), Haze `#9AA3C2` (secondary text). No separate accent
  hue: the live edge and focus use Moon. Lane colours, validated with the dataviz
  skill's `validate_palette.js` in dark mode on Night (adjacent pairs, every check
  passes; worst CVD ΔE 15.1, normal-vision 19.4, all ≥ 4.6:1 contrast): hear `#e24d8b`,
  think `#338ced`, act `#00a888`, speak `#9887ef`. This order matters: blue next to
  violet, or aqua next to rose, fails. Status colours are reserved and never used for
  lanes: good `#0aac23`, warning `#fbb315`, serious `#f18a59`, critical `#dc3c3d`
  (critical is 3.9:1, fine for marks but not for text, so status text stays in Moon
  with an icon).
- **Type.** Fonts already on Windows, so nothing is downloaded and it works offline:
  Bahnschrift (a DIN-style instrument face with tabular figures) for headings, numbers,
  times and axis labels; Segoe UI Variable Text for body text; Nirmala UI as the
  fallback for Devanagari in transcripts; Cascadia Mono only for log lines. Body text is
  15 px, labels 12.5–13 px and the main numbers 24–40 px. (Anek was the first choice,
  but the v1 mockup showed it can't be relied on without bundling a web font.)
- **Words.** Plain, in the interface's voice: "Ollama stopped answering at 14:02. Turns
  used the fallback reply for 3 minutes." Not "ERROR: upstream unavailable".
- **Quality floor.** Readable down to a laptop at 1280 px (a phone layout is
  secondary), visible keyboard focus, a table view for every chart, no information in
  colour alone.

**Data added to `telemetry.db`.**
- `events`: kind, ts, process, trace_id / span_id, name, status, summary, and redacted JSON
  details. Kinds: span start (from a `SpanProcessor.on_start`), health status change,
  model fallback / back, mic reopen / no mic, alert opened / resolved, process start / stop.
- `logs`: ts, level, logger, process, trace_id, span_id, message, exception (redacted).
  Written by a stdlib `QueueHandler` / `QueueListener`. WARNING and above are always
  stored; INFO is stored up to `[dashboard] log_level`, and DEBUG only when asked. The JSON
  file log stays as it is (diagnosis reads it).
- `processes`: one row per Nandi process (pid, command, started, last heartbeat, owner of
  background jobs, version / git commit). A heartbeat older than 3 intervals = down.
- `capabilities`: name, description, the functions offered to the model, confirmation
  class, source (built-in / MCP server), enabled or disabled and why. Written at start and
  whenever MCP tools change.
- `resources`: CPU and RAM of each Nandi process (psutil), GPU memory and use (NVML via
  `nvidia-ml-py`, optional), and which models Ollama has loaded (`/api/ps`). Sampled every
  30 s by the background owner.
- New span attributes: `nandi.tokens.in`, `nandi.tokens.out`, `nandi.tokens_per_sec` on
  `nandi.model`; on `nandi.turn` the route, the session, and a request summary (redacted,
  first 200 characters; `[dashboard] keep_request_text = false` turns it off).
- Retention: `[observability] retention_days` default 30 (spans, events, logs,
  resources), INFO logs 7 days. The prune job already exists.

**Status rules (shown in the UI exactly as defined here).**
- **Capability:** *Executing* (a start event with no end yet), *Failed* (its last run
  failed), *Disabled* (turned off by config, permissions or `[apps] deny`, with the reason),
  *Idle* (otherwise), *Never used* (no runs in the window). Success rate, average and p95
  time, and last run come from `nandi.tool` spans and the audit log.
- **Service:** *Online*, *Degraded* (a WARN check, or slow responses), *Offline* (FAIL or
  unreachable), *Unknown* (no result newer than 2 check intervals). Uptime is computed from
  the `health_checks` history.
- **Nandi itself:** *Running* (fresh heartbeat), *Not responding* (stale heartbeat, process
  alive), *Stopped*.

**Steps.**
- [x] **D1 — Instrumentation.** *(done 2026-12-15)* The `events`, `logs`, `processes`, `capabilities` and
      `resources` tables, with a schema version and migration in `TelemetryStore`.
      Span-start events. The log `QueueHandler`. Token counts from Ollama. Model fallback,
      heavy-model fallback and mic recovery events. Heartbeats. The request summary.
      Retention. Tests: a full queue drops instead of blocking; a missing or locked DB
      doesn't break a turn; nothing unredacted reaches the new tables; turn latency
      overhead stays under the 5 ms target.
- [ ] **D2 — Health coverage.** New checks: the vision model is present in Ollama,
      audio input/output devices (from `device_recovery` state), scheduler jobs (last run,
      next run, missed runs), the reminder notifier, the embedding model, the STT / TTS
      model files, and the web / research sources only when `[web]` is on (otherwise *Not
      enabled*). A cheap fast probe of Ollama (`/api/version`, every `[dashboard]
      probe_secs`, default 15 s) so an outage shows within seconds. A *Unknown* state
      for stale results. Each check reports response time, last success, last failure and
      the failure reason.
- [x] **D3 — Dashboard server.** *(done 2026-12-16; also `/api/services/{name}`,
      `/api/system` (does `nandi serve` answer?) and `POST /api/chat`)* `nandi dashboard [--port 8766] [--window]`: the
      `nandi/dashboard/` package, the read-only API, the SSE stream with resume, sign-in by
      one-time code, Host / Origin checks. Tests: it starts and serves with Nandi stopped,
      with `telemetry.db` missing, and with a locked DB; no secret leaves the API.
      Document the command in the README.
- [x] **D4a — Design mockup, approved before D4.** A clickable mockup of Now (the Line +
      the health sentence), a trace Score and an error case file, filled with a real
      recorded session from `telemetry.db` (no invented numbers). The owner approves or
      redirects it. Made with the frontend-design and dataviz skills, and critiqued
      against the generic-dashboard checklist (sidebar, KPI cards, identical panels, neon
      accent, monospace labels, eyebrow labels) before it's shown.
      *v1 built 2026-12-15 and rejected by the owner as beginner-level: flat navy
      space, small flat text, faint outlined boxes on the Line, no real instruments, a
      font that never loaded, and it was judged from a 600 px preview. v2 rebuilt the
      same day, waiting for the owner's verdict. It keeps the data model, lanes and case
      file, and adds:
      depth (layered panels and lit backgrounds);
      a Vitals ring with one arc per health check;
      a "Who is using Ollama" strip, where amber marks time shared with a background job;
      first-word bars against the 5 s threshold;
      "Running now" with live timers;
      a services map with moving lines while a model works;
      a health rail above the Line;
      lanes that grow to fit stacked tracks.
      Lesson: the owner wants a rich, premium instrument, not austere minimalism, and
      every view must be checked at 1440×900.
      v3 (same day, after "good, now fine-tune it, interactive but not messy"):
      the Nandi logo in the header and at the centre of the services map;
      a scrubber under the header for the whole replay, which you can click or drag;
      drag across the Line to zoom into a stretch of time, with "Reset zoom";
      click a lane's name to show only that lane;
      hovering any turn lights it up in every panel and dims the rest;
      keyboard shortcuts (Space, ←/→, N/P, 1–3, [ ], Esc, ?);
      the legend moved under the Line;
      the unbuilt views were removed from the navigation. v1 is kept beside it as `mockup.v1.html`.
      Files:
      `data/design/dashboard-mockup/mockup.html` (git-ignored; it holds real transcripts).
      It replays 15 Dec 10:46–10:55 at 1–40× speed, with 2-minute, 5-minute and whole-window zoom
      and a Ctrl+K box. `export_replay.py` beside it re-exports the data and rebuilds the
      page. Things the mockup taught:
      (1) overlapping work needs stacked tracks inside a lane (two turns and a background
      job ran at once);
      (2) the Line needs zoom, because a few busy minutes get squeezed;
      (3) a model call reads best as an outline while waiting for the first word, then
      filled while writing;
      (4) the 5-minute health check showed Ollama down 10:47–10:52, but the log says it
      was answering again at 10:47:08 (this is D2's fast probe);
      (5) the turn that failed at 10:53 overlapped the research agent's
      `qwen3-coder:30b` calls on the same Ollama, which Nandi's own diagnosis didn't
      mention. The case file's "Also on Ollama at the time" section is what showed this.
      (6) "time waiting while shared" must be a union of intervals, or two turns waiting
      at once double-count it.*
- [ ] **Logo (draft 2026-12-15, `data/design/logo/index.html`).** Nandi's head seen
      from the front:
      ears open to the sound waves coming in, after the temple custom of whispering
      wishes into Nandi's ear, which he carries to Shiva;
      horns rising like Shiva's crescent;
      the tripundra on the forehead;
      a temple bell at the neck.
      v2 (the owner asked for a hologram like OpenUltron's live particle orb): Nandi's head
      is drawn in about 11,000 points of light. They are rendered with WebGL2 and additive
      light, with a soft halo pass and a 2D-canvas fallback, above a turning projector ring.
      The light moves differently in each voice state and takes that state's
      dashboard lane colour:
      - resting: breathes;
      - heard its name: bursts and re-forms;
      - listening (rose): streams flow into the ears;
      - thinking (blue): specks spiral into the tripundra;
      - working (teal): a crescent circles the horns, and the three lines light up in turn;
      - speaking (violet): the bell swings and sends out ripples;
      - something broke (red): glitch tears.
      The head turns toward the pointer. Reduced motion starts it still, and picking a
      state is the owner asking for motion. Same shape and story as v1; only the technique
      is borrowed, not Ultron's look or code. v1, SVG only, is in `index.v1.html`. The line
      mark stays for small sizes (favicon, tray, header) because points of light blur
      below about 160 px. For D4, move it into the Vite app (raw WebGL2 or vendored
      three.js). Its states then read the real bus events (`stt`/`turn`/`nandi.model`/
      `nandi.tool`/`tts` spans) instead of the demo tour, and the voice level comes from
      the mic meter. The owner approved v2 for now (2026-12-15) and plans more changes later.
- [x] **D4 — Core UI.** *(done 2026-12-16, then redesigned the same day.)* The first build
      followed the mockup; the owner judged it "another generic, AI-generated dashboard" and
      asked for a complete redesign around the approved hologram. The redesign:
      - **The hologram is the page's centre.** The logo v2 is ported faithfully to
        `ui/src/holo.ts` (same points, shaders and per-state motion) and driven by the live
        state, derived in `ui/src/live.ts` from running spans: `nandi.tool` → working,
        `tts` → speaking (a wake acknowledgement → heard its name), a running turn →
        thinking, `stt` or the seconds after a wake → listening, a turn that just failed or
        a critical issue → error, no live process → greyed "Not running". The page sits on
        the hologram's own void, so the projection has no frame.
      - **One persistent presence column** (hologram, state sentence, a box to type to
        Nandi, the microphone): centre stage on the home page between "What Nandi relies
        on" and "Right now", docked on the left on every other page, a strip on tablets.
      - **Plain-words operations** (`ui/src/ops.ts`): each request as its real steps
        (asked → understood as → recalled → model → tool → said / failed).
      - **System** grouped by what each part is for, with state (Healthy / Degraded /
        Unavailable / Connecting / Unknown, shape + word), what it affects, when it was
        checked and how to fix it. **Issues**: what, where, when, impact, automatic
        recovery seen in the log, what to do; the top bar always shows the count.
      - No cards, gradients or glow: hairlines on the void; the six state lights are the
        only saturated colour. Responsive at 1280 / 1100 / 700 px. Reduced motion holds
        the hologram still (state changes still show), with an *Animate* switch.
      Known gap, shown as such rather than invented: no "needs setup" data for
      capabilities. (The mic level and the mute, gaps at first, were added the same day:
      see "Voice levels and mute" below.)
      As first specified: Now (the Line, the health sentence, what's running and the live activity feed (time,
      execution id, task, capability, status, duration). Traces: the Score for each
      turn's real steps (memory recall → model → tool → model → reply, plus STT / TTS for
      voice), each step expandable to its attributes, errors and linked log lines.
      Capabilities list and detail page. Services map, list and detail page with
      history. Logs with filters (time, component, level, capability, execution id).
      The command box. Screenshot each view and critique it before calling it done.)
- [ ] **Redesign 2: the Instrument (2026-12-16).** The owner found the D4 redesign still "not what
      I wanted"; the one requirement was the live hologram at the centre. Three concepts on a
      replay of a real session (`data/design/redesign/`: A Sanctum, B Mandala, C Instrument); the
      owner picked **C**. *Stage 1 done: the home page is a heads-up display. The hologram sits
      inside a dial of the last 40 s of real work, one ring per lane outside in (hear, think, act,
      speak; now at the top like a clock's hand, background model calls dashed, failures red;
      `ui/src/rings.ts`). Four corner readouts: System (one bar per health check, the running
      processes), Brain (models in Ollama and their GPU memory, CPU and RAM), Today (requests by
      hour, failed, cut short, typical first word; new `GET /api/summary`), Voice (the microphone
      as voice reports it, its level). The last exchange runs as subtitles under the dial. On other
      pages the dial docks on the left. Stage 2: restyle the other pages to match.*
      *Hologram states and size, fixed 2026-12-17 (`.kiro/specs/hologram-live-states`). The owner
      saw it not follow its states. Causes: Windows animation effects are off on this PC, so the
      page got `prefers-reduced-motion` and froze the hologram; 26 of 29 tool runs took under
      500 ms (median 40 ms) and fell between redraws; a running speech span has no text, so
      "Yes?" couldn't be told from a reply; finished spans reached the page up to 5 s late
      (OpenTelemetry's 5 s batch). Fixes: the hologram moves unless "Hold still" is pressed; a
      sequencer (`ui/src/sequencer.ts`, `episodes.ts`) plays each real step in order for at
      least its minimum (wake 1.8 s, working and thinking 1.5 s), at most ~3 s behind, and never
      a step that didn't happen (7 fast-check properties, `npm test`); voice emits `voice.wake`;
      spans are written every 0.5 s and the stream polls every 0.5 s when quiet. Measured
      through the page: "what's the volume" now shows Thinking 1.5 s, then Working 1.5 s (before:
      Working never appeared). The head is ~23% larger (rings moved out, stage 64% → 71%, head
      zoom 1.18), no scrolling at 1440×900 or 1280×800. Still to check by voice: the wake burst
      and listening/speaking with the owner at the mic.*
- [x] **Voice levels and mute (2026-12-16).** The voice process serves its live levels and
      the mic mute on 127.0.0.1 (`nandi/voice/control.py`: an OS-chosen port and a per-run
      token in `data/run/voice.json`, local Host only, no web pages). Not in
      `telemetry.db`: ten samples a second would grow it forever. Levels are measured where
      the sound really is: the mic after echo cancellation and the half-duplex gate
      (`MicGate`), Nandi's voice as the output transport writes it to the speakers. The
      mute replaces mic audio with silence of the same length, so wake-word detection and
      speech recognition get nothing while VAD timing is kept; it is saved in
      `data/run/mic_muted.json` and survives restarts. The dashboard follows voice's
      `/stream` in one thread (`nandi/dashboard/voice.py`), relays it as
      `/api/voice/stream`, and passes the mute through `POST /api/voice/mute` (guarded like
      `/api/chat`). The page shows only what voice reports: the hologram's listening and
      speaking motion follows the real levels (the drawn rhythm when voice doesn't report),
      a meter by the mic line, and a Mute button that changes only once voice confirms.
      `python -m nandi mic on|off|status` does the same from the command line, or sets how
      the next voice run starts. Events `mic.muted` / `mic.unmuted` go to the activity
      feed. Pipecat voice only (the old voice loop has no control channel).
- [ ] **D5 — Models, analytics and resources.** Which model is loaded where, calls, tokens
      in / out, time to first token, tokens per second, failures, timeouts, fallback
      events and heavy-model use. Analytics for 1 h / 24 h / 7 d / 30 d: tasks, success
      rate, time per task, per capability, model latency, errors over time, service
      uptime, CPU / RAM / GPU. Computed by SQL over spans. An hourly rollup table is added
      only if the 30-day queries turn out slow.
- [ ] **D6 — Alerts.** Rules in `[dashboard.alerts]` (thresholds: latency, error rate,
      repeated failures of one capability, a service offline, a model fallback, a stale
      heartbeat, a stopped background job). Evaluated by the background owner, so they
      work without the dashboard open, and stored in an `alerts` table (opened /
      resolved). Notified through the existing notifier, without duplicating the
      `[health] notify` notifications. Shown in the dashboard with severity and time. A
      "Nandi stopped" alert can't come from Nandi itself: the dashboard raises it from the
      heartbeat when it's open.
- [ ] **D7 — Error detail and failure testing.** The error page joins what happened (the
      span and its error), where (component, file and line from the stack trace in the
      log), the affected turn or job, the impact (did the user get a reply, was a
      fallback used), and the cause and fix from `diagnoses` when one exists, or a
      "Diagnose" pointer to `nandi diagnose` when not. Failure scenarios tested end to
      end: Ollama stopped, model timeout, out of GPU memory, an MCP server dead, a tool
      that raises, the DB locked, the mic unplugged, Nandi killed, and the dashboard
      restarted mid-stream.
- [ ] Docs: README commands and config, this plan, and `tests/test_dashboard*.py`.

**Left out on purpose.**
- API cost, rate limits and per-provider endpoint panels: every model runs locally on
  Ollama, so cost is always 0 and there are no rate limits. The models page says "local"
  once instead of showing empty or invented numbers.
- Separate "intent detection → planning → capability selection" stages: Nandi doesn't
  have those as steps (the fast path matches a phrase, otherwise the model picks a tool
  through function calling). The trace shows the real steps and the `nandi.intent` /
  route attributes.
- App usage (`data/app_usage.db`): it's about the owner, not Nandi's health. It is not part
  of this dashboard.
- Controls (restart a component, disable a tool, run a check now): not in this phase.
  When added, they go through the same permission gate and audit log as every other
  action.

### Later — "server" evolution
- [ ] Move core service to a home server; desktop/phone/room-mics become clients.
- [ ] **Companion overlay.** A small always-on-top window: listening / thinking / speaking
      state, the live transcript, what Nandi is doing, confirm / cancel buttons for risky
      actions, and a typing fallback. It uses the event stream built in Phase 7.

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
- [x] **Interruptions counted as failed turns.** 2026-12-16: all 6 "failed turns" of the day
      were `TurnInterrupted` (you talked over Nandi), which raised the turn error rate and sent
      them to diagnosis (#16 blamed latency and a missing package). *Fixed 2026-12-16:
      `traced_iter` records an interruption as `nandi.cancelled`, not an error.*
- [x] **`nandi start` from the system Python.** 2026-12-16: started from Python 3.14 (no
      APScheduler, no Pipecat), the supervisor started voice with it too and it crashed 4 times
      in 9 s. *Fixed 2026-12-16: the supervisor and `autostart on` run Nandi with the project's
      `.venv` Python whenever there is one (`health/supervisor.py::project_python`).*
- [x] **Slow first words while a background job used Ollama.** 2026-12-15/16, over 93 turns:
      first word p50 1.7 s, but the 4 slowest (25-76 s) all waited behind the research agent's
      or a diagnosis's `qwen3-coder:30b` calls on the same Ollama. The research run started
      when idle and judged up to 10 findings (~90 s each) without looking up again, and it
      only knew of finished turns. *Fixed 2026-12-16: a turn that has started counts as you
      talking (its `span.start` event, `TelemetryStore.turn_started`); research checks before
      each finding and every second while the answer streams, closes the request when you
      talk, and a stopped run doesn't use up the day (as self-improvement does). Not covered:
      a 30B call still loading or reading its prompt (nothing streams yet), and the single
      diagnosis call.*
- [x] **Spoken fillers kept commands off the fast path.** "uh do one thing now open uh
      youtube", "now open Gmail", "No, I said open chrome" went to the model (3-9 s to the
      first word, with a claim-check retry) while "open chrome" takes the fast path. *Fixed
      2026-12-16: `registry.strip_fillers` drops leading "uh / um / okay / now / do one thing /
      I said" and inner "uh / um" before the fast path is tried.* "open youtube" / "open gmail"
      (a site named without ".com") still go to the model, which calls `open_website`.
- [x] **End-to-end check, service + dashboard (2026-12-16).** `nandi serve` and `nandi
      dashboard` run together; sign-in, every API view, chat typed through the dashboard,
      each chat appearing on the live stream within ~4 s and as a trace with its real steps,
      and the mute refused with a clear reason while voice is off, all work. Found and fixed:
      (1) *the time was made up*: "what time is it" at 17:27 got "The current time is 14:30"
      from the 7B, twice, without the MCP time tool; now a `clock` tool answers time and date
      questions from the PC's clock on the fast path (`nandi/tools/clock.py`, no function
      offered, so the model's tool list is unchanged); (2) *a cold first reply*: `serve` and
      in-process `chat` didn't load the model at start (voice did), so the dashboard's first
      chat took 18 s; now both warm it in the background (first chat 2.8 s); (3) *dead
      processes shown as "not responding"*: a voice process killed at 11:24 still said so at
      17:05, because a killed process never writes its stop time; now a stale process whose
      PID is gone from this PC is shown as stopped. Not checked: the page as drawn in a
      browser (headless screenshots didn't write a file), and voice (needs the owner at the mic).
- [ ] **Screen reading jammed every request (2026-12-18, 20:19–20:22).** Three "what's on my
      screen" asked in a row ran at once; the first took 78 s (not ~10), the other two hit the
      120 s limit, and 9 requests in between each waited 120 s for the 7B until Ollama was
      judged down and replies came from the offline fallback ("[mock] I heard ..."). Ollama's
      log: it evicted the 7B while loading the vision model, read the free GPU memory too early
      (366 MB of 6 GB) and put the image encoder on the CPU ("disabling multimodal projector
      offload, limited-vram"). *Fixed in code 2026-12-18 (`tools/screen_read.py`): one look at a
      time (a repeat gets "I'm still looking"); the 7B is unloaded and confirmed gone before a
      cold look (`OllamaBackend.unload`); while a look runs, requests that need the 7B are told
      to wait at once instead of queueing (`Orchestrator.gpu_busy`). Tests with a fake Ollama.
      Still to measure with Nandi stopped: the time of a cold look with the GPU freed first.*
- [ ] **Nandi answered other voices and filler (2026-12-18, owner: "it must focus on my voice
      only").** The 12-18 session log said `awake, listening to: anyone`: `voice_wake = "off"`
      (set 12-14 because other talk woke Nandi) also turned off the owner-only check, so the
      room was answered ("She's a yellow man"). And 17 of about 115 logged voice turns were only
      "Yeah." / "Okay." / "So" / "Um", each answered by the model. *Fixed in code 2026-12-18:
      the owner-only check now loads the voice profile on its own (`speaker.setup_voice_check`),
      whatever `voice_wake` says; any wake phrase opens a session for the owner only
      (`[voice] guests_can_wake = false`; the owner's own short "Hey Nandi" scored under 0.68 on
      29 of 36 takes, so it can't prove who said it); other voices dropped while awake are
      reported to the dashboard as "voice not recognised as yours"; bare filler is ignored unless
      Nandi just asked something or has a "Should I ...?" waiting
      (`transcript_filter.is_filler`, `Orchestrator.awaiting_answer`). Separation measured on
      the 12-03 profile (`%TEMP%\nandi_spk.py`, CPU only): owner sentences 0.67-0.92 (69/70 at
      0.68), 36 "Hey Nandi" takes 0.51-0.84, 12 TTS voices standing in for others 0.38-0.64
      (0/12 at 0.68). Still to check live: the scores of a real TV or person in the room (the
      12-14 session had talk at 0.69-0.82, maybe the owner's own), with a fresh enrolment on the
      mic in use.*
- [ ] Still to verify on the laptop speakers: `nandi echo-check` (barge-in, Phase 1), and the
      voice-wake scores against the TV or another person (`nandi voice-enroll --check`).
- [ ] **Voice wake is triggered by other talk** (2026-12-14, see Phase 1). Off for now. Needs
      a better enrolment or a second signal before turning it back on.

## 11. System audit and voice fix (spec: .kiro/specs/system-audit-voice-fix)

### 11.1 Test-suite baseline (before any fix)
- Run: `.venv\Scripts\python -m pytest -q` with `NANDI_CONFIG_EXTRA` cleared, on the working tree at
  HEAD c94effa with the uncommitted Phase 7 files.
- Result: **926 passed, 0 failed**, 2 warnings (pipecat `audioop` and `AudioContextTTSService`
  deprecations), 98.6 s.
- Failing tests: none.

### 11.2 Voice baselines on the owner's recorded sets (before any fix, 2026-12-17)
Measured on the working tree at HEAD c94effa, current config (`[voice.stt]` engine
`sherpa-offline`, `sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8`, app hotwords on;
`voice_wake_threshold = 0.68`). Bench result: `data/bench/results/20261217-baseline-voice.json`
(`nandi bench run --suite stt --suite wake`, 73 s).
- **Speech-to-text words wrong** (`stt.wer`, Whisper normaliser):
  - 70 recorded clips in `data/bench/speech` (20 older clips + 50 from session s20261211-160346):
    **13.9 %** (77 errors in 555 reference words: 39 substituted, 30 dropped, 8 added).
  - The bench figure, which also includes the 11 test-side wake takes: 15.5 % over 81 clips;
    193 ms of CPU per second of audio. No reviewed conversation turns are on the test side yet (0).
  - By kind: Hinglish 100 % (6 clips, all heard as English words), "nandi" sentences 72.7 % (3),
    "Hey Nandi on its own" 60 % (11), apps 31.3 % (8), questions 11.5 % (10), files 8.9 % (6),
    conversation 8.5 % (6), reminders 6.3 % (7), older clips 3.3 % (20), numbers 0 % (4).
- **Wake rate on `data/stt/wake`** (does the transcript contain a wake phrase, `stt/wake.py::wakes`):
  - Bench (11 test-side takes, `stt.wake_pct`): **54.5 %** (6/11).
  - All 36 takes, same recogniser and check: **44.4 %** (16/36). By phrase: "Okay Nandi" 5/6,
    "Hello Nandi" 5/6, "Hey Nandi" 4/12, "Hi Nandi" 1/6, "Nandi" alone 1/6.
    One take came back empty (clip-013, "Nandi."). The rest were misheard as other words:
    "I'm indeed", "In and the", "Paint and this", "Henandy", "Okay, Mandy", "Handy", "Monday".
    So the failures are mostly wrong words, with one empty transcript. Short "Hey/Hi Nandi" fails most.
- **Voice match (speaker score vs. the saved profile, threshold 0.68)**:
  - 70 speech clips (`wake.owner_min`): lowest 0.671, median 0.837; 1/70 below threshold.
  - 36 wake takes (same verifier, measured separately; the bench doesn't score these): lowest 0.506,
    median 0.600, highest 0.843; **29/36 below threshold**. Short wake phrases score far lower than
    sentences, matching the live 0.61 from 2026-12-14.
- **False wakes on TV / other voices: not measured.** There are no recordings of the TV or another
  person: `data/bench/others` doesn't exist, so the bench reports no `wake.margin`. The only number is
  the live 2026-12-14 session, where speech not meant for Nandi scored 0.69-0.82 (see Phase 1).
  To measure it, put TV and other-voice clips (WAV/FLAC/MP3) in `data/bench/others` and re-run
  `nandi bench run --suite wake`.
- **`nandi voice-enroll --check`: not run.** It records live from the mic and waits for Enter before
  each take, so it needs the owner at the mic (with the TV on for the false-wake half).
  Manual script: run `nandi voice-enroll --check`; say "Hey Nandi" 3 times at your normal distance,
  then let the TV play for 3 takes; record each score here.

### 11.3 Defect register (task 2.2, exercised 2026-12-17)
How it was exercised, all on the working tree at HEAD c94effa with the Phase 7 files:
- `nandi audit --json data/audit.json --markdown data/audit.md`: 146 documented functions (65 README
  commands, 81 plan checklist items); 12 commands ran (pass), 0 failed, the rest skipped with a reason.
- Chat: the real `nandi chat`, input piped, mock overlay (`[improve]` and `[research]` off, temp memory db):
  `data/audit_chat.py`.
- Service + dashboard: `nandi serve --port 18765` (mock overlay) and the dashboard app
  (`create_app`, real uvicorn on 18766, real `data/telemetry.db`) linked to it: `data/audit_exercise.py`,
  run twice with the same results (`data/audit_exercise2.log`, `data/audit_ex3.log`).
- Model turns: `nandi serve --port 18775` on the real Ollama (`qwen2.5:7b-instruct`), `[improve]` and
  `[research]` off, temp memory db: `data/audit_ollama.py` → `data/audit_ollama.log`.
- Nothing that acts on the PC was sent. The only file touched was a probe file the harness created in
  `~/Documents/Nandi` for the confirmation check, answered "no", then removed by the harness.
- Verdicts: **pass** (seen working), **fail** (seen not working, or measured below target),
  **not-testable** (not run, reason given), **manual** (needs the owner; script given).
- Harness fix made in this task: `nandi audit` crashed after its run while printing a "→" from the
  plan to the cp1252 console (`UnicodeEncodeError`); it now saves first and prints with replacement
  (`nandi/system_audit.py::run_audit`).

**Defects found (to fix in task 6)**

| id | function | how exercised | result | verdict | reason |
|---|---|---|---|---|---|
| F-1 | file lookup ("find X in my documents") | service chat, mock: "find budget in my documents" | Searched for the whole phrase: `No files matching "budget in my documents"`, 4.9 s; same in both runs | fail | Place words ("in my documents") are kept in the search query instead of picking the folder |
| F-2 | service `POST /chat` with a body that isn't JSON | `{nope` with token and JSON content type | HTTP 500, and a `JSONDecodeError` traceback in the serve log | fail | A client error is answered as a server error; should be 400 like an empty message |
| F-3 | wake phrase ("Hey Nandi") | `nandi bench` + all 36 wake takes (§11.2) | 44.4 % of takes woke (16/36); "Hey Nandi" 4/12, "Hi Nandi" 1/6 | fail | Below the 70 % target; misheard as other words, one empty transcript |
| F-4 | speech-to-text words wrong | `nandi bench` on 70 clips (§11.2) | 13.9 % words wrong | fail | Above the 8 % target |
| F-5 | voice match on wake phrases | speaker verifier on 36 wake takes (§11.2) | 29/36 below the 0.68 threshold | fail | Short phrases score far lower than sentences; voice wake stays off |
| F-6 | Hinglish speech | `nandi bench` by kind (§11.2) | 100 % words wrong on 6 Hinglish clips, heard as English words | fail | English-only recogniser (plan §10, multilingual voice) |
| F-7 | sentence split by a pause answered twice | not re-observed in this task | plan §10 records it open from the 2026-12-03 session; exploration test from task 1.3 covers it | fail | Known open defect, needs the fragment join (task 4.6) |
| F-8 | answers with the actual number (prices, weather) | not sent (could reach `open_website` on the PC); mock gives only the canned reply | plan §10 records it open | fail | Known open defect, not re-observed |

**Observed working**

| function | how exercised | result | verdict | reason |
|---|---|---|---|---|
| text chat, in process | `nandi chat` piped: hello, time, delete probe, "nahi rehne do", /clear, /help, /exit | Exit 0; streamed replies; `/clear` cleared 8 messages; `/help` listed commands; "bye." | pass | Every line answered as documented |
| Hinglish "no" to a confirmation | chat: "delete audit_probe.txt" then "nahi rehne do" | Asked "Should I move ...audit_probe.txt to the Recycle Bin? Say yes or no." then "Okay, cancelled."; file still there | pass | Confirmation gate and `_yes_no` work |
| confirmation gate, English "no" | service: same probe, "no" | Same question, "Okay, cancelled.", file still there | pass | Destructive action waited for a yes |
| service `GET /health` | no token | 200 `{"status": "ok", "backend": "mock"}` (and `"ollama"` on the real run) | pass | Answered as documented without a token |
| service `GET /status` | with and without token | 200 with the health report; 401 without | pass | Token required and enforced |
| service access rules | wrong token, Origin header, text/plain, bad Host, empty message, unknown path | 401, 403, 415, 403, 400, 404 | pass | Each refused as documented |
| clock tool | service and dashboard chat: "what time is it", "what's today's date" | "It's 5:54 pm.", "It's Thursday, 17 December 2026." (correct PC time) | pass | Times and dates match the PC clock |
| reminders | service: "remind me in 2 hours to stretch", "what are my reminders" | `Reminder #1 set: "stretch" for Thu 17 Dec 19:54.`, then listed | pass | Temp db; no real reminder fires |
| remember / forget | service: "remember that ...", "forget that ..." | "Got it - I'll remember that.", "Okay, I've forgotten: ..." | pass | Both confirmed in the reply |
| recall from memory | Ollama service: remember, then "what is my favourite colour" | "Your favourite colour is blue.", 5.9 s | pass | On mock it gets the canned reply (no model), as expected |
| model chat | Ollama service: "who are you", "what is 17 times 23" | Correct answers in 2.7 s and 2.2 s (model warmed in the background) | pass | Correct answers from the real model |
| Hinglish text | Ollama service: "kya haal hai", "mujhe ek joke sunao" | "Aapka haal kaise hain? (How are you?)" (asks back, doesn't answer); an English joke, 2.3-2.5 s | pass | Understood; the first reply is awkward but not wrong. Speech is F-6 |
| morning brief | service: "brief me" (18:00) | "Good evening ... Reminders today: stretch at 7:59 pm. In the news: ..." 0.9 s | pass | Went online for headlines because `[web]` is on, as documented. "good morning" after noon goes to chat, by design |
| calendar read | service: "what's on my calendar today" | "No calendar is configured. ... set [calendar] ics_path" | pass | Clear reason; no calendar configured (known) |
| delete a missing file | service: "delete the file audit_probe_does_not_exist.txt" | `I can't find "audit_probe_does_not_exist.txt".` | pass | Clear message, nothing touched |
| app usage, chat | service: "what apps did I use today" | Says usage is off | not-testable | The overlay turned `[usage]` off; `nandi usage` itself passed (below) |
| dashboard sign-in | no cookie, wrong code, right code | 401, 403, 303 with an HttpOnly cookie | pass | One-time code and cookie work as documented |
| dashboard API views | `/`, `/api/window`, `/api/summary`, `/api/capabilities`, `/api/services`, `/api/services/ollama`, `/api/logs`, `/api/system`, `/api/diagnosis/17`, `/favicon.svg` | All 200 on real telemetry, 0.00-0.23 s; summary: 92 requests today, 0 failed; system: service reachable, backend mock | pass | Every view returns real data quickly |
| dashboard API errors | unknown diagnosis, `minutes=0`, unknown trace | 404, 422, 200 with empty lists | pass | Bad input refused with the right code |
| dashboard guard | cross-origin GET, POST without `X-Nandi-Dashboard`, PUT | 403, 403, 405 | pass | Cross-origin and wrong-method requests refused |
| dashboard chat | `POST /api/chat` "what time is it"; empty message | 200 `{"reply":"It's 5:59 pm.","session":"dashboard"}`; 400 | pass | Goes through the service |
| dashboard live stream | `/api/stream` for 4 s | `pulse` with live processes, then an `update` with a cursor | pass | Live events arrive with a cursor |
| dashboard voice state | `/api/voice`, `/api/voice/stream` (voice not running) | `available: false`, "connecting", then "voice isn't answering" | pass | No made-up levels; shows unavailable |

**Commands (README), from `nandi audit`**

| function | how exercised | result | verdict | reason |
|---|---|---|---|---|
| `version`, `health`, `status`, `usage`, `diagnose list`, `snapshot list`, `research`, `improve`, `improve cases`, `stt status`, `voice --check` | run by `nandi audit`, mock overlay | All exit 0 in 0.2-2.8 s; `health` OK; `voice --check`: wake, stt, tts ready; `stt status`: 50 of 206 prompts | pass | Read-only commands, safe to run under the mock overlay |
| `audit` | this run | Ran; 146 rows | pass | After the print fix above |
| `serve`, `chat --remote` (service path) | exercised above through HTTP | see service rows | pass | `chat --remote` uses the same `POST /chat` (interactive client not piped) |
| `chat` | exercised above, piped | see text chat row | pass | Piped chat works, see the text chat row |
| `dashboard`, `dashboard --no-browser` | API exercised above; page not looked at | `--help` works; HTML served (200, 6.7 kB) | manual | Script: run `nandi dashboard`, check the home page draws the dial and hologram at 1440×900 and 1280×800, type "what time is it" in the command box |
| `start`, `start --no-voice`, `voice --engine pipecat`, `voice --engine pipecat --keep-turns`, `voice --sim` | `--help` only | registered | manual | Script: run `nandi start`; say "Hey Nandi, what time is it", "Hey Nandi, remind me in 5 minutes to stand up", then say "Hey Nandi" alone 5 times; note each miss and what the terminal printed |
| `mic off` (and `mic on`, `mic status`) | `--help` only | registered | manual | Changes the real mic. Script: with voice running, `nandi mic off`, say "Hey Nandi" (no answer expected), `nandi mic status`, `nandi mic on`, say it again |
| `voice-enroll`, `voice-enroll --check` | `--help` only | registered | manual | Script in §11.2 |
| `echo-check --no-aec`, `echo-check` | `--help` only | registered | manual | Needs speakers. Script: run `nandi echo-check --no-aec`, then `nandi echo-check`; talk over the test sound and note whether it stops |
| `stt record`, `stt record --train`, `stt record --wake`, `stt review`, `stt train` | `--help` only | registered | manual | Script: `nandi stt record` and read the prompts shown; `stt train` needs at least 4 min of training speech (was 20 until 2026-12-20; 4.3 min recorded, dry run 15.5% -> 12.5% words wrong) |
| `autostart on/off`, `supervise ...`, `notifier`, `mcp`, `usage --clear`, `brief`, `snapshot create/restore`, `diagnose`, `diagnose fix`, `research run/apply/done`, `improve run/adopt/rollback/switchover/dismiss/review` | `--help` only | registered | not-testable | Change Startup, state or data, start MCP servers that act on the PC, go online, or run trials; `brief` was exercised through chat above |
| `snapshot show <id>`, `research show <id>`, `improve show <id>` | `--help` only | registered | not-testable | Read-only but need an id; run by hand |
| `eval`, `bench`, `bench record`, `bench compare` | `--help` only | registered | not-testable | Need Ollama for minutes; `bench run` was used for §11.2 |
| `pytest -q` | not nested | — | not-testable | Run on its own: §11.1 baseline 926 passed; task 7.1 again |
| `uv venv`, `uv tool install aider-chat`, `ollama pull` ×3 | not run | — | not-testable | Install packages or download models |

**Plan checklist items (81), by what the runs above show**

| function (plan item) | how exercised | result | verdict | reason |
|---|---|---|---|---|
| Phase 1: scaffold/config/logging; core service + thin client; orchestrator routing; ModelBackend; memory; safe tools (reminders, file lookup, calendar); permission + confirmation; text chat | service, chat, Ollama runs above | All answered as documented except F-1 | pass (file lookup: F-1) | Each answered as documented in the runs above, except file lookup (F-1) |
| Phase 1: voice loop; streaming + barge-in; wake word; wake on the owner's voice | §11.2 measurements; `voice --check` ready | Below target (F-3 to F-5); barge-in not verified | fail / manual | Scripts above (`start`, `echo-check`) |
| Phase 1: tool-calling eval | not run | — | not-testable | Needs Ollama for minutes |
| Phase 2: PC control (apps, files, documents, commands), system controls, screen reading, desktop clicks, mic recovery, coding agent, MCP client, spoken reminders | not run | — | not-testable | Act on the PC, the screen or the repo; owner's rule. Tool list in chat shows all registered |
| Phase 2: app usage | `nandi usage` | 53 minutes today, by app | pass | Usage report matches the sampler data |
| Phase 2: audit log coverage | `/api/logs?limit=5` after the service chats | newest rows are `nandi.audit` "audit" entries with a trace id | pass | Every call is audited with its trace id |
| Phase 2: secret redaction | no secret was sent | — | not-testable | Covered by its unit tests only; not exercised end to end here |
| Phase 2: morning brief; Hinglish yes/no | chat and service above | works | pass | Brief and Hinglish yes/no worked in chat and service |
| Phase 2: heavy model path | mock only ("think hard" was stripped and reached the mock) | phrase split seen; 30B not called | not-testable | Loading qwen3-coder:30b takes ~28 s and evicts the 7B |
| Phase 2: cloud model dropped | not re-run here | — | not-testable | Covered by the task 1.4 preservation test (`:cloud` refused) |
| Phase 3: observability, health checks + watchdog, snapshots, diagnosis, scheduler | `health`, `status`, `snapshot list`, `diagnose list`, `/api/services`, `/api/window` | All answered with real data | pass | `diagnose run` (heavy model) and a watchdog restart were not exercised |
| Phase 4: online policy, research agent, proposals | `nandi research` (read-only) | Last run 2026-12-16, findings listed | pass | `research run` not run (goes online) |
| Phase 5: crypto trading (7 items) | — | — | not-testable | Deferred: separate trading app |
| Phase 6: bench, trial runner, autonomy levels, supply-chain guard, adopt, watch, learn from use, docs, one start, idle review | `improve`, `improve cases` (read-only) | Off in the overlay; cases listed | pass (read-only) / not-testable | Trials and adoption change Nandi; not run |
| Phase 6: discover new models | — | open in plan | not-testable | Not built |
| Phase 7: D1, D3, D4a, D4, voice levels and mute | dashboard API above | works; mute not sent (changes the real mic) | pass / manual | Mute script under `mic off` |
| Phase 7: D2, D5, D6, D7, docs, logo, redesign stage 2 | — | open in plan | not-testable | Not built yet |
| Phase 8: home server, companion overlay | — | open in plan | not-testable | Not built |
| §10: multilingual voice | §11.2 | F-6 | fail | Hinglish speech fails, see F-6 |
| §10: internet for news; interruptions as errors; warm first reply (end-to-end check) | "brief me" headlines; `/api/summary` "92 requests, 0 failed, 0 interrupted"; first Ollama turn 2.7 s | seen | pass | Each seen working end to end |
| §10: stuck on fallback; slow writing; system Python; slow first words; fillers | not re-observed | — | not-testable | Need Ollama stopped, GPU readings, the system Python or a busy background job; covered by the suite (§11.1) |
| §10: actual numbers; pause split; echo-check and TV scores; voice wake by other talk | — | F-8, F-7, manual, F-5 | fail / manual | Open defects F-5, F-7, F-8; echo-check needs the owner (manual) |
