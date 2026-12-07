"""Command line boundary used by the Pelagia Server Tauri application."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .runtime import DesktopRuntimeError, RuntimeConfig, RuntimeSupervisor


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage a fixed local Pelagia desktop runtime.")
    parser.add_argument("--config", required=True, type=Path, help="absolute runtime JSON config")
    parser.add_argument("--state-directory", type=Path, help="must match state_directory in the config")
    parser.add_argument("--json", action="store_true", help="emit JSON (the default output format)")
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("preflight")
    subcommands.add_parser("status")
    subcommands.add_parser("start")
    subcommands.add_parser("serve", help="internal persistent runtime supervisor")
    drain = subcommands.add_parser("drain")
    drain.add_argument("--reason", default="desktop runtime drain")
    stop = subcommands.add_parser("stop")
    stop.add_argument("--force", action="store_true")
    stop.add_argument("--drain-seconds", type=float, default=60.0)
    logs = subcommands.add_parser("logs")
    logs.add_argument("--service")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    try:
        config = RuntimeConfig.load(args.config, state_directory=args.state_directory)
        supervisor = RuntimeSupervisor(config)
        if args.command == "preflight":
            result = supervisor.preflight()
        elif args.command == "status":
            result = supervisor.status()
        elif args.command == "start":
            result = supervisor.start()
        elif args.command == "serve":
            result = supervisor.serve()
        elif args.command == "drain":
            result = supervisor.drain(reason=args.reason)
        elif args.command == "stop":
            result = supervisor.stop(force=args.force, drain_seconds=args.drain_seconds)
        else:
            path = supervisor.log_directory / (f"{args.service}.log" if args.service else "")
            result = {"log_directory": str(supervisor.log_directory), "log": str(path) if args.service else None}
        print(json.dumps(result, sort_keys=True))
        if args.command == "preflight" and not result.get("ready"):
            raise SystemExit(2)
    except DesktopRuntimeError as exc:
        print(json.dumps({"error": str(exc)}, sort_keys=True), file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
