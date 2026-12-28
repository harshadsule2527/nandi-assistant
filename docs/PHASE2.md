# Nandi Phase 2

## Try it locally

Restart Nandi after updating the code. Try these with text or voice. The preferences
are stored locally under the current session and survive a restart. The built-in
defaults are warm, short replies, automatic language matching and contextual suggestions.

| Say | What happens |
|---|---|
| Set reply tone to playful | Nandi asks before saving. Other choices are warm and direct. |
| Set reply length to balanced | Other choices are short and detailed. |
| Hinglish mein baat karo | Saves Hinglish after confirmation. Use “Set reply language to English” or “Set reply language to auto” to switch. |
| Only give advice when I ask | Sets suggestions to requested. “Set reply suggestions to contextual” restores occasional suggestions. |
| Show my reply preferences | Reads the effective choices, including configured defaults. |
| Reset my reply preferences | After confirmation, clears this session's overrides. Chat history, bookmarks and saved facts are separate. |
| Just listen. I had a rough day. | Asks the chat model to acknowledge the feeling without offering advice. Tool calling is skipped. |
| Check for calendar conflicts tomorrow | Looks for the first overlap in tomorrow's timed calendar entries. |
| Meeting at 2 pm for 45 minutes, call at 2:30 pm. Any conflict? | Reports the 15-minute conflict without needing a calendar. |
| Mere paas 50 minute hain. 15 minute coding aur 10 minute break ke baad kitne minute bachenge? | Reports 25 minutes left without calling the model. |

The four settings in `[personality]` affect the conversational prompt. A specific
request can override a preference for one turn. Models sometimes ignore style or
language instructions. Built-in tool replies and confirmations use their own wording.
The profile accepts fixed choices only. It does not infer habits from personal chats.

Calendar checks require an exported local `.ics` file at `[calendar] ics_path`.
The tested installation has no calendar connected. Calendar summaries, the morning
brief and “What's next?” highlight the first applicable overlap. Back-to-back,
all-day, cancelled and zero-length entries do not count. A reminder has no duration
and is not a meeting. The parser handles a limited set of same-day time questions
and minute budgets. Other questions may reach the language model. Nothing is rescheduled.

## Local routine learning

Routine learning starts **off** for every session. Restart Nandi after the update.
Say **“Enable routine learning”** in the chat or voice session you use every day,
then confirm with **“yes”** or **“haan”**. A new session starts with its own setting
and empty history. Nandi learns from future commands only.

| Say | What happens |
|---|---|
| Enable routine learning | Asks before starting. “Routine learning shuru karo” also works. |
| Show my routines | Shows the learning status and how many days support each pattern. “Meri routine dikhao” also works. |
| What do I usually do now? | Lists patterns matching the current two-hour window. |
| When do I usually work? | Reports when you log project progress or finish tasks. Actual work hours are unknown. |
| Pause routine learning | After confirmation, stops collecting observations and adding hints. You can still review recent observations. |
| Resume routine learning | After confirmation, resumes with the observations still in the 28-day window. |
| Forget my routines | After confirmation, deletes routine observations for this session and turns learning off. “Meri routine bhool jao” also works. |

### What counts as a pattern

Nandi counts the first successful interaction of each kind per local day.

| Activity | Examples |
|---|---|
| Daily brief | “Good morning” before noon, “Brief me” |
| Priority check | “What needs my attention?”, “Aaj pehle kya karun?” |
| Schedule check | “What's next?” |
| Project progress | Confirmed project updates and task completions |

The time windows start at midnight, 2 am, 4 am and so on. A pattern needs at
least three separate days in one window and more than half the recorded days
for that activity within the last 28 days. For example, three updates between
8 and 10 am out of five days with updates qualify. Three out of six is a tie.

If you ask for a brief or priority during a typical project update window,
Nandi can mention the evidence alongside your next open task. Meetings, imminent
commitments, overdue reminders and conflicts take precedence. “Only give advice
when I ask” suppresses these hints. Learned times never schedule notifications,
change task order or trigger actions.

### Local storage and deletion

The routine tables in the local SQLite memory database store a session key,
the learning setting and revision, dates, activity codes and two-hour windows.
They omit exact times, words, task text and project names. The learner has no
access to screen contents, audio, app usage or old conversations. Scheduled
briefings, terminal brief commands and model calls add no observations. Routine
commands bypass chat history and their audit entries omit arguments and replies.
This feature uses simple counts and leaves the model weights unchanged.

Older observations stop contributing after 28 days and are pruned when the
memory store opens or new samples are recorded. “Forget my routines” removes
the observations from the live database immediately. It leaves projects,
reminders, reply preferences and existing backups untouched. Clearing chat
history is separate from erasing learned routines.

## Daily priorities

These answers run locally without a model. They use saved project tasks in the
current session, the local reminder store and the enabled calendar file. They
leave tasks, reminders and events unchanged.

| Ask Nandi | Result |
|---|---|
| What needs my attention? | One priority, with any immediate conflicts or overdue reminders. |
| What should I focus on today? | The same check, including the next open task in your active project. |
| Aaj pehle kya karun? | The priority in Roman Hinglish with automatic language matching. |
| What's unfinished? | Up to five open tasks across projects, active project first, plus a count of any others. |
| Kya baaki hai? | The same list in Roman Hinglish. |
| Brief me | The day's summary with a priority when there's something to flag. |
| What's next? | The next timed commitment in the seven-day window. |

Nandi checks for a meeting in progress, items due within 15 minutes, overdue
pending reminders, and calendar overlaps, in that order. Then it uses your first
open task in the order you saved it. When both sources are available, it can
suggest up to 25 minutes on that task, leaving five minutes before the next
timed item today. This is a suggestion based on the local export. Unrecorded
commitments and changes since the export are invisible to Nandi. Nandi does
not infer deadlines from project text. One-off reminders that already fired
stay out of the pending list.

Try the same commands from the repository root. Add `--session NAME` to choose
another session. Otherwise the CLI uses `[app] default_session`.

```powershell
.venv\Scripts\python -m nandi brief
.venv\Scripts\python -m nandi brief --focus
.venv\Scripts\python -m nandi brief --unfinished
```

Direct brief replies bypass conversation history and leave the audit arguments
and message blank. A model call to the brief tool cannot request project details.
Removing `"focus"` from `[brief] sections` omits priorities from the morning brief.
Removing `"calendar"` or `"reminders"` excludes that source from priorities.
“Only give advice when I ask” suppresses automatic suggestions in the brief and
the daily check-in. Direct questions about priorities still work.

### Optional daily check-in

Check-ins are off by default. To opt in, set `check_in_at` under `[brief]` in
`config/nandi.local.toml`, keep `"focus"` in the sections and restart Nandi.

```toml
[brief]
check_in_at = "09:30"
```

At the chosen local time, the running background scheduler checks the default
session. An open active task, imminent item, pending overdue reminder or conflict
can trigger a generic prompt asking you to request your priority. It can be spoken
if voice is running. It contains no event, reminder or project text. Nandi skips
the prompt during a known meeting, if the enabled calendar file is unreadable,
or if the chosen minute has passed. Without a connected calendar, it cannot
detect meetings. Only the last check-in date per session is saved for duplicate
prevention. Set `check_in_at = ""` and restart to disable it.

The existing `[brief] at` setting schedules a separate full summary. That
notification can include calendar and reminder text. It always omits project
details. Leave both time settings empty for on-demand use only.

## Project memory

In the same chat or voice session, say each command and wait for Nandi's reply.
Confirm every change with “yes” or “haan”. Cancel with “no”. Reading a project
doesn't need confirmation.

| Say | Result |
|---|---|
| Start project Nandi | Creates the project and makes it active. |
| Set project goal to improve wake word recognition | Saves or replaces the goal for the active project. |
| Project update, the quiet room test is complete | Replaces the last progress note. |
| Add project task record a noisy room sample | Appends a task. The first unfinished task is next. |
| Add project task compare both recordings | Adds a second task. |
| Edit project task two to compare missed wake words | Corrects the task without renumbering it. |
| Complete project task one | Marks the first task complete and reads what's next. “Reopen project task one” reverses this. |
| List project tasks | Includes completed tasks and their stable numbers. |
| Resume my project | Reads the goal, last update and first open task. “Project ka status batao” works too. |
| What should I work on next? | Reads the first open task. “Project mein ab kya karna hai?” does the same. |
| Help me plan my project | Asks the local model to suggest a next step. “Project ka plan banao” also works. |
| List my projects | Shows saved names and marks the active one. |
| Show project Nandi | Reads a named project without switching to it. |
| Switch to project Nandi | Activates the named project and reads the summary after confirmation. |
| Delete project Nandi | Removes its goal, progress and all tasks after confirmation. This does not touch any files on the PC. |

“Where did we leave off?” gives priority to an explicit “Save my place” bookmark.
If there isn't one, it reads the active project. “What's next?” still checks timed
commitments. Project tasks do not create reminders. Nothing runs automatically.

Project state is stored in the local SQLite database under the session name and
survives restarts and `/clear`. A session name is not authentication. An update
from another process invalidates an outstanding project confirmation. Names must
match apart from case, spacing and Unicode normalization. A project name can be
up to 64 characters, and a goal, progress note or task up to 400.

Project commands bypass the chat model except for an explicit planning request.
Planning shares only the active summary with local inference, alongside the reply
preferences and request. No tools, other project details, prior chat or personal
fact retrieval are available to that call. The suggestion can be wrong. It never
changes the task list. If the model is unavailable, Nandi reads the summary.
Project turns stay out of normal chat history. The action audit retains status
without the task or response text. Console output and existing local backups may
still contain information. Deleting a project does not delete earlier snapshots.

## Correcting a saved fact

Say “Correct memory about my favourite fruit to my favourite fruit is mango”.
Nandi searches the existing long-term fact store and reads back the best match
and proposed replacement. Say “no” if the match is wrong. A confirmed edit
replaces the fact and its search vector together. This store is shared across
sessions, unlike projects. The correction leaves old chat messages and snapshots
unchanged. It does not change reply preferences or project records.

### Local verification

Two separate text chat processes used a temporary home and a synthetic lamp project.
After restarting, Nandi reported the second task as next, kept the first marked done
and retained the project after clearing the chat. The project audit held no argument
or response text. A separate test with the cached FastEmbed model retrieved the
corrected fact after reopening a temporary database.

For a synthetic garden project, local Qwen3 4B used the saved progress and current
task to suggest choosing a sunny spot for basil. It had no tools available. These
checks used text and simulated voice turns. Live microphone performance and
machine-wide network isolation were outside this test.

## Permissions

Screen reading always requires a separate yes or haan in the same session before
the confirmation expires. A different turn supersedes it. Each confirmation covers
the whole active monitor once. Check what is visible before saying yes. A visual
reference must come from the user's turn for the model to request a screenshot.
The vision model receives the user's question, not an expanded model-generated request.
The screenshot stays in memory for local processing. The screen answer is excluded
from the SQLite conversation and action audit. Your original request and the
confirmation question may remain in history. No real screenshot was used in testing.

In local-only mode a model proposal to change reminders, stored facts, media or PC
controls requires confirmation. Direct commands still use the regular permission
policy. Recognized requests for listening or advice alone skip model tool calls.
This does not change Windows networking, other processes or the user identity
associated with a shared session. See [the privacy boundary](LOCAL_ASSISTANT.md).

## Model comparison on 27 December 2026

The comparison used fresh synthetic context and no tool execution. Run it again with

```powershell
python -m nandi phase1 --with-holdout --models qwen3:4b-instruct,qwen2.5:7b-instruct
python -m nandi model check
```

| Model | Original 24 questions | 12 additional questions | Median warm text time |
|---|---:|---:|---:|
| Qwen3 4B Instruct | 18/24 | 8/12 | 0.364 s |
| Qwen2.5 7B Instruct | 17/24 | 7/12 | 1.070 s |

The [Phase 1 baseline](PHASE1_BASELINE.md) was 21/24 and 18/24 respectively.
An intermediate 4B prompt scored 19/24. The current prompt and tool description
changed, sampling was unseeded and some tests ran concurrently. These results
do not establish a model improvement. Both models missed the new scheduling and
time-budget questions. Some replies passed keyword checks while missing the tone
or including extra words. The 4B model proposed reading brightness for a battery
advice question. The live application now handles this advice pattern without tools.
The comparison measures raw model proposals, bypassing live protections and arithmetic.
The additional questions are now regression examples. Use fresh unseen examples
before evaluating trained weights. The installed default remains unchanged.

### Application checks

The comparison above preceded the last listening and language prompt adjustments.
During separate local 4B checks, the assistant gave immediate charging advice without
reading brightness. The time calculations returned the expected 15, 40 and 15 minutes
on the mixed-language budget, English budget and interview overlap. The model itself
had missed all three. Calendar tests used a temporary file and screen tests used a
fake capture function. These checks did not use a live microphone.

In a separate language experiment, the system prompt alone produced English for
three English questions despite a saved Hinglish preference. Repeating a Roman
Hinglish cue with the input elicited mixed-language answers on all three. This cue
is for inference only. Parsing, memory search and conversation history still use the
original question. The phrasing was uneven and some explanations were misleading.
The model also repeated the speaker's words in a listening test. Review factual
accuracy and naturalness separately from language matching.

## Training readiness

The [synthetic examples](../training/nandi_core.jsonl) are drafts for review.
Keep personal data out of this version-controlled file. Only reviewed rows should
be marked `approved`. The check rejects duplicate prompts, normalized matches
to evaluation prompts, unknown fields, unsupported statuses and detected secrets.
It cannot detect every secret, paraphrase or unsuitable answer.

The check exits nonzero when prerequisites are missing. On this laptop the project
has CPU-only PyTorch, no Transformers, PEFT, Accelerate or bitsandbytes packages,
and no training checkpoint in `models/nandi-core-base`. The Ollama inference
installation is separate.

The isolated Python 3.12 environment lives in `.venv-training`. From the repository
root, run the following to create it if missing, verify isolation and check readiness.

```powershell
.venv\Scripts\python scripts/prepare_training.py
```

The script uses the bundled Python installer to initialize a fresh virtual environment.
It never changes the assistant's `.venv`. With no wheels installed, the check reports
missing dependencies and returns a nonzero status. With CUDA-enabled PyTorch available,
it also tests a small forward and backward calculation on synthetic data and reports
GPU memory. This check alone cannot establish whether a 4B adapter will fit.

To populate the environment offline, supply trusted Windows x64 wheels compatible
with Python 3.12 in `training/wheels`. Include CUDA-enabled PyTorch, Transformers,
PEFT, Accelerate, bitsandbytes and all transitive dependencies. Use a compatible
local base model with configuration, tokenizer and safetensors weights under
`models/nandi-core-base`. The optional install command requires local uv and uses
only the wheel directory with network access and package indexes disabled.

```powershell
.venv\Scripts\python scripts/prepare_training.py --install-wheels
.venv-training\Scripts\python -m nandi model check --probe-gpu
```

On this installation, the isolated environment passed its separation check. The
wheel bundle and checkpoint were absent and all 16 synthetic examples remained
drafts. No GPU training test, downloads, training, model replacement or deployment
occurred. The next validation after supplying the missing inputs is a measured
adapter memory trial on the 6 GB GPU.
