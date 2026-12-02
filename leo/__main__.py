"""Leo command-line entry point.

    python -m leo chat            # text chat (in-process, streaming)
    python -m leo chat --remote http://127.0.0.1:8765
    python -m leo serve           # run the core HTTP service
    python -m leo supervise serve # ...and restart it if it crashes
    python -m leo health          # run the health checks now
    python -m leo status          # recent metrics, errors, health
    python -m leo snapshot list   # known-good snapshots (create | show | restore)
    python -m leo diagnose        # what's wrong and how to fix it (list | show | fix)
    python -m leo mcp             # MCP servers and their tools (what Leo may use)
    python -m leo version
"""

from __future__ import annotations

import argparse

from . import __version__
from .config import load_config
from .logging_setup import setup_logging


def _init_logging(config, service: str = "leo") -> None:
    setup_logging(
        level=config.get("logging", "level", default="INFO"),
        log_dir=config.resolve_path(config.get("logging", "dir", default="logs")),
        console_level=config.get("logging", "console_level", default="WARNING"),
    )
    from .observability import setup_observability

    try:
        setup_observability(config, service_name=service)
    except Exception:  # noqa: BLE001 - telemetry problems must never stop Leo starting
        import logging

        logging.getLogger("leo").exception("observability setup failed; continuing without it")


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
    parser = argparse.ArgumentParser(prog="leo", description="Leo - voice-first local assistant")
    sub = parser.add_subparsers(dest="command")

    p_chat = sub.add_parser("chat", help="text chat with Leo")
    p_chat.add_argument("--session", default=None, help="conversation session name")
    p_chat.add_argument("--remote", default=None, help="URL of a running Leo service")

    p_serve = sub.add_parser("serve", help="run the core HTTP service")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)

    p_voice = sub.add_parser("voice", help="run the voice loop (wake word, STT, TTS)")
    p_voice.add_argument("--engine", choices=["legacy", "pipecat"], default="legacy",
                         help="voice engine: legacy (hand-rolled) or pipecat (new pipeline, needs the 3.12 venv)")
    p_voice.add_argument("--sim", action="store_true", help="legacy only: console mode, no mic/models")
    p_voice.add_argument("--real", action="store_true", help="legacy only: force real engines")
    p_voice.add_argument("--check", action="store_true", help="legacy only: report engine readiness and exit")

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

    sub.add_parser("health", help="run Leo's health checks now (exit code 1 if any fail)")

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

    sub.add_parser("mcp", help="start the configured MCP servers and list their tools and what Leo may do")

    p_diag = sub.add_parser(
        "diagnose", help="diagnose recent failures: likely cause and fix (run | list | show | fix)",
        description="leo diagnose [run]  |  leo diagnose list  |  leo diagnose show <id>  |  "
                    "leo diagnose fix <id>  (hands a proposed code fix to the coding agent, after you approve)")
    p_diag.add_argument("action", nargs="?", choices=["run", "list", "show", "fix"], default="run")
    p_diag.add_argument("id", nargs="?", type=int, help="diagnosis number (show / fix)")
    p_diag.add_argument("--window", type=float, default=None, help="minutes to look back (run; default 60)")
    p_diag.add_argument("--yes", action="store_true", help="fix: don't ask for confirmation")

    p_sup = sub.add_parser("supervise", help="run a Leo command and restart it if it crashes",
                           description="e.g. leo supervise serve | leo supervise voice --engine pipecat")
    p_sup.add_argument("leo_args", nargs=argparse.REMAINDER, help="the leo command to keep running")

    sub.add_parser("version", help="print version")

    args = parser.parse_args(argv)

    if args.command in (None, "version") and getattr(args, "command", None) != "chat":
        if args.command == "version":
            print(f"leo {__version__}")
            return 0
        if args.command is None:
            parser.print_help()
            return 0

    config = load_config()
    service = args.command
    if args.command == "voice":
        service = f"voice-{args.engine}"
    _init_logging(config, service=f"leo-{service}")
    session = getattr(args, "session", None) or config.get("app", "default_session", default="default")

    if args.command == "chat":
        from .client import run_text_chat
        run_text_chat(session=session, remote=args.remote)
        return 0

    if args.command == "serve":
        from .app import build_orchestrator
        from .health import start_self_healing
        from .scheduler import start_reminder_notifier
        from .service import serve

        orch = build_orchestrator(config)
        notifier = start_reminder_notifier(config)
        healing = start_self_healing(config, notifier)
        try:
            serve(orch, host=args.host, port=args.port, monitor=healing.monitor)
        finally:
            healing.stop()
            notifier.stop()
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
            run_pipecat_voice(config, announcer)
        except ImportError as exc:
            print("Pipecat/voice deps aren't in this interpreter "
                  f"({exc}).\nRun it from the 3.12 venv:\n"
                  "  .venv\\Scripts\\python -m leo voice --engine pipecat")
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
        return 0

    if args.command == "health":
        from .health.cli import run_health
        return run_health(config)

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
        from .health.supervisor import supervise
        from .scheduler import deliver

        leo_args = [a for a in args.leo_args if a != "--"]
        if not leo_args or leo_args[0] in ("supervise", "version", "health", "status"):
            print("usage: leo supervise <command> [args]   e.g. leo supervise serve")
            return 2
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

        on_give_up = None
        if config.get("diagnosis", "enabled", default=True):
            from .health.diagnosis import Diagnoser
            from .observability import telemetry_store

            def on_give_up(code: int, stderr: str):
                from .health.snapshots import SnapshotManager

                snaps = (SnapshotManager.from_config(config)
                         if config.get("snapshots", "enabled", default=True) else None)
                d = Diagnoser.from_config(config, store=telemetry_store(), snapshots=snaps).diagnose(
                    f"crash loop: leo {' '.join(leo_args)} exited with code {code}",
                    extra={"exit_code": code, "command": f"leo {' '.join(leo_args)}",
                           "stderr": stderr[-3000:]})
                return f"Likely cause: {d.headline()} Details: python -m leo diagnose show {d.id}"

        return supervise(leo_args, max_restarts=int(w("max_restarts", 5)),
                         window_secs=float(w("restart_window_mins", 10)) * 60, notify=deliver,
                         rollback=rollback, on_give_up=on_give_up)

    if args.command == "mcp":
        from .mcp_client.cli import list_servers
        return list_servers(config)

    if args.command == "diagnose":
        from .health import cli as health_cli

        if args.action in ("show", "fix") and args.id is None:
            print(f"usage: leo diagnose {args.action} <id>   (ids: leo diagnose list)")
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
        store = ReminderStore(config.resolve_path(config.get("memory", "db_path", default="data/leo.db")))
        poll = args.interval or int(config.get("reminders", "poll_seconds", default=15))
        print(f"Leo reminder notifier running (every {poll}s). Press Ctrl+C to stop.")
        notifier = ReminderNotifier(store, poll_seconds=poll, tts=tts)
        healing = start_self_healing(config, notifier)
        try:
            notifier.run_forever()
        finally:
            healing.stop()
        print("notifier stopped.")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
