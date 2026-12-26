"""Replay a sealed case: show what was captured, without judging it."""

import argparse
import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from rootcase.case import (
    Case,
    Evidence,
    Impact,
    Manifest,
    NotMeasured,
    UnmeasuredCase,
)


def check[T](where: str, validate: Callable[[Any], T], data: object) -> T:
    """Validate data, or raise one short message that says where the problem is."""
    try:
        return validate(data)
    except ValidationError as error:
        first = error.errors()[0]
        field = "".join(f"{part}." for part in first["loc"]).rstrip(".")
        parts = [where, field, first["msg"]]
        raise ValueError(": ".join(part for part in parts if part)) from error


def has_status(data: bytes) -> bool:
    """Only an impact that was not measured has a status."""
    try:
        return "status" in dict(json.loads(data))
    except (ValueError, TypeError, RecursionError):
        return False  # Not an object at all. Checking it as an Impact says so.


def load_case(folder: Path) -> Case:
    """Read the three files of a case. Nothing else in or near the folder is opened."""
    manifest = (folder / "manifest.json").read_bytes()
    # Split bytes, not text: text would also split on characters inside a log message.
    lines = (folder / "evidence.jsonl").read_bytes().splitlines()
    impact = (folder / "impact.json").read_bytes()
    kinds = (NotMeasured, UnmeasuredCase) if has_status(impact) else (Impact, Case)
    impact_kind, case_kind = kinds
    parts = {
        "manifest": check("manifest.json", Manifest.model_validate_json, manifest),
        "evidence": [
            check(f"evidence.jsonl line {number}", Evidence.model_validate_json, line)
            for number, line in enumerate(lines, start=1)
        ],
        "impact": check("impact.json", impact_kind.model_validate_json, impact),
    }
    return check("case", case_kind.model_validate, parts)


def render_impact(impact: Impact | NotMeasured) -> list[str]:
    if isinstance(impact, NotMeasured):
        return [f"Impact: not measured. {impact.reason}"]
    lines = [f"Impact as of {utc(impact.as_of)}", f"  Counted: {impact.cohort_rule}"]
    for state, currencies in impact.counts.items():
        amounts = ", ".join(f"{count} {name}" for name, count in currencies.items())
        lines.append(f"  {state:<24} {amounts}")
    if not impact.counts:
        lines.append("  no orders counted")
    return lines


def utc(moment: datetime) -> str:
    text = moment.astimezone(UTC).isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")


def printable(line: str) -> str:
    """Captured text is data: it must not control the terminal or start a new line."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in line)


def render(case: Case) -> str:
    manifest = case.manifest
    seconds = (manifest.cutoff - manifest.start).total_seconds()
    lines = [
        f"Case {manifest.case_id}, environment {manifest.environment}",
        f"Window: {utc(manifest.start)} to {utc(manifest.cutoff)} ({seconds:g} s)",
        "",
        f"Evidence: {len(case.evidence)} items, in the order they were captured",
    ]
    for item in case.evidence:
        late = "[after cutoff] " if item.event_time > manifest.cutoff else ""
        lines.append(
            f"  {item.id:<8} {utc(item.event_time)}  {item.source:<10}  "
            f"{item.service:<8}  {item.revision or 'unknown':<8} "
            f"{late}{json.dumps(item.payload, ensure_ascii=False)}"
        )

    lines += ["", *render_impact(case.impact)]
    lines += ["", "Known gaps"]
    lines += [f"  - {gap}" for gap in manifest.known_gaps] or ["  none recorded"]
    return "\n".join(printable(line) for line in lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rootcase")
    commands = parser.add_subparsers(dest="command", required=True)
    replay = commands.add_parser("replay", help="show a sealed case, offline")
    replay.add_argument("folder", type=Path, help="for example cases/case-001")
    arguments = parser.parse_args(argv)

    try:
        text = render(load_case(arguments.folder))
    except (OSError, ValueError, OverflowError) as error:
        print(f"error: {printable(str(error))}", file=sys.stderr)
        return 1
    # Always UTF-8, so the output is the same whatever the terminal is set to.
    sys.stdout.buffer.write(f"{text}\n".encode())
    return 0
