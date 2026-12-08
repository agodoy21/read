"""The command line.

    uv run python -m readily load data/policies
    uv run python -m readily search "hospice election within 24 hours"
    uv run python -m readily serve

Each group of commands lives in its own module and registers itself here: `library` (the policies and
the web pages), `reviews` (forms and Guides) and `measuring` (answer keys, trials, the second reader).
A handler reads its arguments, calls one function and prints. The work itself lives in the package
that owns it. `python -m readily --help` lists every command.
"""

from __future__ import annotations

import argparse

from readily.cli import library, measuring, reviews
from readily.config import DATABASE, load_keys
from readily.infra.store import Store


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="readily", description="Check a regulator's requirements against a plan's policies.")
    parser.add_argument("--db", default=str(DATABASE), help="database file")
    commands = parser.add_subparsers(dest="command", required=True)
    for group in (library, reviews, measuring):
        group.register(commands)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    load_keys()  # once, for every command: keys live in .env and nowhere else
    args.handler(args, Store(args.db))
