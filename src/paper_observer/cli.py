"""本地 CLI：serve / run-once / schedule。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from paper_observer.config.loader import load_config, setup_logging


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="paper_observer")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="Start read-only observation page")
    serve.add_argument("--config", default="config/local.yaml")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)

    run_once = sub.add_parser("run-once", help="Run one detection cycle")
    run_once.add_argument("--config", default="config/local.yaml")
    run_once.add_argument("--fixtures-dir", default=None)

    schedule = sub.add_parser("schedule", help="Poll on configured cadence")
    schedule.add_argument("--config", default="config/local.yaml")
    return parser


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    args = _build_parser().parse_args(argv)

    try:
        config = load_config(args.config)
    except Exception as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if args.command == "run-once":
        from paper_observer.scheduler.runner import run_once

        fixtures = Path(args.fixtures_dir) if args.fixtures_dir else None
        try:
            n = run_once(config, fixtures_dir=fixtures)
        except Exception as exc:
            print(f"run-once error: {exc}", file=sys.stderr)
            return 3
        print(f"inserted={n}")
        return 0

    if args.command == "schedule":
        from paper_observer.scheduler.runner import schedule_loop
        from paper_observer.scheduler.lock import SchedulerLock

        try:
            with SchedulerLock(config.scheduler_lock_path):
                schedule_loop(config)
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            return 4
        return 0

    if args.command == "serve":
        host = args.host or config.bind_host
        port = args.port or config.bind_port
        if host != "127.0.0.1":
            print("bind host must be 127.0.0.1", file=sys.stderr)
            return 2
        # US3 将接入 Flask；此处先做绑定校验入口
        from paper_observer.observation.app import create_app, run_app

        app = create_app(config)
        run_app(app, host=host, port=port)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
