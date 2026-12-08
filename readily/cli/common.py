"""What the command groups share: the options they repeat, and how progress is shown."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from readily import wiring


def comma_list(text: str) -> list[str]:
    """ "Q1, Q2,Q3" -> ["Q1", "Q2", "Q3"]"""
    return [part.strip() for part in text.split(",") if part.strip()]


def parts(text: str) -> tuple[str, ...]:
    """The parts named after --decide, or a message that lists the ones there are."""
    try:
        return wiring.parts_from(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def add_pin(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--pin", type=comma_list, default=[], metavar="NUMBERS", help="comma-separated policy numbers to read in full for every question")


def add_extras(parser: argparse.ArgumentParser) -> None:
    """`--decide` alone switches on the three uses of the decision model; `--decide second,sentences` names the parts."""
    parser.add_argument(
        "--decide",
        dest="parts",
        nargs="?",
        type=parts,
        const=",".join(wiring.DECIDES),
        default=(),
        metavar="PARTS",
        help="switch on extras: rank, second, conflict (the decision model; all three when given alone) or sentences (search by the sentence, no model)",
    )


def only_file(given: Path | None, folder: Path, pattern: str) -> Path:
    """The file named, or the single one in a folder."""
    if given:
        return given
    found = sorted(folder.glob(pattern))
    if len(found) != 1:
        raise SystemExit(f"{folder} holds {len(found)} files matching {pattern}; name the one to use")
    return found[0]


def progress(line: str) -> None:
    """One line that is written over as work goes on. It goes to stderr, so piped output stays clean."""
    print(f"\r{line}   ", end="", file=sys.stderr, flush=True)


def progress_done() -> None:
    print(file=sys.stderr)
