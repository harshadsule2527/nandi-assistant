# Nandi project review

**24 December 2026 · Windows · commit `4ad0a1c`**

The original audit found two reminders saved for one spoken request. The follow-up below describes the changes in the working tree. The baseline measurements and original findings refer to commit `4ad0a1c`.

[Source map and related tests](SOURCE_MAP.md) · [Existing refinement tracker](PROD_REFINEMENT_TRACKER.md) · [Implementation plan](../IMPLEMENTATION_PLAN.md)

## Follow-up on short calls and reminders · 25 December 2026

Replaying the same 81 recordings with the tuned profile lowered word error from
14.96% to 12.52%. All 11 wake examples still matched. With the shared defaults
the error rate fell from 16.00% to 13.57%, with 8 of 11 wake matches unchanged.
The six Hinglish examples
went from 92.86% to 42.86% word error. The clips guided development, so use new
recordings to estimate accuracy on unseen speech. All reference prompts remain
unchanged. These tests use saved audio and do not measure live microphone quality.

| Spoken example | Result |
|---|---|
| “Leo, suno” | Both the Hindi and Roman retries agree. The existing call response handles this after wake. |
| “Uth jao Leo, kaam hai” | The replay recovers “Uth jao kaam hai”. The name is unclear in the recording. The full phrase also works when the name is heard. |
| “Mummy ko call karna hai, yaad dila dena” | The focused pass suggests Mummy. The independent model hears the reminder but struggles with the opening words. Nandi reads the proposed task back before saving it. |
| Water reminder | The recording sounds like “paani pilane” and has no clear interval. The decoders disagree about a negative. Nandi asks for the task and time without sending a command to the agent. |

The optional local model and settings are described in the [speech setup guide](../README.md#speech-recognition).

## Spoken names, numbers and reminder times · 25 December 2026

The English offline Pipecat path can now recheck a missing number even when the
primary speech model reports high confidence. Swift and the installed Hindi Nemotron
model must agree on the interval for this repair. Two recognizers can still agree on
the wrong words. Voice actions still require a readback before execution. Optional
name spellings, controls and examples are in the [setup guide](../README.md#speech-recognition).

| Local replay | Observation |
|---|---|
| Four development recordings of reminders | The plant-watering and bill-payment tasks came through in Hindi with ten-minute intervals. The medicine task kept “tomorrow morning” and the milk task kept “in ten minutes”. These clips are on the training side. |
| Six held-out Hinglish clips | “Kahan ho tum?” and the request for today's news were recovered. Four needed repetition, including both clips with “Leo”, the call to “Mummy” and the recurring water reminder. The previous incorrect negative on the water reminder no longer reached the assistant. |
| Tuned profile, 81 benchmark clips | 11 of 11 wake clips matched. Overall word error rate stayed at 14.96%. The six Hinglish clips still scored 92.86% word error. The Hindi news transcript differs in script from the Roman reference. |
| Shared profile, same 81 clips | 8 of 11 wake clips matched. Overall word error rate stayed at 16.00%. |

The tool now parses the schedule independently of the task. Tests exercise names that
look like dates, years, amounts, clock fractions, mixed Hindi and English numbers,
recipient disagreements and expired clock times. A readback can use approximate Roman
pronunciation while the saved task keeps its script. Speaker and microphone quality
were outside the replay checks. A fresh set with named recipients and exact clock times
is still needed to estimate live performance.

The [Qwen3-ASR 0.6B comparison model](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/export.html)
missed several names and switched languages on short clips. Its temporary download was
removed. The final configuration uses existing local assets. In a separate comparison,
giving the Hindi recognizer example spellings recovered part of “Leo, suno” but left
the command incomplete. The recognizer still asked for a repeat. No personal names
were added to the local settings.

The first tool preview run missed an English request for running programs. The same
request passed by itself. English and Hindi requests for the running app list now use
the existing allow-listed `tasklist` route and require confirmation. The final local
run passed all 139 previews, including 20 Hinglish cases. These measure routing and
arguments without executing desktop commands. The dashboard passed all 19 tests and
the TypeScript check.

The final local Python run passed 1,155 tests with no exclusions. The isolated run
from the lockfile passed 1,154 and skipped the single replay test for the locally
tuned model. Both reported the same two dependency deprecations. These runs include
the in-memory Piper speech tests that were excluded in the earlier rounds.

## Earlier wake and Hinglish follow-up

The English offline Pipecat path now retries short, doubtful speech while asleep. The retry
uses a fixed vocabulary without app names and accepts a configured wake phrase on its own.
The main recognizer still handles ordinary commands. Once awake, Nandi can use the local
[Hindi2Hinglish Swift model](https://huggingface.co/MSpider3/whisper-hindi2hinglish-swift-ct2)
for uncertain turns. The [base Hinglish model](https://huggingface.co/abhishekgautamm/whisper-base-hinglish)
was also tested and is unused at runtime. Both downloads are local assets outside Git.

| Replay on this machine | Result |
|---|---|
| Stock Parakeet with app names, all 36 wake clips | 16 recognized before retry, 26 after retry (72.2%). This set includes training clips. |
| Held-out wake clips | Stock went from 6 to 8 of 11. The tuned profile retained 11 of 11. |
| All 81 clips | Stock word error rate rose from 15.48% to 16.00% with eight requests to repeat. Tuned word error rate fell from 15.30% to 14.96% with five requests to repeat. A repeat counts as an empty transcript. |
| Other speech | The stock retry added no activations across the 70 benchmark clips. This test lacks independent speakers, background TV and room noise. |
| Tuned speech, six held-out Hinglish clips | One correct “Kahan ho tum?”, four requests to repeat and one incorrect negation that suppressed a reminder. Word error rate was 92.86%. Roman spelling variants also affect this metric. |
| Eight difficult recordings | One correct greeting and seven requests to repeat. Names, times and short commands remain difficult. |
| Other 64 benchmark clips, tuned profile | 63 passed through the English path and one needed a repeat. Passing through does not guarantee correct words. |

The [language matcher](../nandi/hinglish.py) handles common Roman Hindi and Devanagari commands.
Tests check filenames, application names, reminder tasks, recurrence and clock times. The original
request stays in history. Mixed voice actions such as opening an app or creating a reminder use
the existing confirmation flow. Speculative speech cannot approve a pending action. Unclear
requests can still be misheard, particularly when the English recognizer is confident.

Conversational questions can use a locally installed Qwen3 4B with the default Qwen 2.5 7B
setup. Model comparison on synthetic prompts showed clearer answers on some questions
and factual errors on others. Switching models took about 12 seconds in cold tests.
The [setup guide](../README.md#speech-recognition) covers controls and installation.

### Verification of the follow-up

| Check | Result |
|---|---|
| Local Python 3.12 environment | 1,103 passed, six deselected, two dependency deprecation warnings |
| Isolated Python 3.12 with shared settings | 1,099 passed and four greeting comparisons failed on the trailing space added by the voice stream. After correcting the comparison, all 73 tests in the affected suites passed, including those four. |
| Dashboard | 19 passed and TypeScript check passed |

The local evaluation passed 131 of 131 routing previews, including 12 Hinglish cases.
These checks exercise tool selection and arguments. Desktop changes and external requests
were disabled. The separate conversational tests used synthetic questions and local models.
The speech tests replayed existing recordings and simulated frames. No microphone or
speaker was opened. Six Piper synthesis tests were excluded. The lock check, whitespace
check, prepublication scan and Pipecat setup check passed.

Before treating Hinglish speech as reliable, measure exact names, times, negations and
task wording on fresh recordings from multiple speakers. Include silence, unrelated speech
and background media. Keep these checks separate from tuning data.

## First round of fixes and evidence

| Area | Change and verification |
|---|---|
| P0 · Voice actions | The voice processor distinguishes a conversational fragment from a turn that already reached a tool. Replaying “Remind me to call Sam” followed by “in ten minutes” left a single timed row and a create followed by an update in the audit log. A separate request still created a second reminder. Completed and already scheduled rows reject stale updates. |
| P0 · Empty responses | A blank agent response can retry once within the step budget before a tool runs. After a write, a blank response returns the existing tool result. The original resignation-letter prompt with local Qwen and the real writer created one nonempty file in a temporary folder, made one call to the simulated editor and returned a reply. Tests cover editor failure after saving. Plain chat asks for clarification and previews reject empty answers. |
| P1 · Evaluations and installation | One local, deterministic Qwen 2.5 7B run passed all 119 previews, including 61 direct decisions and 58 model decisions. The preview registry includes the clock. Separate tests check web tools enabled and disabled. The revised lock installs into an isolated Python 3.12 environment. CI checks the lock, tests and dashboard build. |
| P1 · Files | In temporary folders, both resumes appeared, an unavailable Downloads folder stayed out of scope, and “the one in B” opened only the selected file through a recording stub. Expired and missing choices, compound requests, confirmations and duplicate filenames have regression coverage. |
| Voice recognition | English offline Parakeet checks doubtful speech before routing. A local, optional Whisper tiny detector supplies language scores. On the tuned profile with app names, all eight difficult recordings and six benchmark Hinglish recordings were flagged. One of 64 other benchmark recordings was also flagged, and its transcript differed from the reference. These are replay measurements on one speaker. They measure requests to repeat, not successful translation. |
| Calendar and brief | The weekly fixture returned three dates. Tests cover exclusions, a DST change, all-day and overnight events, the same recurring instance in the brief, and an unavailable calendar. Advanced iCalendar features such as per-instance overrides remain outside this parser. |
| Diagnostics and automation | The Pipecat check reports settings and known asset gaps without opening the microphone. Periodic capability updates explain disabled tools, unavailable vision and disconnected MCP servers. Improvement trials record required metrics and flag missing measurements for review. |

### First verification on Windows

| Profile | Result |
|---|---|
| Existing Python 3.12 environment and local settings | 1,041 passed, 6 deselected, two dependency deprecation warnings |
| Isolated Python 3.12 environment from `uv.lock`, all extras, shared settings | 1,040 passed, 1 expected failure, 6 deselected, the same two warnings |
| Dashboard | 19 passed, TypeScript and production build passed, both generated asset references resolved |
| Repository | Lock check, whitespace check and prepublication scan passed |

The expected failure is the stock wake model with retry off. It recognized 19 of 36 wake recordings against a 70% target. The opt-in second pass met the target on both profiles. It tries a short, low-confidence segment at a different speed while asleep and accepts only a configured wake phrase. These 36 recordings include training examples. Use separate held-out speakers and background samples before considering a default change.

### Repeat the checks

Run `python -m nandi voice --engine pipecat --check` for the non-recording setup report. The check cannot establish microphone quality or load every cached model. Use `NANDI_TEST_PROFILE=defaults` to exclude machine-specific TOML and trial overlays when invoking pytest. Omit the variable for a run with local overrides. Model assets and recordings remain local and are optional for a fresh checkout.

### Limits

Six tests that synthesize speech through Piper were excluded. The voice comparisons used saved recordings and simulated frames. Desktop openers were replaced with recording stubs. No live microphone, speaker, desktop control, external delivery, training or unattended adoption was tested. The first round kept wake retry opt-in. The later wake follow-up enabled the exact-phrase retry by default.

## How Nandi works

1. [The CLI](../nandi/__main__.py) has 25 top-level commands. `start` supervises Pipecat voice. `start --no-voice` supervises the HTTP service. Local chat builds its own assistant. Remote chat and the dashboard's text box go through the service.
2. [Configuration](../nandi/config.py) loads shared TOML, then machine-local overrides, then an optional trial overlay. [Application assembly](../nandi/app.py) connects the backend, SQLite history, long-term memory, tool registry, MCP providers, permissions, audit log and model warmup hooks.
3. [Voice](../nandi/voice_pipecat.py) joins audio transport, speech detection, recognition, speaker checks, wake and interruption logic, the shared orchestrator and speech output. It can merge a continuation when the previous reply has not started playing.
4. [The orchestrator](../nandi/orchestrator/orchestrator.py) resolves pending confirmations first. [The registry](../nandi/tools/registry.py) then tries direct phrase matches, including simplified spoken variants. Other turns can use prior messages, recalled facts, a preliminary web lookup, or model-selected tools. The configured default budget is four agent steps.
5. A selected tool validates its arguments, identifies its action, checks cancellation and requests confirmation where required. The orchestrator records action outcomes separately from conversation history. Direct answers such as screen reading can bypass another model pass.
6. [The background runtime](../nandi/health/runtime.py) coordinates one owner for shared jobs, plus watchdogs for individual processes. It schedules checks, snapshots, usage sampling, diagnosis, cleanup and optional research and improvement. [The dashboard](../nandi/dashboard/server.py) reads local telemetry and relays chat and microphone controls.

### What is available

The Windows registry built with memory and vision has **20 built-in tool objects**. The model sees **20 callable functions with the shared defaults** and **23 with web search enabled**. A tool may expose several functions or only accept direct phrases. MCP can add more at runtime. The registry counts exclude dynamically connected servers.

| User task | Built-in tools | Next useful improvement |
|---|---|---|
| Plan the day | `clock`, `calendar_read`, `morning_brief`, `reminders` | Handle recurring calendar instances and report which brief sources were unavailable. Distinguish untimed notes from scheduled reminders. |
| Find and change files | `file_lookup`, `open_file`, `file_ops`, `write_document` | Reuse one candidate list for find, choose, open and follow-up actions. Preserve the requested folder and ask on ties. |
| Work on the PC | `app_launch`, `app_usage`, `desktop_click`, `system_control`, `screen_read` | Check the destination window or resulting control state where possible. Report when an action was sent but its result could not be verified. |
| Use the internet | `web`, `open_website` | Distinguish a browser launch from retrieval. For recent questions, test that the final answer contains the requested value, source and date. |
| Remember information | `remember`, `recall`, `forget` | Add conflicting-fact and ambiguous-forget tests. Preview the selected fact when multiple candidates are close. |
| Work on code | `command_runner`, `coding_agent` | Show repository, branch, worktree, test result and changed files together. Keep normal coding jobs separate from improvement trials. |

## Measured baseline

| Check | Observed result | What the result covers |
|---|---|---|
| Python 3.12.12 | 1,005 passed, 8 expected failures, 2 unexpected passes, 6 deselected, 2 warnings | The eight expected failures were Hinglish cases. Wake and pause merging passed their current assertions. Six local Piper speech-generation tests were excluded. |
| Dashboard | TypeScript check passed, 19 of 19 tests passed | Includes the historical comparison and sequencer tests. This does not exercise a live browser or microphone. |
| Local Qwen 2.5 7B | 116/117 previews passed, including 59/59 direct decisions and 57/58 model decisions | One temperature-zero run over the [synthetic cases](../evals/tool_calls.jsonl), fixed apps and web tools available. No actions ran. Warm model decision latency was 0.56 s median and 1.22 s at the 90th percentile. |
| Memory | 10/10 expected facts ranked first | FastEmbed, temporary store, ten built-in question pairs. No conclusions about a large personal history. |
| Command inventory | 65 README entries and 83 plan items | Eleven commands returned success in an isolated mock home. The audit counts itself as a twelfth pass. The other 53 README entries required manual checks or were outside its execution list. All 83 plan items were marked manual. |
| Project checks | Prepublication scan passed. Installed package check passed. `uv lock --check --offline` failed. | Local packages are mutually compatible, but a fresh install can differ from this environment. |

The Python run used the repository's temporary test home. That fixture copies the local configuration when present. A separate run forcing `HF_HUB_OFFLINE=1` exposed an assumption in [the simulated download test](../tests/test_tts_engines.py). It expects the original flag to allow a first download. Set the starting flag explicitly in the test and cover both initial states.

### Speech comparison

The same [speech benchmark](../nandi/improve/bench.py) ran twice over existing local recordings. The comparison changes the speech configuration as a whole, including the recognizer model and blank penalty.

| Measure | Shared defaults | Local configuration |
|---|---:|---:|
| Wake phrase matched, 11 held-out clips | 6/11 | 11/11 |
| Word error rate, 81 clips | 15.48% | 15.30% |
| App commands, 8 clips | 31.25% | 28.12% |
| File commands, 6 clips | 8.89% | 4.44% |
| Reminders, 7 clips | 6.35% | 9.52% |
| Hinglish, 6 clips | 100.00% | 103.57% |

Keep the local wake improvements while testing harder examples. Wake detection checks whether a phrase occurs anywhere. Word error rate also counts extra words and can exceed 100%. The benchmark has no other-speaker examples here, so the wake result cannot estimate false activations. A separate replay through the actual phrase gate matched 35/36 clips, including training-side clips. Use the held-out result for comparison.

Seven of the eight separate Hinglish exploration clips produced a different transcript, and one produced none. These are selected difficult cases. Compare an offline multilingual recognizer against the current engine on the same splits. Measure names, numbers, intended action, wrong actions, requests for clarification and latency. When recognition is uncertain, ask the speaker to repeat the request before acting.

## Findings and acceptance tests

### 1. A pause can repeat a completed action

**Reproduced with the real reminder store and simulated Pipecat frames.** Use the frame helpers in [the exploration test](../tests/test_voice_exploration.py) with a temporary SQLite database, a mock backend and a real `RemindersTool`. Send “Remind me to call Sam”, then the generated assistant text and “in ten minutes” in the next context. Deliver no bot-speaking event between the frames.

[The merge logic](../nandi/voice_pipecat.py#L355) rolls back the unspoken conversation and combines the two inputs. [Reminder creation](../nandi/tools/reminders.py#L531) has already saved the first reminder. The second pass saves another. History contains one merged request, but the store contains both an untimed and a timed reminder. Only the timed one has a due time.

**First change.** Track completed actions alongside the turn. When a continuation changes an already-created reminder, update that reminder by ID or ask for clarification. Never replay a completed write just because no audio played. Preserve normal merging for unanswered questions. Test the resulting rows and action log, plus separate cases for a genuine second request, an interruption and a cancelled confirmation.

### 2. Finding a file and opening it use different rules

**Reproduced in temporary folders with a recording opener.** The fixture contained `Documents/A/resume.pdf` and `Documents/B/resume.pdf`. Only Documents was available.

| Request | Observed | Acceptance test |
|---|---|---|
| “Find my resume” | No results. “Find resume” found both. | Try the literal name, then normalize spoken filler if necessary. Both files are discoverable. |
| “Find resume in Downloads” | Returned matches in Documents. | Report the unavailable location and offer to broaden the search. |
| “Open the file resume.pdf” | Selected one result before mentioning the other. | Ask which folder first. “The one in B” must reuse the selection and open exactly one file. |
| “Open the file resume.pdf and then open Calculator” | Treated the rest of the sentence as part of the file name. | Recognize separate intents or ask for clarification. Keep quoted names intact. |

[Lookup](../nandi/tools/file_lookup.py#L124) does a substring scan and falls back to every root if narrowing fails. [Open](../nandi/tools/open_file.py#L124) ranks fuzzy matches and breaks close ties by modification time. Share normalization and location handling first. Expose incomplete searches when time or item limits are hit. Measure search latency on large trees before adding an index.

The same exercise verified directory creation, saving `notes.txt` twice without overwriting the first copy, copying, declining a move, approving a move and declining deletion. Real desktop applications and the Recycle Bin were not exercised.

### 3. A document request can end silently

The only preview miss was `doc-2`, “draft a resignation letter for me and save it”. A full turn with a recording tool stub returned no text and made no call. Repeating it with 1,500 and 3,000 agent tokens gave the same outcome. Ollama reported a normal stop both times. A short thank-you letter reached the writer. These runs do not establish why the model emitted no usable output.

[The agent loop](../nandi/orchestrator/orchestrator.py#L685) can return with neither text nor calls. Add an explicit empty-response outcome. If no action has run, allow one bounded retry or ask for the missing details. If an action already ran, report its stored result. Test blank streams, partial streams, a successful save and a save followed by an editor failure. A blank reply should never count as a successful chat case.

### 4. Calendar recurrence is incomplete

A synthetic calendar with one weekly event and `COUNT=3` produced one event in the month containing all three occurrences. [The parser](../nandi/tools/calendar_read.py#L58) reads start, end and summary, strips time-zone parameters and filters by start date. This also affects the brief. Add recurrence, exclusions, named time zones, all-day events and events spanning midnight. Confirm the calendar and morning brief agree on the same date.

### 5. Startup guidance and readiness can disagree

- [The dashboard's offline hint](../nandi/dashboard/ui/src/presence.ts#L172) suggests `nandi start` for typed chat. That launches voice. Point to `nandi start --no-voice` or `nandi serve` and check the actual service connection.
- [Capability reporting](../nandi/observability/samplers.py#L26) marks every registered tool enabled. Include availability and a reason for an unconfigured calendar, disabled search, missing model or disconnected provider. Reuse these checks in the dashboard and CLI.
- [Legacy readiness](../nandi/voice/factory.py) checks openWakeWord and Piper. The normal supervised path uses Pipecat. Add a diagnostic for the selected pipeline that never opens the microphone. Reject unsupported flag combinations before starting voice. Test that a readiness request always exits.
- [Health checks](../nandi/health/checks.py#L295) cover the resident and heavy models. Add the configured vision model and report the speech assets separately. Distinguish a missing optional asset from an unhealthy core service.

### 6. Reproduce the tested environment before expanding automation

[CI](../.github/workflows/tests.yml) and the installed environment use Pipecat 1.13.0. [The manifest](../pyproject.toml#L27) admits newer releases and the lock contains 1.16.0. The lock still lists a cloud extra and lacks the current system, vision, usage, privacy and dashboard extras. [The installation notes](../requirements.txt) also mention the removed cloud extra. [Package trials](../nandi/improve/trial.py) compare against this lock, so unrelated drift can complicate trial results.

Align the supported Pipecat version, regenerate the lock in a separate change, and verify a clean Python 3.12 installation. Add lock freshness, dashboard checks and a rebuilt-asset comparison to CI. Keep machine-local settings out of the baseline test job and run a separate profile for local speech data.

The [privacy summary](../README.md#privacy) should distinguish normal local inference from model downloads, browser launches, configured MCP servers and package trials. The shared [permissions file](../config/permissions.toml) already enables a time server via `uvx` and includes machine-specific coding paths. Separate portable examples from machine-specific configuration. Show enabled integrations, their first-run requirements, request-text retention and the effective improvement level during setup.

## Recommended order

| Order | Deliverable | Evidence to require |
|---|---|---|
| 1 | Fix duplicate actions and silent replies. | One intended action per merged request, no empty final turn, no duplicate write after a retry. |
| 2 | Align dependencies and improve evaluations. | A clean install passes CI. The [preview registry](../nandi/evals/tool_calls.py#L174) includes the production clock and tests both web modes. Verify outcomes as well as tool arguments. |
| 3 | Make file selection and calendar results predictable. | The temporary-folder examples and recurring-event fixture pass. Ambiguous selections wait for a choice. |
| 4 | Improve multilingual voice and recognition of app names. | Compare on fixed held-out sets, including other speakers and background speech. Track false activations alongside missed wakes and word errors. |
| 5 | Connect readiness, diagnostics and improvement decisions. | A missing capability explains itself. A trial with missing required measurements stays pending review. Show which metrics were measured on both sides. |

The last item matters because [benchmark comparison](../nandi/improve/bench.py#L172) iterates over measurements present in the baseline. A metric absent from both runs cannot flag a regression. Define required measurements for each change type before relying on the aggregate verdict.

## Original review boundaries

The review covered the tracked source inventory, configuration, routing, test suites and targeted functional checks. No application code, dependencies, configuration or model files were intentionally changed. The local model was used for synthetic prompts. Speech checks used existing recordings locally. No microphone session, live desktop action, live web retrieval, coding job, model training, production rollback or autonomous change was initiated. The reported checks do not certify those paths.
