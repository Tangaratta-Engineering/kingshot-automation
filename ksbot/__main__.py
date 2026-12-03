"""CLI entry point: python -m ksbot [--live] [--observe-only] [--once] [--config config.yml] [--verbose]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ksbot.config import ConfigError, load_config

EPILOG = """\
modes:
  (default)       DRY-RUN: runs the task logic, logs "would tap" and saves annotated shots; no taps.
  --live          really taps the game (through the allowlist gate). Prints a loud banner.
  --observe-only  screenshots and reading only; records queue/auto-join times; no gate, no taps.

exit codes:
  0    finished normally (--once done, or STOP file found)
  2    usage or config error (bad flags, --live with --observe-only, invalid config.yml)
  3    preflight failed (device unreachable, screen not 720x1280, BlueStacks proxy set)
  4    gave up waiting for another bot instance (scheduling.lock_wait_minutes, default 20)
  130  interrupted with Ctrl+C

stop the bot by creating a file named STOP in the project folder.

only one instance taps at a time (ksbot.lock): a second live / dry-run process queues, and runs
its cycle in between the first one's cycles. --observe-only never waits.
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m ksbot",
        description="Kingshot construction / auto-join bot (dry-run unless --live).",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--live", action="store_true", help="really tap the game (default is dry-run)")
    p.add_argument("--observe-only", action="store_true", help="read-only: no tasks, no taps, even simulated")
    p.add_argument("--once", action="store_true", help="run one cycle and exit")
    p.add_argument("--config", default="config.yml", help="path to config.yml (default: %(default)s)")
    p.add_argument("--verbose", action="store_true", help="DEBUG logging")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.live and args.observe_only:
        parser.error("--live and --observe-only cannot be combined")  # exits with code 2
    try:
        config = load_config(Path(args.config))
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    from ksbot.runner import build_runner, setup_logging

    setup_logging(config, args.verbose)
    runner = build_runner(config, live=args.live, observe_only=args.observe_only)
    return runner.run(once=args.once)


if __name__ == "__main__":
    sys.exit(main())
