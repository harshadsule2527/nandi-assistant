"""Leo command-line entry point.

    python -m leo chat            # text chat (in-process, streaming)
    python -m leo chat --remote http://127.0.0.1:8765
    python -m leo serve           # run the core HTTP service
    python -m leo version
"""

from __future__ import annotations

import argparse

from . import __version__
from .config import load_config
from .logging_setup import setup_logging


def _init_logging(config) -> None:
    setup_logging(
        level=config.get("logging", "level", default="INFO"),
        log_dir=config.resolve_path(config.get("logging", "dir", default="logs")),
        console_level=config.get("logging", "console_level", default="WARNING"),
    )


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
    _init_logging(config)
    session = getattr(args, "session", None) or config.get("app", "default_session", default="default")

    if args.command == "chat":
        from .client import run_text_chat
        run_text_chat(session=session, remote=args.remote)
        return 0

    if args.command == "serve":
        from .app import build_orchestrator
        from .scheduler import start_reminder_notifier
        from .service import serve

        orch = build_orchestrator(config)
        notifier = start_reminder_notifier(config)
        try:
            serve(orch, host=args.host, port=args.port)
        finally:
            notifier.stop()
        return 0

    if args.command == "voice" and args.engine == "pipecat":
        from .scheduler import set_speaker, start_reminder_notifier
        from .voice_pipecat import VoiceAnnouncer, run_pipecat_voice

        # Reminders and finished background jobs are spoken through the voice pipeline.
        announcer = VoiceAnnouncer()
        set_speaker(announcer.speak)
        notifier = start_reminder_notifier(config)
        try:
            run_pipecat_voice(config, announcer)
        except ImportError as exc:
            print("Pipecat/voice deps aren't in this interpreter "
                  f"({exc}).\nRun it from the 3.12 venv:\n"
                  "  .venv\\Scripts\\python -m leo voice --engine pipecat")
            return 1
        finally:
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
        from .scheduler import set_speaker, start_reminder_notifier

        orch = build_orchestrator(config)
        mode = "sim" if args.sim else ("real" if args.real else "auto")
        loop = build_voice(config, orch, mode=mode)
        set_speaker(loop.tts.speak)  # reminders and finished background jobs
        notifier = start_reminder_notifier(config)
        try:
            loop.run()
        finally:
            notifier.stop()
        return 0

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

        tts = _build_notifier_tts(config) if args.speak else None
        store = ReminderStore(config.resolve_path(config.get("memory", "db_path", default="data/leo.db")))
        poll = args.interval or int(config.get("reminders", "poll_seconds", default=15))
        print(f"Leo reminder notifier running (every {poll}s). Press Ctrl+C to stop.")
        ReminderNotifier(store, poll_seconds=poll, tts=tts).run_forever()
        print("notifier stopped.")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
