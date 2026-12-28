"""Nandi command-line entry point.

    python -m nandi start           # start Nandi: voice, with every background feature, kept running
    python -m nandi start --no-voice  # ...without the microphone (chat with: nandi chat --remote)
    python -m nandi autostart on    # start Nandi when you log in to Windows (off | status)
    python -m nandi chat            # text chat (in-process, streaming)
    python -m nandi chat --remote http://127.0.0.1:8765
    python -m nandi serve           # run the core HTTP service
    python -m nandi supervise serve # ...and restart it if it crashes
    python -m nandi health          # run the health checks now
    python -m nandi status          # recent metrics, errors, health
    python -m nandi snapshot list   # known-good snapshots (create | show | restore)
    python -m nandi diagnose        # what's wrong and how to fix it (list | show | fix)
    python -m nandi research        # updates to what Nandi is built on (run | show | apply ...)
    python -m nandi improve         # what Nandi tried, adopted, proposes (run | show | adopt ...)
    python -m nandi bench           # measure Nandi's quality and speed (record | compare)
    python -m nandi stt record      # read prompts for the speech test set (--train | --wake | status | review | train)
    python -m nandi mcp             # MCP servers and their tools (what Nandi may use)
    python -m nandi version
"""

from __future__ import annotations

import argparse

from . import __version__
from .config import load_config
from .logging_setup import setup_logging
from . import privacy


def _init_logging(config, service: str = "nandi", live: bool = False, tracing: bool = True) -> None:
    """Logging, and (``tracing``) telemetry; ``live`` also feeds the dashboard (long-running
    processes only)."""
    setup_logging(
        level=config.get("logging", "level", default="INFO"),
        log_dir=config.resolve_path(config.get("logging", "dir", default="logs")),
        console_level=config.get("logging", "console_level", default="WARNING"),
    )
    if not tracing:
        return
    from .observability import setup_observability

    try:
        setup_observability(config, service_name=service, live=live)
    except Exception:  # noqa: BLE001 - telemetry problems must never stop Nandi starting
        import logging

        logging.getLogger("nandi").exception("observability setup failed; continuing without it")


def _build_notifier_tts(config):
    """A TTS engine for spoken reminders: real Piper if ready, else console."""
    try:
        from .voice.tts_piper import PiperTTS
        tts = PiperTTS(voice_path=config.get("voice", "tts", "voice_path", default=""))
        if tts.available():
            return tts
    except Exception:  # noqa: BLE001
        pass
    from .voice.textsim import ConsoleTTS
    return ConsoleTTS()


def main(argv: list[str] | None = None) -> int:
    """Run a Nandi command. A supervised Nandi that shuts down to apply a self-improvement exits
    with ``RESTART_EXIT``, so the supervisor switches over and starts it again."""
    from .improve.restart import RESTART_EXIT, restart_requested

    try:
        code = _main(argv)
    except privacy.PrivacyError as exc:
        print(f"Privacy check failed: {exc}")
        return 2
    except KeyboardInterrupt:
        if not restart_requested():
            raise
        code = 0
    return RESTART_EXIT if restart_requested() else code


# Commands that keep running (and hold Nandi's packages open): a waiting self-improvement
# switch is made before they start, when no supervisor does it for them.
_RUNTIMES = ("serve", "voice", "notifier", "chat")
# What `nandi start` keeps running: voice with everything, or (--no-voice) the service.
START_VOICE = ["voice", "--engine", "pipecat"]
START_NO_VOICE = ["serve"]


def _main(argv: list[str] | None = None) -> int:
    import sys

    parser = argparse.ArgumentParser(prog="nandi", description="Nandi - voice-first local assistant")
    sub = parser.add_subparsers(dest="command")

    p_start = sub.add_parser(
        "start", help="start Nandi: voice with every background feature, restarted if it crashes",
        description="Starts Nandi the usual way: Pipecat voice, with self-healing, research, "
                    "self-improvement and reminders running in the background, restarted if it "
                    "crashes. --no-voice runs the same without the microphone (the local service; "
                    "chat with: nandi chat --remote http://127.0.0.1:8765).")
    p_start.add_argument("--no-voice", action="store_true",
                         help="no microphone: run the local service with the background features")

    p_auto = sub.add_parser("autostart", help="start Nandi when you log in to Windows (on | off | status)")
    p_auto.add_argument("action", nargs="?", choices=["on", "off", "status"], default="status")
    p_auto.add_argument("--no-voice", action="store_true",
                        help="on: start without the microphone (nandi start --no-voice)")

    p_chat = sub.add_parser("chat", help="text chat with Nandi")
    p_chat.add_argument("--session", default=None, help="conversation session name")
    p_chat.add_argument("--remote", default=None, help="URL of a running Nandi service")

    p_serve = sub.add_parser("serve", help="run the core HTTP service")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)

    p_voice = sub.add_parser("voice", help="run the voice loop (wake word, STT, TTS)")
    p_voice.add_argument("--engine", choices=["legacy", "pipecat"], default="legacy",
                         help="voice engine: legacy (hand-rolled) or pipecat (new pipeline, needs the 3.12 venv)")
    p_voice.add_argument("--sim", action="store_true", help="legacy only: console mode, no mic/models")
    p_voice.add_argument("--real", action="store_true", help="legacy only: force real engines")
    p_voice.add_argument("--check", action="store_true", help="report selected engine readiness and exit")
    p_voice.add_argument("--keep-turns", action="store_true",
                         help="pipecat only: keep your turns this run for nandi stt review "
                              "(always: [stt] keep_turns = true)")

    p_echo = sub.add_parser("echo-check",
                            help="Pipecat voice: check Nandi doesn't hear itself on the speakers")
    p_echo.add_argument("--no-aec", action="store_true",
                        help="control run with echo cancellation and mic mute off")

    p_enroll = sub.add_parser("voice-enroll",
                              help="Pipecat voice: teach Nandi your voice for follow-ups and optional voice wake")
    p_enroll.add_argument("--check", action="store_true",
                          help="score a few takes against your saved voice profile")

    p_notifier = sub.add_parser("notifier", help="fire reminders at their due time (always-on)")
    p_notifier.add_argument("--speak", action="store_true", help="also speak reminders aloud (needs a Piper voice)")
    p_notifier.add_argument("--interval", type=int, default=None, help="poll interval in seconds")

    p_eval = sub.add_parser("eval", help="score tool-calling accuracy of one or more Ollama models")
    p_eval.add_argument("--models", default=None, help="comma-separated Ollama models (default: the configured one)")
    p_eval.add_argument("--cases", default=None, help="path to a .jsonl case file (default: evals/tool_calls.jsonl)")
    p_eval.add_argument("--category", default=None, help="only run this category")
    p_eval.add_argument("--limit", type=int, default=None, help="only run the first N cases")
    p_eval.add_argument("--show-passes", action="store_true", help="list passing cases too")
    p_eval.add_argument("--no-think", action="store_true", help="turn off reasoning for models that have it (qwen3)")

    sub.add_parser("health", help="run Nandi's health checks now (exit code 1 if any fail)")

    p_brief = sub.add_parser("brief", help="your personal morning brief or local priorities")
    p_brief.add_argument("--session", default=None, help="conversation session name")
    brief_mode = p_brief.add_mutually_exclusive_group()
    brief_mode.add_argument("--focus", action="store_true", help="what needs attention now")
    brief_mode.add_argument("--unfinished", action="store_true", help="open tasks across saved projects")

    p_usage = sub.add_parser("usage", help="which apps you used and for how long (today, last week, ...)")
    p_usage.add_argument("period", nargs="*", help="today (default), yesterday, this week, last 7 days, monday, ...")
    p_usage.add_argument("--app", help="just this app, e.g. chrome")
    p_usage.add_argument("--clear", action="store_true", help="delete everything recorded (asks first)")
    p_usage.add_argument("--yes", action="store_true", help="with --clear: don't ask")

    p_status = sub.add_parser("status", help="recent metrics, errors and health results")
    p_status.add_argument("--window", type=float, default=60, help="minutes to look back (default 60)")

    p_snap = sub.add_parser("snapshot", help="known-good snapshots of config and data, and rollback")
    snap_sub = p_snap.add_subparsers(dest="snap_command")
    snap_sub.add_parser("list", help="list snapshots, newest first")
    p_snap_create = snap_sub.add_parser("create", help="health check, then snapshot config and data")
    p_snap_create.add_argument("--label", default="manual")
    p_snap_show = snap_sub.add_parser("show", help="details of one snapshot, and what changed since")
    p_snap_show.add_argument("id")
    p_snap_restore = snap_sub.add_parser("restore", help="put a snapshot back (asks first)")
    p_snap_restore.add_argument("id")
    p_snap_restore.add_argument("--only", choices=["config", "data"], default=None,
                                help="restore only the config files or only the database")
    p_snap_restore.add_argument("--yes", action="store_true", help="don't ask for confirmation")

    sub.add_parser("mcp", help="start the configured MCP servers and list their tools and what Nandi may do")

    p_res = sub.add_parser(
        "research", help="research agent: updates to what Nandi is built on, as proposals (list | run | show | apply | done | dismiss)",
        description="nandi research [list] [--all]  |  nandi research run  |  nandi research show <id>  |  "
                    "nandi research apply <id>  (code change -> coding agent, after you approve)  |  "
                    "nandi research done <id>  |  nandi research dismiss <id>")
    p_res.add_argument("action", nargs="?", choices=["list", "run", "show", "apply", "done", "dismiss"],
                       default="list")
    p_res.add_argument("id", nargs="?", type=int, help="proposal number (show / apply / done / dismiss)")
    p_res.add_argument("--all", action="store_true", help="list: include closed and not-relevant ones")
    p_res.add_argument("--yes", action="store_true", help="apply: don't ask for confirmation")

    p_imp = sub.add_parser(
        "improve", help="self-improvement: what Nandi tried, adopted and proposes (list | run | show | adopt | rollback ...)",
        description="nandi improve [list] [--all]  |  run  |  show <id>  |  adopt <id>  |  dismiss <id>  |  "
                    "rollback <id>  |  switchover  |  cases  |  review [<case id> --tool T --arg k=v | --skip]")
    p_imp.add_argument("action", nargs="?", default="list",
                       choices=["list", "run", "show", "adopt", "dismiss", "rollback", "switchover",
                                "cases", "review"])
    p_imp.add_argument("id", nargs="?", type=int, help="candidate number (or case number for review)")
    p_imp.add_argument("--all", action="store_true", help="list: include rejected, kept and undone")
    p_imp.add_argument("--yes", action="store_true", help="adopt / rollback: don't ask for confirmation")
    p_imp.add_argument("--tool", default=None, help="review: the tool Nandi should have used (or none)")
    p_imp.add_argument("--arg", action="append", default=[], help="review: key=value the tool should get")
    p_imp.add_argument("--skip", action="store_true", help="review: drop this case")

    p_bench = sub.add_parser(
        "bench", help="measure Nandi's quality and speed (run | record | compare)",
        description="nandi bench [run] [--suite tools ...]  |  nandi bench record (= nandi stt record)  |  "
                    "nandi bench compare <before.json> <after.json>")
    p_bench.add_argument("action", nargs="?", default="run", choices=["run", "record", "compare"])
    p_bench.add_argument("paths", nargs="*", help="compare: two result files")
    p_bench.add_argument("--suite", action="append", default=None,
                         choices=["tools", "reply", "stt", "wake", "memory"], help="only this suite (repeatable)")
    p_bench.add_argument("--json", default=None, help="where to save the result")
    p_bench.add_argument("--quiet", action="store_true", help="no progress or report")
    p_bench.add_argument("--count", type=int, default=None, help="record: how many sentences")

    p_stt = sub.add_parser(
        "stt", help="tune speech recognition to your voice: record takes, see progress, review "
                    "kept conversation turns, train (record | status | review | train)",
        description="nandi stt record [--train | --wake] [--count N]  |  nandi stt status  |  "
                    "nandi stt review  |  nandi stt train [--dry-run [--from DIR]] [--epochs N] [--batch N] [--no-trial]")
    p_stt.add_argument("action", nargs="?", default="status", choices=["record", "status", "review", "train"])
    p_stt.add_argument("--count", type=int, default=None,
                       help="record: prompts in this session (default 50, or 100 with --train)")
    p_stt.add_argument("--train", action="store_true",
                       help="record: the training set, hands-free (never scored by nandi bench)")
    p_stt.add_argument("--wake", action="store_true",
                       help="record: \"Hey Nandi\" on its own, said many ways, hands-free (36 takes, "
                            "about 3 minutes): teaches the recogniser the name as you say it")
    p_stt.add_argument("--dry-run", action="store_true",
                       help="train: train, convert and score, then delete the model (Nandi unchanged)")
    p_stt.add_argument("--from", dest="source", default=None,
                       help="train --dry-run: take the takes from this folder of sessions")
    p_stt.add_argument("--epochs", type=int, default=None, help="train: passes over the takes")
    p_stt.add_argument("--batch", type=int, default=None, help="train: takes per step (GPU memory)")
    p_stt.add_argument("--no-trial", action="store_true",
                       help="train: if it's better, don't hand it to self-improvement; say how to switch")

    p_diag = sub.add_parser(
        "diagnose", help="diagnose recent failures: likely cause and fix (run | list | show | fix)",
        description="nandi diagnose [run]  |  nandi diagnose list  |  nandi diagnose show <id>  |  "
                    "nandi diagnose fix <id>  (hands a proposed code fix to the coding agent, after you approve)")
    p_diag.add_argument("action", nargs="?", choices=["run", "list", "show", "fix"], default="run")
    p_diag.add_argument("id", nargs="?", type=int, help="diagnosis number (show / fix)")
    p_diag.add_argument("--window", type=float, default=None, help="minutes to look back (run; default 60)")
    p_diag.add_argument("--yes", action="store_true", help="fix: don't ask for confirmation")

    p_sup = sub.add_parser("supervise", help="run a Nandi command and restart it if it crashes",
                           description="e.g. nandi supervise serve | nandi supervise voice --engine pipecat")
    p_sup.add_argument("nandi_args", nargs=argparse.REMAINDER, help="the nandi command to keep running")

    p_dash = sub.add_parser(
        "dashboard", help="open the local monitoring dashboard in your browser",
        description="Runs the monitoring page on http://127.0.0.1 (its own process, so it works while "
                    "Nandi is stopped) and opens it, signed in. It only reads Nandi's data, except what "
                    "you type to Nandi and the mic mute. Running it again while it runs just opens the "
                    "browser.")
    p_dash.add_argument("--port", type=int, default=None, help="port (default [dashboard] port, 8766)")
    p_dash.add_argument("--no-browser", action="store_true", help="print the link instead of opening it")

    p_mic = sub.add_parser(
        "mic", help="mute or unmute the microphone of the running voice (on | off | status)",
        description="off: Nandi hears nothing (its mic audio is replaced with silence) until you turn it "
                    "on again; it stays muted across restarts. Works while voice runs, or sets how the "
                    "next voice run starts. The dashboard has the same switch.")
    p_mic.add_argument("action", choices=["on", "off", "status"])

    p_audit = sub.add_parser(
        "audit", help="list every documented function and exercise the safe ones (defect register)",
        description="Reads the README commands tables and the plan checklist, runs the read-only "
                    "commands with the mock backend ([improve] and [research] off), and skips "
                    "anything that acts on the PC. Prints markdown; --json saves the rows.")
    p_audit.add_argument("--json", default=None, help="save the register as JSON here")
    p_audit.add_argument("--markdown", default=None, help="save the register as markdown here")
    p_audit.add_argument("--no-run", action="store_true", help="only list the functions, run nothing")
    p_audit.add_argument("--timeout", type=float, default=60.0, help="seconds per command (default 60)")

    phase1 = sub.add_parser("phase1", help="compare local models on synthetic assistant tasks")
    phase1.add_argument("--models", help="comma-separated installed local Ollama model names")
    phase1.add_argument("--with-holdout", action="store_true", help="also score the separate Phase 2 cases")
    model = sub.add_parser("model", help="inspect local Nandi-Core training prerequisites")
    model.add_argument("action", choices=("check",))
    model.add_argument("--probe-gpu", action="store_true", help="test a small synthetic CUDA gradient")
    sub.add_parser("privacy", help="show effective local-only policy and retention settings")
    sub.add_parser("version", help="print version")

    args = parser.parse_args(argv)

    if args.command in (None, "version") and getattr(args, "command", None) != "chat":
        if args.command == "version":
            print(f"nandi {__version__}")
            return 0
        if args.command is None:
            parser.print_help()
            return 0

    config = load_config()
    local_only = config.get("privacy", "local_only")
    if local_only:
        privacy.check_command(args)
        privacy.activate(config)
    if args.command == "phase1":
        from .evals import phase1
        return phase1.main(config, args.models, with_holdout=args.with_holdout)
    if args.command == "model":
        from .models import readiness
        return readiness.main(config, probe_gpu=args.probe_gpu)
    if args.command == "privacy":
        print("\n".join(privacy.report(config)))
        return 0
    if args.command == "voice":
        if sum((args.real, args.sim, args.check)) > 1:
            p_voice.error("choose only one of --real, --sim and --check")
        if args.engine == "pipecat" and (args.real or args.sim):
            p_voice.error("--real and --sim require --engine legacy")
        if args.keep_turns and (args.engine != "pipecat" or args.check):
            p_voice.error("--keep-turns requires a live Pipecat session")
        if args.engine == "pipecat" and args.check:
            from .voice.factory import pipecat_readiness
            from .mcp_client import servers_from_config
            from .improve.cycle import improve_enabled, improve_level
            details, issues = pipecat_readiness(config)
            print("Pipecat configuration check (no microphone or model started)")
            for detail in details:
                print(detail)
            servers, problems = servers_from_config(config)
            print("Configured MCP servers:", ", ".join(s.name for s in servers) or "none")
            if any(s.command in ("uvx", "npx") for s in servers):
                print("First launch may download MCP packages.")
            if problems:
                print("MCP configuration needs attention. Run nandi mcp for details.")
            for section, key in (("web", "enabled"), ("research", "enabled"),
                                 ("dashboard", "keep_request_text"), ("stt", "keep_turns"),
                                 ("stt", "keep_turns_owner_only")):
                print(f"{section}.{key} = {config.get(section, key, default=False)}")
            print(f"Self-improvement enabled = {improve_enabled(config)}, level = {improve_level(config)}")
            for issue in issues:
                print(f"Unavailable: {issue}")
            return int(bool(issues))
    if local_only and args.command in _RUNTIMES:
        print("[local-only mode: internet and external actions blocked]", flush=True)
    service = args.command
    if args.command == "voice":
        service = f"voice-{args.engine}"
    # The dashboard and `nandi mic` are tools, not Nandi: they don't trace themselves or count as a Nandi process.
    _init_logging(config, service=f"nandi-{service}", live=args.command in _RUNTIMES,
                  tracing=args.command not in ("dashboard", "mic", "audit"))
    # Perform any waiting switchover BEFORE acquiring runtime or voice locks, so a re-exec
    # after a code change does not deadlock against the parent's own locks.
    if not local_only and args.command in _RUNTIMES and not getattr(args, "remote", None):
        from .improve.restart import supervised

        if not supervised():
            from .improve.adopt import startup_switchover
            from .scheduler.notify import deliver

            rerun = startup_switchover(config, list(sys.argv[1:] if argv is None else argv), deliver)
            if rerun is not None:
                return rerun
    # Nor do they run Nandi: a self-improvement switch needn't wait for them.
    if args.command not in ("supervise", "start", "autostart", "dashboard", "mic", "audit"):
        from .improve.adopt import register_runtime

        register_runtime(config)   # a self-improvement switch waits while Nandi runs
    if (args.command == "voice" and not args.check and not args.sim
            and not _hold_voice(config)):
        # Exit 0: a supervisor (nandi start) takes it as a clean stop, not a crash to retry.
        return 0
    session = getattr(args, "session", None) or config.get("app", "default_session", default="default")

    if args.command == "start":
        from .health.owner import hold_instance

        if not hold_instance(config, "start"):
            print("Nandi is already running (started at login, or in another window).")
            return 0
        return _supervise(config, START_NO_VOICE if args.no_voice else START_VOICE)

    if args.command == "autostart":
        from .health import autostart

        # The shortcut runs `nandi start` (supervised: restarted if it crashes, and switched over
        # to adopted improvements), never the bare voice or service command.
        return autostart.command(args.action, ["start", "--no-voice"] if args.no_voice else ["start"])

    if args.command == "chat":
        from .client import run_text_chat

        if args.remote:   # the service runs the background features
            run_text_chat(session=session, remote=args.remote)
            return 0
        from .health import start_self_healing
        from .scheduler import start_reminder_notifier

        # Chat gets what voice gets: reminders, self-healing, research, self-improvement.
        notifier = start_reminder_notifier(config)
        healing = start_self_healing(config, notifier)
        try:
            run_text_chat(session=session)
        finally:
            healing.stop()
            notifier.stop()
        return 0

    if args.command == "serve":
        from .app import build_orchestrator
        from .health import start_self_healing
        from .scheduler import start_reminder_notifier
        from .service import serve

        orch = build_orchestrator(config)
        notifier = start_reminder_notifier(config)
        healing = start_self_healing(config, notifier)
        import threading

        # Load the model now, as voice does, so the first request isn't the slow one (the
        # dashboard's first chat took 18 s on 2026-12-16 with the model unloaded). In the
        # background: the service answers meanwhile (a request just waits for the load).
        threading.Thread(target=orch.warmup, name="nandi-warmup", daemon=True).start()
        try:
            serve(orch, host=args.host, port=args.port, monitor=healing.monitor)
        finally:
            healing.stop()
            notifier.stop()
            orch.close()
        return 0

    if args.command == "voice" and args.engine == "pipecat":
        from .health import start_self_healing
        from .scheduler import set_speaker, start_reminder_notifier
        from .voice_pipecat import VoiceAnnouncer, run_pipecat_voice

        # Reminders and finished background jobs are spoken through the voice pipeline.
        announcer = VoiceAnnouncer()
        set_speaker(announcer.speak)
        notifier = start_reminder_notifier(config)
        healing = start_self_healing(config, notifier)
        try:
            run_pipecat_voice(config, announcer, keep_turns=args.keep_turns)
        except ImportError as exc:
            print("Pipecat/voice deps aren't in this interpreter "
                  f"({exc}).\nRun it from the 3.12 venv:\n"
                  "  .venv\\Scripts\\python -m nandi voice --engine pipecat")
            return 1
        finally:
            healing.stop()
            notifier.stop()
        return 0

    if args.command == "voice":
        from .voice import build_voice, voice_status

        if args.check:
            status = voice_status(config)
            print("voice engine readiness:")
            for key in ("wake", "stt", "tts"):
                state = "ready" if status.get(key) else "not ready -> console fallback"
                print(f"  {key}: {state}")
            return 0

        from .app import build_orchestrator
        from .health import start_self_healing
        from .scheduler import set_speaker, start_reminder_notifier

        orch = build_orchestrator(config)
        mode = "sim" if args.sim else ("real" if args.real else "auto")
        loop = build_voice(config, orch, mode=mode)
        set_speaker(loop.tts.speak)  # reminders and finished background jobs
        notifier = start_reminder_notifier(config)
        healing = start_self_healing(config, notifier)
        try:
            loop.run()
        finally:
            healing.stop()
            notifier.stop()
            orch.close()
        return 0

    if args.command == "audit":
        from pathlib import Path

        from .system_audit import run_audit
        return run_audit(Path(__file__).resolve().parent.parent, json_path=args.json,
                         markdown_path=args.markdown, run=not args.no_run, timeout=args.timeout)

    if args.command == "mic":
        from .voice.control import mic_command
        return mic_command(config, args.action)

    if args.command == "dashboard":
        from .dashboard import run_dashboard
        return run_dashboard(config, port=args.port, open_browser=not args.no_browser)

    if args.command == "health":
        from .health.cli import run_health
        return run_health(config)

    if args.command == "brief":
        from .tools.morning_brief import run_brief_cli
        return run_brief_cli(config, session=session, focus=args.focus, unfinished=args.unfinished)

    if args.command == "usage":
        from .usage.cli import run_usage
        return run_usage(config, args.period, app=args.app, clear=args.clear, yes=args.yes)

    if args.command == "status":
        from .health.cli import print_status
        return print_status(config, window_mins=args.window)

    if args.command == "snapshot":
        from .health import cli as health_cli

        sc = args.snap_command or "list"
        if sc == "list":
            return health_cli.snapshot_list(config)
        if sc == "create":
            return health_cli.snapshot_create(config, label=args.label)
        if sc == "show":
            return health_cli.snapshot_show(config, args.id)
        return health_cli.snapshot_restore(config, args.id, only=args.only, yes=args.yes)

    if args.command == "supervise":
        nandi_args = [a for a in args.nandi_args if a != "--"]
        if not nandi_args or nandi_args[0] in ("supervise", "start", "autostart", "version", "health",
                                           "status"):
            print("usage: nandi supervise <command> [args]   e.g. nandi supervise serve")
            return 2
        return _supervise(config, nandi_args)

    if args.command == "research":
        from .research import cli as research_cli
        if args.action in ("show", "apply", "done", "dismiss") and args.id is None:
            print(f"nandi research {args.action} needs a proposal number (see: nandi research list)")
            return 2
        if args.action == "run":
            return research_cli.research_run(config)
        if args.action == "show":
            return research_cli.research_show(config, args.id)
        if args.action == "apply":
            return research_cli.research_apply(config, args.id, yes=args.yes)
        if args.action in ("done", "dismiss"):
            return research_cli.research_mark(config, args.id,
                                              "done" if args.action == "done" else "dismissed")
        return research_cli.research_list(config, include_all=args.all)

    if args.command == "improve":
        from .improve import cli as improve_cli

        if args.action in ("show", "adopt", "dismiss", "rollback") and args.id is None:
            print(f"nandi improve {args.action} needs a candidate number (see: nandi improve list)")
            return 2
        if args.action == "run":
            return improve_cli.improve_run(config)
        if args.action == "show":
            return improve_cli.improve_show(config, args.id)
        if args.action == "adopt":
            return improve_cli.improve_adopt(config, args.id, yes=args.yes)
        if args.action == "dismiss":
            return improve_cli.improve_dismiss(config, args.id)
        if args.action == "rollback":
            return improve_cli.improve_rollback(config, args.id, yes=args.yes)
        if args.action == "switchover":
            return improve_cli.improve_switchover(config)
        if args.action == "cases":
            return improve_cli.improve_cases(config)
        if args.action == "review":
            return improve_cli.improve_review(config, args.id, tool=args.tool, args=args.arg,
                                              skip=args.skip)
        return improve_cli.improve_list(config, include_all=args.all)

    if args.command == "bench":
        from .improve.cli import bench_command
        return bench_command(config, args.action, args.paths, args.suite, args.json, args.quiet,
                             args.count)

    if args.command == "stt":
        from .stt import record as stt_record

        if args.action == "record":
            if args.wake:
                if args.train:
                    print("--wake and --train are separate sessions: choose one.")
                    return 2
                from .stt.wake import record_session as record_wake
                return record_wake(config, args.count)
            return stt_record.record_session(config, args.count, train=args.train)
        if args.action == "review":
            from .stt.turns import review
            return review(config)
        if args.action == "train":
            from .stt.train import train as stt_train
            return stt_train(config, dry_run=args.dry_run, source=args.source, epochs=args.epochs,
                             batch=args.batch, trial=not args.no_trial)
        return stt_record.status(config)

    if args.command == "mcp":
        from .mcp_client.cli import list_servers
        return list_servers(config)

    if args.command == "echo-check":
        from .voice.echo_check import run_echo_check
        return run_echo_check(config, no_aec=args.no_aec)

    if args.command == "voice-enroll":
        from .voice.enroll import run_enroll
        return run_enroll(config, check=args.check)

    if args.command == "diagnose":
        from .health import cli as health_cli

        if args.action in ("show", "fix") and args.id is None:
            print(f"usage: nandi diagnose {args.action} <id>   (ids: nandi diagnose list)")
            return 2
        if args.action == "list":
            return health_cli.diagnose_list(config)
        if args.action == "show":
            return health_cli.diagnose_show(config, args.id)
        if args.action == "fix":
            return health_cli.diagnose_fix(config, args.id, yes=args.yes)
        return health_cli.diagnose_run(config, window_mins=args.window)

    if args.command == "eval":
        from .evals.tool_calls import main as eval_main
        return eval_main(
            config,
            models=[m.strip() for m in args.models.split(",") if m.strip()] if args.models else None,
            cases_path=args.cases, category=args.category, limit=args.limit,
            show_passes=args.show_passes, think=False if args.no_think else None,
        )

    if args.command == "notifier":
        from .scheduler import ReminderNotifier
        from .tools.reminders import ReminderStore

        from .health import start_self_healing

        tts = _build_notifier_tts(config) if args.speak else None
        store = ReminderStore(config.resolve_path(config.get("memory", "db_path", default="data/nandi.db")))
        poll = args.interval or int(config.get("reminders", "poll_seconds", default=15))
        print(f"Nandi reminder notifier running (every {poll}s). Press Ctrl+C to stop.")
        notifier = ReminderNotifier(store, poll_seconds=poll, tts=tts)
        healing = start_self_healing(config, notifier)
        try:
            notifier.run_forever()
        finally:
            healing.stop()
            store.close()
        print("notifier stopped.")
        return 0

    parser.print_help()
    return 0


def _hold_voice(config) -> bool:
    """One voice at a time: two would both hear you and both answer."""
    from .health.owner import hold_instance

    if hold_instance(config, "voice"):
        return True
    print("Nandi's voice is already running (started at login, or in another window). "
          "Type to it with: python -m nandi chat")
    return False


def _supervise(config, nandi_args: list[str]) -> int:
    """Run ``nandi <nandi_args>`` and keep it running: restarted when it crashes (after undoing a
    self-improvement in probation, or restoring the known-good config, if it keeps crashing),
    and switched over to adopted self-improvements between runs."""
    from .health.supervisor import supervise
    from .scheduler import deliver

    w = lambda key, default: config.get("watchdog", key, default=default)  # noqa: E731
    rollback = None
    if (config.get("snapshots", "enabled", default=True)
            and config.get("snapshots", "auto_rollback_config", default=True)):
        from .health.snapshots import SnapshotManager

        snapshots = SnapshotManager.from_config(config)

        def rollback():
            done = snapshots.rollback_config()
            if done is None:
                return None
            good, files = done
            return f"restored {', '.join(files)} from known-good snapshot {good.id} ({good.when})"

    from .improve.adopt import has_pending, rollback_in_probation, switchover

    config_rollback = rollback

    def rollback():
        # A crash loop right after Nandi adopted a change: undo that change first.
        undone = rollback_in_probation(config, "Nandi kept crashing after it was adopted")
        if undone:
            return f"undid a recent self-improvement ({undone})"
        return config_rollback() if config_rollback is not None else None

    def before_start():
        # Self-improvement: switch over a waiting change while Nandi is stopped.
        if has_pending(config):
            result = switchover(config, notify=deliver, wait_secs=60)
            if result.waiting:
                print(f"Self-improvement: {result.waiting}", flush=True)

    on_give_up = None
    if config.get("diagnosis", "enabled", default=True):
        from .health.diagnosis import Diagnoser
        from .observability import telemetry_store

        def on_give_up(code: int, stderr: str):
            from .health.snapshots import SnapshotManager

            snaps = (SnapshotManager.from_config(config)
                     if config.get("snapshots", "enabled", default=True) else None)
            d = Diagnoser.from_config(config, store=telemetry_store(), snapshots=snaps).diagnose(
                f"crash loop: nandi {' '.join(nandi_args)} exited with code {code}",
                extra={"exit_code": code, "command": f"nandi {' '.join(nandi_args)}",
                       "stderr": stderr[-3000:]})
            return f"Likely cause: {d.headline()} Details: python -m nandi diagnose show {d.id}"

    return supervise(nandi_args, max_restarts=int(w("max_restarts", 5)),
                     window_secs=float(w("restart_window_mins", 10)) * 60, notify=deliver,
                     rollback=None if config.get("privacy", "local_only") else rollback,
                     on_give_up=on_give_up,
                     before_start=None if config.get("privacy", "local_only") else before_start)


if __name__ == "__main__":
    raise SystemExit(main())
