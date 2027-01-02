"""Command-line entry point: ``python -m app.main``."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from app.config import load_config
from app.core.constants import APP_NAME


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=APP_NAME)
    parser.add_argument("--demo", action="store_true", help="use the separate demo database")
    parser.add_argument("--data-dir", help="keep all data in this folder")
    parser.add_argument(
        "--reset-pin", action="store_true", help="remove a forgotten PIN, keeping all data"
    )
    args = parser.parse_args(argv)
    config = load_config(data_dir=args.data_dir, demo_mode=True if args.demo else None)

    from app.application import run  # Qt is slow to import, so --help should not need it.

    return run(config, reset_pin=args.reset_pin)


if __name__ == "__main__":
    raise SystemExit(main())
