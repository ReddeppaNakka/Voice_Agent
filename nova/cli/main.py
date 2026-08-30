"""NOVA command line interface.

    nova                         voice conversation (VAD, local TTS)
    nova --text                  text REPL (no microphone needed)
    nova --say "what time is it" one text query, then exit
    nova --ui                    desktop UI (needs PySide6)
    nova --mode meeting          start in a mode
    nova --diagnostics           health + latency report
    nova --config                print the effective configuration as YAML
    nova --index ~/Documents     index a folder for local RAG
    nova --mock                  run with mock engines (no hardware/models)

Legacy flags from voice_agent.py keep working: --model, --whisper, --lang,
--duration, --threshold, --no-tts, --once.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from nova import __version__
from nova.agent.agent_state import AGENT_MODES


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nova", description="NOVA — your voice. your data. your agent.")
    p.add_argument("--version", action="version", version=f"NOVA {__version__}")
    # legacy-compatible flags
    p.add_argument("--model", help="Ollama model name (default: mistral)")
    p.add_argument("--whisper", help="Whisper size: tiny/base/small/medium/large")
    p.add_argument("--lang", help="Language code for STT/TTS, or 'auto'")
    p.add_argument("--duration", type=float, help="Fixed recording length in seconds (default: stop on silence)")
    p.add_argument("--threshold", type=float, help="Silence RMS threshold for VAD")
    p.add_argument("--no-tts", action="store_true", help="Print replies only, don't speak them")
    p.add_argument("--once", action="store_true", help="Single exchange, then exit")
    # new
    p.add_argument("--mode", choices=AGENT_MODES, help="Agent mode")
    p.add_argument("--text", action="store_true", help="Text REPL instead of the microphone")
    p.add_argument("--say", metavar="TEXT", help="Handle one text request and exit")
    p.add_argument("--ui", action="store_true", help="Launch the desktop UI")
    p.add_argument("--wake-word", action="store_true", help="Enable wake-word passive mode")
    p.add_argument("--online", action="store_true", help="Enable optional online tools for this run")
    p.add_argument("--tts", help="TTS engine: piper/pyttsx3/sapi/mock/none")
    p.add_argument("--config-file", help="Path to config.yaml")
    p.add_argument("--config", action="store_true", help="Print effective configuration and exit")
    p.add_argument("--diagnostics", action="store_true", help="Print system status and exit")
    p.add_argument("--list-tools", action="store_true", help="List registered tools and exit")
    p.add_argument("--index", metavar="DIR", help="Index a folder of documents for local RAG and exit")
    p.add_argument("--new-plugin", metavar="NAME", help="Scaffold a plugin in the plugins folder and exit")
    p.add_argument("--mock", action="store_true", help="Use mock engines (no hardware, models or network)")
    p.add_argument("--verbose", "-v", action="store_true")
    return p


def overrides_from_args(args: argparse.Namespace) -> dict[str, Any]:
    o: dict[str, Any] = {}
    if args.model:
        o.setdefault("llm", {})["model"] = args.model
    if args.whisper:
        o.setdefault("whisper", {})["model"] = args.whisper
    if args.lang:
        o.setdefault("whisper", {})["language"] = args.lang
    if args.threshold is not None:
        o.setdefault("vad", {})["threshold"] = args.threshold
    if args.no_tts:
        o.setdefault("tts", {})["engine"] = "none"
    elif args.tts:
        o.setdefault("tts", {})["engine"] = args.tts
    if args.mode:
        o["mode"] = args.mode
    if args.wake_word:
        o.setdefault("wake_word", {})["enabled"] = True
    if args.online:
        o.setdefault("online", {})["enabled"] = True
    if args.verbose:
        o.setdefault("logging", {})["level"] = "DEBUG"
    return o


def _print_response(resp) -> None:  # noqa: ANN001
    if resp is None:
        print("(heard nothing, try again)")
        return
    if resp.text:
        print(f"AI: {resp.text}\n")


def run_text_repl(app, once_text: str | None = None) -> int:  # noqa: ANN001
    from nova.security.confirmation import stdin_handler

    c = app.container
    c.confirmations.set_handler(stdin_handler)
    orch = c.orchestrator
    if once_text:
        _print_response(orch.handle_text(once_text, voice=False))
        return 0
    print(f"NOVA text mode | mode={orch.mode} | model={c.config.llm.model} | type 'exit' to quit\n")
    while True:
        try:
            text = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        resp = orch.handle_text(text, voice=False)
        _print_response(resp)
        if resp.exit:
            break
    return 0


def run_voice(app, args: argparse.Namespace) -> int:  # noqa: ANN001
    from nova.agent.confirmation import VoiceConfirmationHandler
    from nova.agent.events import EventType

    c = app.container
    c.confirmations.set_handler(VoiceConfirmationHandler(c))
    c.events.subscribe(lambda e: print(f"You: {e.payload.get('text', '')}"), EventType.TRANSCRIPT)
    c.events.subscribe(lambda e: print("Speak now... (pause to finish)"), EventType.LISTENING)
    c.events.subscribe(lambda e: print(f"[!] {e.payload.get('message', '')}", file=sys.stderr), EventType.ERROR)
    orch = c.orchestrator
    print(f"\nNOVA | mode={orch.mode} | model={c.config.llm.model} | whisper={c.config.whisper.model} | say 'exit' to stop\n")
    try:
        orch.run_voice_loop(once=args.once, fixed_duration=args.duration, on_response=_print_response)
    except KeyboardInterrupt:
        print("\nInterrupted. Goodbye!")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from nova.app.main import build_application

    if args.config:
        from nova.app.config import dump_example_yaml, load_config

        import yaml

        cfg = load_config(config_file=args.config_file, overrides=overrides_from_args(args))
        print(yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False) if not args.mock else dump_example_yaml())
        return 0

    app = build_application(overrides_from_args(args), config_file=args.config_file, mock=args.mock)
    try:
        report = app.preflight()
        for note in report.notes:
            print(f"[i] {note}")
        for issue in report.issues:
            print(f"[!] {issue}", file=sys.stderr)

        if args.new_plugin:
            from nova.plugins.loader import scaffold_plugin

            path = scaffold_plugin(app.config.paths.plugins_dir, args.new_plugin)
            print(f"Plugin scaffold created at {path}")
            return 0
        if args.list_tools:
            print(app.container.tools.describe())
            return 0
        if args.index:
            target = Path(args.index).expanduser()
            summary = app.container.rag.index_path(target) if target.is_file() else app.container.rag.index_all() if not args.index else app.container.rag.index_directory(target)
            print(summary)
            return 0
        if args.diagnostics:
            app.start_services()
            print(app.container.diagnostics.render())
            print("\nTools:\n" + app.container.tools.describe())
            print(f"\n{app.container.online.mode_label()}")
            return 0

        app.install_signal_handlers()
        app.start_services()
        if args.ui:
            from nova.ui.desktop.app import launch_ui

            return launch_ui(app.container)
        if args.say:
            return run_text_repl(app, once_text=args.say)
        if args.text:
            return run_text_repl(app)
        if report.issues and any("Speech recognition" in i or "Microphone" in i for i in report.issues):
            print("Falling back to text mode (use --text to skip this check).", file=sys.stderr)
            return run_text_repl(app)
        return run_voice(app, args)
    finally:
        app.shutdown()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
