# Nandi

A voice-first, local-first personal AI assistant. See
[IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) for the full architecture and roadmap.

**Status:** Phase 1 (voice-first assistant), Phase 2 (PC control, coding agent, MCP tools),
Phase 3 (self-healing), Phase 4 (research agent) and Phase 6 (self-improvement: Nandi tries
changes in an isolated copy, adopts only what the benchmark proves, and undoes them if real
use gets worse) are built, plus [internet access](#internet-search-news-websites) (web search,
news, reading pages; opt-in) and opening sites in your browser. One command, `nandi start`, starts Nandi with all of them (and
`nandi autostart on` runs it at login): see [Starting Nandi](#starting-nandi). Not started: online
model discovery and trading (Phase 5, deferred: Nandi will later use
your separate trading app). All commands are listed under [Commands](#commands).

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
  `.[control]`, `.[web]` (internet access). Each feature falls back to a simpler built-in version when its extra is missing.
- **Ollama** (optional, for real answers): https://ollama.com. Without it, Nandi
  automatically uses an offline **mock backend** so you can still run the whole pipeline.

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
| `.venv\Scripts\python -m nandi autostart off` / `status` | Stop starting at login / see whether it does. |
| `.venv\Scripts\python -m nandi chat` | Type to Nandi instead, with the same background features. In chat: `/help`, `/clear` (forget this conversation), `/exit`. |
| `.venv\Scripts\python -m nandi voice --engine pipecat` | Voice on its own, not restarted if it crashes (`nandi start` is the usual way). |
| `.venv\Scripts\python -m nandi supervise voice --engine pipecat` | What `nandi start` runs: any Nandi command, restarted if it crashes. |
| `.venv\Scripts\python -m nandi notifier` | Fire reminders on time (toast and beep) when nothing else of Nandi's runs; voice, chat and `serve` already do it. `--speak` also says them aloud. |

**Voice setup and checks**

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m nandi voice-enroll` | Teach Nandi your voice once, so anything you say wakes it. |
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
| `.venv\Scripts\python -m nandi stt status` | How far your speech test and training sets have come: prompts recorded, by kind and by place, and minutes of training speech. |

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
| `uv tool install --python 3.12 aider-chat` | The coding agent Nandi hands coding tasks to. |

## Starting Nandi

```powershell
.venv\Scripts\python -m nandi start            # once, now
.venv\Scripts\python -m nandi autostart on     # every time you log in to Windows
```

That is the only command needed: nothing else has to be started by hand. However Nandi runs
(voice, chat, `serve`), it starts every background feature with it:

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

## Voice (Phase 1b)

Nandi's primary interface. The loop is **wake word → speech-to-text → orchestrator →
text-to-speech**, and it always runs: anything not yet installed falls back to a console
("sim") stage so you can exercise the flow with no microphone or models.

```bash
# Console mode — works right now, no installs, no mic:
python -m nandi voice --sim

# Check which real engines are ready:
python -m nandi voice --check

# Full voice (after installing the stack + models below):
python -m nandi voice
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

Engines (all local/offline): **openWakeWord** (wake word), a speech recogniser (NVIDIA's
**Parakeet** through sherpa-onnx by default, or **faster-whisper**; see
[Speech recognition](#speech-recognition)), and a voice (Kyutai's **Pocket TTS** by default
with the Pipecat engine, or **Kokoro** or **Piper**; see [Nandi's voice](#nandis-voice)). Both run
on the CPU to keep the GPU free for the LLM. The legacy loop speaks with Piper.

**Honest notes:**
- The default wake phrase is **"hey_jarvis"** (a pretrained openWakeWord model). A custom
  **"hey nandi"** phrase needs a small trained model — a later task.
- STT and TTS run on **CPU** by design (6 GB VRAM is reserved for the model).
- Real mic/model behaviour (and exact Piper API across versions) is finalized on *your*
  machine the first time you run `python -m nandi voice` — the sim path is what's verified here.

### Speech recognition

`[voice.stt] engine` picks the recogniser, for the Pipecat engine, the legacy loop and
`nandi bench` alike. Measured on the recorded clips in `data/bench/speech` (CPU, i7-10870H),
scored against what was actually said:

| engine | model | words wrong | wait after you stop |
|---|---|---|---|
| `sherpa-offline` (default) | Parakeet TDT 0.6B v2, with `hotwords = "Nandi"` | 1.7% | ~0.6 s |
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
  look-alikes such as "Andy". Add other names it
  mishears, comma separated; `hotwords_score` (default 1.5) sets how hard (too high inserts
  them where they weren't said).
- **App names**: `hotwords_apps = true` (the default) also listens harder for the name of
  every app Nandi can open (its app index and nicknames such as "vs code"), so "open Claude"
  isn't heard as "open clawed". The list is read afresh for each sentence, so an app you
  install is covered from the next sentence on. On "open <app>" for all 143 apps on this PC
  it opened 131 right, against 128 with only the name as a hotword, with your recorded clips unchanged
  (1.7%). Names unlike any English word (Ollama, PyCharm) still slip; give those a nickname
  in `[apps.allow]` in `config/permissions.toml`.
- **Hindi and Hinglish**: these English models write Hindi words as the nearest English.
  NVIDIA's multilingual Nemotron 3.5 streaming model (`language = "auto"`) does understand
  Hindi, but in a test it also wrote Indian-accented *English* in Devanagari, which Nandi's
  phrase matching can't use yet.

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
- **Read exactly what it says.** If you fluff a word, press `r`: a training take must match
  its text, or it teaches the wrong thing.
- **Best first**: the order leans on what session 1 got wrong: calling Nandi, Hinglish and
  app names come up most, numbers least, and about a third of other prompts start with
  "Hey Nandi", "Okay Nandi" and so on. Numbers are written as words, as Parakeet writes them.
- **How much**: `nandi stt status` counts minutes of speech (not the silence around it). About
  20 minutes (roughly 400 takes, four sessions) is enough to try a first tuning; 45 is a
  good amount. Do sessions in different places, as with the test set.
- **Saved** under `[stt] train_dir` (`data/stt/train/<session>/`), the same layout as the
  test set. `nandi bench` never reads it. Like all of `data/`, it's kept out of git.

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
Teach it your voice once (about a minute: you read six short lines, in English and Hindi):

```powershell
.venv\Scripts\python -m nandi voice-enroll
```

From then on, each thing the mic hears while Nandi is asleep is compared with your voice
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
you; this keeps that to a single reply, where it used to keep Nandi talking to the TV.) A
wake phrase in someone else's voice ("Hey Nandi" from a guest) lets anyone talk, as before.

Nandi answers you whenever you speak, which you won't want while you're talking to someone else
or on a call. Say **"go to sleep"** (or "stop listening", "so jao"): Nandi goes back to sleep,
and only a wake phrase ("Hey Nandi") wakes it again, which also turns voice wake back on.

`--check` records a few takes and prints each score (from 0 = a different voice to 1 = yours).
Try it with your own voice, someone else's, or a video playing:

```powershell
.venv\Scripts\python -m nandi voice-enroll --check
```

Settings in `[voice]`:
- `voice_wake`: `"auto"` turns it on once you've enrolled; `"off"` disables it.
- `voice_wake_threshold` (default 0.68): lower it if Nandi misses you, raise it if others wake it.
  In real use the TV and other background speech scored 0.50-0.65 against an enrolled voice,
  and its owner 0.71-0.88 when heard clearly. Check yours with `--check`, or with `nandi bench`
  (the wake suite) once other people's clips are in `data/bench/others`.
- `voice_follow_ups` (default `"yours"`): who Nandi listens to once your voice has woken it.
  `"yours"` = only you, `"anyone"` = everyone heard while it is awake.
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

Nandi routes a request to a tool before falling back to the model. Three safe tools ship now
(all read-only or write only to Nandi's own data — no confirmation needed):

| Tool          | Say                                            | Notes                                   |
|---------------|------------------------------------------------|-----------------------------------------|
| Reminders     | "remind me to call mom in 10 minutes" / "remind me to take vitamins every day at 9am" / "list my reminders" / "snooze for 30 minutes" / "mark reminder 3 done" / "cancel the reminder about rent" | Stored locally; a notifier fires them when due (see below). Understands dates like "next friday at 4"; repeating reminders reschedule themselves. |
| File lookup   | "find file budget.xlsx"                        | Searches **only** dirs in `permissions.toml` (deny-by-default). |
| Calendar read | "what's on my calendar today"                  | Reads a local `.ics` set in `[calendar] ics_path`. |
| Remember      | "remember that my sister's birthday is June 3" | Saves a fact to long-term memory.       |
| Recall        | "what do you know about my sister"             | Retrieves saved facts.                  |
| Forget        | "forget that my car is a blue Honda"           | Deletes the best-matching fact and says which one. |

To let file lookup search a folder, edit `config/permissions.toml`:

```toml
[filesystem]
allow_read = ["C:/Users/you/Documents"]
```

Routing is deterministic (keyword matching) so it works offline and the model can never
trigger a tool on its own — only what *you* say can.

## PC control (Phase 2)

| Tool           | Say                                              | Gate (`config/permissions.toml`)          |
|----------------|--------------------------------------------------|-------------------------------------------|
| App launch     | "open notepad" / "launch calculator"             | Only names in `[apps.allow]`              |
| Command runner | "run command git status" / "execute ipconfig"    | Only prefixes in `[commands] allow`; **always confirmed** |
| File ops       | "create folder drafts", "copy a.txt to archive", "move / rename a.txt to b.txt", "delete old.txt" | Only inside `[filesystem] allow_write`; move & delete **confirmed** |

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
and it expires after `[tools] confirm_timeout_secs` (default 60s).

**Safety rules enforced in code:** nothing is overwritten (copy/move refuse an existing
destination); delete sends to the **Recycle Bin** (needs `pip install -e ".[control]"`);
commands run without a shell, so pipes/redirects/`&&` are rejected; an allowed root folder
can't itself be moved or deleted.

**Audit log:** every tool action — asked, confirmed, cancelled, refused, run or failed — is
recorded in the `audit_log` table of `data/nandi.db` (and the JSON log).

## Internet: search, news, websites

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

`evals/tool_calls.jsonl` holds 70 things a user might say and the tool Nandi should pick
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
you asked), so it is **off until you set `[research] enabled = true`**. (The only other part
of Nandi that goes online is [internet access](#internet-search-news-websites), also off until
you turn it on.) When it's on:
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
   process it started) and is tried again later.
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
| stt | Your speech test set (`nandi stt record`) through the speech recogniser as configured (`[voice.stt]`). Word error rate (overall, and by kind of speech in the report), and speed. |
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

## Layout

```
nandi/
  config.py          # loads config/nandi.toml (+ optional nandi.local.toml, + NANDI_CONFIG_EXTRA)
  logging_setup.py   # console + JSON file logs (with trace ids)
  models/            # ModelBackend interface: ollama | mock; failover between them
  memory/            # short-term (conversation) + long-term (vector) memory + embedders
  orchestrator/      # routing + confirmation flow + context assembly + model call
  tools/             # reminders, files, calendar, memory, app launch, commands, file ops, coding agent,
                     # web search / news / page reading and opening sites (web.py)
  evals/             # tool-calling eval runner (cases live in evals/tool_calls.jsonl)
  audit.py           # action audit log (SQLite)
  observability/     # OpenTelemetry tracing into a local SQLite store; metrics from spans
  health/            # health checks, monitor, watchdog, idle review, background owner,
                     # `nandi start` / `autostart` / `supervise`, `nandi health/status`
  scheduler/         # reminder notifier, notifications, APScheduler jobs
  mcp_client/        # MCP servers' tools behind the permission gate; `nandi mcp`
  research/          # Phase 4: guarded fetcher, release/feed watchers, proposals; `nandi research`
  improve/           # Phase 6: benchmark, candidates, trials, switchover/undo, probation; `nandi improve`
  voice/             # wake word / STT / TTS engines + the voice loop (+ console sim)
  service/           # HTTP wrapper around the orchestrator
  client/            # text REPL
config/              # nandi.toml, permissions.toml
evals/               # eval cases
tests/               # unit tests (run offline, on mock/scripted backends)
```

## Tests

```bash
python -m pytest        # needs pip install -e ".[dev]"
```

## Config highlights (`config/nandi.toml`)

- `[models] default` / `fallback` — `ollama` or `mock`; falls back automatically, and back
  to Ollama as soon as it answers (`[models.ollama] retry_secs`); a local Ollama that isn't
  running at start is started (`start_if_down`, `start_wait_secs`).
- `[models.ollama] num_ctx` — the resident model's context window (8192: the tool list alone is
  ~2.4k tokens, and a web search plus a page overflowed Ollama's default 4096).
- `[models.heavy]` — the bigger local model for "think hard" turns and diagnosis, how long it
  stays loaded, its context size.
- `[memory] context_turns` — how many recent turns feed back as context.

- `[tools]` — confirmation timeout, command timeout and working directory.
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
