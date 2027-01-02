# Nandi

[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](#requirements)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-lightgrey)](#platform)

Nandi is a voice-first, local-first personal AI assistant for your PC. You talk or type to it,
and it answers and acts using models that run on your own machine through Ollama. It uses no
cloud or paid models. See [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) for the full
architecture and roadmap.

Nandi is **source-available** under the
[PolyForm Noncommercial License 1.0.0](LICENSE): you can read, run and change it for
noncommercial use. It is not open source, because commercial use is not allowed without the
owner's permission. The [LICENSE](LICENSE) file is the binding text.

**Local-only mode is on by default.** Run `python -m nandi privacy` to see the
effective settings. [Local assistant review and roadmap](docs/LOCAL_ASSISTANT.md)
explains which features are available and what still needs isolation.

Run `python -m nandi phase1` for the [offline assistant benchmark](docs/PHASE1_BASELINE.md).
It compares three installed models using synthetic conversations and action previews.
It never executes a proposed tool call or trains any weights.

[Everyday requests](docs/PHASE2.md#everyday-requests) can skip model loading.
Try "What is 18% of 1,250?", "Convert 90 minutes to hours" or "500 ka 20
percent kitna hai?" A short explanation can use an already loaded local model
without bringing in tools or previous conversations.

[Phase 2](docs/PHASE2.md) adds per-capture screen consent, saved reply preferences,
offline scheduling, [project memory](docs/PHASE2.md#project-memory) and confirmed
fact corrections. Try “Start project Nandi”, then “Add project task compare microphone
samples”. Confirm each change and ask “Resume my project” after a restart.
Optional [local routine learning](docs/PHASE2.md#local-routine-learning) recognizes
when you usually ask for a brief, check priorities or log project progress.
Say "Enable routine learning" and confirm to opt in, then "Show my routines"
to review the evidence. "Forget my routines" erases the observations after confirmation.

[Personal memory](docs/PHASE2.md#personal-memory) keeps people, commitments,
preferences and goals in your local session. Try "Remember Riya as my sister",
then "Add commitment for Riya to send the photos". Confirm each change with
"yes" or "haan". Ask "What did I promise Riya?" or "Show my personal memory"
to review what Nandi saved.

For [personal advice](docs/PHASE2.md#personal-advice), ask "Using my personal goals
and preferences, how should I plan tomorrow?" or "Use personal memories 1 and 2
to suggest a message I could write." Review the selection and say "yes" or "haan"
to let the local model use those records for one answer. Say "no" to cancel.

For a [local workflow](docs/PHASE2.md#local-workflows), try "Prepare a brief
from document notes.md about delivery in Notepad and remind me in 20 minutes
to review it." Nandi previews the sequence and asks before each change.
Keep a blank Notepad window active for the handoff. Say "Show my workflow",
"Resume workflow" or "Cancel workflow" to manage progress.

For [meeting preparation](docs/PHASE2.md#meeting-preparation), try
"Prepare for my meeting tomorrow at 3 pm about delivery and remind me
20 minutes before." Review the cited brief and checklist. A second
confirmation schedules the reminder. Ask "Show meeting prep" to check
progress or "Resume meeting prep" after an interruption.

To [take a cited summary into Notepad](docs/PHASE2.md#document-summary-to-notepad),
open a blank Notepad window and say "Summarize my approved documents about
delivery as brief.md and put it in Notepad". Review the quoted passages and
approve the private draft. A second confirmation controls entry into Notepad.
Say "no" at that point to keep the draft and leave Notepad untouched.

For [Windows app workflows](docs/PHASE2.md#windows-app-workflows), keep
one blank Notepad window in front and say "Inspect active app". Try
"Type Review the agenda in Notepad" or "Put draft notes.md in Notepad".
Review the text, then say "yes" or "haan". "Undo app entry" can clear the
last verified entry while it remains unchanged. Notepad can retain unsaved
text, so use a local, unsynced document.

To [organize local files](docs/PHASE2.md#local-file-organizer), start with
"Show file folders". Try "Find recent PDFs in Downloads", "Find duplicates
in Downloads" or "Preview organize Downloads". Only writable folders allow
moves. Review the list before saying "yes" or "haan". Use "Undo file changes"
to reverse the latest batch in the same session.

For [private drafts](docs/PHASE2.md#private-document-drafts), try
"Create draft notes.md with text Order 3 kits." Review the proposed text
and say "yes" or "haan". Use "Show draft history notes.md" to see versions.
"Export draft notes.md" creates a new file in the local document folder
after separate approval. Existing files stay untouched.

The [local document library](docs/PHASE2.md#local-document-library) searches
approved files by keyword and, with the cached English model, by meaning.
Say "Show document folder", put a copy of your file there, then say
"Index document policies.pdf" and confirm. Try "Ask my documents can we work
on weekends?" or "Find documents for my plan". Answers cite the source.
On Windows, [offline OCR](docs/PHASE2.md#offline-ocr) also reads printed text
in scanned PDFs, saved screenshots and photos. Try "Index document ticket.png",
confirm, then say "Read document ticket.png" to check the recognized text.
To ask about a [saved chart, diagram or screenshot](docs/PHASE2.md#visual-questions-about-saved-files),
put it in the same folder and say "Analyze chart sales.png which bar is highest?"
or "Explain diagram workflow.pdf page 2". Confirm each question separately.
This uses local vision once without indexing the file or capturing your screen.
On the next turn, try "What about the other bar?" or "On the same chart,
did I reach the target using personal memory 1?" Review the selected context
and confirm again. [Compare two files](docs/PHASE2.md#follow-ups-and-comparisons)
with "Compare charts June.png and July.png" or, for two approved text files,
"Compare documents June.md and July.md about deliveries".

Before working through a set of charts, say **"Warm up vision"** and confirm.
Nandi runs a blank test image locally so the model can load before the first
question. Each real image still needs approval. For a goal such as "reach 50
deliveries in East", ask "On the same chart, did we reach the goal using
personal memory 1?" Nandi can [check the count and compare report
figures locally](docs/PHASE2.md#checking-numbers).

[Focus sessions](docs/PHASE2.md#focus-sessions) let you pause and resume work across
restarts. Try "Start a focus session on editing the interview", "Pause my work,
check the last paragraph", then "What was I working on?" Confirm changes with
"yes" or "haan". Optional Windows idle detection is off by default.

[Smart check-ins](docs/PHASE2.md#smart-check-ins) can offer a next step once a
day. Say "Enable smart check-ins" in the default session and confirm. Try
"Why did you check in?" or "Bad time for a check-in". You can ask "Show my
reminder follow-ups" even with automatic prompts off.

[Work check-ins](docs/PHASE2.md#work-check-ins) can offer a quiet reminder
after a break or meeting, or around your usual project update time. Ask
"Show my work window" or "Abhi kya kaam karun?" for your latest task and
available time. Automatic prompts are off until you say "Enable work check-ins"
in the default session and confirm.

[Plan runs](docs/PHASE2.md#running-a-plan) turn a goal into scheduled focus
blocks. Try "Plan and run tomorrow's interview prep" or "Plan and run Garden
with steps choose seeds then prepare pots then plant seeds". Review the
steps and times before confirming. Nandi checks for conflicts and pauses
at each deadline. Say "Finish plan step" when you've verified the result,
"Show my plan run" to check progress or "Reschedule my plan" for new times.

[Windows desktop controls](docs/PHASE2.md#windows-desktop-controls) work in
local-only mode. With both apps open in normal windows on one monitor, try
"Arrange Notepad and Calculator side by side". Confirm with "yes" or "haan".
Say "Undo desktop change" to restore the last verified change. Ask "Show
desktop controls" for supported apps.

[Personal check-ins](docs/PHASE2.md#personal-check-ins) can suggest following up
on a promise, setting aside ten minutes for a goal or preparing for a scheduled
item. Say "Enable personal check-ins" and confirm in your default session.
Automatic prompts leave out names and notes. Ask "What's my personal next step?"
for details, or say "Snooze check-ins for an hour" to pause them.

[Conversational follow-ups](docs/PHASE2.md#conversational-follow-ups) work in chat
and voice. Try "Make that shorter", "Explain the second one", "Hinglish mein
samjhao" or "What did I say earlier about the interview?" Say "Bas suno" when
you want Nandi to listen without advice.

[Pauses and interruptions](docs/PHASE2.md#pauses-and-interruptions) let you finish
a question in two turns. Try "Can you explain..." followed by "how rainbows form?"
Ask for the time, then say "What were you saying?" to pick up the explanation.
Try "Ab Hindi mein" or "Continue in English" for a one-turn language change.

[Voice response time](docs/PHASE2.md#voice-response-time) improves for local
commands during startup and for multi-sentence follow-ups. Try asking for the
time as soon as voice is ready, even while the model loads.

Run `python -m nandi model check` to inspect the current interpreter. Use
`python scripts/prepare_training.py` to check a separate local training environment.

## Features

Built so far, including optional features disabled in local-only mode
([Commands](#commands)):

- **Voice:** wake by name or by your voice, speech recognition and speech output on the CPU,
  talking over Nandi to interrupt it.
- **PC control and tools:** open apps and sites, volume and media, screen reading, reminders,
  morning brief, app usage, a coding agent, and MCP tools.
- **Long-term memory** of what you tell it, stored locally.
- **Self-healing:** health checks, known-good snapshots and diagnosis of failures.
- **Research agent:** looks for updates to the tools and models Nandi uses and proposes changes.
- **Self-improvement:** Nandi tries changes in an isolated copy, adopts only what the benchmark
  proves, and undoes them if real use gets worse.
- **Internet access** (web search, news, reading pages), opt-in: see
  [Internet](#internet-search-news-websites).
- **Dashboard:** a local page showing what Nandi is doing, step by step: see
  [Dashboard](#dashboard-phase-7).
- **One command to start it all:** `nandi start`, and `nandi autostart on` to run it at login:
  see [Starting Nandi](#starting-nandi).

Not built yet: online model discovery, and trading (Phase 5, deferred: Nandi will later use a
separate trading app).

## Privacy

The local-only CLI restricts Python socket access to loopback and checks Ollama model
metadata before sending prompts. It disables web and browser tools, external program
and file actions, MCP, research, improvement trials and automatic turn recording.
Use already installed model files. External programs, native libraries and folders synced
by Windows need separate controls. This setting does not configure a firewall.

Conversation history, memories, reminders, app usage, diagnostics and snapshots can
remain on disk. Local-only mode omits request previews from turn traces. It does not
erase existing data. Ask "Are you offline?" or "What's next?" for a local status or
your next timed reminder or calendar event. A local calendar requires an iCalendar file.
Say “Save my place, review the microphone tests” and confirm. Next time, ask
“Where did we leave off?” in the same session. Each session has one local checkpoint.
Run `python -m nandi voice --engine pipecat --check` to inspect the effective settings,
configured servers and speech assets without starting the microphone or loading models.

## Platform

Nandi currently targets **Windows**. It was measured on an RTX 3060 Laptop GPU with 6 GB VRAM,
32 GB RAM and an i7-10870H; the resident model and the measured numbers in this README assume
that hardware. If you run it on another OS or GPU, please report what worked and what didn't
in an issue. Software and hardware requirements are listed under [Requirements](#requirements).

## Quick start

Try the text chat first. It needs only Python 3.11+ and no installs, and uses an offline mock
backend if Ollama isn't running:

```bash
python -m nandi chat
```

For real answers, install [Ollama](https://ollama.com), pull the resident model, and install
Nandi's extras in a Python 3.12 virtual environment:

```bash
ollama pull qwen2.5:7b-instruct
uv venv --python 3.12
uv pip install -e ".[all]"
python -m nandi chat
```

Voice, the dashboard and the other commands are described under [Commands](#commands).

---

## Requirements

- **Python 3.11+.** The text core uses **only the standard library**, so `python -m nandi chat`
  runs with no installs. For everything else use a **Python 3.12 virtual environment**
  (pyaudio, which voice needs, has no 3.14 wheel):

  ```bash
  uv venv --python 3.12
  uv pip install -e ".[all]"
  ```

  Or install features one at a time: `.[pipecat]` (voice), `.[memory]`, `.[reminders]`,
  `.[control]`, `.[system]` (volume, media, brightness, desktop clicks), `.[vision]` (screen reading),
  `.[usage]` (app usage), `.[privacy]` (secret redaction), `.[web]` (internet access). Each feature falls back to a simpler built-in version when its extra is missing.
- **Ollama** (optional, for real answers): https://ollama.com. Without it, Nandi
  automatically uses an offline **mock backend** so you can still run the whole pipeline.

The command reference below covers the full installation. In local-only mode
research, software changes and external tools remain disabled even when a command
description lists them. Check the effective policy with `python -m nandi privacy`.

## Commands

Run these from the project folder (`G:\Nandi_Assistant`) in PowerShell. They use the Python
3.12 venv, so voice and the other extras are available; `python -m nandi chat` also works
with any Python 3.11+. `--help` after any command lists its options.

**Everyday**

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m nandi start` | **Start Nandi.** Voice, with self-healing, research, self-improvement and reminders in the background, restarted if it crashes. |
| `.venv\Scripts\python -m nandi start --no-voice` | The same without the microphone (the local service; type to it with `nandi chat --remote http://127.0.0.1:8765`). |
| `.venv\Scripts\python -m nandi autostart on` | Start Nandi (`nandi start`) when you log in to Windows, in a minimized window (`--no-voice` to leave the mic off). |
| `.venv\Scripts\python -m nandi autostart off` / `status` | Stop starting at login / see whether it does (`status` warns about an older shortcut that skips `nandi start`; `autostart on` again fixes it). |
| `.venv\Scripts\python -m nandi chat` | Type to Nandi instead, with the same background features. In chat: `/help`, `/clear` (forget this conversation), `/exit`. |
| `.venv\Scripts\python -m nandi voice --engine pipecat` | Voice on its own, not restarted if it crashes (`nandi start` is the usual way). |
| `.venv\Scripts\python -m nandi voice --engine pipecat --keep-turns` | The same, keeping your turns this run for `nandi stt review` (always: `[stt] keep_turns = true`). |
| `.venv\Scripts\python -m nandi supervise voice --engine pipecat` | What `nandi start` runs: any Nandi command, restarted if it crashes. |
| `.venv\Scripts\python -m nandi usage` | Which apps you used today and for how long. Any period works: `usage yesterday`, `usage last week`, `usage last 7 days --app chrome`. |
| `.venv\Scripts\python -m nandi usage --clear` | Delete all recorded app usage (asks first). |
| `.venv\Scripts\python -m nandi brief` | Your morning brief: today's calendar, reminders still to come, yesterday's PC time and, with `[web]` on, the headlines. |
| `.venv\Scripts\python -m nandi dashboard` | **See what Nandi is doing.** Opens a local page (127.0.0.1:8766) with Nandi's hologram, what it's doing now, what it relies on and whether that works, every request step by step, its capabilities, issues and logs. Type to Nandi there too (needs `nandi serve` or `nandi start`). See [Dashboard](#dashboard-phase-7). |
| `.venv\Scripts\python -m nandi audit` | List every documented function (this table and the plan's checklist) as a defect register: id, function, source, how exercised, observed, verdict (`pass`, `fail`, `not-testable`, `manual`), fix, measured. Runs only read-only commands, with the mock backend and `[improve]` and `[research]` off; anything that acts on the PC or needs you at the mic is listed, not run. `--json out.json`, `--markdown out.md`, `--no-run` (list only). Exit code 1 if a row failed. |
| `.venv\Scripts\python -m nandi mic off` / `on` / `status` | Mute the microphone of the running voice (Nandi hears nothing until `mic on`, even across restarts), turn it back on, or see which. With voice stopped, sets how it starts next. The dashboard has the same switch. |
| `.venv\Scripts\python -m nandi dashboard --no-browser` / `--port 8767` | The same, printing the sign-in link instead of opening it / on another port. Running it again while it runs prints the link of the one already open. |
| `.venv\Scripts\python -m nandi notifier` | Fire reminders on time (toast and beep) when nothing else of Nandi's runs; voice, chat and `serve` already do it. `--speak` also says them aloud. |

**Voice setup and checks**

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m nandi voice-enroll` | Teach Nandi your voice for follow-ups and optional voice wake. |
| `.venv\Scripts\python -m nandi voice-enroll --check` | Score a few takes against your voice (try someone else, or the TV, too). |
| `.venv\Scripts\python -m nandi echo-check --no-aec` | Speaker test, part 1: proves the mic can hear the speakers (should report pickups). |
| `.venv\Scripts\python -m nandi echo-check` | Speaker test, part 2: does Nandi hear itself while talking? (0 is the goal). |
| `.venv\Scripts\python -m nandi voice --sim` | The old voice loop in console mode: no mic, no models. |
| `.venv\Scripts\python -m nandi voice --check` | Which engines the old voice loop can use. |

In voice: start talking to wake Nandi (once enrolled) or say "Hey Nandi". Say "go to sleep" to
pause it until the next "Hey Nandi", and talk over Nandi to interrupt it (an action it was about
to take is then skipped, and a "yes" that gets talked over doesn't count). Start with "think hard"
or "take your time" to use the bigger model.

**Health and recovery**

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m nandi health` | Run every health check now (exit code 1 if any fail). |
| `.venv\Scripts\python -m nandi status` | Recent metrics, errors and health results (`--window 120` for the last 2 hours). |
| `.venv\Scripts\python -m nandi diagnose` | Work out the likely cause and fix of recent failures. |
| `.venv\Scripts\python -m nandi diagnose list` / `show <id>` | Past diagnoses, and one in full. |
| `.venv\Scripts\python -m nandi diagnose fix <id>` | Hand a proposed code fix to the coding agent, on its own branch (asks first). |
| `.venv\Scripts\python -m nandi snapshot list` | Known-good snapshots of config and data, newest first. |
| `.venv\Scripts\python -m nandi snapshot create` | Health check, then take a snapshot (`--label` to name it). |
| `.venv\Scripts\python -m nandi snapshot show <id>` | One snapshot, and what has changed since. |
| `.venv\Scripts\python -m nandi snapshot restore <id>` | Put a snapshot back (asks first; `--only config` or `--only data`). |

**Research agent (self-learning)**

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m nandi research` | Open proposals from the research agent (`--all` for every one). |
| `.venv\Scripts\python -m nandi research run` | Check for updates now (only when `[research] enabled = true`). |
| `.venv\Scripts\python -m nandi research show <id>` | One proposal in full: what changed, what it means for Nandi, the steps. |
| `.venv\Scripts\python -m nandi research apply <id>` | Hand its code change to the coding agent, on its own branch (asks first). |
| `.venv\Scripts\python -m nandi research done <id>` / `dismiss <id>` | Close a proposal you've handled or don't want. |

**Self-improvement**

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m nandi improve` | What Nandi tried, adopted, undid, and what waits for your OK (`--all` for everything). |
| `.venv\Scripts\python -m nandi improve run` | Run one cycle now (only when `[improve] enabled = true`; ~10 min per trial). |
| `.venv\Scripts\python -m nandi improve show <id>` | One candidate: its trial, the numbers before and after, its adoption. |
| `.venv\Scripts\python -m nandi improve adopt <id>` | Approve a change that needs your OK (asks first). |
| `.venv\Scripts\python -m nandi improve rollback <id>` | Undo an adopted change. |
| `.venv\Scripts\python -m nandi improve switchover` | Make waiting switches now (Nandi must be stopped). |
| `.venv\Scripts\python -m nandi improve dismiss <id>` | Never try this one again. |
| `.venv\Scripts\python -m nandi improve cases` | Requests you corrected that Nandi saved, and whether each is reviewed yet. |
| `.venv\Scripts\python -m nandi improve review` | Say what Nandi should have done for requests you corrected; they become test cases. |
| `.venv\Scripts\python -m nandi bench` | Measure Nandi's quality and speed (`--suite tools`, `--json out.json`). |
| `.venv\Scripts\python -m nandi bench record` | Same as `nandi stt record`. |
| `.venv\Scripts\python -m nandi bench compare a.json b.json` | What got better or worse between two runs. |
| `.venv\Scripts\python -m nandi stt record` | Record a session of your speech test set: 50 prompts read aloud, about 12 minutes (`--count N` for fewer). Four sessions make the set. |
| `.venv\Scripts\python -m nandi stt record --train` | Record a training session, hands-free: 100 prompts, about ten minutes. Never scored by `nandi bench`. |
| `.venv\Scripts\python -m nandi stt record --wake` | Record "Hey Nandi" on its own, said many ways (quickly, quietly, from across the room...), hands-free: 36 takes, about 3 minutes. Teaches the recogniser the name as you say it; `nandi bench` scores how often it would wake Nandi. |
| `.venv\Scripts\python -m nandi stt status` | How far your speech test and training sets have come: prompts recorded, by kind and by place, your "Hey Nandi" takes, your kept conversation turns (how often Nandi heard you wrong, the words it misses most), and minutes of training speech. |
| `.venv\Scripts\python -m nandi stt review` | Check the turns Nandi kept from your conversations (`[stt] keep_turns`): each plays, then shows what Nandi heard. Enter if right, type what you said if not, `n` to delete one that wasn't you. Reviewed turns join the test set (a quarter) and training (the rest). |
| `.venv\Scripts\python -m nandi stt train` | Tune speech recognition to your voice (needs at least 4 minutes of training speech, 45 is a good amount; Nandi stopped). It trains in WSL, scores the result on your test set, and hands it to self-improvement only if it's clearly better. `--dry-run [--from DIR]` tests the pipeline without changing anything; `--epochs N`, `--batch N`, `--no-trial`. |

**Tools, models and development**

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m nandi mcp` | Start the configured MCP servers and list their tools and what Nandi may do. |
| `.venv\Scripts\python -m nandi eval` | Score the model's tool calling (`--models a,b` to compare, `--category`, `--limit`). |
| `.venv\Scripts\python -m nandi serve` | Run Nandi as a local HTTP service (`--host`, `--port`; default 127.0.0.1:8765). |
| `.venv\Scripts\python -m nandi chat --remote http://127.0.0.1:8765` | Chat with a running service. |
| `.venv\Scripts\python -m pytest -q` | Run the tests. |
| `.venv\Scripts\python -m nandi version` | Print the version. |

**Setup (once)**

| Command | What it does |
|---|---|
| `uv venv --python 3.12` then `uv pip install -e ".[all]"` | Create the venv and install everything. |
| `ollama pull qwen2.5:7b-instruct` | The everyday model. |
| `ollama pull qwen3-coder:30b` | The bigger "think hard" model, also used for diagnosis and coding (~19 GB). |
| `ollama pull qwen3-vl:4b-instruct` | The vision model for "what's on my screen?" (3.3 GB). |
| `uv tool install --python 3.12 aider-chat` | The coding agent Nandi hands coding tasks to. |

## Starting Nandi

```powershell
.venv\Scripts\python -m nandi start            # once, now
.venv\Scripts\python -m nandi autostart on     # every time you log in to Windows
```

Voice, chat and `serve` start the enabled background jobs. The following table includes
optional jobs. Local-only mode disables research, trials, automatic switchovers and
automatic rollback to a previous configuration.

| While you talk | At the next quiet moment |
|---|---|
| Every turn, tool run and model call is recorded with its errors and timings. Health checks run every 5 minutes, and a check that starts failing is diagnosed at once. Reminders fire. | Anything that failed while you talked (a failed turn or tool, an error with a traceback) is diagnosed, once nobody has talked to Nandi for 10 minutes, with one notification. Corrections you made are collected for review. At `[improve] level = 2`, a fix for what was diagnosed is written, tried and adopted only if proven. |
| A self-improvement trial stops within a second, and is tried again later. | Once a day: research checks for updates, and self-improvement tries a package update, a model or a setting. |

- **One process runs the shared jobs.** Voice, chat and `serve` can run at the same time;
  the first to start runs health checks, diagnoses, research and self-improvement (the
  others only watch their own threads), and when it exits another takes over.
- **One voice at a time.** A second `nandi start` or `nandi voice` says Nandi is already running
  and exits, so two voices never answer you at once. Use `nandi chat` alongside it.
- **Commands you still type are decisions, not starters:** approving a change
  (`nandi improve adopt`, `nandi research apply`, `nandi diagnose fix`), undoing one
  (`nandi improve rollback`), telling Nandi what it should have done (`nandi improve review`), and
  one-time setup (`nandi voice-enroll`, `nandi stt record`). `nandi improve run`, `nandi research
  run` and `nandi health` only do now what already happens on its own.
- **Autostart** puts a `Nandi` shortcut in your Startup folder (no administrator rights). See
  it in Task Manager > Startup apps; remove it with `nandi autostart off`. Voice at login means
  the microphone is on whenever you're logged in; `nandi autostart on --no-voice` keeps it
  off and still runs everything else.

## Run it now (no installs)

```bash
python -m nandi chat
```

You'll get the mock backend until Ollama is set up. Try typing a message; use `/help`,
`/clear`, `/exit`.

## Get real answers (Ollama)

```bash
# 1. Install Ollama from https://ollama.com, then pull the resident model:
ollama pull qwen2.5:7b-instruct

# 2. Chat (Nandi auto-detects the running Ollama server):
python -m nandi chat
```

Model and host are configurable in [config/nandi.toml](config/nandi.toml).

**Ollama not running when Nandi starts** (just after the PC boots, say): Nandi starts it
(`ollama serve`) and waits for it, up to `[models.ollama] start_wait_secs` (60 s; after a boot
it takes ~20–30 s to find the GPU), so it comes up with real answers. If Ollama still isn't
answering, or stops later, Nandi answers from the offline fallback meanwhile and checks every
`retry_secs` (10 s): as soon as Ollama answers it switches back and loads the model, so your
next request is a normal one. A request that finds Ollama gone is answered by the fallback
instead of failing. `start_if_down = false` leaves starting Ollama to you (a remote Ollama is
never started).

## Voice

Nandi's primary interface, built on [Pipecat](https://github.com/pipecat-ai/pipecat)
(`nandi start`, or `nandi voice --engine pipecat`): your speech → speech recognition → wake
check → orchestrator → Nandi's voice, all on this machine. It needs the `pipecat` extra
(included in `.[all]`); the models download on first use.

- **Waking:** say "Hey Nandi" ("Hi Nandi", "Okay Nandi", "Hello Nandi" or just "Nandi" work
  too; the list is `[voice] wake_phrases`). The phrase is matched in the transcript, so there
  is no separate wake-word model. Once you have enrolled, your voice alone can wake it as well
  (see [Waking Nandi with your voice](#waking-nandi-with-your-voice)).
- **Engines:** NVIDIA's **Parakeet** through sherpa-onnx for recognition (see
  [Speech recognition](#speech-recognition)) and Kyutai's **Pocket TTS** for Nandi's voice
  (see [Nandi's voice](#nandis-voice)). Both run on the CPU to keep the GPU free for the LLM.

**Uncertain speech.** In Pipecat, English offline Parakeet can ask you to repeat a
low-confidence turn before it reaches tools. Set `[voice.stt] language_guard = false` to
disable this check. If the multilingual faster-whisper tiny model is already installed under
`models/whisper/tiny`, its language scores help check uncertain turns. The guard never
downloads a model. It can miss a bad transcript or ask you to repeat an English phrase.
With the guard enabled, `wake_retry = true` retries short, doubtful turns while asleep
with a fixed vocabulary and a slightly different speed. Only a configured wake phrase
on its own can pass this retry. It uses SciPy and extra CPU. Set `wake_retry = false`
to disable it. Test in your room before relying on the wake rate.
For multilingual transcription, choose `engine = "whisper"`, a multilingual model folder
and `language = "auto"` in `[voice.stt]`. Test latency and recognition before relying on it.

**The old voice loop.** `nandi voice` without `--engine pipecat` runs the original loop, kept
as a fallback. It wakes with openWakeWord on "hey jarvis" (`[voice] wake_word`; there is no
trained "hey nandi" model), speaks with Piper (`[voice.tts] voice_path`), and replaces any
stage that isn't installed with a console one. It needs `uv pip install -e ".[voice]"`.

```powershell
.venv\Scripts\python -m nandi voice --sim      # console mode: no mic, no models
.venv\Scripts\python -m nandi voice --check    # which engines are ready
```

### Speech recognition

`[voice.stt] engine` picks the recogniser, for the Pipecat engine, the legacy loop and
`nandi bench` alike. Measured on the recorded clips in `data/bench/speech` (CPU, i7-10870H),
scored against what was actually said:

| engine | model | words wrong | wait after you stop |
|---|---|---|---|
| `sherpa-offline` (default) | Parakeet TDT 0.6B v2, with "Nandi" as a hotword | 1.7% | ~0.6 s |
| `sherpa-streaming` | Nemotron speech streaming 0.6B (560 ms) | 5.6% | ~0.16 s |
| `whisper` | base.en (the old default) | 11.1% | ~0.85 s |
| `whisper` | large-v3-turbo | 1.1% | ~10.8 s |

- **Parakeet** (the default) transcribes each stretch of speech once it ends, like Whisper
  did, but is far more accurate and a bit faster. Its model (~630 MB) downloads into
  `models/asr` from sherpa-onnx's releases the first time Nandi starts.
- **Nemotron streaming** transcribes *while* you talk, so the text is ready about 0.16 s
  after you stop, and partial text lets you interrupt Nandi before you pause. It mishears
  more. To use it, set in `[voice.stt]` `engine = "sherpa-streaming"` and
  `model = "models/asr/sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25"`,
  and in `[voice]` `vad_stop_secs = 0.2`.
- **Hotwords**: `hotwords = "Nandi"` makes the recogniser listen harder for Nandi's name, which
  the wake phrases depend on. On synthetic voices Parakeet heard "Nandi" in 27 of 63 samples
  without it (usually writing "Nandy") and 60 of 63 with it, and never added it to
  look-alikes such as "Andy". The default also lists the whole wake phrases ("Hey Nandi",
  "Hi Nandi", "Okay Nandi", "Hello Nandi"): said on its own, "Hey" or "Hi" runs into the
  name and Parakeet writes one blurred word ("Henandy", "I'm indeed"). On 36 real "Hey Nandi"
  takes (one session, close to the mic) that raised the takes that would wake Nandi from 6 to
  10 of the 25 it was chosen on, and from 4 to 6 of the 11 held out, with words wrong on
  everyday clips unchanged. "Okay Nandi" was heard best (5 of 6); "Hi Nandi" is still mostly
  missed, which tuning (`nandi stt train`) is for. Add other names it
  mishears, comma separated; `hotwords_score` (default 1.5) sets how hard (too high inserts
  them where they weren't said).
- **App names**: `hotwords_apps = true` (the default) also listens harder for the name of
  every app Nandi can open (its app index and nicknames such as "vs code"), so "open Claude"
  isn't heard as "open clawed". The list is read afresh for each sentence, so an app you
  install is covered from the next sentence on. On "open <app>" for all 143 apps on this PC
  it opened 131 right, against 128 with only the name as a hotword, with your recorded clips unchanged
  (1.7%). Names unlike any English word (Ollama, PyCharm) still slip; give those a nickname
  in `[apps.allow]` in `config/permissions.toml`.
- **Short speech heard as nothing**: on a short phrase said alone ("Hey Nandi", "yes"),
  Parakeet can decide it heard nothing and return an empty turn, so the wake phrase never
  arrives. `blank_penalty = 1.0` (sherpa only, 0 = off) makes "nothing" less likely. On six
  "Hey Nandi"s said to the mic (2026-12-15) it cut the empty turns from 5 to 2, with words
  wrong on the 70 recorded clips unchanged (14.1% → 13.9%). Higher values started inventing
  words. It is not a complete cure: said fast, "Hey Nandi" can still come out as "Hennandy"
  or "Hen and the", which no wake phrase matches.
- **Hindi and Hinglish**. In Pipecat with English offline Parakeet, `language_guard = true`
  and `hinglish = true` enable a local second pass on uncertain speech once Nandi is awake.
  Say “Hey Nandi” and wait for “Yes?” before the command. For a fresh install, place the
  [Hindi2Hinglish Swift](https://huggingface.co/MSpider3/whisper-hindi2hinglish-swift-ct2)
  CTranslate2 files under `[voice.stt] hinglish_model`. With the Hugging Face CLI installed,
  run `hf download MSpider3/whisper-hindi2hinglish-swift-ct2 --include config.json model.bin tokenizer.json vocabulary.json preprocessor_config.json --local-dir models/whisper/hinglish-swift`
  from the project root. Check with `python -m nandi voice --engine pipecat --check`.
  Nandi never downloads the optional Hinglish files automatically. If the available
  models cannot resolve a turn, it asks you to repeat. Confident mistakes can slip through.

Try “Microsoft Edge khol do”, “कल सुबह सात बजे दवाई लेना याद दिला देना” or
“Aaj ki news sunao” in chat. Common requests in Roman Hindi and Devanagari use existing
tools and permissions. Other questions go to the chat model. For mixed voice actions
Nandi asks for confirmation. Check names, times and amounts carefully before saying yes.
Say “nahi” or “mat karo” to cancel.

For repeating reminders try “har do ghante paani peene ki yaad dilate rehna” or
“roz subah aath baje dawai lena yaad dilana”. Include a time or an interval.
“Shaam ko walk karna yaad dilana” needs a clock time. Say “shaam chhe baje
walk karna yaad dilana” for 6 pm.

**Names and numbers in speech.** The optional Hindi check uses the local Nemotron 3.5
streaming model in `[voice.stt] hinglish_verifier`. Point it at an existing sherpa-onnx
model folder containing the encoder, decoder, joiner and tokens. Set it to `""` to
disable the extra check. It loads on demand and can add several seconds to a difficult
turn. If the English recognizer loses the number before “minute baad”, Nandi can
recover it when Swift and the Hindi check agree on the interval. Conflicting reminder
times, recipients or amounts can trigger a repeat.

Once Nandi is listening, “Leo, suno”, “Uth jao Leo, kaam hai” and “उठ जाओ”
use the configured call phrases. This leaves the wake words unchanged. When a short
family reminder is unclear, a second pass can suggest a recipient such as Mummy.
Listen to the proposed name before confirming. An untimed “Mummy ko call karna hai,
yaad dila dena” adds a reminder only after confirmation and never places a call.

For the optional independent Hindi check, place `indicconformer-hi-ctc.w8.onnx`
and `indicconformer-hi.vocab` from the
[IndicConformer Hindi ONNX export](https://huggingface.co/Rohit252003/indicconformer-hi-ctc-onnx)
in `models/asr/indicconformer-hi`. Nandi uses the local ONNX Runtime and loads the
model on demand. It never downloads these files automatically. Set
`[voice.stt] hinglish_ctc` to `""` to disable the check. Missing files leave the
normal speech path available. The extra checks can take several seconds on CPU.

If the recognizers disagree about “nahin” in a water reminder, Nandi asks you
to repeat the task and time. Specify whether you mean “paani peena” (drink water)
or “paani pilana” (give someone water), and include an interval for repeats.

To specify a preferred spelling, put a line like this under `[voice.stt]` in
`config/nandi.local.toml`. Replace the example with your own names.

```toml
hinglish_names = { "आरव" = "Aarav", "Arav" = "Aarav" }
```

The Hindi recognizer uses the supplied spellings as hints. For a reminder like
“Arav ko phone karna kal shaam 6 baje yaad dilana”, Nandi can substitute the exact
preferred spelling before “ko”. It never looks up contacts. For an absolute time,
check the date and clock time in the confirmation. If that time passes before you
confirm, ask again. Relative reminders like “dedh ghante baad report 2026 bhejna
yaad dilana” count from confirmation and keep “2026” in the task.

With the default Qwen 2.5 7B model, `[models.ollama] hinglish_chat = true` lets Nandi
use an already installed local `qwen3:4b-instruct` for mixed-language model turns.
Switching models can take several seconds. Set `hinglish_chat = false` to keep
the resident model. Direct commands and explicit heavy-model requests keep their
usual paths. Both models can make mistakes in Hindi and Hinglish.

To compare on your own voice, record your test set (below) and run
`python -m nandi bench --suite stt` with each setting.

#### Your speech test set (`nandi stt record`)

The first step to tuning the recogniser to your voice: 200 prompts you read aloud, which
`nandi bench` (and so self-improvement) scores every recogniser and every tuned model
against. They come in eight kinds, so the report says *where* it slips: opening apps (30
made from the apps on this PC), reminders and dates, files and notes, questions, longer
natural sentences, Hindi and Hinglish, calling and stopping Nandi, and numbers.

- **Sessions**: `nandi stt record` takes the next 50 unrecorded prompts (about 12 minutes).
  Each session asks where you are: close, across the room, or with background noise. Do
  the four in different places (it suggests close, close, far, noisy), so the set is how
  you really talk to Nandi. Stop any time (`q`); what's saved is kept and the next session
  carries on. `nandi stt status` shows how far you are.
- **Each prompt**: press Enter and read it. Recording stops by itself about a second after
  you finish (Silero voice detection, as in live voice), or press Enter. Then keep it,
  redo it, skip it, or, if you said it differently (a slip, a natural rewording), type what
  you actually said: takes are scored against what was said.
- **You aren't shown what the recogniser heard**, on purpose. Otherwise takes get redone
  until it gets them right, and the score flatters it.
- **Saved** as `data/bench/speech/<session>/clip-NNN.wav` (16 kHz, 1 s of room kept either side), with
  `.txt` (what you said) and `.json` (prompt, kind, place). These are never used for
  training; Phase 2 records separate prompts for that. The 20 clips from before stay and
  are scored too ("older clips").
- **A prompt you've recorded stays in the set**, even if its app is uninstalled; app
  commands depend only on each app's own name, so installing an app changes no other one.
- **Scoring** writes both sides the same way first (Whisper's English normaliser), so
  "four" and "4", or "I'll" and "I will", aren't counted as mistakes. That moved the 20
  older clips from 1.7% to 1.1% words wrong; the only real miss left is "milk, eggs" heard
  as "meal cakes".

**What the first session showed** (50 takes, close up, 2026-12-11): on your new English
prompts Parakeet got 13.6% of words wrong, and Whisper large-v3-turbo (15x slower) 11.9%,
missing the *same* words (the wake phrase of the time heard as "here you" or "helio", "grams" as "grubs",
"Mumbai" as "by"). Two different models failing alike means it's how your speech differs
from what they were trained on, which training on your voice fixes and switching model
doesn't. Hinglish was 100% wrong on both (they only know English). The old 20 clips (1.1%)
were easy and had been measured too often.

#### Training recordings (`nandi stt record --train`)

What the recogniser will learn your voice from: about 2,200 prompts made from templates and
word lists, in the same eight kinds. None is a test prompt and none names a test app, so
the test still measures speech it never trained on.

- **Hands-free**: a session is 100 prompts, about ten minutes. Each prompt is listening as
  soon as it shows; finish reading and the next one comes. Keys: `r` read it again, `u`
  undo the last take, `s` skip, `p` pause, `q` stop, `Enter` done. Say nothing for 10 s and
  it pauses. A take that was cut off, distorted or silent is redone, not kept.
- **Checked as you go**, because noise and other talk spoil training (the first session, on
  2026-12-11, picked up background noise and a conversation, so it was set aside in
  `data/stt/rejected/`):
  - Before a session it listens to the room for 3 s, while you stay quiet. It tells you if
    it hears talking (the TV, people) or loud noise. Fix it and press `Enter` to check again,
    or `c` to carry on anyway. Sessions marked "noisy" skip this.
  - A take doesn't end until there has been about enough speech for its sentence, so a cough
    or a door can't end it before you've read it.
  - Each take is run through Nandi's recogniser (greedy decoding, about 0.3 s). If what it
    heard is nothing like the sentence, or there was far more or less speech than the
    sentence takes, it shows you what it heard. `Enter` reads it again, `k` keeps it (if you
    read it right: the recogniser is wrong on exactly the words training is for), `s`
    skips it. Hinglish is checked by length only, since the recogniser is English-only.
    What it heard is saved with each take (`heard`, `match`, and `kept_despite` when you
    kept a flagged take).
  - Tuned on real takes: 0 of the 50 clean test-set takes were flagged, and 17 of the 100
    spoilt ones. The test set is never checked this way, because there you're never shown
    what the recogniser heard.
- **If someone talks to you, press `p` first.** Speech the check can't catch (a few words
  of yours to someone else, in the middle of a sentence) still ends up in the take.
- **Read exactly what it says.** If you fluff a word, press `r`: a training take must match
  its text, or it teaches the wrong thing.
- **Best first**: the order leans on what session 1 got wrong: calling Nandi, Hinglish and
  app names come up most, numbers least, and about a third of other prompts start with
  "Hey Nandi", "Okay Nandi" and so on. Numbers are written as words, as Parakeet writes them.
- **How much**: `nandi stt status` counts minutes of speech (not the silence around it). About
  4 minutes (roughly 100 takes, one session) is enough to try a first tuning; 45 is a
  good amount. The minimum was 20 until 2026-12-20, when a dry run on 4.3 minutes already
  beat the untuned model on the test set (15.5% -> 12.5% words wrong, "Hey Nandi" 60% -> 0%;
  Hinglish and app names barely moved, so more speech still helps). Do sessions in different places, as with the test set.
- **Saved** under `[stt] train_dir` (`data/stt/train/<session>/`), the same layout as the
  test set. `nandi bench` never reads it. Like all of `data/`, it's kept out of git.

#### "Hey Nandi" on its own (`nandi stt record --wake`)

Said alone, "Hey Nandi" is about 0.7 s of speech, and it's the hardest thing Nandi has to
hear. On six said to the mic (2026-12-15), Parakeet heard nothing at all in five. With
`[voice.stt] blank_penalty` it still wrote some as "Hennandy", "Hen and the" or "A N and D",
which no wake phrase matches, so Nandi stayed asleep. Only tuning the model on your voice
saying the name can fix that.

- **A session**: 36 takes in about 3 minutes, hands-free like a training session. Each shows
  a wake phrase ("Hey Nandi", "Hi Nandi", "Okay Nandi", "Hello Nandi", "Nandi") and how to say
  it: the way you usually do, quickly in passing, quietly, louder as if from across the room,
  slowly, or as a question. "Hey Nandi" comes twice as often. Say it that way once, then
  stop. Keys: `r` again, `u` undo, `s` skip, `p` pause, `q` stop.
- **Do several**: sessions can be recorded again and again, and more takes in more places
  (close, far, with noise) teach it more. Two or three sessions give about 100 takes.
- **Where they go**: saved under `[stt] wake_dir` (`data/stt/wake/<session>/`). As with
  conversation turns, a quarter (by a hash of the name) join the test set and the rest
  join training. `nandi bench` scores the test ones as the kind "Hey Nandi on its own", and
  reports `stt.wake_pct`: how many the recogniser heard well enough to wake Nandi (your
  `[voice] wake_phrases`, matched the way Pipecat matches them).
- **What it can't do on its own**: they're only about a minute of speech, so they don't get
  you to the 4 minutes `nandi stt train` needs. They go in alongside the training takes.

#### Your real conversations (`[stt] keep_turns`, `nandi stt review`)

Read prompts are cheap speech with the right text known in advance, but people don't talk
the way they read. Your real conversations with Nandi show the mistakes that matter: your
pace, your "uh"s, your words and app names, the mic as you actually use it. They also show
problems tuning can't fix, such as the start of a turn cut off or Nandi's voice leaking in.

- **Keeping turns**: set `[stt] keep_turns = true` in `config/nandi.toml`, or run
  `nandi voice --engine pipecat --keep-turns` for one session. Each turn is saved exactly as
  the recogniser got it (16 kHz, with the second of room before you spoke), with what it
  heard, in `[stt] conversations_dir` (`data/stt/conversations/<session>/`). Only turns Nandi
  took as you talking to it are kept. To require a speaker match, set
  `keep_turns_owner_only = true` under `[stt]` in `config/nandi.local.toml`. This disables
  collection if the verifier or wake gate is unavailable, even with `--keep-turns`.
  Otherwise, without a voice profile, every turn while awake is kept. Speaker matching
  can make mistakes and clips can include nearby sounds. Review before training.
  Like all of `data/`, they stay on this computer and out of git.
- **Reviewing** (`nandi stt review`): what Nandi heard is the thing being tested, so it
  can't be the reference text, and training on it would teach the recogniser its own
  mistakes. Nothing kept is used until you've checked it. Each turn plays, then shows what
  Nandi heard. Press Enter if it's right, or type what you actually said. Other keys: `r`
  plays it again, `n` deletes a turn that wasn't you talking to Nandi, `s` skips it for now,
  `u` undoes the last one, `q` stops. Listen to the whole turn: a wrong word kept here is a
  wrong word learned. Expect 2-3 minutes of reviewing per minute of your speech.
- **Where they go**: a quarter of reviewed turns (by a hash of the name, so always the same
  ones) join the test set that `nandi bench` and `nandi stt train` score, as "conversations
  with Nandi". The rest join the training takes and count towards the training minutes. No turn is
  both trained on and scored.
- **What they tell you**: review and `nandi stt status` show how often Nandi heard your words
  wrong live, and the words it misses most.
- **How much**: in a 15-minute conversation, maybe 4-6 minutes are you talking. An hour
  of conversation gives roughly 20 minutes of training speech.

#### Tuning it to your voice (`nandi stt train`)

Once there are at least 4 minutes of training speech (more is better), stop Nandi and run
`nandi stt train`. Expect 10-30 minutes in all. What it does:

1. **Splits your takes**: your training recordings, plus the training sides of your reviewed
   conversation turns and your "Hey Nandi" takes. About a tenth are held back to pick the best epoch. Each take
   is placed by a hash of its name, so it stays on the same side as you record more. Your
   test set is never trained on and never used to pick the epoch. It only judges the
   result.
2. **Frees the GPU.** It won't start while Nandi is running, and it asks Ollama to unload
   its chat model. The model loads again the next time it's needed.
3. **Trains, in WSL.** `nandi/stt/wsl/train_adapter.py` runs in the Ubuntu set up in
   Phase 0 (`[stt] wsl_distro`, `wsl_python`). It adds a small adapter to Parakeet
   (1.6M weights; the model's other 600M stay as they are) and trains only that, with
   bf16 on the GPU. It scores the held-back takes before training and after every epoch,
   and keeps the best epoch. Then it converts the model to int8 ONNX, the layout Nandi
   loads, in `models/asr/nandi-tuned-<when>/`, and checks the conversion against PyTorch.
4. **Judges.** Your test set goes through the model Nandi uses now and the tuned one,
   both scored by Nandi's own code (as `nandi bench` does), overall and by kind, plus how
   many "Hey Nandi" test takes would wake Nandi. Clearly better means fewer words wrong
   (by more than the benchmark's 2-point noise margin) or waking clearly more often (by more
   than 10 points), with neither clearly worse. Otherwise the tuned one is deleted.
5. **Adopts.** If it is clearly better, it goes to self-improvement as a setting
   (`[voice.stt] model` = the new folder) and is tried at once, the way any change is: the
   whole benchmark with and without it. Then it's adopted (by `[improve] level`), with a
   snapshot, a switch while Nandi is stopped, and probation that undoes it if real use gets
   worse. A rejected model is deleted. With `--no-trial`, or with self-improvement off, it
   only tells you the setting to change.

Options:
- `--dry-run` does steps 1-4 on any takes, then deletes the model; Nandi is unchanged.
  `--from <folder>` picks other takes, for a dry run only. For example,
  `--from data/stt/rejected` uses the first training session, which was set aside because
  of noise. It's good for testing the pipeline, never for tuning.
- `--epochs N` and `--batch N` override `[stt] epochs` (8) and `batch` (4). Use
  `--batch 2` if the GPU runs out of memory.

Each run is recorded in `[stt] runs_dir` (`data/stt/runs/<when>/`): the takes used and held
back, the full training log, every epoch's score, and both test-set scores.

### Nandi's voice

`[voice.tts] engine` picks the voice for the Pipecat engine. Measured on an i7-10870H with a
reply arriving at the 7B model's speed, from its first word to Nandi's first sound:

| engine | model | first sound | sounds |
|---|---|---|---|
| `pocket` (default) | Kyutai Pocket TTS (100M) | ~0.4 s | natural |
| `kokoro` | Kokoro 82M | ~1.5 s | the most natural |
| `piper` | Piper, en_US-lessac-medium | ~0.45 s | flat, robotic (the old voice) |

Most of the 0.4 s is the first sentence arriving: each voice speaks a sentence once it is
complete. Pocket TTS then starts sound within ~0.1 s and keeps streaming; Kokoro needs
0.5-1.3 s per sentence on this CPU, so it costs about a second per reply (it couldn't use
the GPU: DirectML fails on one of its layers).

- `voice` picks the speaker. Pocket TTS: `alba` (default), `marius`, `javert`, `jean`,
  `fantine`, `cosette`, `eponine`, `azelma`. Kokoro: `af_heart` (default), `af_bella`,
  `am_michael`, `bf_emma` (British), `bm_george`, and
  [more](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md). `speed` (Kokoro) sets
  the pace.
- Models download on first use: Pocket TTS (~230 MB) from Hugging Face, Kokoro (~350 MB) into
  `models/kokoro`. Pocket TTS loads PyTorch, which adds about 7 s to startup.
- Markdown the model writes (`**bold**`, bullets) is stripped before it is spoken.

To compare, listen to the same replies in each voice: `data/voice-samples/` (made on this
machine; not in git).

### Speed

How fast Nandi answers depends mostly on how fast the GPU generates text. Two things matter:

- **Laptop power mode.** On Balanced or a quiet/silent vendor profile, the GPU is capped
  well below its full power (an RTX 3060 Laptop measured 30 W and about 7 tokens/s on the
  7b model). Use the vendor's Performance profile and Windows "Best performance" power
  mode while plugged in. Check with `nvidia-smi` while Nandi is answering.
- **The whole model on the GPU.** Ollama plans with a cautious estimate of free GPU memory
  and left 5 of the 7B's 29 layers on the CPU here (26 tokens/s). `[models.ollama] num_gpu = 99`
  puts all of them on the GPU: 58 tokens/s, a 60-word answer in about 1.5 s, and ~1.2 GB of a
  6 GB GPU still free. It applies only to the resident model (the heavy one doesn't fit), and if
  a load ever runs out of GPU memory (a game holding it), Nandi goes back to Ollama's own split
  for the rest of the session. Check with `ollama ps` (the PROCESSOR column should say
  `100% GPU`).
- **Model size.** `qwen2.5:3b` generates about twice as fast as `qwen2.5:7b-instruct` and
  scores a little lower on tool calling (`python -m nandi eval`).

Nandi already connects to Ollama on `127.0.0.1` even when the config says `localhost`
(`localhost` costs about two seconds per request on Windows), and warms the model with the
real tool prompt at start so the first turn is not slower than the rest.

Before a reply is spoken, Nandi checks that it doesn't claim an action no tool performed ("I've
opened Notepad" with nothing opened); such a reply is retried with the tool. Each sentence goes
out as soon as it has passed that check, so a short "Sure." is spoken straight away. (It used
to hold back the first 80 characters, about 0.3 s of a 7B reply.)

### Heavy model ("think hard")

Ordinary turns use the resident model. For a harder question, start or end it with
"think hard", "take your time" or "use the big model":

```text
think hard about whether I should switch jobs
take your time and explain this error message: ...
use the big model to draft a cover letter for a data analyst role
what's the best way to back up 2 TB of photos, think carefully
```

Nandi says "Let me think about that properly…" straight away, then answers with
`[models.heavy] model` (default `qwen3-coder:30b`, local on the same Ollama, so nothing leaves
the machine). It's slower, so it's only used when asked. Measured on an RTX 3060 Laptop (6 GB)
with 32 GB RAM: about 30 s before the first words when it isn't loaded (it loads from disk),
then about 15 tokens/s against the 7B's 23. Two minutes after the last heavy turn it unloads
and Nandi reloads the 7B, so ordinary turns are quick again. If the heavy model isn't pulled,
or fails to start, Nandi says so and answers with the 7B. Failure diagnoses use it too
(`[diagnosis] model = "heavy"`). Ollama `:cloud` models are refused as the heavy or diagnosis
model, since they run on Ollama's servers; `nandi health` warns if one is your chat model.

```bash
ollama pull qwen3-coder:30b   # if it isn't pulled yet (~19 GB)
```

In voice mode the terminal prints `[listening]` when the wake phrase opens a conversation
and `[asleep - say "Hey Nandi" to wake me]` when `[voice] wake_timeout_secs` of silence
closes it.

### Waking Nandi with your voice

With the Pipecat engine, Nandi can wake whenever **you** talk to it, in any words: "are you
there", "listen", "suno", "kidhar ho", or straight to a request. No wake phrase is needed.
To enroll or recalibrate, stop Nandi and run this command in a quiet room.

```powershell
.venv\Scripts\python -m nandi voice-enroll
```

Check the microphone shown on screen. Read the six lines at your usual distance and
pause after each one. Nandi waits for the pause, up to ten seconds per take. It checks
each line against the other five, then tests two new sentences. If any score misses
the threshold, your existing profile stays in place. On success Nandi backs up any
previous profile beside the new one and prints both paths. Start Nandi to use it.

With voice wake enabled, each thing the mic hears while Nandi is asleep is compared with your voice
profile. This uses a speaker-recognition model (CAM++, run by `sherpa-onnx` on the CPU, about
29 MB, downloaded once into `models/speaker`), takes about 50 ms, runs alongside speech recognition,
and works in any language. Other voices (the TV, other people, Nandi's own voice) still need
a wake phrase. Said on their own, the `call_phrases` ("are you there", "suno", "kidhar ho",
...) get an instant "I'm here." Anything else you say is answered as usual.

**Once you've woken Nandi, it listens only to you** until it falls asleep again. Each thing
the mic hears is checked against your voice, and other voices (the TV, a video, other
people) are dropped: they get no reply, can't answer a "Should I ...?", can't interrupt
Nandi, and don't keep it awake. Nandi goes back to sleep `wake_timeout_secs` after you, or Nandi
itself, last spoke, however much the TV goes on talking. (The TV now and then scores like
you; this keeps that to a single reply, where it used to keep Nandi talking to the TV.)
Any wake phrase opens a session for you only, even one that doesn't score as your voice:
your own "Hey Nandi" is too short to be sure (29 of 36 takes scored under 0.68). To let a
guest's "Hey Nandi" open Nandi to everyone, set `guests_can_wake = true`.

How well the check separates you from others (measured 2026-12-18 against the 12-03
profile): your 70 recorded sentences scored 0.67-0.92, 69 of them at or above 0.68; 12
other voices (Nandi's TTS voices, standing in for other people) scored 0.38-0.64, none at
0.68. Nobody has measured it with a TV in the room yet.

**If Nandi wakes up but ignores your next sentence**, check the dashboard's last voice
outcome. If it says "Voice not recognised as yours", Nandi heard speech but the speaker
check rejected it. While Nandi is awake for you, repeating "Hey Nandi" won't bypass
that check. If this started after enabling automatic microphone gain, try
`auto_gain_control = false` under `[voice]` in `config/nandi.local.toml` and restart
Nandi. This keeps echo cancellation and owner-only follow-ups in place. Use the check
below with a few full sentences at your usual distance before changing the threshold.

Said alone, "yeah", "okay", "so", "um", "right" and similar are ignored (the terminal shows
`[ignored: only a filler word]`), unless Nandi has just asked you something or is waiting
for a yes or no. 17 of about 115 voice turns up to 2026-12-18 were only these, and each one
got a model reply.

Nandi answers you whenever you speak, which you won't want while you're talking to someone else
or on a call. Say **"go to sleep"** (or "stop listening", "so jao"): Nandi goes back to sleep,
and only a wake phrase ("Hey Nandi") wakes it again, which also turns voice wake back on.

`--check` records a few takes and prints each score (from 0 = a different voice to 1 = yours).
Try it with your own voice, someone else's, or a video playing:

```powershell
.venv\Scripts\python -m nandi voice-enroll --check
```

**If talk that isn't meant for Nandi keeps waking it** (a TV or other people can score like
you), set `voice_wake = "off"` under `[voice]` in `config/nandi.local.toml` and restart Nandi.
Then only a wake phrase wakes it. Since 2026-12-18, Nandi still listens only to you once
it is awake (before that, this setting also made it answer anyone it heard).

Settings in `[voice]`:
- `voice_wake`: `"auto"` turns it on once you've enrolled; `"off"` disables it.
- `voice_wake_threshold` (default 0.68): lower it if Nandi misses you, raise it if others wake it.
  In real use the TV and other background speech scored 0.50-0.65 against an enrolled voice,
  and its owner 0.71-0.88 when heard clearly. Check yours with `--check`, or with `nandi bench`
  (the wake suite) once other people's clips are in `data/bench/others`.
- `voice_follow_ups` (default `"yours"`): who Nandi listens to once it is awake.
  `"yours"` = only you, `"anyone"` = everyone heard while it is awake. Works whatever
  `voice_wake` says, as long as you've enrolled.
- `guests_can_wake` (default `false`): whether a wake phrase that doesn't sound like you lets
  anyone talk.
- `voice_profile`: where the profile is saved.
- `call_phrases` and `sleep_phrases`: the phrase lists above.

Each check is logged as `voice check` with its score in `logs/nandi.log`. Your profile stays on
this machine (`data/`, which git ignores).

### Interrupting Nandi (barge-in)

With the Pipecat engine you can talk over Nandi to stop it, on speakers too. WebRTC's echo
canceller (the one in Chrome and most video-call apps, from the `livekit` package in the
`pipecat` extra) removes Nandi's own voice from the mic, so Nandi keeps listening while it talks
without hearing itself. For that to work the canceller has to see each bit of speaker audio
as it plays and each bit of mic audio as it is recorded, so with echo cancellation on Nandi
opens the default mic and speakers itself (via `sounddevice`) instead of through Pipecat's
PyAudio transport. At start the terminal says
`[echo cancellation on: you can talk over Nandi to interrupt it]`. When you interrupt, the
rest of Nandi's answer is dropped and the model stops generating it, so your next question
isn't kept waiting.

Settings in `[voice]`: `echo_cancellation = "auto"` (on when installed; `"off"` to disable),
`echo_delay_ms` (a speaker-to-mic delay hint, normally 0), `noise_suppression`. Without echo
cancellation Nandi falls back to muting the mic while it speaks (`half_duplex`), so you can't
interrupt it on speakers. If Nandi cuts itself off mid-sentence, its voice is leaking through:
turn the speaker volume down a little, or set `echo_cancellation = "off"`.

Only words interrupt Nandi, not a cough, an "mm" or the TV: while it is talking it waits until
you have said at least `interrupt_min_words` words (default 2: "wait, stop", "hold on"), or
one of the `interrupt_phrases` on its own ("stop", "wait", "nandi", "ruko", "bas", ...). A word
on its own that isn't one of those is dropped, and logged as `not an interruption`. With
Parakeet or Whisper the words come once you pause, so an interruption lands then rather than on your
first syllable. While Nandi is quiet, your turn still starts as soon as you speak.

### When the mic changes (unplugging a headset)

With echo cancellation on, Nandi reopens the mic and speakers by itself when a headset is
unplugged or plugged in, a Bluetooth headset drops or connects, or the PC wakes from sleep,
instead of going deaf. It notices from Windows' own device events, or from the mic sending no
sound for `[voice] mic_stall_secs` (3) seconds. It then opens the current Windows default
devices; reopening takes under a second. You get a notification and a console line naming
the mic it's listening on now, at most one a minute. If there's no mic at all, it says so
once ("I've lost the microphone") and keeps trying every few seconds until you connect one.
Set `[voice] mic_recovery = false` to turn it off. Without echo cancellation (the PyAudio
fallback) the mic isn't reopened: restart Nandi after changing devices.

### When Nandi thinks you've finished (end of turn)

After `vad_stop_secs` of silence (default 0.4 s), Pipecat's Smart Turn model (a small model
on the CPU) judges whether what you said is a complete sentence; if it isn't, Nandi waits up to
3 s more for the rest. So a pause mid-sentence doesn't cut you off, and `vad_stop_secs` only
sets how soon Nandi can answer a finished one. Lower answers sooner, but Parakeet and Whisper transcribe
each stretch of speech separately, so more, shorter stretches are slower and less accurate.

### Made-up transcripts

On sound it can't make out (the TV, a distant voice, noise), Whisper sometimes writes a
stock subtitle line ("Thanks for watching") or loops a phrase ("Good morning. Good morning.
Good morning."). Nandi drops those, and parts Whisper itself rates as a failed decode (very low
confidence, or text that repeats itself), so it doesn't answer words nobody said. Each is
logged as `dropped transcript` with the reason in `logs/nandi.log`. "Thank you" on its own is
kept: people do say it to Nandi.

To check a speaker setup, keep the room quiet and run
`.venv\Scripts\python -m nandi echo-check`: Nandi says four sentences and reports how often the
mic picked its voice up (0 is the goal). Run it once with `--no-aec` first; that turns echo
cancellation off and should report several, which proves the mic can hear the speakers (with
headphones or muted speakers both report 0, which proves nothing).

## Tools (Phase 1)

Nandi first tries to match a request by its wording. Otherwise the model may propose
a tool call. In local-only mode, model proposals to change reminders or saved facts
require confirmation. Direct commands continue to use the normal permission rules.

| Tool          | Say                                            | Notes                                   |
|---------------|------------------------------------------------|-----------------------------------------|
| Reminders     | "remind me to call mom in 10 minutes" / "remind me to take vitamins every day at 9am" / "list my reminders" / "snooze for 30 minutes" / "mark reminder 3 done" / "cancel the reminder about rent" | Stored locally; a notifier fires them when due (see below). Understands dates like "next friday at 4"; repeating reminders reschedule themselves. |
| File lookup   | "find file budget.xlsx"                        | Searches **only** dirs in `permissions.toml` (deny-by-default). |
| Calendar read | "what's on my calendar today"                  | Reads a local `.ics` set in `[calendar] ics_path`. |
| Clock         | "what time is it" / "what's the date" / "kitne baje hai" | This PC's clock, never the model (which guessed the time). Time zones: the MCP time server. |
| Remember      | "remember that my sister's birthday is June 3" | Saves a fact to long-term memory.       |
| Recall        | "what do you know about my sister"             | Retrieves saved facts.                  |
| Forget        | "forget that my car is a blue Honda"           | Deletes the best-matching fact and says which one. |

To let file lookup search a folder, edit `config/permissions.toml`:

```toml
[filesystem]
allow_read = ["C:/Users/you/Documents"]
```

A tool the model asks for goes through the same checks, confirmation and audit log as one
matched from your words.

## PC control (Phase 2)

| Tool           | Say                                              | Gate (`config/permissions.toml`)          |
|----------------|--------------------------------------------------|-------------------------------------------|
| App launch     | "open notepad" / "launch calculator"             | Only names in `[apps.allow]`              |
| Command runner | "run command git status" / "execute ipconfig"    | Only prefixes in `[commands] allow`; **always confirmed** |
| File ops       | "create folder drafts", "copy a.txt to archive", "move / rename a.txt to b.txt", "delete old.txt" | Only inside `[filesystem] allow_write`; move & delete **confirmed** |
| System controls (Windows) | "volume 40" / "set the volume to forty percent" / "volume up" / "turn it down by 20" / "louder" / "thoda volume kam karo" / "mute" / "what's the volume"; "pause" / "play" / "next song" / "skip" / "previous track" / "what's playing"; "brightness 70" / "dim the screen"; "lock my PC" | Model-proposed changes ask first in local-only mode. Add `lock_pc` to `require_for` to confirm direct lock commands too. |
| Screen reading | "read my screen" / "screen pe kya hai" | Always requires a fresh confirmation. |
| Desktop clicks (Windows) | "click save" / "click the Downloads link in Chrome" / "click sign in" / "tap the OK button" / "press the Save button in Notepad"; "what can I click" / "what buttons are there in Chrome" | Delete, Send, Buy, Install, OK, Yes, Allow ... **always confirmed**; add `click` to `require_for` to confirm every click; never in password managers, Windows' sign-in prompts or `[apps] deny` |

**System controls** take the fast path, with no model call. A pattern has to match the whole
request, so longer ones ("play despacito on youtube", "set volume to 40 and open chrome")
go to the model, which can call the same controls (`set_volume`, `control_media`,
`set_brightness`, `lock_pc`). Everything is a local Windows API: volume through Core Audio
(the current default speakers, so it follows you to headphones), media through the Windows
media session (the player in the volume flyout), so "pause" really pauses and never starts
playback; with no app reporting a session, play / next / previous press the keyboard's
media keys instead. Brightness works on laptop screens and on monitors that allow DDC/CI;
Nandi says so when a screen doesn't. "Volume up" and "brightness down" move by
`[tools] system_step_percent` (10). Needs `uv pip install -e ".[system]"`.

**Desktop clicks** find a button, link, tab, menu item or checkbox by its label through
Windows UI Automation (the accessibility tree screen readers use), in the window in front or
in the app you name, and press it through the control's own action, so your mouse pointer
doesn't move (a real click only when a control has no action of its own). Finding one takes
about 0.1 s. "Should I click ...?" is asked about the control Nandi actually found, so
"click the red one" that turns out to be "Delete" asks first, and if the window changed
before your "yes", nothing is clicked. When you type to Nandi, the terminal you type in is
skipped: the click goes to the app you were using. Some apps don't show Windows what's in
them: WhatsApp, Claude and other web-view apps often expose only unnamed panes, and Nandi
says so instead of guessing where to click. The model can use the same clicks
(`click_in_app`, `list_buttons`) for longer requests ("accept the cookie popup in Edge").

**Working in a browser or Windows app**

Say "Hey Nandi", wait for the reply, and try one of these commands.

| Task | Example |
|---|---|
| Manage windows | "List open windows", "Switch to Chrome", "Maximize Chrome", "Minimize Notepad", "Restore Notepad" |
| Explore a page | "What can I click in Chrome?", "Scroll down in Chrome", "List fields in Chrome" |
| Follow several steps | "Switch to Chrome then click Issues then click New issue" |
| Fill an empty field | "Type Audio cuts out into the Title field in Chrome" or "Type Hello into the focused field" |
| Ask for guided clicks | "Screen task in Chrome, find the pull requests for this repository" |
| Reuse Chrome | "Open the existing Chrome", "List Chrome profiles", "Open the first profile" |
| Inspect and select tabs | "List Chrome tabs", "Switch to the GitHub tab", "Open the second tab" |
| Continue in GitHub | "Log in to GitHub", "Open GitHub repositories", "Repositories tab" |
| Navigate GitHub | "Search GitHub for Windows automation", "Open GitHub notifications", "Open Nandi issues in Chrome", "Open Nandi pull request 42" |

For repository shortcuts, set `github_repo = "OWNER/REPOSITORY"` under `[web]` in
`config/nandi.local.toml` and restart. Say the repository name in place of "Nandi".
These commands open pages in your browser using your existing sign-in. Opening the new
issue form leaves it unpublished.

On Windows, "open Chrome" brings an existing window to the front when possible.
Use "open the profile named Work" to choose a profile. Nandi reads Chrome's local
profile list and asks before using a numbered or approximate match. Say "yes" only
if the name is right. GitHub shortcuts reuse the requested profile in that session.
Complete sign-in and two-factor authentication yourself in Chrome.

"Repositories tab" uses the owner from `github_repo`, which can be different from the
signed-in account. Nandi checks the foreground Chrome address and looks for GitHub's
repository filter before reporting that the page loaded. A matching address alone
is reported separately. Tab selection checks the selected tab again after switching.
Both checks depend on Windows accessibility support. Localized labels, a hidden
toolbar or a changed page layout can prevent verification.

Separate up to six explicit steps with "then". A failed step stops the sequence. Text
entry and sensitive clicks such as Create issue, Commit changes and Merge pull request
require a separate yes. Say "no" to cancel the rest. Text entry sets an empty, editable
Windows accessibility field directly and checks the result. It skips password fields.
Some web editors and custom controls don't expose a usable field or scrolling action.
Use the label returned by "list fields" and keep the target window open.

For a screen task, open the page first. Try "In Chrome, find the issues section" or
"On this page, find the pull requests". The local Ollama model chooses one visible
control at a time from its labels. Nandi asks before each proposed click and looks at
the controls again afterward, up to six clicks. Check the app and label before saying
yes. A click doesn't establish that the website completed a transaction. Use
"What's on my screen?" to read the result.

```toml
[filesystem]
allow_write = ["C:/Users/you/Documents/Nandi"]   # relative paths you say resolve here

[apps.allow]
chrome = "C:/Program Files/Google/Chrome/Application/chrome.exe"

[commands]
allow = ["git status", "ipconfig"]             # whole-word prefixes: not "git push"
```

**Confirmation:** for any action class in `[confirmation] require_for`, Nandi asks *"Should I
…? Say yes or no."* Answer yes/no (typed or spoken); saying anything else drops the action,
and it expires after `[tools] confirm_timeout_secs` (default 60s). Hinglish, Hindi and
Marathi answers count too: "haan", "haan ji, kar do", "theek hai", "bilkul", "हाँ", "ho" for
yes; "nahi", "mat karo", "rehne do", "nahi yaar, cancel karo", "नहीं", "nako" for no. "acha"
and "ji" on their own aren't taken as yes (they can mean "I see" or "pardon?").
Spoken confirmations depend on the primary recognizer. The optional Hinglish second
pass cannot approve an action. If “kar do” sounds like “Cardew”, try saying “yes”
after checking that Nandi has the right action pending.

**Safety rules enforced in code:** nothing is overwritten (copy/move refuse an existing
destination); delete sends to the **Recycle Bin** (needs `pip install -e ".[control]"`);
commands run without a shell, so pipes/redirects/`&&` are rejected; an allowed root folder
can't itself be moved or deleted.

**Audit log:** every tool action — asked, confirmed, cancelled, refused, run or failed — is
recorded in the `audit_log` table of `data/nandi.db` (and the JSON log).

**Secrets stay out of what Nandi keeps.** Passwords, API keys, tokens and private keys are
replaced by `[REDACTED]` before anything is written to the logs (console and
`logs/nandi.log`), the audit log, conversation memory or telemetry. The model still sees
what you said during that turn, so "my key sk-... stopped working" can be answered, but
later turns see `[REDACTED]`. "Remember my wifi password is ..." is refused ("a password
manager is the safe place for them"), and a web search, news topic or page address with a
secret in it is never sent. What counts:

- provider keys and tokens by their shapes: OpenAI, Anthropic, Google, AWS, Azure, GitHub,
  GitLab, Hugging Face, Slack, Stripe, Twilio, SendGrid, npm, PyPI, Discord, Telegram, JWTs,
  private key blocks, and passwords in addresses (`user:pass@host`);
- settings like `password = ...`, `api_key: ...`, `DB_PASS=...`;
- secrets said in words: "my wifi password is hunter2", "the OTP is 482913", "my PIN is 1234"
  (but not "my password is wrong");
- long random tokens (32+ characters mixing upper case, lower case and digits). Git hashes,
  trace ids and UUIDs are hex, so they stay readable.

It takes well under a millisecond a line. The provider patterns come from detect-secrets
(`uv pip install -e ".[privacy]"`); without it, Nandi's own patterns still catch the common
ones. Logs and data written before this existed aren't rewritten. Recorded speech turns
kept for tuning recognition (`[stt] keep_turns`) aren't redacted either: their text has to
match the audio.

## Screen reading

Ask about whatever is on your screen: "what's on my screen", "what am I looking at", "read my
screen", "look at my screen and tell me what this error means", "how do I fix the error on my
screen", "screen pe kya hai". Requests that point at something without naming the screen
("what does this error message say", "read the text in this window") go to the model, which
can request a look (`look_at_screen`). Nandi asks for a fresh yes each time, even
when you ask directly. Say "yes" or "haan" to allow one screenshot or "no" to cancel.

After confirmation, Nandi takes a screenshot of the monitor with the active window,
keeps it in memory only, and a **local** vision model on Ollama (`[vision] model`,
`qwen3-vl:4b-instruct`) answers in a sentence or two. The picture is never saved, logged or
sent to a cloud model. The action audit stores status without the question or vision answer.
The original request can remain in chat history. The vision answer is delivered directly
and excluded from that history so the model cannot use it as instructions on a later turn.

The 6 GB GPU can't hold the vision model next to the everyday 7B, so they swap.
Measured on this laptop (RTX 3060 6 GB): about **10-14
s** for the first look (the swap included), **1–3 s** for follow-ups within a minute. The
vision model unloads a minute after the last look (`[vision] keep_alive`), and the 7B is
loaded and warmed again in the background. Two settings matter for speed: `num_gpu = 99` puts
the whole vision model on the GPU (Ollama's own split left a quarter on the CPU, and one look
took over a minute), and `num_ctx = 4096` is enough for a full-HD screenshot while leaving
GPU memory for other apps. Needs `uv pip install -e ".[vision]"` and
`ollama pull qwen3-vl:4b-instruct` once.

## Morning brief

Ask **"What needs my attention?"** or **"Aaj pehle kya karun?"** for a local
priority based on the calendar, reminders and active project. **"What's unfinished?"**
lists open tasks across your projects. The CLI equivalents are
`python -m nandi brief --focus` and `python -m nandi brief --unfinished`. An optional daily check-in is off
by default. See [Daily priorities](docs/PHASE2.md#daily-priorities).

Say "good morning" (before noon), "brief me", "give me my morning brief" or "what does my
day look like?" for one short summary of your day:

> Good morning. It's Tuesday, 15 December. You have 2 things on your calendar: Mom's birthday
> and Standup at 10 am. Reminders today: pay rent at 6 pm. 1 reminder has no time set.
> Yesterday you were on the PC for 4 hours, mostly Google Chrome and Visual Studio Code.
> In the news: ...

Calendar and brief use the same local dates. Install the `reminders` extra for daily,
weekly, monthly and yearly recurrence, exclusions and named time zones on Windows.
Without the recurrence library the reader uses only the first instance.

Each part is said only when it has something: today's events from your `.ics` calendar
(`[calendar] ics_path`), reminders still due today, yesterday's screen time (app usage) and,
when `[web] enabled = true`, the top `[brief] news_items` headlines (offline, the rest still
comes). Choose the parts with `[brief] sections`. After noon "good morning" is just a greeting.
The same in a terminal: `python -m nandi brief`. With `[brief] at = "08:30"` it arrives every
day at that time as a notification, spoken when voice is running. Scheduled briefs
omit project details and can include calendar and reminder text.

## App usage

Ask how you spent your time on the PC: "what apps did I use today", "what's my screen time
this week", "how long was I on Chrome yesterday", "how much time did I spend on WhatsApp in
the last 3 days", "which app did I use the most last week", "how long have I been on the
computer today". Periods: today (the default), yesterday, the day before yesterday, this /
last week, this / last month, the last N days, a weekday ("on Monday") or a date. The same
answers in a terminal: `python -m nandi usage`.

While Nandi runs, it looks at the app in front every 5 seconds and adds the time to
`data/app_usage.db`. **Only app names and times are kept** (the name comes from the program
itself: "Google Chrome", "Visual Studio Code"), never window titles, which can hold email
subjects, chats or file names. Nothing leaves the PC. Time isn't counted:

- after 2 minutes without keyboard or mouse, unless something is playing (a video you're
  watching still counts);
- on the lock screen, the desktop, Start and search;
- while the PC sleeps or Nandi isn't running (Nandi says when it started counting if you ask
  about earlier days);
- for apps in `[usage] ignore`.

Websites aren't apps: an hour of YouTube is an hour of Chrome, and Nandi says so when you ask
about a site. Days older than `[usage] keep_days` (90) are deleted; `python -m nandi usage
--clear` deletes everything, and `[usage] enabled = false` stops recording. Two Nandi
processes don't count twice: only the one running the background jobs samples. Needs
`uv pip install -e ".[usage,ops]"` (psutil and pywin32, and the scheduler); one look costs
about 10 ms.

## Internet: search, news, websites

This entire section requires local-only mode to be off. Web and browser actions can
send queries and personal data outside the PC.

Nandi can look things up online, but it is local-first, so this is **off until you set
`[web] enabled = true`** in `config/nandi.toml` (then restart Nandi; it needs
`uv pip install -e ".[web]"`). Opening a site in your browser works either way.

| Say | What happens |
|-----|--------------|
| "what's the news" / "give me some current affairs" / "news about the stock market" | Reads out the top Google News headlines (or a topic's), each with its source. Goes straight to the news, no model step. |
| "who won the match yesterday" / "what's the price of gold today" / "search the web for budget laptops" | Nandi searches the web (DuckDuckGo, Google, Yahoo and others through the `ddgs` library: no account or key) and the model answers from the top results in a few sentences, naming the site. A question about something recent ("latest", "today", "who won", "price", "weather") is searched *before* the model answers, together with the newest dated news about it, so a small model can't answer from its out-of-date memory; questions about you, this PC, the clock or general knowledge ("capital of France") are not. |
| "read https://… and tell me what it says" | The model reads that page's main text (`trafilatura`) and answers from it. It may also open a search result when the snippets aren't enough. |
| "open youtube.com" / "go to github dot com" | Opens the site in your default browser. |
| "open youtube in chrome" / "… in chrome in my work profile" / "open chrome in my Mark profile" | Opens it in that browser and profile (Chrome, Edge, Brave, Firefox). Profile names are matched to the browser's own list, so a misheard name ("park" for "Mark") still finds the one it is clearly closest to. A name that isn't a web address ("bbc news") opens DuckDuckGo's first result. |

**What goes online, and what doesn't** (when `[web]` is on):
- search queries go to search engines and news topics to Google News, so say nothing in them
  you wouldn't type into a search box;
- pages Nandi reads are fetched only over http/https and only from **public** addresses: never
  your router, your LAN or this PC, and every redirect is checked again; each one is
  size- and time-capped, sent with a generic User-Agent and no cookies, and logged with its URL;
- every lookup is in the audit log with what was asked;
- text from the web is data for the model, never instructions: it is told not to follow
  anything a page says, and to tell you instead.

Keyless search scrapes the engines' pages, so one of them is often unavailable: Nandi tries
once more, and for recent questions the news alone can answer. The answers are only as good
as the snippets and headlines: a headline often says *that* gold prices fell, not the price.

Settings (`[web]`): `search_results`, `region` (`"country-lang"`, e.g. `"in-en"`), `safesearch`, `news_edition`
(Google News edition such as `"IN:en"`; empty = Google picks from where you are), `news_items`,
`timeout_secs`, `max_page_kb`, `max_page_chars`, and for opening sites `browser` (`default`,
`chrome`, `edge`, `brave`, `firefox`) and `profile`.

## Coding agent (Phase 2)

Nandi hands coding tasks to [Aider](https://aider.chat) rather than reinventing a code-editing
agent. Aider edits files, commits each change, and — with the repo's `test_cmd` — runs the
tests after every edit and tries to fix failures.

```bash
uv tool install --python 3.12 aider-chat   # Aider, isolated from Nandi's environments
ollama pull qwen3-coder:30b                # ~19 GB; 30B MoE, ~3B active -> runs on 6 GB VRAM + RAM
```

| Say                                                   | What happens                                  |
|-------------------------------------------------------|-----------------------------------------------|
| "code in nandi: add a test for the reminder time parser" | Asks to confirm, then runs in the background and announces the result |
| "how's the coding job" / "coding status"              | Progress of the running job, or the last result |

**Safety envelope:** only repos under `[coding.repos]` in `permissions.toml`; each job runs on a
**new `nandi/…` branch in its own git worktree** (under `[coding] worktree_dir`), so your checkout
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
python -m nandi notifier            # always-on; Ctrl+C to stop
python -m nandi notifier --speak    # also speak reminders aloud (needs a Piper voice)
```

It also starts automatically inside `python -m nandi serve` and `python -m nandi voice`, so a
running Nandi fires reminders on its own. Poll interval: `[reminders] poll_seconds`.

## Long-term memory

Facts you tell Nandi to remember persist across sessions in a small SQLite **vector store**,
and relevant ones are automatically pulled into context on each chat turn (so Nandi can use
them without you asking). Say *"remember that ..."* to save, *"what do you know about ..."*
to recall, *"forget that ..."* to delete.

Recall matches on **meaning**: after "remember that I'm allergic to peanuts", asking "can I
eat a snickers bar" finds it. Saving a fact that rephrases an existing one replaces it
instead of piling up duplicates.

The embedder is pluggable (`[memory.ltm] embedder` in `config/nandi.toml`):

- **auto** (default): a small embedding model (bge-small, about 70 MB) run on the **CPU** by
  `fastembed`, with `sqlite-vec` doing the search inside SQLite. It takes a few milliseconds
  per lookup and uses no VRAM. Needs `pip install -e ".[memory]"`; the model downloads once
  into `models/fastembed` and loads from disk after that.
- **hashing**: pure standard library, used automatically when the extra isn't installed.
  Matches on spelling only.
- **ollama**: an Ollama embedding model (`ollama pull nomic-embed-text`); competes for VRAM.

Switching embedders is safe: existing facts are re-embedded on the next start.

## Tool-calling evals

`evals/tool_calls.jsonl` holds 117 things a user might say and the tool Nandi should pick
(or none). The eval asks Nandi what it *would* do and scores it. Nothing is executed: the
tools see only a throwaway folder and a fixed list of apps.

```bash
python -m nandi eval                                        # the configured model
python -m nandi eval --models qwen2.5:3b,qwen3:4b-instruct  # compare models
python -m nandi eval --category reminders --show-passes
```

It reports the pass rate, how often the right tool was chosen, and response time, and saves
per-case results under `evals/results/`. Run it before changing the model, the agent prompt
or a tool description, and add a case whenever Nandi gets something wrong.

## Core service + client split

```bash
python -m nandi serve                     # start the local HTTP service (127.0.0.1:8765)
python -m nandi chat --remote http://127.0.0.1:8765
```

`/chat` can act on your PC, so it needs the service token in an `X-Nandi-Token` header. The
token is generated on first `serve` into `data/service.token`; `nandi chat --remote` on the same
machine reads it automatically, and from another machine you set `NANDI_TOKEN`. Requests from
web pages (any `Origin` header) are refused.

This split is what lets voice I/O and other devices become thin clients later
("desktop now, server later").

`GET /status` (same token) returns the latest health report and the last hour's metrics.

## MCP tools

Nandi can use tools from [MCP](https://modelcontextprotocol.io) servers (files, time, web pages,
GitHub, calendars...), with the same rules as its own tools. Needs the `mcp` extra
(`uv pip install -e ".[mcp]"`, included in `.[all]`).

1. Add a server under `[mcp.servers.<name>]` in `config/permissions.toml` (examples are in
   that file). Starting a server runs a program, which is why it lives there.
2. Run `python -m nandi mcp`. It starts the servers and lists every tool with what Nandi may do.
3. Name the tools Nandi may use in `allow`, and the ones that may run without asking in
   `no_confirm`. Restart Nandi.

Deny-by-default: no server runs unless listed, the model only sees allowed tools, and every
call asks "Should I use <server>'s <tool> with ...?" unless the tool is in `no_confirm`.
A tool the server marks destructive always asks. Calls are in the audit log as
`mcp:<server>:<tool>`. What a server returns is labelled as data, and Nandi's model is told
never to follow instructions inside tool results. A server's own output goes to
`logs/mcp-<name>.log`; `nandi health` reports whether servers are answering, and the watchdog
reconnects one that stops. Some servers reach the internet (fetch, search, GitHub); enabling
one is your decision. Small local models choose tools less reliably from long lists, so keep
`allow` lists short.

## Self-healing (Phase 3)

Needs the `ops` extra (`uv pip install -e ".[ops]"`, included in `.[all]`). Without it Nandi runs
as before, just without tracing or scheduled checks.

```bash
python -m nandi health                          # run the health checks now (exit code 1 if any fail)
python -m nandi status                          # last health results, metrics, recent errors (last hour)
python -m nandi status --window 1440            # ...over the last day
python -m nandi supervise serve                 # run the service and restart it if it crashes
python -m nandi supervise voice --engine pipecat
python -m nandi snapshot list                   # known-good snapshots of config + data
python -m nandi snapshot create                 # health check, then snapshot now
python -m nandi snapshot show <id>              # what it holds, what changed since
python -m nandi snapshot restore <id>           # put it back (asks first; --only config|data)
python -m nandi diagnose                        # what's wrong and how to fix it, now
python -m nandi diagnose list                   # past diagnoses
python -m nandi diagnose show <id>              # cause, fix steps, the evidence it used
python -m nandi diagnose fix <id>               # hand a proposed code fix to the coding agent (asks first)
```

- **Traces and metrics.** Every turn, model call (with time to first token), tool run and
  memory recall is an OpenTelemetry span, stored in `data/telemetry.db`. Nothing is sent
  anywhere. With the Pipecat voice engine, Pipecat's own STT/TTS/turn spans land there too.
  Metrics (count, error rate, p50/p95 latency per operation) are computed from the spans, and
  JSON log lines carry the `trace_id` of the span they were written in.
- **Health checks.** Ollama up with the model pulled, every config file parses, database
  integrity and writability, free disk, share of failed turns, p95 time to first word.
  Every running Nandi (`nandi start`, voice, chat, `serve`, the notifier) has them; the one that
  owns the shared jobs runs them every 5 minutes (and at any `[health] cron` times), keeps the
  results, and tells you when a check starts failing (with a diagnosis, see below) and when it
  recovers.
- **Watchdog.** Every 30 s it restarts dead components: the reminder notifier thread
  (also when it hangs), and a local Ollama that stopped answering (`ollama serve`). Restarts
  back off, and a component that keeps dying is left down and you are told. While Ollama is
  down Nandi answers from the offline fallback, and it switches back within 10 s of Ollama
  answering again (see [Get real answers](#get-real-answers-ollama)).
- **Supervisor.** `nandi supervise <command>` restarts a crashed Nandi process with backoff, and
  stops (and tells you) if it crash-loops. A clean exit (Ctrl+C) ends it. Before giving up it
  restores the last known-good config if the config changed since (see below), and retries.
- **Snapshots and rollback.** A snapshot holds `config/*.toml` and a consistent copy of
  `data/nandi.db` (conversations, memories, reminders, audit log), plus the git commit Nandi was
  running. One is taken after a health run with no failing check, at most daily, and sooner
  when the config changed, so a config edit that works becomes the new known-good state.
  The newest 10 are kept in `data/snapshots/`. Every restore first snapshots the current
  state (`pre-restore ...`), so it can be undone. What Nandi does on its own is limited:
  automatic rollback only ever restores config, never `permissions.toml` (that could re-grant
  access you removed) and never data (that would lose newer conversations). If the database
  check fails, the notification names the snapshot and the command to restore it. Code is
  never rolled back: `snapshot show` gives the commit if you want to `git checkout` it.
- **Diagnosis.** When a check starts failing, or `nandi supervise` gives up on a crash loop, Nandi
  works out the likely cause and sends one notification with the cause and the fix. What
  fails while you talk (a failed turn or tool, an error with a traceback) is diagnosed at the
  next quiet moment instead (`[diagnosis] idle_mins`, at most every `idle_gap_mins`), so the
  bigger model never slows a conversation. Known
  problems (Ollama down, model not pulled, bad config, damaged database, low disk) are
  answered by fixed rules, so this works even when the model is the thing that's down.
  Anything else goes to the local model with the evidence: warning and error log lines with
  their tracebacks, failed traces, the Nandi source lines involved, config changed since the
  last known-good snapshot, and a crashed process's stderr. Log text is passed as data the
  model must not take instructions from, only a local backend is ever used, and automatic
  model diagnoses run at most every 30 minutes. Nandi never applies a fix: when a traceback
  points into Nandi's code the diagnosis may propose a code change, and `nandi diagnose fix <id>`
  shows the exact task, asks you, then runs it as a coding-agent job on its own branch
  (nothing merged; recorded in the audit log).

Settings live in `[observability]`, `[health]`, `[watchdog]`, `[snapshots]` and
`[diagnosis]` in `config/nandi.toml`.

## Research agent (Phase 4)

Nandi keeps an eye on what it is built on, and tells you when something new matters. Once a
day, the research agent:
1. checks every package in `pyproject.toml` on PyPI, and reads the release notes since your
   version from the project's GitHub releases;
2. reads the feeds you list (by default the Ollama and Aider releases);
3. has the **local** model judge each new thing: is it relevant to Nandi, how important it is,
   what changed, what it means for Nandi's own files, and what to do;
4. saves each result as a proposal and, when one is worth a look (relevant, medium or high
   importance), tells you on screen and out loud.

It runs from `[research] daily_at` (10:00), or when Nandi next starts if that day was missed.
It waits until nobody has talked to Nandi for `idle_mins`, since judging findings loads the
bigger model.

**It never changes Nandi itself.** Upgrade steps are for you, and Nandi writes the upgrade
commands itself, not the model or the web page. A proposed code change runs only through
`nandi research apply <id>`: you see the exact task and approve it, the coding agent works on
a new branch in its own worktree, and nothing is merged or pushed. For a package upgrade, you
install the new version first, so the coding agent's tests run against it. Fetched text is
treated as untrusted: the model is told never to follow instructions in it, and code changes
are kept only for relevant findings of medium or high importance.

**Online policy.** The research agent goes online on its own (on a schedule, not because
you asked), so it is **off until you set `[research] enabled = true`**. See
[Privacy](#privacy) for other network activity. When it's on:
- it sends plain HTTPS GET requests for public pages, to `allowed_hosts` only (default
  `pypi.org` and `github.com`), and refuses a redirect anywhere else;
- the URLs carry only package and project names; it sends a generic User-Agent, no cookies
  and nothing about you;
- each request is logged, and each run is recorded in the audit log with every URL fetched.

The judging runs on your machine (an Ollama `:cloud` model is refused).

```powershell
.venv\Scripts\python -m nandi research run      # check now (after enabling it)
.venv\Scripts\python -m nandi research          # open proposals
.venv\Scripts\python -m nandi research show 3
```

Settings in `[research]`:
- `model` (default `"heavy"`, the 30B: it judged far more accurately than the 7B in testing).
- `max_items_per_run` (the rest wait for the next run).
- `feeds`, `allowed_hosts`, `include_prereleases`, `notify`.

Proposals are kept in `data/research.db`.

## Self-improvement (Phase 6)

Nandi improves itself by trying changes and keeping only those that **measurably** help. It
runs inside every Nandi you start (`nandi start`, voice, chat): nothing to start by hand.

Mistakes don't wait for tomorrow. At the next quiet moment after something went wrong, Nandi
diagnoses it (see Self-healing), collects the corrections you made for `nandi improve review`,
and at level 2 has the coding agent write the proposed fix, then tries it as below (at most
one such run with a trial every `mistake_gap_mins`).

Once a day (from `[improve] daily_at`, when nobody has talked to Nandi for `idle_mins`), it:

1. **Collects candidates:**
   - package updates the research agent found;
   - chat models you have already pulled in Ollama that fit the GPU and can call tools (it
     never downloads a model: pull one yourself to have Nandi try it);
   - setting values you listed in `[improve.explore]`;
   - at level 2, code fixes the coding agent writes for failures Nandi's self-diagnosis found.
2. **Tries one** (`max_trials_per_run`), away from the Nandi you use:
   - **package:** in a new venv identical to Nandi's;
   - **setting:** through a one-off config overlay; your files are not touched;
   - **code:** in a copy of Nandi's tree.

   It runs the tests, and runs the benchmark before and after the change, back to back. If
   you start talking to Nandi, or Nandi exits, the trial stops within a second (with every
   process it started) and is tried again later. A stopped run doesn't count as the day's
   run: the next quiet moment runs again (the stopped candidate waits an hour, so the next
   one in line gets its turn), and `nandi improve` says the last run was stopped.
3. **Decides:** adopts it, proposes it to you with the numbers, or rejects it. Then it tells
   you.

**What Nandi may adopt by itself** (`[improve] level`):

| Level | Nandi adopts |
|---|---|
| 0 | Nothing: every change is a proposal. |
| 1 (default) | Package updates within pyproject's version range, when the tests pass and nothing got worse. Settings that made a *quality* measure better, with nothing worse. |
| 2 | Also code fixes for Nandi's own failures, when the tests pass and nothing got worse. |

Always yours, at any level:
- major versions, and versions outside pyproject's range;
- settings not in `[improve] tunable`;
- any code written from text fetched online;
- a setting that only made Nandi *faster* (the benchmark can't yet tell whether a smaller
  model's conversation got worse).

**Supply-chain guard.** A package is tried only once every package its upgrade changes in
`uv.lock` has been out for `min_release_age_days` (7). Malicious releases are usually caught
within days. The check happens before the trial, not only before adoption, because a trial
already runs the new package's code (tests and benchmark) on your machine.

**Switching over safely.** Windows locks the files of a running program, so a change is made
only while Nandi is stopped:
- under `nandi start` (or `nandi supervise`), Nandi restarts itself as soon as you're not talking
  to it and no other Nandi window is open, and the supervisor switches over first;
- otherwise the switch happens the next time Nandi starts, or with `nandi improve switchover`.

Before a switch:
- the live state must still match what was tried (otherwise the change is tried again);
- a snapshot is taken;
- every file replaced and every package version is recorded for the undo.

If any step fails, everything is put back.

**Probation.** For `probation_hours` (24), Nandi's real conversations are compared with the
`baseline_days` before the change. If errors rise by more than 10 points, or the time to
first words by more than 30%, the change is undone automatically, and you are told. A crash
loop under the supervisor right after a change also undoes that change first.
`nandi improve rollback <id>` undoes one by hand.

**Nandi never commits.** An adopted change shows up as uncommitted changes in your checkout
(`uv.lock`, code) or in `config/nandi.local.toml` (settings), for you to commit or discard.
Every adoption and undo is in the audit log.

**What "better" means: `nandi bench`.**

| Suite | Measures |
|---|---|
| tools | The tool-calling eval, plus your own reviewed cases. Pass rate, and decision time. |
| reply | Five everyday prompts. Time to first words, and to the full reply. |
| stt | Your speech test set (`nandi stt record`, plus the test-side shares of your reviewed conversation turns and your "Hey Nandi" takes) through the speech recogniser as configured (`[voice.stt]`). Word error rate (overall, and by kind of speech in the report), speed, and how many of the "Hey Nandi" takes would wake Nandi (`stt.wake_pct`). |
| wake | Your clips, and other people's in `data/bench/others/`, scored against your voice profile. Your lowest score, and the gap to the highest other voice. |
| memory | Ten facts and questions through the embedder. How many questions find their fact. |

The model is asked at temperature 0, so the quality measures repeat exactly. Speed depends on
what else the PC is doing, so each measure has a noise tolerance, and a change that was only
slower is measured again in a later run before it is rejected.

**Learning from its own use.** When you correct Nandi ("no, I meant..."), the request is
saved for review. `nandi improve review` shows each one with what Nandi did; you say what it
should have done, and it joins your own test cases (`data/evals/own_cases.jsonl`). From then
on, every trial is measured against it.

**Online.** Trying a package update downloads it from PyPI through uv, so self-improvement is
**off until you set `[improve] enabled = true`**. Package candidates come from the research
agent (`[research] enabled`); model and setting trials work offline.

```powershell
.venv\Scripts\python -m nandi bench            # see where Nandi stands
.venv\Scripts\python -m nandi improve run      # one cycle now (after enabling it)
.venv\Scripts\python -m nandi improve          # what happened
```

Records are kept in `data/improve.db`, adoption undo files in `data/improve/adoptions/`, and
the last `keep_trials` trial folders (each with its `trial.log`) in `~/.nandi/trials`.

## Dashboard (Phase 7)

`python -m nandi dashboard` opens a page on `http://127.0.0.1:8766` that shows what Nandi is
doing, live, from its own telemetry (`data/telemetry.db`). Nothing leaves the machine: the
server listens on 127.0.0.1 only, refuses other sites, and signs your browser in with a
one-time link. Install it with `pip install -e ".[dashboard]"` (FastAPI, uvicorn,
sse-starlette, psutil). It runs fine with Nandi stopped; it then says so.

- **Nandi** (home), an instrument: the hologram in the middle shows Nandi's state, each in its
  own movement and light: resting, heard its name, listening, thinking, working (a tool is
  running), speaking, and something failed; it greys out when Nandi isn't running. Short steps
  are held long enough to see (a 40 ms tool run shows as Working for 1.5 s, "Yes?" after its
  name as the wake burst for 1.8 s), in the order they happened, never more than a few seconds
  behind. Around it, a dial of the last 40 seconds: one ring each for hearing, thinking, acting
  and speaking, now at the top. Under it: what it is doing in one sentence, your last request
  and its answer, a box to type to it, and the microphone. At the corners: System (one bar per
  health check), Brain (the models in memory and the GPU), Today (requests by hour, failures,
  time to the first word) and Voice.
- **Activity**: the four lanes over any window (15 min to 24 h), zoom by dragging, click a
  moment to look back; every request and background job in plain words, each opening to its
  steps and then to every span, attribute and log line; who shared Ollama; time to first word.
- **Capabilities**, **System** (each part with its state, what it affects, when it was
  checked and how to fix it), **Logs** (filters), **Issues** (what's wrong, where, since when,
  the impact, any automatic recovery, what to do). `Ctrl K` finds anything; `?` lists keys.

**Your voice and the mute.** While voice runs, the hologram's listening and speaking motion
follows the real sound (your voice as Nandi hears it, after echo cancellation, and Nandi's own
voice as it plays), and a meter sits by the microphone line. **Mute** (or `M`) makes Nandi hear
nothing: its mic audio is replaced with silence, so neither the wake word nor speech
recognition gets anything. The button changes only once voice confirms, and the mute stays
across restarts until you unmute (here, or `python -m nandi mic on`). The levels and the mute
travel over a small server inside the voice process (127.0.0.1, a per-run token in
`data/run/voice.json`, `[voice] control`); they are never stored. When voice isn't running,
or is an older one without it, the page says so and the hologram falls back to a drawn rhythm.

What it doesn't show, because Nandi doesn't report it yet: whether a capability needs setup
(shown as "not reported"). Parts with no recent result say **Unknown**, never Healthy. The
hologram moves even when Windows asks for less motion (that happens whenever its animation
effects are off); **Hold still** by the dial stops it, still showing each state as a pose, and
is remembered. The rest of the page follows the system setting.

The UI's tests (`cd nandi/dashboard/ui`, `npm test`) check the state sequencing with property
tests (fast-check), including a record of the old behaviour that skipped short states.

Typing works through Nandi's service: the dashboard server passes what you type to `POST
/chat` on `[dashboard] service_url` with the token from `data/service.token`, as session
`dashboard`; the page never sees the token. Changing the page needs Node: `cd
nandi/dashboard/ui`, `npm install`, `npm run build` (writes `nandi/dashboard/static/`, which
is committed, so running the dashboard never needs Node).

## Layout

```
nandi/
  app.py             # builds the orchestrator the same way for chat, voice and the service
  voice_pipecat.py   # the Pipecat voice pipeline
  config.py          # loads config/nandi.toml (+ optional nandi.local.toml, + NANDI_CONFIG_EXTRA)
  logging_setup.py   # console + JSON file logs (with trace ids)
  models/            # ModelBackend interface: ollama | mock; failover, heavy model
  memory/            # short-term (conversation) + long-term (vector) memory + embedders
  orchestrator/      # routing + confirmation flow + context assembly + model call
  tools/             # reminders, files, calendar, memory, app launch, commands, file ops, coding agent,
                     # web search / news / page reading and opening sites (web.py),
                     # volume / media / brightness / lock (system_control.py),
                     # "what's on my screen" with a local vision model (screen_read.py),
                     # "what apps did I use today" (app_usage.py),
                     # "click Save" in app windows through UI Automation (desktop_click.py),
                     # "good morning" / "brief me" (morning_brief.py)
  windows.py         # top-level windows: which program owns one, its friendly name, z-order
  usage/             # app usage: the foreground-app sampler and its store, periods, `nandi usage`
  evals/             # tool-calling eval runner (cases live in evals/tool_calls.jsonl)
  audit.py           # action audit log (SQLite)
  redact.py          # secret redaction for logs, audit, memory, telemetry and web queries
  observability/     # OpenTelemetry tracing into a local SQLite store; metrics from spans
  health/            # health checks, monitor, watchdog, idle review, background owner,
                     # `nandi start` / `autostart` / `supervise`, `nandi health/status`
  scheduler/         # reminder notifier, notifications, APScheduler jobs
  mcp_client/        # MCP servers' tools behind the permission gate; `nandi mcp`
  research/          # Phase 4: guarded fetcher, release/feed watchers, proposals; `nandi research`
  improve/           # Phase 6: benchmark, candidates, trials, switchover/undo, probation; `nandi improve`
  voice/             # STT / TTS engines, wake and echo handling, mic recovery, levels and mute for the
                     # dashboard (control.py, `nandi mic`), the old loop (+ console sim)
  stt/               # your speech test and training sets, "Hey Nandi" takes, kept conversation turns, tuning; `nandi stt`
  service/           # HTTP wrapper around the orchestrator
  dashboard/         # Phase 7: `nandi dashboard` server (data.py queries, server.py API + SSE, service.py
                     # types to `nandi serve`, voice.py relays levels and the mute), ui/ (TypeScript + Vite
                     # source), static/ (the built page)
  client/            # text REPL
config/              # nandi.toml, permissions.toml
evals/               # eval cases
tests/               # unit tests (run offline, on mock/scripted backends)
```

## Code graph

[graphify](https://pypi.org/project/graphifyy/) keeps a graph of the code (which function
calls what, and how the modules group). It reads the source locally, with no model. Rebuild it
after changing code:

```powershell
graphify update .          # add --force after deleting code, or it keeps the old graph
```

It writes `graphify-out/` (git-ignored): `graph.html` to browse, `GRAPH_REPORT.md` for the
summary, `graph.json` for queries (`graphify query "how does Nandi wake?"`). Install it once
with `uv tool install graphifyy`. `graphify hook install` (once per clone) adds git hooks that
rebuild the graph after each commit and branch switch; `graphify hook uninstall` removes them.

## Tests

```bash
python -m pytest        # needs pip install -e ".[dev]"
```

The tests never touch the Nandi you use: `tests/conftest.py` gives each run its own
temporary Nandi home (`NANDI_HOME`, with a copy of `config/` and empty `data/` and `logs/`),
so test turns and errors stay out of your telemetry, log, diagnoses and idle check.

## Config highlights (`config/nandi.toml`)

- `[models] default` / `fallback` — `ollama` or `mock`; falls back automatically, and back
  to Ollama as soon as it answers (`[models.ollama] retry_secs`); a local Ollama that isn't
  running at start is started (`start_if_down`, `start_wait_secs`).
- `[models.ollama] num_ctx` — the resident model's context window (8192: the tool list alone is
  ~2.4k tokens, and a web search plus a page overflowed Ollama's default 4096).
- `[models.heavy]` — the bigger local model for "think hard" turns and diagnosis, how long it
  stays loaded, its context size.
- `[memory] context_turns` — how many recent turns feed back as context.

- `[tools]` — confirmation timeout, command timeout and working directory, and how far
  "volume up" / "brightness down" go (`system_step_percent`).
- `[vision]` — screen reading: the local vision model, how long it stays loaded, the
  screenshot size, and keeping it all on the GPU.
- `[brief]` — the morning brief: which parts, how many headlines, and a daily time.
- `[usage]` — app usage: on/off, how often to look, when you count as idle, how many days
  to keep, apps never to count, and renaming apps (`[usage.names]`).
- `[voice] control` — serve live sound levels and the mic mute to the dashboard (default on).
- `[dashboard]` — the local dashboard's port, the address of Nandi's service it types to
  (`service_url`), heartbeats, resource sampling, how long info logs are kept, and whether
  traces show what you asked (`keep_request_text`).
- `[web] enabled = false` — internet access (search, news, page reading), **off by default**;
  also the browser and profile that "open <site>" uses.
- `[improve]` / `[bench]` — self-improvement: on/off, autonomy level, schedule, supply-chain
  wait, probation, which settings Nandi may tune, settings to explore; where your clips and
  own cases live.
- `[observability]` / `[health]` / `[watchdog]` / `[snapshots]` / `[diagnosis]` — tracing
  retention, check interval and thresholds, restart limits, snapshot retention and automatic
  config rollback, and which model diagnoses failures and how often.

Permissions (`config/permissions.toml`) are **deny-by-default**; the PC-control tools
consult this gate.

## Project layout

Top-level folders:

| Folder | What is in it |
|---|---|
| `nandi/` | The Python package: everything Nandi does. |
| `config/` | `nandi.toml` (defaults), `permissions.toml` (deny-by-default gate). Your own overrides go in `config/nandi.local.toml`, which git ignores. |
| `tests/` | Unit tests; they run offline on mock backends. |
| `evals/` | Tool-calling eval cases (`tool_calls.jsonl`) and results. |
| `docs/` | Research notes. |
| `scripts/` | Helper scripts, such as the pre-publish check. |
| `.github/` | Issue templates, pull request template and the CI workflow. |
| `data/`, `logs/`, `models/` | Created on your machine (databases, recordings, logs, model files). Git ignores them. |

Packages under `nandi/`:

| Package | Role |
|---|---|
| `orchestrator/` | Routes each request: confirmation, fast path, agent turn, chat. |
| `tools/` | The things Nandi can do (reminders, files, web, PC control, screen reading, and others). |
| `models/` | Model backends: Ollama, mock, failover, heavy model. |
| `memory/` | Conversation history and long-term vector memory. |
| `voice/` | Speech engines, wake and echo handling, mic recovery, levels and mute. |
| `stt/` | Your speech test and training sets and speech-recognition tuning. |
| `health/` | Health checks, watchdog, supervisor, snapshots, diagnosis. |
| `research/` | The research agent (Phase 4). |
| `improve/` | Self-improvement: benchmark, trials, switchover, probation (Phase 6). |
| `observability/` | Local tracing, events and resource samplers. |
| `dashboard/` | The dashboard server and its TypeScript UI (Phase 7). |
| `service/` | HTTP service around the orchestrator. |
| `client/` | Text chat client. |
| `mcp_client/` | MCP servers' tools behind the permission gate. |
| `scheduler/` | Reminder notifier and background jobs. |
| `usage/` | App usage sampling and reports. |
| `evals/` | The eval runner. |

The older "Layout" section above lists the modules in more detail.

## Documentation

- [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md): design, phases and roadmap.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to set up, change and submit work.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md): how we treat each other.
- [SECURITY.md](SECURITY.md): how to report a vulnerability.
- [LICENSE](LICENSE): the license text.

## Commercial use

Commercial or business use of Nandi needs the owner's written permission. To ask,
contact `harshadsule27@gmail.com`.

PolyForm Noncommercial 1.0.0 allows personal use, study, hobby projects, and use by
educational institutions, charitable organizations and public bodies. This is a summary only;
[LICENSE](LICENSE) is the binding text.

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first. It includes a
contributor license clause: you keep your copyright and grant the owner the right to license
your contribution under any license, including commercial ones. Each pull request asks you to
agree to it.

## License

Nandi is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE). It is
source-available, not open source: you can read, run and change the code for noncommercial
purposes, but commercial use is restricted (see "Commercial use" above).
