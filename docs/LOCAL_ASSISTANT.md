# Nandi as a private daily assistant

The most useful next milestone is a dependable morning, work session and evening
handoff on one PC. A good test is whether Nandi can help you resume a project, warn
you of a conflict and remember a correction tomorrow, with the internet disconnected.

## Try the current build

Run these in the project environment. Restart any older Nandi processes before relying
on the new policy. The first two commands do not turn on the microphone.

```powershell
python -m nandi privacy
python -m nandi voice --engine pipecat --check
python -m nandi start
```

| Say | What to expect |
|---|---|
| “Hey Nandi” | A short acknowledgement. Wait for it, then ask your question if the combined wake and request was missed. |
| “Are you offline?” | The local-only tool answers directly when the policy is on. |
| “What's next?” or “Ab kya karna hai?” | The next timed item for today or the next six days. Includes a same-minute tie and mentions ongoing meetings or overdue reminders. |
| “Good morning” | Before noon, a summary of enabled local sources. |
| “Remember that I prefer short replies” | An explicit saved fact in long-term memory when enabled. |
| “Save my place, compare the two microphone samples tomorrow” | With the supplied permissions Nandi reads it back before replacing your session's checkpoint. Say yes to save. This creates no reminder. |
| "Where did we leave off?" or "Hum kahan ruke the?" | Reads your checkpoint first, then a relevant focus session or the active project. "Clear my checkpoint" removes the bookmark after confirmation. Previous chat and audit records remain. |
| "I got interrupted" | Offers to pause your [focus session](PHASE2.md#focus-sessions) or save the active project's first open task. Ask "What was I working on?" when you return. |
| "Enable smart check-ins" | Offers one [local prompt](PHASE2.md#smart-check-ins) per day when you have a reason to check your schedule, reminders or work. Requires confirmation. "Disable smart check-ins" clears timing feedback. |
| "Show my reminder follow-ups" | Reviews recent one-time reminders without a recorded completion. Reading them leaves them unchanged. |
| "Resume my project" | Reads the active goal, progress and first open task. [Project memory](PHASE2.md#project-memory) also supports switching projects and asking the local model to suggest a next step. |
| “What do you know about my preferences?” | A search of saved facts. |
| "Show my routines" | Reviews this session's [local routine learning](PHASE2.md#local-routine-learning). It starts off. Say "Enable routine learning" and confirm to start, "Pause routine learning" to suspend collection and hints, or "Forget my routines" to erase the observations and turn it off. |
| "Read the error on my screen" | Say yes to authorize one screenshot of the active monitor. The local vision answer is left out of SQLite chat history and the action audit. |
| "Set reply tone to direct" | Confirm to save this preference for the current session. See [Phase 2](PHASE2.md) for more choices. |
| "Check for calendar conflicts today" | Returns the first overlap between timed events in the local calendar. |
| “Go to sleep” | Closes the wake window. For persistent mic mute use `python -m nandi mic off`. |

The calendar is unset on this installation. The reminder store works independently.
To include calendar events, point `[calendar] ics_path` in `config/nandi.local.toml`
at a local, unsynced iCalendar export. Relative paths start at Nandi's home.
An export goes stale until refreshed. The next-item answer excludes all-day events
and untimed tasks. It cannot establish that you are free.

## What changed and why

The machine settings enabled web access, scheduled research, level-2 improvement and
automatic capture of accepted speech turns. The shared permissions also configured a
time server launched through an external package runner. These settings allowed
outbound activity. They do not establish that personal information was transmitted.

The normal CLI now defaults to `[privacy] local_only = true`, including for older
configurations with no privacy section. The effective policy overrides individual
feature switches. A trial overlay cannot turn it off. The machine's original settings
and data are untouched. **Disabling this policy can reactivate the previous settings.**

| Area | Review and current behavior | Remaining work |
|---|---|---|
| Speech | Pipecat, local ASR, Hindi verification, interruption, speaker profile and local speech synthesis are present. With owner verification, a guest can say a bare wake phrase but an unverified combined request is dropped. | Measure false accepts, missed requests, echo and interrupt latency in the actual room. Enrollment is required for speaker checks. Voice matching alone cannot authenticate a sensitive action. |
| Models | Everyday, Hinglish, vision and larger reasoning models use Ollama. The CLI checks loopback origins and model metadata before sending prompts, images or Ollama embeddings. Cached model assets are needed. | Test long exchanges and cold model changes on the 6 GB GPU. Record time to first speech and fallback frequency separately. A mock response means normal reasoning is unavailable. |
| Memory | SQLite stores conversations. Explicit facts use local retrieval and support confirmed corrections. Forgetting a fact does not remove the original chat, audit rows or snapshots. | Add a review screen with provenance, expiry and export. Include a private session that avoids writing any turn content. |
| Planning | The clock, reminders, scheduler, local calendar, daily brief, active project and ordered task list work without external tools. | Support explicit task priorities and dependencies. |
| Local workflows | [Chain local tasks](PHASE2.md#local-workflows) with reviewed steps, checked draft references and progress that survives a restart. | One unfinished workflow per session, up to six steps. An unverified write requires manual inspection before clearing the workflow. |
| Meeting preparation | [Meeting briefs](PHASE2.md#meeting-preparation) combine approved local documents, a three-step checklist and a separately approved local reminder. Progress survives restarts and leaves the active project alone. | Recheck invitations after calendar changes. Reminders use the approved time and do not move automatically. |
| Local files | The [file organizer](PHASE2.md#local-file-organizer) searches approved folders. Duplicate checks require consent. Reviewed moves and renames have one in-memory undo. [Private drafts](PHASE2.md#private-document-drafts) have persistent version history. | Test additional storage configurations and spoken filenames. Keep file permissions narrow. |
| Computer control | Screen analysis, volume, brightness, media and lock remain. [Window layouts and document scrolling](PHASE2.md#windows-desktop-controls) and [reviewed Notepad entries](PHASE2.md#windows-app-workflows) have separate undo commands. Supported ribbon tabs can be selected by name. App launches, general clicking and typing, commands, browser, coding, general file tools and MCP remain disabled. | Test the Windows accessibility controls exposed by each installed application version and display language. |
| Operations | Dashboard and service are local. Health checks, diagnostics and snapshots remain. Research, improvement jobs, automatic software/config switches and WSL training are restricted. | Test recovery from missing models, corrupted profiles and full disks. Audit every child process before enabling new automation. |

## Privacy boundary

The guard covers audited Python network operations during normal CLI use, including
workers, DNS requests and connections to non-loopback addresses. The CLI requests
offline behavior from model libraries and Ollama processes it starts. It does not
change a running Ollama server. It trusts the local service and its model metadata.
Direct Python integrations must initialize the policy before loading models.

**This is not machine-wide network isolation.** Native code, an existing service,
browser extensions, OS notifications, backups and synchronized folders operate
outside the Python guard. The dashboard launches a browser unless started with
`--no-browser`. For a strict offline environment, use a disconnected PC or enforce
and independently verify outbound restrictions for the entire runtime and its
children. Keep model caches, Nandi's home, calendar and backups on unsynced local
storage. No Windows network settings were changed.

Automatic audio collection and request previews in turn traces are disabled.
Existing recordings, the voice profile, local history, reminders, usage summaries,
logs, telemetry databases and snapshots can still reveal personal information.
Explicit recording commands still save takes. App usage tracking is enabled here.
Set `[usage] enabled = false` to stop future sampling. No historical data is purged.

## Local verification on 27 December 2026

| Check | Observation |
|---|---|
| Regression tests | All 1,244 Python tests passed. The two warnings concern deprecated Pipecat dependencies or APIs. The dashboard type check and all 19 dashboard tests passed. |
| Effective configuration | The privacy and Pipecat checks reported no active MCP servers, no research or improvement, and no automatic turn recording or request previews. |
| Cached speech and memory | The enrolled speaker profile, Sherpa recognizer, Pocket TTS and FastEmbed loaded with the guard active. A synthetic embedding had 384 dimensions. |
| Model selection | A temporary loopback Ollama server reported local weights for Qwen 2.5 7B, Qwen 3 4B, Qwen 3 VL 4B and Qwen 3 Coder 30B. Only the 7B was asked to generate text. |
| Cold response | An initial request timed out after 75 seconds. A repeat with the configured GPU layers and context returned the requested word after about 118 seconds under concurrent test load. Measure again at idle before changing the model or timeout. |
| Continuity | Two separate CLI processes using a temporary home and mock backend saved and recalled a confirmed checkpoint. The website request was refused. The next-item response identified the disconnected calendar. |

These checks used synthetic prompts and existing local test fixtures. They did not
include live microphone capture, a live desktop screenshot, packet inspection or a
long-running test of scheduled notifications. The privacy command reports the
configuration of its own process. It cannot attest to an older running instance.

## Recommended implementation order

1. **Prove isolation and voice reliability.** Test offline startup, a full conversation,
   local memory, screen reads, mute, restart and missing assets. Verify outbound
   traffic independently, including the model server. Test both owner and guest
   voices with fresh English and Hinglish examples. Require zero guest actions in
   the test set and publish the sample size alongside miss rates.
2. **Make memory correctable.** Save facts with source, date and purpose. Ask before
   replacing conflicting facts. A correction must survive restart, stop stale recall
   and show which copies still exist. Allow “don't remember this conversation.”
3. **Extend continuity across days.** Expand the single session checkpoint into
   separate named projects. Show the last completed step, next action and blockers.
   Keep projects and personal conversations separate.
4. **Offer timely help.** Add opt-in check-ins, quiet hours and deduplicated conflict
   warnings. Prefer a single useful suggestion. Respect mute and sleep. Never
   announce private content to the room without a user-selected delivery rule.
5. **Restore local actions deliberately.** Give each workflow a bounded set of
   allowed actions. Test cancellation, restart, duplicate requests, rollback and
   results before expanding access. Screen or document text must never authorize
   execution. Require an independent confirmation for consequential actions.

Keep the existing models until tests show which part loses time or accuracy.
A larger model alone cannot supply missing calendar data, reliable ownership checks
or continuity across tasks.
