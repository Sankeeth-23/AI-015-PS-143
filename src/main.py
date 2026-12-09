"""Command-line entry point for the EPF ledger engine."""

from typing import Sequence

from src.services.command_processor import run_cli


def main(argv: Sequence[str] | None = None) -> int:
    """Run the provisional command CSV and return a process exit status."""
    return run_cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
