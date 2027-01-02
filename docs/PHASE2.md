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

## Conversational follow-ups

Restart Nandi and use the same chat or voice session. Recognized follow-ups
have no access to actions. You can quote an old command without running it.

| Say | What Nandi uses |
|---|---|
| Why? / Aur batao / Make that shorter | The latest exchange and up to four recent chat messages. |
| Say that again / Phir se bolo | The last saved assistant answer, repeated directly. |
| Explain the second one | The second item in a numbered or bulleted list. Nandi asks for clarification when the list is ambiguous. |
| Doosra wala batao | Reads the second item. After “List my project tasks”, it reads the current task number and status privately. |
| Hinglish mein samjhao / Say that in English | A one-turn rewrite of the last answer. Your saved language preference stays the same. |
| What did I say earlier about the interview? | The most recent matching user message in the last 60 saved messages of this session. |
| Maine interview ke baare mein kya kaha tha? | The same phrase search in Roman Hinglish. |
| What were we talking about? | Your last saved chat input, skipping simple confirmation words. |
| I need to vent / Bas suno | A short acknowledgement. A connected follow-up such as “And they laughed” can continue listening mode. |
| What should I do now? / Ab kya karun? | Switches to practical advice. Nandi does not perform the suggested action. |

Chat search matches whole words or a phrase, ignoring capitalization and extra spaces.
It works after restarting if the messages are still in local history. It quotes
up to 400 characters. “What did I tell you about…” continues to use saved facts.
“What was I working on?” reads your private focus session. These are separate sources.

Project list references are valid in the current process while the last list is
current. Changing a project invalidates the list. Ask for it again after a restart.
Private project details stay out of the text model on this path. Explicit project
planning still has its own separate controls. “Do that again” without a named
action asks for a full request. A pending confirmation still has first priority.

Direct quotes and task lookups add no copies to chat history. Generated follow-ups
and supportive conversations use normal local chat history, including its existing
secret redaction. Nandi creates no mood profile. It takes cues from what you say.
Short phrases and numbered lists are easier to resolve than ambiguous pronouns or
multiple lists in the same response. Local model wording can still vary.

## Pauses and interruptions

Try this conversation after restarting Nandi. It works in the same local
chat or voice session. You can finish a question even if Nandi has already
said “Go on, I'm listening.”

| Say | What happens |
|---|---|
| Can you explain… | Nandi acknowledges the pause without calling the model. |
| how rainbows form? | Within 15 seconds, Nandi answers the two parts together. Only the complete question and answer enter chat history. |
| Wait / Ruko | In voice, Nandi stops without starting another explanation. |
| What time is it? | The clock answers without replacing the conversation topic. |
| What were you saying? / Aap kya keh rahe the? | Nandi returns to the most recent discussion it can still identify. |
| No, I meant moonbows | Nandi uses the correction to answer again. It leaves stored facts and tasks alone. |
| Ab Hindi mein / इसे हिंदी में समझाओ | Nandi rewrites the previous answer in spoken Hindi using English letters for the local voice. |
| Continue in English / Aur batao | Nandi continues in the requested language for this turn. Your saved language preference stays the same. |

**Finishing a question.** Nandi recognizes specific unfinished phrases such as
“I was wondering if”, “What's the difference between” and “Mujhe ye batao ki”.
It holds one opening per session and input channel. A new wake phrase, sleep,
a direct command, or “Never mind” ends that attempt. A joined question goes
to conversation only. It cannot invoke tools. A separate complete command
uses normal permissions and confirmations. If Nandi misses a pause, say the
whole question again.

**Returning to a discussion.** The running assistant keeps the message ID of
the latest conversational answer for up to ten minutes. It retrieves just the
matching question and answer from recent local history. The reference expires
when that exchange leaves the configured context window, the chat is cleared,
you say “Never mind”, you use a private project or focus command, or Nandi
restarts. Resuming never reruns a tool. It continues from generated text,
which can be ahead of what actually played through the speakers. Interrupting
playback while Nandi talks still requires a voice setup that supports it.

**Switching languages.** A Hindi rewrite uses the local voice's approximate
Roman pronunciation for Devanagari. English and Hinglish still use the
existing language preferences outside that turn. Nandi checks numbers and
times in rewrites and filters obvious cases of English sentences returned
for Hindi. These checks cannot verify every translation. Names, meaning
and pronunciation can vary with the installed model. When switching back to
English directly after a Hindi or Hinglish rewrite, Nandi can repeat the
original English answer from recent history to avoid translating it twice.

**Listening.** After “Just listen” or “Bas suno”, short connected statements
such as “And they laughed” and “I couldn't speak” can keep Nandi in listening
mode for up to four follow-ups. It checks recent messages for that request.
“What should I do now?” explicitly invites advice. A new subject or a private
command can end the listening context.

## Everyday requests

Nandi chooses a route for each request. This works in voice, typed chat and
the local service. No extra model is needed to choose a route.

| Try saying | What Nandi does |
| --- | --- |
| Are you there? | Replies directly using your language preference |
| What is 17 times 23? | Calculates 391 without loading a model |
| How much is 25% off 800? | Returns the discounted total of 600 |
| 1,00,000 ka 15 percent kitna hai? | Calculates 15000 |
| Convert 90 minutes to hours | Returns 1.5 hours |
| Explain photosynthesis in one sentence | Asks a local chat model without sending tool descriptions or prior conversation |
| Explain the second one | Uses the existing conversation follow-up rules |

Short greetings, thanks, arithmetic and unit conversions can run during
model startup or a screen read. The calculator accepts two numbers written
as digits, including decimals and common English operator names. It supports
percentages, discounts and conversions within length, mass or duration.
Rounded results use up to eight decimal places. Longer expressions and
unsupported units go through normal routing. No expression runs as code.

For a standalone question such as a definition, Nandi checks which model
is loaded. With the default Qwen 7B configuration, it can reuse
`qwen3:4b-instruct` when the 7B is absent and the 4B has the expected
context size. If that check fails, Nandi stays with the configured model.
If the 4B fails before producing output, the configured model gets one
attempt. Nandi never retries a partial answer with a second model.
Cold model starts can still take a minute or more.

These ordinary exchanges use the existing local chat history, so "Repeat
that" works. Pending confirmations, private requests and direct commands
take precedence. Explicit heavy-model requests keep their existing route.

In `config/nandi.local.toml`, set `reuse_warm_small = false` under
`[routing]` to keep the default model for short answers. Set
`enabled = false` there to disable the new shortcuts as well. The existing
Hinglish and explicit Hindi controls are separate.

## Voice response time

Voice, local chat and the service load the model in the background. With the
default Ollama setup, the initial availability probe can take up to three
seconds. If the server needs starting, its launch and the wait for it to answer
run alongside the rest of startup. Voice still needs its audio engines, wake
gate and configured speaker verification before it can take requests.

Once voice is ready, try "What time is it?" or "Repeat that" while the model
loads. These requests can run immediately. A question requiring the model waits
for warmup. After 1.5 seconds of waiting, Nandi gives one spoken loading update.
You can interrupt a waiting question on a pipeline with barge-in enabled.
The loading update stays out of saved chat history.

English follow-ups such as "Tell me more" can reach speech one checked sentence
at a time. Nandi drops a later sentence if it detects a false action claim or
tool markup. Translations, listening mode and mixed-language rewrites wait for
the complete answer so the checks can consider the whole response.

With the default 7B model already loaded and Qwen3 4B cold, spoken Hinglish
uses the warm 7B model to avoid a swap. Wording and language quality may vary.
An explicit request for Hindi uses the installed local Qwen3 4B with the
default 7B and `hinglish_chat = true`. Voice announces a cold switch, which
can take a minute or more. Ordinary Hinglish retains the warm-model rule.
To retain the same mixed-language model selection as typed chat, set
`prefer_resident_voice = false` in the existing `[models.ollama]` section of
`config/nandi.local.toml`. Explicit model overrides still take priority.

For startup, look for `model warmup ended` in local logs. This measures the
entire attempt, including any wait for the server and the memory embedder.
For Pipecat model and tool replies, look for `voice latency`.
The two durations start when the final transcript reaches the assistant and end
at the first text chunk and the first playback signal. They exclude speech
recognition. Timing entries contain no transcript or audio. A loading cue, if
spoken, counts as the first output.

An isolated 7B test on this laptop used synthetic history, a temporary local
Ollama server, an 8192-token context and the spoken reply prompt. The clock
answered in 0.32 seconds during a 77-second warmup. A three-sentence follow-up
delivered the first sentence in 0.27–0.29 seconds and finished in 0.61–0.62
seconds across three warm runs. A different, uncached follow-up took 11.4
seconds after warmup. These measurements cover text generation and exclude
audio input and playback.

## Focus sessions

Nandi can hold your place through an interruption or restart. Each chat or voice
session can have one saved activity. It can follow a project task or a topic you
name yourself. Starting, pausing, resuming and clearing it require a separate
**yes** or **haan**. A second activity cannot silently replace the first.

| Say | What happens |
|---|---|
| Start a focus session | Links to the first open task in the active project. “Focus session shuru karo” also works. |
| Start a focus session on editing the interview | Saves a standalone topic without changing a project. |
| I got interrupted | Pauses the current activity. If you haven't started a session, Nandi offers to hold your place on the active project's first open task. |
| Pause my work and remember to check the last paragraph | Pauses and saves a short return note. You can also say “Pause my work, check the last paragraph”. |
| I'm back | Offers a generic prompt if you have saved work. It leaves the topic and note private. |
| What was I working on? | Reads the activity and return note. “Main kya kar raha tha?” also works. |
| Resume my work | Marks the session active again. “Kaam resume karo” also works. |
| End focus session | Erases the saved activity and note. Project tasks and bookmarks stay as they were. “Forget my work context” does the same. |

When you ask for a recap, Nandi checks enabled local calendar and reminder sources.
It flags a meeting in progress, a commitment within 15 minutes, a pending overdue
reminder or a conflict before suggesting a return to work. “Only give advice when
I ask” suppresses these extra prompts. “What needs my attention?” considers the
saved activity after urgent items. A greeting never resumes work on its own.

For a linked task Nandi stores the project key and task position. Edits appear on
the next recap. Switching projects pauses linked work. Switch back before resuming
it. Completing the linked task or deleting its project clears the saved activity
and return note at the same time. A standalone topic stays independent of projects.
Resuming records your decision to continue. It doesn't launch apps or open files.

The local SQLite database holds the focus state and any topic or return note you
provide, up to 400 characters each. A new return note replaces the previous one.
Routine learning can remain off. Focus commands and replies bypass model inference
and conversation history, and their action audit entries omit arguments and reply
text. The model and scheduled brief cannot request these details. Clearing work
leaves a revision number to reject stale confirmations. Existing backups are unchanged.

### Optional idle pause on Windows

Idle detection starts off. To opt in, set a whole number of minutes from 1 to
1440 in `config/nandi.local.toml` and restart Nandi. This example uses ten minutes.

```toml
[focus]
idle_pause_minutes = 10
```

For work started or resumed with this setting, the local scheduler checks the
default session once a minute. It saves the start time while active. Once both
the session and Windows input inactivity reach the threshold, it pauses silently.
No key contents, app names, window titles, audio or screenshots are needed for this
check. Reading or watching a presentation can look like inactivity. Say “Resume
my work” to continue. Set the value to `0` and restart to turn off future checks.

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

## Smart check-ins

Smart check-ins start **off**. After restarting Nandi, use the default session
in voice or local chat. Say **"Enable smart check-ins"** and confirm with
**"yes"** or **"haan"**. Each settings change asks for confirmation. You can
review recent reminders without enabling background prompts.

| Say | What happens |
|---|---|
| Enable smart check-ins / Smart check in shuru karo | Allows a daily prompt and local timing feedback. |
| Show my smart check-ins | Reviews the hours, today's status and any times muted by feedback. |
| Why did you check in? | Gives the reason for today's smart, personal or work prompt. The situation may have changed since then. |
| Show my reminder follow-ups / Reminder follow ups dikhao | Reads up to three recent one-time reminders with no recorded completion, newest first. |
| Skip smart check-ins today | Silences smart, personal and work prompts through midnight. Other scheduled notifications still run. |
| Bad time for a check-in | Records the time window of today's prompt, even if you respond later that day. |
| Disable smart check-ins / Smart check in band karo | Stops smart check-ins. Shared timing feedback stays while another mode is enabled. |

### What prompts a check-in

Every five minutes the running background scheduler checks whether smart prompts
are enabled. By default it considers local times from 9 am until 7 pm. It looks
for one reason in this order.

1. A commitment in 5 to 15 minutes, an overdue pending reminder or a calendar conflict.
2. A one-time reminder that went off 30 minutes to 24 hours ago with no recorded completion.
3. Paused work on the current project or a paused standalone focus session.
4. An open task on the active project.

For example, Nandi might say *“I saved your place. Ask me, ‘What was I working
on?’”* The prompt can be spoken or appear as a local notification. It omits
names, titles, reminder text and work notes. Ask the suggested question for
the current details. The check itself never resumes work, creates reminders
or marks them done. Snoozed reminders awaiting their next alert, recurring
reminders and completed reminders stay out of the follow-up list. To clear
a finished item, use its actual number, for example "Mark reminder 7 done".

### When Nandi stays quiet

Smart prompts wait during an active focus session, a known timed meeting,
the last five minutes before a commitment, or a recent interaction with Nandi
visible in the last five minutes of local activity records. Without those
records Nandi cannot detect recent conversation. Without a connected calendar
it cannot detect meetings. If an enabled calendar file cannot be read, Nandi
skips the check. "Only give advice when I ask" also suppresses smart prompts.

The optional fixed daily check-in runs first if configured. Smart prompts
can follow only after its scheduled minute and only if it didn't claim today's
one check-in. The separate full morning brief and normal reminder alerts keep
their own schedules. To adjust hours, add these settings under the existing
`[brief]` section in `config/nandi.local.toml` and restart Nandi. Use whole
hours with the start earlier than the end. Keep `"focus"` in the sections.

```toml
[brief]
smart_start_hour = 9
smart_end_hour = 19
```

### How feedback works

Flagging a bad time on two different days in the same two-hour window within
28 days mutes that window. For example, two inconvenient prompts at 10:15 am
and 11:30 am on different days mute 10 am to noon. The window becomes eligible
again when fewer than two votes remain in the last 28 days. Silence alone
teaches Nandi nothing.

The local SQLite settings row holds the opt-ins, revision, last prompt
date, reason code and two-hour slot, any skipped date, snooze deadline,
text-only setting and explicit feedback dates and slots. Old feedback stops
counting after 28 days and is pruned on the next prompt or feedback update.
Turning off all three modes leaves a revision and the
shared daily limit date. Existing backups are unchanged. These commands
bypass the model and chat history. The action audit omits arguments and
replies. Existing voice recording and diagnostic settings still apply.

## Work check-ins

After restarting Nandi, ask **"Show my work window"** or **"Abhi kya kaam
karun?"** in any session. Nandi checks that session's saved focus and return
note or the first unfinished task on the active project. It reads the current
schedule again each time you ask. For example, with a meeting in 20 minutes
and no conflicts, it can suggest a 15-minute focus block. It flags missing
schedule sources and never starts a session or changes a task on its own.

Automatic work check-ins start **off**. In the default session, say **"Enable
work check-ins"** or **"Work check in shuru karo"** and confirm with **yes**
or **haan**. The running scheduler checks every five minutes during the
[smart check-in hours](#when-nandi-stays-quiet). With unfinished work, any
one of these signals can trigger a prompt.

- You returned after at least 15 minutes of Windows inactivity observed at
  the previous check. Restarting Nandi clears this observation.
- A timed event on your local calendar ended in the last 15 minutes.
- You usually record project progress around this time. This signal requires
  separate consent for routine learning.

On Windows, all three signals require input within the last five minutes.
Nandi checks only the duration since the last input. It keeps the break
observation in memory and saves only the prompt date and work revision numbers
alongside shared check-in settings to avoid repeating unchanged work for seven
days. It uses no model, screen capture or keystroke content for these checks.

Work prompts wait during focus, meetings, calendar conflicts, overdue
reminders and the last 20 minutes before a known timed item. An unreadable
configured schedule suppresses the check. Without a connected calendar,
Nandi cannot see meetings. Enabling work check-ins also replaces the generic
paused-work and project prompts from smart check-ins with these timing rules.

Notifications are text only and omit project names, meeting titles and notes.
Windows may still play its own notification sound. Ask **"Show my work
check-ins"** to review settings or **"Why did you check in?"** for today's
reason. **"Disable work check-ins"** stops this mode and keeps saved work.

## Personal check-ins

Personal check-ins start **off**, even if you already enabled smart check-ins.
Restart Nandi after updating. In the default session, say **"Enable personal
check-ins"** or **"Enable proactive assistance"** and confirm with **yes** or
**haan**. The running scheduler checks every five minutes. You can use personal
check-ins on their own or alongside smart check-ins.

For example, save a promise with "Add commitment return the library books".
When the timing is suitable, Nandi can ask whether you have a moment to follow
up. The notification leaves out the books and any names. Ask **"What's my
personal next step?"** to hear the current record and how to mark it done.
If you edited or completed it since the prompt, Nandi uses your latest records.

| Say or type | What happens |
|---|---|
| Show my personal check-ins | Reviews hours, muted windows, pauses and speech settings. |
| Why did you check in? | Gives today's reason without reading private details. |
| What's next? | Reads the next scheduled item after a preparation prompt. |
| What's my personal next step? / Mera agla personal step kya hai? | Reads the oldest open item in today's suggested category. Otherwise commitments come first, followed by goals. |
| Snooze check-ins for 30 minutes | Pauses smart, personal and work prompts for 5 minutes to 24 hours. You can also say "Snooze check-ins for an hour". |
| Skip check-ins today / Resume check-ins | Pauses through midnight or ends a temporary pause. Resuming preserves quiet hours and the daily limit. |
| Make check-ins text only / Turn on spoken check-ins | Controls speech and Nandi's beep for smart and personal prompts. Work prompts always stay text only. |
| Disable personal check-ins | Stops personal checks and keeps your saved records. Smart check-ins keep their own opt-in. |
| Stop all check-ins | Switches off smart, personal and work prompts and clears their shared preferences and feedback. |

**Timing.** Smart, personal, work and fixed daily check-ins share one prompt per
local day. The fixed check-in has first priority. It has its own schedule,
as do full briefs and reminder alerts. Those separately configured jobs
keep their own delivery settings when you pause or disable these three modes.

Personal checks respect the [same quiet hours and interruptions](#when-nandi-stays-quiet)
as smart checks. The default window is 9 am to 7 pm. A known timed item in
5 to 15 minutes, overdue reminder or calendar conflict takes priority. For an
item more than 15 and up to 30 minutes away, Nandi suggests preparing. It
skips the final five minutes before a scheduled item. If smart checks are
also on, reminder follow-ups and paused work come next. Otherwise Nandi rotates
among open commitments, goals and eligible project tasks, suggesting a small
ten-minute step for a goal. A missing calendar means Nandi cannot see meetings.
It never infers a deadline from the text of a promise.

**Privacy.** The background query returns only which personal categories have
open items and the session revision. It never sends records to a model, reads
personal notes aloud, contacts anyone or changes completion status. The job
discards a suggestion if those records change before it claims the daily slot.
Personal advice still needs separate approval for each answer.

## Personal memory

Restart Nandi after updating. In the same chat or voice session, try the
commands below. Nandi reads back each proposed change. Say **yes** or **haan**
in a separate turn to approve it, or **no** to cancel. If another client edits
the same session before you confirm, Nandi asks you to review it again.

| Say or type | What happens |
|---|---|
| Remember Riya as my sister | Saves a name and relationship. Use distinct full names for two people with the same first name. |
| Add commitment for Riya to send the photos | Links the promise to the exact saved name. Capitalization does not matter. |
| Who is Riya to me? / What did I promise Riya? | Reads the relationship and open promises for Riya. |
| Add commitment return the library books | Saves a commitment without linking it to anyone. |
| Add personal goal learn guitar | Adds an open goal. |
| Save personal preference quiet mornings | Records a preference for review. Reply settings stay separate. |
| Show my personal memory / Meri personal memory dikhao | Lists five records at a time. Add "page 2" to the English command for more. |
| Show my people / Show my personal preferences | Lists one category. |
| Show my open commitments / Show my personal goals | Lists commitments or goals. Omit "open" to include completed items. |
| Edit personal memory 2 to print the photos | Updates the note or relationship, keeping any links. |
| Rename personal memory 1 to Riya Shah | Updates a person's name and keeps their commitments linked. |
| Complete commitment 2 / Reopen commitment 2 | Updates the status. "Complete personal goal 4" works for a goal. |
| Forget personal memory 2 | Removes a single record. |
| Forget person Riya | Also removes that person's linked commitments, including completed ones. Nandi gives the count before confirmation. |
| Clear my personal memory | Erases all four categories for the current session. |

Use the numbers Nandi reads back. They stay stable and can have gaps after
changes. Names can contain up to 64 characters and notes up to 300. Avoid
saving secrets. Nandi checks for common password and code patterns.

When you ask **"What needs my attention?"** or run `python -m nandi brief --focus`,
urgent agenda items, current work and active project tasks take priority.
If none apply, Nandi suggests the oldest open commitment, then the oldest
open goal. Ordinary briefs and automatic check-ins omit personal record text.
A promise never schedules a reminder, opens an app or contacts anyone.

These commands work without an LLM or the semantic memory index. Nandi stores
the records in the local SQLite database by session. It never imports chat
history or infers relationships. General facts saved with "Remember that..."
stay separate. Use the explicit commands above when you want a personal record.
Personal memory commands bypass chat history, model prompts and raw dashboard
request text. The tool audit keeps the outcome with blank arguments and message.

Anyone with access to the same session can ask to read its records. Voice
answers may be heard by people nearby. Clearing removes the records from
Nandi's active data and retains a revision counter. It does not scrub backups,
separately enabled audio recordings, general facts or earlier chats.

### Personal advice

Ask a question with an explicit selection of up to five records. For example,
save a personal goal to learn guitar and a personal preference for ten-minute
sessions before breakfast. Then ask **"Using my personal goals and preferences,
how should I get started tomorrow?"**

Nandi reads back the question and selected records before using the model.
Check the selection, especially when speaking. Say **yes** or **haan** by itself
to approve one answer. Say **no** to cancel. If you want to change the selection,
ask the question again with different numbers. Consent expires with the normal
confirmation timeout and never carries over to another question.

| Request | Records selected |
|---|---|
| Show my personal memory | Lists numbers for review without calling the model. |
| Use personal memories 1 and 2 to plan a practice session | Only those two records in this session. Spoken numbers one through ten also work. |
| Using my personal commitments, what should I tackle first? | Open commitments. The linked person's name and relationship stay out unless you select their record too. Names typed into a note or question remain part of that text. |
| Use personal memories 3 and 4 to suggest a short message I can write | If 3 is a person and 4 is a promise linked to them, the model sees the connection. Nandi only drafts the message. |
| Personal advice using people and preferences, what could we do together? | All saved people and preferences, subject to the five-record limit. Use numbers to narrow the selection. |

Categories include open goals and commitments. A completed item is available
only by number and is labelled completed. Nandi asks for a new selection if
a number is missing, a category has no matching records, the selection is too
large, or the session's personal records change while you are deciding.

Personal advice requires local-only mode, Nandi's active network guard and a
local Ollama model with verified weights. If verification fails, the request
stops. The prompt contains your question, the selected records and fixed
guidance based on your reply settings. This path uses no chat history, general
fact lookup, tools or fallback model. It does not save the exchange in chat
history, change your records or train the model. The audit records the outcome
without the question, records or answer. The answer is still visible in your
client and audible if you use voice.

Treat suggestions and drafts as proposals. Check names, dates and details
before relying on them. Nandi checks for some reversed timing instructions
and unsupported action claims, but a local model can still make mistakes.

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
Otherwise it reads a standalone focus session or a focus session linked to the
active project, then falls back to that project's summary. "What's next?" still
checks timed commitments. Project tasks do not create reminders.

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

## Guided multi-step plans

Restart Nandi and say **“Help me prepare for tomorrow's interview.”** Review the
five steps, then answer **“yes”** or **“haan”** separately to save them as the
active project. Say **“no”** to cancel. The interview plan uses a built-in
checklist and pins tomorrow to a date, so restarting the next day keeps the
same target. Saving a plan pauses an active focus linked to another project.
It leaves the old project intact.

| Say | What Nandi does |
|---|---|
| Show my plan | Lists completed, next and later steps for the active plan. |
| Start next step | Asks before starting or resuming focus on the first open step. Repeating this while focused repeats the guidance. |
| Check my plan schedule | Checks the interview date, or today for other plans. Reads the enabled calendar and reminder sections of your brief. |
| Find plan resources | Matches related project titles in this session. No files are searched. |
| Help me with this plan step | Reviews the goal and current task before asking the local model for one example. |
| Review my practice answer, I led a team of three | Includes the answer in a one-time feedback request after confirmation. Use this prefix each time. Unprefixed replies follow normal chat routing. |
| Finish plan step | Asks before marking the first open step done and clearing focus linked to it. Check the result yourself before confirming. |
| Edit project task two to rehearse a product demo | Changes the task after confirmation. Editing replaces the entire step, including any completion check or built-in coaching. |
| Reopen project task one | Reopens the prerequisite after confirmation. Later completed work stays recorded. |

For other goals, try **“Make a plan to build a balcony herb garden.”** Only the
stated goal goes to the verified local Ollama model for a draft. Review the
proposed order and expected results carefully. A model can leave out a requirement.
If it is unavailable, dictate **“Create plan Garden with steps choose seeds then
prepare pots then plant seeds.”** Use two to five distinct steps of up to 160
characters each. Dictated plans and the interview template work without an LLM.

Plans share the project list and use the same local database. Use **“List my
projects”** and **“Switch to project Garden”** to return to a plan. End an
unrelated saved focus session before starting a new one. The new commands keep
plan text out of chat history and detailed audit records. A changed project or
focus invalidates a pending approval. The model receives no tools. Plan steps
guide your work, and their wording cannot trigger other PC actions. Nandi relies
on your completion report. The scheduling commands below can run in the background.

## Running a plan

Restart Nandi and try **"Plan and run tomorrow's interview prep"**. Nandi
uses the built-in interview checklist and looks for time to prepare today.
It reads back the proposed steps, start and end times and the schedule sources
it can check. Say **"yes"** or **"haan"** separately to save the plan and
queue the run. Saying **"no"** leaves the current plan and schedule intact.

| Say or type | What happens |
|---|---|
| Plan and run a balcony garden | The verified local model drafts steps and checks from the stated goal. Review them for omissions. |
| Plan and run Garden with steps choose seeds then prepare pots then plant seeds | Uses your exact checklist without a model. |
| Run my plan / Mera plan chalao | Finds times for the active plan's unfinished steps. |
| Run my plan for 15 minutes per step | Uses 15 minutes per remaining step. The default is 25. |
| Show my plan run / Plan run dikhao | Reports the current block and later windows. Ask "Show my plan" for the task text. |
| Finish plan step | Asks you to confirm completion and release the next approved block. |
| Reschedule my plan | Rechecks the remaining work with the same block length. Add "for 10 minutes per step" to change it. The old times remain until you confirm. |
| Cancel my plan run / Plan run band karo | After confirmation, stops the sequence and pauses the focus it started. The project and completed steps remain. |

Nandi looks up to four hours ahead, ending by local midnight. It schedules
up to five unfinished steps in order, allows 5 to 60 minutes per step and
leaves at least five minutes between blocks. The first start is at least
one minute after the initial search. If the whole run cannot fit, nothing
is queued or created. Try shorter blocks or a [single timer](#verified-background-work).
The times are local to Nandi. It does not write to your calendar.

At least one schedule source must be enabled. Checks include overlapping
events in the local calendar export and pending reminders with a due time
inside a block. With reminders alone, Nandi cannot see meetings. It checks
again when you approve and before each start. A new conflict stops the run.
Use **"Reschedule my plan"** to review alternatives. Cancel an active block
before replacing its schedule. If you edit the project, ask **"Run my plan"**
for a fresh review.

Keep Nandi running for timers. On restart it can use the time remaining in
an approved block and pause an overdue session. If the next window has
already ended, Nandi waits for a new schedule. A completed timer never
marks work done. Check the actual result before confirming **"Finish plan
step"**. A late confirmation cannot extend an approved end time.

Nandi verifies the saved project, focus changes and job record in local
SQLite. A failed write rolls back the related changes. The scheduler uses
the [same retry rules as a single timer](#verified-background-work). Its
record uses step numbers and times without copying task text. Updates are
text only and omit task details. The scheduler never interprets checklist
text as PC commands, invokes the model or opens a file.

## Verified background work

With an active plan, say **“Start next plan step in 10 minutes for 25 minutes.”**
Nandi reads back the step, the time window and which schedule sources it can check.
Confirm with a separate **“yes”** or **“haan”**. The timer starts counting from
confirmation. One job can be pending or active per session.

| Command | Effect |
|---|---|
| Run plan checks in the background | Checks the next 25 minutes for calendar events and pending timed reminders. Leaves focus unchanged. |
| Run plan checks for 45 minutes | Checks a different window once. |
| Focus on my plan for 25 minutes | Starts or resumes focus on the first open step if the check passes. Automatically pauses at the end. |
| Show plan job | Reports the latest job, its approved window, source coverage and any pending retry. |
| Cancel plan job | After confirmation, cancels pending work or pauses the running session it owns. |
| Retry plan job | Offers a new window of the same length starting after fresh approval if the previous job failed, expired or encountered a conflict. |

Use whole numbers of minutes. Blocks last 1 to 180 minutes and can start up to
24 hours later. A running Nandi process checks the queue every ten seconds.
While Nandi is closed, the queue stays on disk. A restart during a window can
use its remaining time. A missed start expires, and an overdue pause runs when
the scheduler returns. Edits to the plan or focus invalidate pending work.
Manually pausing or replacing focus prevents a timer from changing the newer session.

Checks use the calendar and reminders enabled in the local brief. Without a
calendar export, Nandi checks reminders alone and says so. An overlapping event
(including an all-day event) or a pending reminder due during the window blocks
the start. The check is a snapshot, so later changes and meetings missing from
the export can still cause conflicts. A configured but unreadable or unsupported
calendar triggers retries. Events using DURATION, RDATE or RECURRENCE-ID need
manual review. The Windows notification is silent and contains no step details.

Nandi verifies the saved focus state and job status in one database transaction.
Failed schedule reads and rolled-back focus changes can retry after 30 seconds
and then 90 seconds, within the approved window for starting. If a pause still
cannot be verified, check **“What was I working on?”** and pause manually if
needed. Timing a session never marks the task done. Use **“Finish plan step”**
once you have checked the result. No model inference, file automation or command
execution occurs in the background job.

## Windows desktop controls

Restart Nandi on Windows with the system dependencies installed. These
commands work with local-only mode enabled. Open the apps yourself. Keep
exactly one visible window of each requested app on the same monitor.
For layouts, use normal resizable windows. Restore maximized windows first.
Leave the foreground window unchanged between the request and confirmation.

| Say or type | What happens |
|---|---|
| Show desktop controls / Desktop controls dikhao | Lists supported apps without inspecting your desktop. |
| Arrange Notepad and Calculator side by side | Places Notepad on the left and Calculator on the right. |
| Notepad aur Calculator ko side by side rakho | Requests the same layout in Hinglish. |
| Snap VS Code to the right | Moves and resizes the window to the right half of its monitor's work area. |
| Scroll Notepad to 50 percent | Sets the vertical scroll position. You can also ask for the top, middle or bottom. |
| Scroll to the bottom in Word | Requires one accessible, vertically scrollable document in that window. |
| Undo desktop change / Desktop undo karo | Reviews the previous positions before restoring them. |

Layouts support Notepad, Calculator, Paint, VS Code, Word, Excel, PowerPoint
and File Explorer, subject to the app deny list. Matching uses the named app
and executable, never a partial document title. For scrolling, Windows must
expose the document's scroll position through UI Automation. Support varies
by app version. A jump to a percentage is approximate within one percentage
point. This command does not move the text cursor.

Each change requires a separate **yes** or **haan**. Say **no** to cancel.
Nandi checks the foreground window, target identity, monitor and original
positions again. It verifies the result after each move. If a second move
fails, Nandi tries to restore the first window only while its identity and
position still match. If verification fails, inspect the windows before
retrying. An application may enforce a minimum window size.

One undo is available in the session that made the last verified change.
It expires on restart or after another successful desktop change. Moving a
window yourself, switching documents or changing the view can invalidate
undo. Nandi keeps window identifiers, title fingerprints and positions in
memory. It omits these commands and replies from chat history and detailed
audit fields. The controls use no model, screenshots, document text,
clipboard, simulated clicks or keystrokes. They do not change the network
or sync settings of the apps you have open.

## Local workflows

In local-only mode, try **"Prepare a brief from document notes.md about
delivery in Notepad and remind me in 20 minutes to review it."** Put the
source in `data/documents`. If the named file still needs approval, Nandi
includes indexing in the proposal. An already approved source skips this
step. For a brief across existing approvals, say **"Prepare a brief from my
documents about delivery in Notepad."**

Review the proposed order and say **"yes"** or **"haan"** to save the
workflow and begin. Read-only steps run in sequence. Each change needs
another, separate confirmation. Review the quoted passages before saving
the draft. For the handoff, keep a blank Notepad document active. Nandi
checks the draft version, source approvals and editor before writing.
It leaves the document unsaved. The reminder has its own review.

### Combining steps

Say **"Start a workflow to"** followed by two to six steps separated by
**"then"**. Some sequences also work without the introductory phrase.

- **"Index document notes.md, then summarize it as brief.md, then put it
  in Notepad."** The second step uses the named document. The third uses
  the exact saved draft. A handoff after an unsaved summary adds a draft
  to the review.
- **"Show my plan then start next step then remind me in 25 minutes to
  check progress."** This starts focus on the current plan step. It leaves
  completion up to you.
- **"Check my calendar tomorrow then prepare for my meeting tomorrow at
  3 pm about delivery then put it in Notepad."** The first step requires
  a local calendar export. A meeting inside a workflow needs an explicit
  time. Use [meeting preparation](#meeting-preparation) directly to choose
  between calendar events or schedule a reminder relative to the meeting.

Other supported steps include **"List my reminders"**, **"List my documents"**,
**"Search my documents for invoices"**, **"Check my plan schedule"**,
**"Find plan resources"** and **"Summarize my documents for my plan"**.
One-time reminders accept a delay of up to 24 hours in minutes or hours,
or a time today or tomorrow such as **"Remind me tomorrow at noon to
review supplies."** The proposed time is fixed when you ask. A late retry
cannot move it. Keep the local scheduler running for delivery.

### Interruptions and privacy

| Command | Effect |
| --- | --- |
| Show my workflow | Check the completed count, next step and remaining sequence. |
| Resume workflow | Retry the unfinished step with fresh checks and a new review for changes. |
| Cancel workflow | Review clearing the workflow. Completed actions remain in place. A step already running may finish. |

Say **"no"** at a step review to pause. A missing file, unavailable editor
or failed check stops subsequent steps. Fix the issue and resume in the
same session, even after restarting Nandi. If the active plan, document
approvals or relevant dates changed, you may need to cancel and request
a fresh workflow. If a write started but its outcome could not be verified,
inspect the result first. Nandi blocks replay. Clear the workflow and ask
only for the remaining work.

One unfinished workflow per session is stored in the local SQLite database.
It holds step parameters, progress and any required draft reference.
After completion the workflow record retains only a step count. Documents,
drafts, reminders and focus sessions keep their own normal records. Workflow
requests and replies stay out of chat history and the audit log omits their
contents. Only supported local operations can run. Text in documents,
calendar entries, model replies and plan checklists cannot add new actions.

## Meeting preparation

Try **"I have a meeting tomorrow. Go through my relevant documents, prepare
discussion points, create a checklist and remind me before the meeting."**
For a specific subject and time, try **"Prepare for my meeting tomorrow at
3 pm about delivery and remind me 20 minutes before."** The supported days
are today and tomorrow. **"Kal ki meeting ki taiyari karo"** also starts
preparation for tomorrow.

1. Nandi uses the time you give. If you omit it, Nandi checks the enabled
   local calendar export for a single upcoming timed event on that day.
   With several events or no match, answer the time question with a clock
   time such as **"3 pm"** or **"15:00"**. A time reply cannot approve a change.
2. Nandi prepares discussion questions and a checklist. It searches only
   [documents approved in this session](#local-document-library), using your
   topic or words from the calendar title when available. Without a topic,
   it selects general highlights. If you explicitly request documents, first
   approve at least one. A brief can also be created without documents.
3. Review the proposed text. Say **"yes"** or **"haan"** to save the private
   draft and checklist together. No active project or focus timer changes.
4. A reminder is optional. If requested, approve its exact time separately.
   The default lead is 15 minutes when you say "remind me before" without
   an interval. The notification gives the meeting time and a prompt to
   review the brief. It omits the topic, document contents and filenames.
   Say **"no"** to keep the draft without scheduling the reminder.

| What to say | Result |
| --- | --- |
| `Show meeting prep` | List upcoming preparation, checklist progress, the next step and reminder status. |
| `Read meeting brief` | Read the saved brief for the upcoming meeting. |
| `Finish meeting prep step` | Review marking just the next step complete. |
| `Resume meeting prep` | Review a requested but unscheduled reminder after a restart or interruption. Otherwise show progress. |
| `Put meeting prep in Notepad` | Review entry of the saved brief into an empty active [Notepad window](#windows-app-workflows). |
| `Cancel meeting reminder` | Review cancelling this meeting's pending reminder while keeping the checklist. |
| `Reset meeting prep` | Review clearing tracking for the selected meeting. This preserves the private draft. Cancel a pending reminder first. |

For two upcoming meetings, specify the day and time, such as **"Finish
meeting prep step tomorrow at 3 pm"**. One preparation record is supported
per start time in each session. A saved draft stays available after the
meeting through **"List my drafts"**. Progress is tracked separately from
the original text. Editing the saved draft can invalidate subsequent steps.

Keep Nandi's local reminder scheduler running for delivery. A calendar
export is a snapshot. A moved or cancelled event does not automatically
change an approved reminder. Check **"Show meeting prep"**, cancel any old
reminder, reset tracking and prepare again against the updated export.
When a source changes, verify the document before reindexing it. A new
brief receives a fresh name if the previous draft still exists.

## Document summary to Notepad

First [approve the documents](#local-document-library) you want Nandi to use.
Say **"List my documents"** to check the selection in this session. For the
full workflow, keep a single blank Windows Notepad window in front and use
voice mode. Try **"Prepare a summary from my approved documents, create a
draft, and put it into Notepad."**

1. Nandi reads the proposed summary aloud, including the sources. Say **"yes"**
   or **"haan"** to save a private draft. Say **"no"** to discard the preview.
2. Nandi checks the saved version and the active editor. Confirm separately
   to enter that draft in Notepad. Say **"no"** to keep the draft only.
3. Nandi checks the resulting text. Use **"Undo app entry"** to review clearing
   the unchanged entry. This leaves the private draft intact.

| What to say | Result |
| --- | --- |
| `Summarize document policy.pdf` | Read a summary of one approved document without saving it. |
| `Summarize my documents about delivery as dispatch.md` | Review a topic-specific draft without using Notepad. |
| `Summarize my documents for my plan as brief.md and put it in Notepad` | Use the current plan's first unfinished step to find relevant passages. The step stays open. |
| `Mere documents ki summary banao aur Notepad mein likho` | Review a summary of approved documents and then review entry into Notepad. |

Nandi selects up to five short passages using keyword overlap, recurring
terms and concrete details such as dates and quantities. Spoken summaries
have a shorter length budget. Each passage includes the filename and source
location. Text extraction normalizes whitespace. Check OCR against the
original scan. This is a selection of evidence and can omit relevant details.
The workflow runs locally without sending document text to a model.

The default draft name is `summary.md`, followed by `summary-2.md` and so on.
An explicitly named draft must be new. Changing a source, its approval, the
selected plan or the reviewed draft can stop the workflow. If Notepad is
unavailable, read the saved draft before continuing with **"Put draft
summary.md in Notepad"** using its actual name. A saved draft is an independent
copy. Revoking access to the source leaves that copy in place.

Nandi leaves the Notepad document unsaved. Notepad may retain its own copy
of unsaved text. Keep private material in an unsynced location and use
text mode for the summary if others could hear the preview.

## Windows app workflows

Use voice mode and keep the requested app in front, with only one visible
window of that app. Nandi checks the active window again at confirmation.
Switching to a terminal to type a reply can invalidate the request. Use
**"Inspect active app"** to check which supported controls Windows exposes.
Use **"Show app automation"** for command examples.

| What to say | What Nandi does |
| --- | --- |
| `Show controls in Notepad` | List supported visible controls by role, without quoting their text. |
| `Type Review the agenda in Notepad` | Preview the text and enter it in an empty document. |
| `Notepad mein kal meeting hai likho` | Dictate a short note in Hinglish. |
| `Put draft notes.md in Notepad` | Preview the latest version of this session's draft. A changed draft needs a new review. |
| `Focus the Find field in Notepad` | Move focus to an existing Find field and verify it. |
| `Fill Find with "March" and Replace with "April" in Notepad` | Fill two empty fields in order. Verify each one and leave the form open for your review. |
| `Select View tab in Word` | Select a supported ribbon tab and check that Windows reports it selected. |
| `Undo app entry` | Review clearing the last unchanged entry in this session. Window layout undo remains separate. |

Open the Find or Replace panel yourself before addressing its fields.
For speech, try **"Fill Find with March and Replace with April in Notepad"**.
You can also fill a single field with **"Fill Find in Notepad with March"**.
Each separate entry replaces the previous undo record. Nandi never presses
Replace, Replace All, Save or Send.

### Review and recovery

Say **"yes"** or **"haan"** separately after the preview. Say **"no"** to
cancel. Each step checks the app, window and control identities. An occupied
field, ambiguous target or unsupported app stops entry. If a later step fails,
check the app before continuing. A timed-out write may still finish. Nandi
never retries it automatically. Use **"Undo app entry"** for the verified
part of a partially completed form. Undo uses the latest verified text
fingerprints in memory, expires on restart and refuses to clear changed text.
Tab selection and focus are separate navigation actions without undo.

### Supported controls and privacy

Text entry is limited to Windows Notepad. The document needs an accessible
native multiline editor. Find and Replace require supported English labels
and editable Windows accessibility controls in the main window. Separate
modal dialogs and some app versions cannot be controlled. The limit is
4,000 characters for a document and 160 per single-line field. Keep secrets
out of dictated text. Voice previews can be heard by others.

Word, Excel, PowerPoint and Paint support a limited set of English ribbon
tabs, such as Home and View, where Windows exposes their selection state.
The app deny list in `config/permissions.toml` still applies. The workflow
uses direct Windows controls without model calls, screenshots, clipboard
access, simulated keystrokes or arbitrary clicks. Ordinary chat history and
detailed audit fields omit the command and result. Notepad may retain
unsaved text independently of Nandi. Use an unsynced local document.

## Local file organizer

In local-only mode, say **"Show file folders"**. Nandi lists existing local
folders from `[filesystem]` in `config/permissions.toml`. Only a folder listed
directly in `allow_write` can receive changes. A folder listed only in
`allow_read` supports search, duplicate checks and previews. The shipped
settings give Downloads read access and reserve writes for `~/Documents/Nandi`.
Use an existing unsynced local folder. Keep cloud-backed folders out of both
lists because sync software can copy files independently of Nandi.

If two folders share a name, use the full path from the list or a drive
letter, as in "Find PDFs in G drive Downloads". Restart after adding a folder
so Nandi recognizes its name. The examples below assume an existing writable
folder called Nandi.

| What to say | What happens |
| --- | --- |
| `Find recent PDFs in Downloads` | List PDFs modified in the last seven calendar days, including today. |
| `Find files named invoice in Downloads` | Search names for invoice. |
| `Find largest files in Downloads` | Show up to ten matches ordered by size. |
| `Downloads mein photos dikhao` | Find images. |
| `Find duplicates in Downloads` | Review the scope and approve a local content check for equal-size files. No duplicates are deleted. |
| `Preview organize Downloads` | Show the proposed moves without asking for approval or changing files. |
| `Organize Nandi by type` | Review up to ten moves into category folders. Existing destination names are skipped. |
| `Rename receipt.pdf to May receipt.pdf in Nandi` | Keep the file extension and change the name. |
| `Move May receipt.pdf to Receipts in Nandi` | Move a file into a single child folder, creating it if needed. |
| `Undo file changes` | Review the reverse moves for the most recent successful batch. |

### Review and recovery

Confirm each change or duplicate check separately with **"yes"** or **"haan"**.
Say **"no"** to cancel. Nandi checks permissions and file identities again.
An interrupted batch triggers an attempt to reverse completed moves without
overwriting other files. If recovery fails, check the reported locations.
Undo is held in memory for the current session and expires on restart or
after another successful batch. Undo removes folders Nandi created only
while they remain empty. If a moved file changes or its old name is taken,
Nandi refuses the undo.

### Scope and privacy

The organizer checks the top level of one approved folder at a time.
It handles common documents, spreadsheets, presentations, images, videos,
audio and archives with simple names. It skips hidden files, links and
unsupported formats. Searches use names and metadata. Duplicate checks
compare local SHA-256 digests for at most 100 same-size candidates totaling
up to 256 MiB. A scan stops if the folder exceeds 3,000 entries or takes
too long. No model is involved. Commands and results stay out of ordinary
chat history and detailed audit fields. Voice replies can read names aloud.
Use text chat when other people are nearby.

## Private document drafts

Use text chat for sensitive material. In voice mode Nandi may read proposed
text aloud. Review each change and answer **"yes"** or **"haan"** separately
to approve it. Say **"no"** to cancel. If another window edits the same
draft during review, ask again to review the latest version.

| What to say | What happens |
| --- | --- |
| `Create draft notes.md with text Order 3 kits.` | Preview version 1 without using a model. |
| `Draft notes dot txt banao, Aaj ka kaam.` | Dictate a separate text draft. Try `Draft notes dot txt mein jodo Doosra kaam.` and `Draft notes dot txt padho`. |
| `Draft document checklist.md about a kit delivery checklist` | Ask a verified local model for a first draft. Check the wording and facts before saving. |
| `Copy document letter.md to draft reply.md` | Copy an approved UTF-8 document. The source stays unchanged. |
| `Append to draft notes.md Review them on Friday.` | Add a line. |
| `Edit draft notes.md replace "3 kits" with "7 kits"` | Change a passage that appears exactly once. |
| `Update draft notes.md with text Order 4 kits.` | Replace the whole draft. |
| `List my drafts` or `Mere drafts dikhao` | List drafts in this session. |
| `Read draft notes.md` or `Read draft notes.md version 2` | Read the current version or an earlier one. |
| `Show draft history notes.md` | List the ten most recent versions with timestamps. |
| `Undo last edit to draft notes.md` or `Restore draft notes.md to version 1` | Save a previous version as a new one, keeping history. |
| `Export draft notes.md as checklist.txt` | Create a new UTF-8 file. Omit `as checklist.txt` to keep the draft name. |
| `Delete draft notes.md and all versions` | Remove this draft and its saved versions from the session. Exports and backups remain. |

Use a simple `.md` or `.txt` filename without a folder path. Drafts can
contain up to 4,000 characters. Leave passwords and other secrets out.
Only generation uses a model. It receives the topic (up to 500 characters)
and writing instructions. Chat history, draft names and library files stay
out of that request. Dictation and manual edits also work without a model.

Versions persist in Nandi's local SQLite database, separate from chat
history. Session separation does not encrypt the database. Keep Nandi's
home on an unsynced local drive. Export writes a new file under
`data/documents` outside the session. Anyone with access to that folder
can read it. Nandi refuses to overwrite an existing file. Index the export
separately if you want to search it in the library.

## Local document library

Say **"Show document folder"** to find `data/documents` under Nandi's home.
Create the folder if needed and put a copy of a document directly inside it.
Keep the folder on an unsynced local drive. Nandi does not scan the folder.
Choose a file by name and approve it with a separate **"yes"** or **"haan"**.
Use text chat if you don't want the contents spoken aloud.

| What to say | What happens |
| --- | --- |
| Index document notes.md | Check the filename and file metadata, then ask before reading the file. In voice you can say "notes dot md". |
| Read document ticket.png | Show a short, cited preview of this approved file without using the chat model. |
| Read document schedule.pdf page 2 | Read the selected page. For longer pages, follow the suggested command to continue. |
| List my documents | Show the filenames approved for this session. |
| Search my documents for sunlight | Quote up to three matching passages with a filename and line, paragraph or page. |
| Keyword search my documents for sunlight | Use only words in the text for this search. |
| Ask my documents how much sunlight does basil need? | Review up to two matching passages before approving one local model request. |
| Find documents for my plan | Search using the active plan's goal and first unfinished step. |
| Use my documents for this plan step | Ask for a suggestion using the reviewed excerpts. The plan stays unchanged. |
| Reindex document notes.md | Approve the new version after editing or replacing the file. |
| Forget document notes.md | Revoke access in this session. The original stays on disk. |
| Clear my document library | Revoke all document approvals for this session. |

English search combines keywords with meaning. For example, **"Search my
documents for can we work on weekends?"** can find a note saying "Our office
is closed on Saturdays and Sundays." Complete keyword matches take priority.
For a plan, Nandi compares the meaning of the first unfinished step and also
looks for keywords from the goal and step. A related passage can still be
irrelevant. Check the citation or use keyword search to narrow the results.

Semantic search runs on the CPU in local-only mode using the cached
`BAAI/bge-small-en-v1.5` model in `models/fastembed` and the `memory` extra.
It never requests a download. Nandi reuses the local encoder when available.
Document vectors stay in RAM and are separate from long-term memory. Only the
latest selection of files is cached, keyed by session, approval revision and
passage fingerprints. Changing approvals clears the cache in that process.
Set `semantic_search = false` in the `[documents]` section of
`config/nandi.local.toml` and restart for keyword-only search.

To limit delays, each search fits complete files into a budget of 512 distinct
passages and 96,000 characters, starting with files with fewer passages. Files
outside that budget still get keyword search, and Nandi reports the count.
If the model is unavailable, search falls back to keywords. Devanagari queries
and passages containing redaction markers also use keywords only.

For a generated answer, the chat model receives only the question or plan step
and the reviewed passages after confirmation. It needs
local-only mode and a verified local Ollama model. If unavailable, Nandi can
still show excerpts. Nandi checks that a supporting quote occurs in the passage
and that numbers in the answer occur in that quote. Check the cited source
before relying on the interpretation. Document text cannot trigger tools.

Approvals persist across restarts in the same session. Nandi stores filenames,
OCR permissions, file metadata and content fingerprints in its local database. It reads approved
files on demand and skips changed or unavailable copies. Document turns stay
out of chat history. Keep secrets out of the files and filenames. Automatic
redaction only recognises some patterns.

The library accepts up to 12 files per session, each up to 8 MiB, 500,000
extracted characters and 10,000 passages. Use UTF-8 text (`.txt`, `.md`, `.rst`,
`.csv`, `.json`, `.toml`, `.py`, `.js`, `.ts`), Word body paragraphs (`.docx`),
PDFs up to 100 pages (requires the `documents` extra) or the images described
below. Source files are read as text. Encrypted files and linked files are unsupported.

### Offline OCR

On Windows, put a saved PNG, JPEG, BMP or scanned PDF in the document folder.
Say **"Index document ticket.png"**, review the offline OCR request and say
**"yes"**. For PDFs approved before OCR was available, say **"Reindex document
schedule.pdf"** to include scans. Nandi keeps old approvals text-only until then.

Use **"Read document ticket.png"** to check the result without model inference.
Each preview includes up to six passages and 1,000 characters of extracted text.
For example, **"Read document ticket.png from passage 7"** resumes at passage
seven. Search, questions and plan suggestions use the same passages. A citation
such as **"schedule.pdf, page 2, OCR line 3"** identifies the third line the
recognizer found on page two. Verify names, dates and numbers against the image.

Nandi uses the Windows OCR language available for your user profile, falling back
to the first installed recognizer. It does not install language packs. Printed,
upright text works best. Handwriting and complex table layouts may read poorly.
Single images can be up to 32 megapixels. Nandi uses selectable text where
present and runs OCR on up to 12 PDF pages with content but no selectable text.
If more pages require OCR, split the scan into smaller files. If recognition
fails on a mixed PDF, Nandi reports the skipped pages and keeps searchable text.

Windows PowerShell runs a fixed local Windows OCR command. Nandi sends approved
bytes through a pipe and renders PDF pages in memory. It rechecks the file
before using cached, redacted passages. These stay in RAM for the active
approval set and are discarded on revocation in that process or when it exits.
The chat model sees only the passages you confirm. This feature never captures
the screen or uses a camera.

### Visual questions about saved files

Put a PNG, JPEG, BMP or PDF directly in the folder shown by **"Show document
folder"**. You can ask about shapes, arrows, charts or error dialogs even if
there is no searchable text. There is no need to index the file first.

| What to say | What Nandi examines |
| --- | --- |
| Analyze chart sales.png which region had the most deliveries? | The labels and bars in the saved chart |
| Explain diagram workflow.pdf page 2 what happens after upload? | The selected page and its arrows |
| Explain screenshot export.jpg why did it fail? | The saved error dialog and possible causes |
| Describe image sketch dot png | The main takeaway from a saved image |

Review the filename, page and question. Say **"yes"** or **"haan"** on its
own to allow one analysis. Say **"no"** to cancel. Each question needs a new
confirmation, including for indexed files. If an indexed copy has changed,
reindex it or revoke the old approval before asking about the replacement.

Nandi sends the reviewed question, any context you select and a single
rendered image to the local vision model.
The whole image or page is visible to the model. Crop out sensitive details
before requesting analysis. Nandi does not capture the live screen, add the
file to the library, or give the model tools to act on anything in the image.
It keeps the question and answer out of conversation history. In voice mode
the answer is spoken aloud. Check interpretations against the original,
especially small labels, figures and arrows.

This requires local-only mode, the `vision` extra and the installed Ollama
model configured under `[vision]`. The initial model load can take a minute
or more. Files must fit the 8 MiB limit. Use a single still image up to
32 megapixels or specify one PDF page from 1 to 100. PDF rendering requires
Windows. Nandi strips image metadata and scales large images down to at most
1,920 pixels on the longer side. For exact printed text, use the OCR commands
above and check the line references.

### Preparing the vision model

Say **"Warm up vision"** or **"Get ready for image questions"**, then confirm.
Nandi uses a blank image generated in memory to load both the vision model
and its image encoder. This takes the first load out of your next question.
It can still take over a minute and may unload the chat model on a small GPU.
It opens no document, captures no screen and gives no permission to read
another image. Wait for the ready message before asking your first question.

Under `[vision]`, `saved_keep_alive = "5m"` keeps the model available after
warmup or a saved image. Starting text generation can release it earlier.
Other GPU workloads can also evict it. The screen reader uses the separate
`keep_alive` setting. Older configurations without `saved_keep_alive` use
`keep_alive` for both. The default timeout is now 180 seconds.
Ollama may keep its working cache in local memory while loaded. Clearing
the follow-up reference ends Nandi's ability to reuse it. It does not flush
the model server's cache.

### Follow-ups and comparisons

Start with **"Analyze chart July.png how many deliveries did West have?"**.
After Nandi answers, try **"What about East?"** or **"On the same chart,
which region had more deliveries?"**. Review the file and question before
saying **"yes"** or **"haan"** again. You can ask another follow-up after
each successful answer.

The reference works only on the next turn in that session, for up to five
minutes. Nandi keeps file references and fingerprints in RAM. For questions
without project or personal context it also keeps the last question and shows
it before reuse. It reopens the file after confirmation. It does not carry
over the image, previous answer or selected private records. Saying
**"Forget the last image"**, changing the subject, cancelling or restarting
ends the follow-up. Your original files and library approvals stay intact.

| What to say | What Nandi uses |
| --- | --- |
| Compare charts June.png and July.png how did East change? | Two saved images, labeled A on the left and B on the right |
| Compare images old.pdf page 2 and new.pdf page 3 | One selected page from each PDF |
| On the same image, what should I check using my current project? | Active project name, goal if different, and first open task |
| Analyze chart July.png did we meet the goal using my current project and personal memory 1? | Selected project fields and the one numbered record |
| Compare documents June.md and July.md about deliveries | Matching passages from two approved library files |

Use **"Show my personal memory"** to find record numbers. Choose up to five
with a phrase such as **"using personal memories 1 and 2"**. The confirmation
shows exactly which fields will go to the local model for that answer. Voice
mode reads the preview aloud. Selected records and project state are checked
again before the result is returned. Nandi does not update them during analysis.

Visual comparisons use the same one-time approval as individual images. Small
details can become less legible in the combined view. Inspect one page
separately for fine print. Visual answers are model interpretations.

For text comparisons, index both files first. Nandi selects up to two passages
per file. Without a topic, it prefers passages absent from the other file.
This is a sample, so it can miss changes elsewhere. Confirm the excerpts for
a local model comparison. Nandi checks for a supporting quote from each file
and checks numbers against those quotes. If it cannot verify the response or
the model is unavailable, it shows the original passages instead.

### Checking numbers

If personal memory 1 contains the goal **"reach 50 deliveries in East"**, try
**"Analyze chart July.png did we reach the goal using personal memory 1?"**
The preview identifies the goal. For a single named count like this, Nandi
sends the chart, label and metric to local vision. It leaves the target,
previous question and other records out of the model prompt. Nandi checks
the returned label and metric, then compares the whole number locally.
It recognizes "reach", "at least", "at most", "no more than" and "exactly".
A missing or mismatched reading gives no verdict. Check the chart itself
if a decision depends on the value. Vision can still misread a number.
More complex questions use ordinary visual interpretation.

For **"Compare documents June.md and July.md about East"**, suppose the
selected passages are "East deliveries total 45." and "East deliveries
total 60." The preview offers a local calculation. After approval, Nandi
reports the second value is 15 higher and cites both lines without loading
a chat model. This also works for matching labels such as "Rate: 12.5%"
and "Rate: 14%", where the difference is 1.5 percentage points.
The calculation requires one matching measurement per file. Other
selections use the excerpt comparison above. When checking generated
figures against quotes, Nandi also checks the sign, percent symbol and
supported currency symbols.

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
