# Nandi source map

Use this index with the [project review](PROJECT_REVIEW.md). It covers the tracked Python and TypeScript files at `4ad0a1c`, grouped by the behavior they control. Test links are starting points for each change. Some suites span several areas.

## Runtime and tests

The wake and language follow-up adds [Hindi and Hinglish command matching](../nandi/hinglish.py),
[spoken numbers and times](../nandi/hinglish_time.py),
[name comparison and pronunciation](../nandi/voice/hindi_text.py),
[addressed Hindi speech retries](../nandi/voice/hindi_recovery.py),
[optional offline speech recognition](../nandi/voice/mixed_speech.py) and
[mixed-language regression tests](../tests/test_hinglish.py).

The [project manifest](../pyproject.toml) defines the CLI and install extras. Start with the [shared defaults](../config/nandi.toml) and [tool permissions](../config/permissions.toml). The [test home](../tests/conftest.py) isolates ordinary runtime data and normally copies local overrides. The follow-up adds `NANDI_TEST_PROFILE=defaults` for a run without those overrides. The [MCP fixture](../tests/fixtures/mcp_test_server.py) supports local integration tests.

### Startup and controls

CLI parsing, configuration overlays, application assembly, process logging and shared Windows helpers.

[__init__.py](../nandi/__init__.py) · [__main__.py](../nandi/__main__.py) · [config.py](../nandi/config.py) · [app.py](../nandi/app.py) · [logging_setup.py](../nandi/logging_setup.py) · [windows.py](../nandi/windows.py)

**Related tests** [smoke](../tests/test_smoke.py) · [background](../tests/test_background.py) · [public_files](../tests/test_public_files.py)

### Chat and service

Local and remote text clients and the HTTP service. Trace session selection and client errors here.

[client/__init__.py](../nandi/client/__init__.py) · [client/text_client.py](../nandi/client/text_client.py) · [service/__init__.py](../nandi/service/__init__.py) · [service/server.py](../nandi/service/server.py)

**Related tests** [safety](../tests/test_safety.py) · [notifications](../tests/test_notifications.py)

### Request routing

Phrase matching, model calls, confirmation, cancellation, tool contracts, permissions, auditing and redaction.

[orchestrator/__init__.py](../nandi/orchestrator/__init__.py) · [orchestrator/orchestrator.py](../nandi/orchestrator/orchestrator.py) · [tools/__init__.py](../nandi/tools/__init__.py) · [tools/base.py](../nandi/tools/base.py) · [tools/permissions.py](../nandi/tools/permissions.py) · [tools/registry.py](../nandi/tools/registry.py) · [audit.py](../nandi/audit.py) · [redact.py](../nandi/redact.py)

**Related tests** [agent](../tests/test_agent.py) · [tools](../tests/test_tools.py) · [safety](../tests/test_safety.py) · [redact](../tests/test_redact.py) · [prod_hardening](../tests/test_prod_hardening.py)

### Model backends

Ollama streaming and host selection, heavy model switching, availability checks, and mock replies.

[models/__init__.py](../nandi/models/__init__.py) · [models/base.py](../nandi/models/base.py) · [models/factory.py](../nandi/models/factory.py) · [models/hosts.py](../nandi/models/hosts.py) · [models/ollama_backend.py](../nandi/models/ollama_backend.py) · [models/failover.py](../nandi/models/failover.py) · [models/heavy.py](../nandi/models/heavy.py) · [models/mock_backend.py](../nandi/models/mock_backend.py)

**Related tests** [failover](../tests/test_failover.py) · [heavy_model](../tests/test_heavy_model.py)

### Speech input

Pipecat setup, audio transport, echo control, interruptions, microphone recovery, level reporting and mute.

[voice_pipecat.py](../nandi/voice_pipecat.py) · [voice/__init__.py](../nandi/voice/__init__.py) · [voice/aec_transport.py](../nandi/voice/aec_transport.py) · [voice/echo.py](../nandi/voice/echo.py) · [voice/echo_check.py](../nandi/voice/echo_check.py) · [voice/barge_in.py](../nandi/voice/barge_in.py) · [voice/device_recovery.py](../nandi/voice/device_recovery.py) · [voice/control.py](../nandi/voice/control.py) · [voice/diagnostics.py](../nandi/voice/diagnostics.py)

**Related tests** [echo](../tests/test_echo.py) · [mic_recovery](../tests/test_mic_recovery.py) · [voice_control](../tests/test_voice_control.py) · [voice_diagnostics](../tests/test_voice_diagnostics.py) · [voice_turns](../tests/test_voice_turns.py)

### Recognition and speech output

Owner enrollment, speaker matching, wake state, speech recognition, transcript filtering, phrasing and speech engines.

[voice/enroll.py](../nandi/voice/enroll.py) · [voice/speaker.py](../nandi/voice/speaker.py) · [voice/voice_wake.py](../nandi/voice/voice_wake.py) · [voice/asr.py](../nandi/voice/asr.py) · [voice/stt_pipecat.py](../nandi/voice/stt_pipecat.py) · [voice/transcript_filter.py](../nandi/voice/transcript_filter.py) · [voice/speech_text.py](../nandi/voice/speech_text.py) · [voice/tts_pipecat.py](../nandi/voice/tts_pipecat.py)

**Related tests** [voice_wake](../tests/test_voice_wake.py) · [speech_recognition](../tests/test_speech_recognition.py) · [voice_phrasing](../tests/test_voice_phrasing.py) · [voice_exploration](../tests/test_voice_exploration.py) · [tts_engines](../tests/test_tts_engines.py)

### Legacy voice

Console simulation and the older wake, record, listen and speak loop. The legacy readiness command uses this factory.

[voice/base.py](../nandi/voice/base.py) · [voice/factory.py](../nandi/voice/factory.py) · [voice/loop.py](../nandi/voice/loop.py) · [voice/audio.py](../nandi/voice/audio.py) · [voice/stt_listener.py](../nandi/voice/stt_listener.py) · [voice/textsim.py](../nandi/voice/textsim.py) · [voice/tts_piper.py](../nandi/voice/tts_piper.py) · [voice/wakeword_oww.py](../nandi/voice/wakeword_oww.py)

**Related tests** [smoke](../tests/test_smoke.py) · [speech_recognition](../tests/test_speech_recognition.py)

### Speech datasets and training

Recording prompts, reviewed turns, wake splits, training dispatch and the WSL adapter trainer.

[stt/__init__.py](../nandi/stt/__init__.py) · [stt/common.py](../nandi/stt/common.py) · [stt/prompts.py](../nandi/stt/prompts.py) · [stt/record.py](../nandi/stt/record.py) · [stt/train_prompts.py](../nandi/stt/train_prompts.py) · [stt/turns.py](../nandi/stt/turns.py) · [stt/wake.py](../nandi/stt/wake.py) · [stt/train.py](../nandi/stt/train.py) · [stt/wsl/train_adapter.py](../nandi/stt/wsl/train_adapter.py)

**Related tests** [stt_test_set](../tests/test_stt_test_set.py) · [stt_train](../tests/test_stt_train.py) · [stt_turns](../tests/test_stt_turns.py) · [stt_wake](../tests/test_stt_wake.py)

### Memory

Session history, embedding selection, vector retrieval, replacement, explicit recall and forgetting.

[memory/__init__.py](../nandi/memory/__init__.py) · [memory/store.py](../nandi/memory/store.py) · [memory/embeddings.py](../nandi/memory/embeddings.py) · [memory/vector_store.py](../nandi/memory/vector_store.py) · [tools/memory_tools.py](../nandi/tools/memory_tools.py)

**Related tests** [memory](../tests/test_memory.py) · [memory_semantic](../tests/test_memory_semantic.py)

### Files and apps

Installed apps and aliases, fuzzy ranking, lookup, open, document creation and file changes.

[tools/app_index.py](../nandi/tools/app_index.py) · [tools/app_launch.py](../nandi/tools/app_launch.py) · [tools/fuzzy.py](../nandi/tools/fuzzy.py) · [tools/file_lookup.py](../nandi/tools/file_lookup.py) · [tools/open_file.py](../nandi/tools/open_file.py) · [tools/write_document.py](../nandi/tools/write_document.py) · [tools/file_ops.py](../nandi/tools/file_ops.py)

**Related tests** [pc_control](../tests/test_pc_control.py) · [prod_hardening](../tests/test_prod_hardening.py)

### Desktop and vision

COM work, controls, screen interpretation and UI Automation.

[tools/com_worker.py](../nandi/tools/com_worker.py) · [tools/system_control.py](../nandi/tools/system_control.py) · [tools/screen_read.py](../nandi/tools/screen_read.py) · [tools/desktop_click.py](../nandi/tools/desktop_click.py)

**Related tests** [system_control](../tests/test_system_control.py) · [screen_read](../tests/test_screen_read.py) · [desktop_click](../tests/test_desktop_click.py)

### Daily planning

Clock, calendar, reminder storage, scheduling, notification delivery and the combined brief.

[tools/clock.py](../nandi/tools/clock.py) · [tools/calendar_read.py](../nandi/tools/calendar_read.py) · [tools/reminders.py](../nandi/tools/reminders.py) · [tools/morning_brief.py](../nandi/tools/morning_brief.py) · [scheduler/__init__.py](../nandi/scheduler/__init__.py) · [scheduler/jobs.py](../nandi/scheduler/jobs.py) · [scheduler/notify.py](../nandi/scheduler/notify.py) · [scheduler/reminder_notifier.py](../nandi/scheduler/reminder_notifier.py)

**Related tests** [clock](../tests/test_clock.py) · [reminders](../tests/test_reminders.py) · [morning_brief](../tests/test_morning_brief.py) · [notifications](../tests/test_notifications.py)

### App activity

Foreground app sampling, time ranges, usage reports and the usage CLI.

[usage/__init__.py](../nandi/usage/__init__.py) · [usage/tracker.py](../nandi/usage/tracker.py) · [usage/periods.py](../nandi/usage/periods.py) · [usage/cli.py](../nandi/usage/cli.py) · [tools/app_usage.py](../nandi/tools/app_usage.py)

**Related tests** [app_usage](../tests/test_app_usage.py)

### Web and connected tools

Search, news, page reading, browser launch, external server lifecycle and dynamic tools.

[tools/web.py](../nandi/tools/web.py) · [mcp_client/__init__.py](../nandi/mcp_client/__init__.py) · [mcp_client/config.py](../nandi/mcp_client/config.py) · [mcp_client/manager.py](../nandi/mcp_client/manager.py) · [mcp_client/tools.py](../nandi/mcp_client/tools.py) · [mcp_client/cli.py](../nandi/mcp_client/cli.py)

**Related tests** [web](../tests/test_web.py) · [mcp_client](../tests/test_mcp_client.py)

### Commands and coding

Command execution, isolated worktrees, Aider jobs and handoff of approved fixes.

[tools/command_runner.py](../nandi/tools/command_runner.py) · [tools/coding_agent.py](../nandi/tools/coding_agent.py) · [tools/self_fix.py](../nandi/tools/self_fix.py)

**Related tests** [pc_control](../tests/test_pc_control.py) · [coding_agent](../tests/test_coding_agent.py)

### Health and recovery

Background ownership, monitoring, startup, component recovery, process restarts and snapshots.

[health/__init__.py](../nandi/health/__init__.py) · [health/runtime.py](../nandi/health/runtime.py) · [health/owner.py](../nandi/health/owner.py) · [health/monitor.py](../nandi/health/monitor.py) · [health/checks.py](../nandi/health/checks.py) · [health/watchdog.py](../nandi/health/watchdog.py) · [health/supervisor.py](../nandi/health/supervisor.py) · [health/snapshots.py](../nandi/health/snapshots.py) · [health/autostart.py](../nandi/health/autostart.py) · [health/cli.py](../nandi/health/cli.py)

**Related tests** [background](../tests/test_background.py) · [self_healing](../tests/test_self_healing.py) · [snapshots](../tests/test_snapshots.py)

### Diagnosis and research

Evidence, idle reviews, model-assisted explanations, release feeds and stored proposals.

[health/diagnosis.py](../nandi/health/diagnosis.py) · [health/evidence.py](../nandi/health/evidence.py) · [health/idle.py](../nandi/health/idle.py) · [research/__init__.py](../nandi/research/__init__.py) · [research/agent.py](../nandi/research/agent.py) · [research/cli.py](../nandi/research/cli.py) · [research/fetch.py](../nandi/research/fetch.py) · [research/sources.py](../nandi/research/sources.py) · [research/store.py](../nandi/research/store.py)

**Related tests** [diagnosis](../tests/test_diagnosis.py) · [research](../tests/test_research.py)

### Trials and adoption

Candidate generation, corrections, benchmarks, test runs, adoption decisions, restart, probation and rollback.

[improve/__init__.py](../nandi/improve/__init__.py) · [improve/bench.py](../nandi/improve/bench.py) · [improve/cases.py](../nandi/improve/cases.py) · [improve/candidates.py](../nandi/improve/candidates.py) · [improve/cli.py](../nandi/improve/cli.py) · [improve/cycle.py](../nandi/improve/cycle.py) · [improve/proc.py](../nandi/improve/proc.py) · [improve/store.py](../nandi/improve/store.py) · [improve/trial.py](../nandi/improve/trial.py) · [improve/policy.py](../nandi/improve/policy.py) · [improve/adopt.py](../nandi/improve/adopt.py) · [improve/restart.py](../nandi/improve/restart.py) · [improve/watch.py](../nandi/improve/watch.py)

**Related tests** [improve](../tests/test_improve.py)

### Telemetry and dashboard

Local traces, events, sampling, query assembly, web endpoints, chat relay and microphone relay.

[observability/__init__.py](../nandi/observability/__init__.py) · [observability/events.py](../nandi/observability/events.py) · [observability/samplers.py](../nandi/observability/samplers.py) · [observability/store.py](../nandi/observability/store.py) · [observability/tracing.py](../nandi/observability/tracing.py) · [dashboard/__init__.py](../nandi/dashboard/__init__.py) · [dashboard/data.py](../nandi/dashboard/data.py) · [dashboard/server.py](../nandi/dashboard/server.py) · [dashboard/service.py](../nandi/dashboard/service.py) · [dashboard/voice.py](../nandi/dashboard/voice.py)

**Related tests** [observability](../tests/test_observability.py) · [dashboard_events](../tests/test_dashboard_events.py) · [dashboard_server](../tests/test_dashboard_server.py)

### Evaluation and release checks

Tool previews, command inventory and prepublication checks. The action log lives in audit.py, separate from system_audit.py.

[evals/__init__.py](../nandi/evals/__init__.py) · [evals/tool_calls.py](../nandi/evals/tool_calls.py) · [system_audit.py](../nandi/system_audit.py) · [prepublish_check.py](../scripts/prepublish_check.py)

**Related tests** [evals](../tests/test_evals.py) · [audit_register](../tests/test_audit_register.py) · [system_audit](../tests/test_system_audit.py) · [preservation](../tests/test_preservation.py) · [prepublish_check](../tests/test_prepublish_check.py)

## Dashboard frontend

The [package scripts](../nandi/dashboard/ui/package.json) build the [source page](../nandi/dashboard/ui/index.html) and [styles](../nandi/dashboard/ui/src/styles.css) through [vite.config.ts](../nandi/dashboard/ui/vite.config.ts). The Python server reads the [compiled page](../nandi/dashboard/static/index.html). Edit the sources and rebuild the assets together.

### Dashboard state

Navigation, live updates, derived state, operations and shared rendering utilities.

[main.ts](../nandi/dashboard/ui/src/main.ts) · [store.ts](../nandi/dashboard/ui/src/store.ts) · [model.ts](../nandi/dashboard/ui/src/model.ts) · [live.ts](../nandi/dashboard/ui/src/live.ts) · [state.ts](../nandi/dashboard/ui/src/state.ts) · [ops.ts](../nandi/dashboard/ui/src/ops.ts) · [util.ts](../nandi/dashboard/ui/src/util.ts)

### Voice display

Microphone events, presence, the hologram, timelines, rings and minimum display times for brief events.

[voice.ts](../nandi/dashboard/ui/src/voice.ts) · [presence.ts](../nandi/dashboard/ui/src/presence.ts) · [holo.ts](../nandi/dashboard/ui/src/holo.ts) · [lanes.ts](../nandi/dashboard/ui/src/lanes.ts) · [rings.ts](../nandi/dashboard/ui/src/rings.ts) · [episodes.ts](../nandi/dashboard/ui/src/episodes.ts) · [sequencer.ts](../nandi/dashboard/ui/src/sequencer.ts)

### Dashboard views

Home, history, system health, trace detail and list views.

[home.ts](../nandi/dashboard/ui/src/views/home.ts) · [activity.ts](../nandi/dashboard/ui/src/views/activity.ts) · [system.ts](../nandi/dashboard/ui/src/views/system.ts) · [trace.ts](../nandi/dashboard/ui/src/views/trace.ts) · [lists.ts](../nandi/dashboard/ui/src/views/lists.ts)

### Dashboard test harness

Property tests and the historical comparison implementation. The old behavior reproduced by current.test.ts is intentional.

[current.ts](../nandi/dashboard/ui/test/current.ts) · [current.test.ts](../nandi/dashboard/ui/test/current.test.ts) · [episodes.test.ts](../nandi/dashboard/ui/test/episodes.test.ts) · [gen.ts](../nandi/dashboard/ui/test/gen.ts) · [properties.ts](../nandi/dashboard/ui/test/properties.ts) · [sequencer.test.ts](../nandi/dashboard/ui/test/sequencer.test.ts)

## Working references

- [Synthetic routing cases](../evals/tool_calls.jsonl) and the [Windows CI workflow](../.github/workflows/tests.yml)
- [Dependency lock](../uv.lock) and [installation notes](../requirements.txt)
- [Command guide](../README.md), [development plan](../IMPLEMENTATION_PLAN.md) and [previous refinement tracker](PROD_REFINEMENT_TRACKER.md)
- [Contribution guide](../CONTRIBUTING.md), [reporting process](../SECURITY.md) and [license](../LICENSE)
