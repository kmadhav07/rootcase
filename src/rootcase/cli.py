"""The rootcase command. It only reads a case: no network, no key, no changes."""

import argparse
import sys
from pathlib import Path

from rootcase.replay import load_case, printable, render
from rootcase.report import render_detection, render_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rootcase")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, show, text in (
        ("replay", render, "show what a sealed case holds, without judging it"),
        ("detect", render_detection, "say if customers were hurt, and since when"),
        ("report", render_report, "say what happened in a sealed case, and why"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("folder", type=Path, help="for example cases/case-001")
        command.set_defaults(show=show)
    arguments = parser.parse_args(argv)

    try:
        text = arguments.show(load_case(arguments.folder))
    except (OSError, ValueError, OverflowError) as error:
        print(f"error: {printable(str(error))}", file=sys.stderr)
        return 1
    # Always UTF-8, so the output is the same whatever the terminal is set to.
    sys.stdout.buffer.write(f"{text}\n".encode())
    return 0
