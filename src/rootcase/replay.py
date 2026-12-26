"""Replay a sealed case: show what was captured, without judging it."""

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from rootcase.case import (
    Case,
    Evidence,
    Impact,
    Manifest,
    NotMeasured,
    UnmeasuredCase,
)

FILES = {"manifest.json", "evidence.jsonl", "impact.json"}


def check[T](where: str, validate: Callable[[Any], T], data: object) -> T:
    """Validate data, or raise one short message that says where the problem is."""
    try:
        return validate(data)
    except ValidationError as error:
        first = error.errors()[0]
        field = "".join(f"{part}." for part in first["loc"]).rstrip(".")
        parts = [where, field, first["msg"]]
        raise ValueError(": ".join(part for part in parts if part)) from error
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{where}: {error}") from error


def without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    names = Counter(name for name, _ in pairs)
    if repeated := [name for name, count in names.items() if count > 1]:
        raise ValueError(f"duplicate key {repeated[0]!r}")
    return dict(pairs)


def finite(number: str) -> float:
    if not math.isfinite(value := float(number)):
        raise ValueError(f"{number} is not a finite number")
    return value


def strict_json(data: bytes) -> Any:
    """Refuse what two programs could read differently: duplicate keys, NaN, Infinity."""
    return json.loads(
        data,
        object_pairs_hook=without_duplicates,
        parse_constant=finite,
        parse_float=finite,
    )


def read[T: BaseModel](where: str, kind: type[T], data: bytes) -> T:
    check(where, strict_json, data)
    return check(where, kind.model_validate_json, data)


def check_names(where: str, names: Iterable[str], expected: Iterable[str]) -> None:
    names, expected = set(names), set(expected)
    problems = [f"{name!r} is missing" for name in sorted(expected - names)]
    problems += [f"{name!r} does not belong here" for name in sorted(names - expected)]
    if problems:
        raise ValueError(f"{where}: {', '.join(problems)}")


def load_case(folder: Path) -> Case:
    """Read a case, and refuse it if it is not exactly as it was sealed.

    Nobody can check the manifest itself: whoever changes it can also change a checksum.
    """
    manifest = read("manifest.json", Manifest, (folder / "manifest.json").read_bytes())
    check_names("case", (path.name for path in folder.iterdir()), FILES)
    sealed = FILES - {"manifest.json"}
    check_names("manifest.json: checksums", manifest.checksums, sealed)
    check_names("manifest.json: item_counts", manifest.item_counts, ["evidence.jsonl"])

    # Read each file once, so that what is checked is also what is used.
    files = {name: (folder / name).read_bytes() for name in sorted(sealed)}
    for name, data in files.items():
        if hashlib.sha256(data).hexdigest() != manifest.checksums[name]:
            raise ValueError(f"{name}: the checksum is wrong, so the file was changed")

    # Split bytes, not text: text would also split on characters inside a log message.
    lines = files["evidence.jsonl"].splitlines()
    if len(lines) != (count := manifest.item_counts["evidence.jsonl"]):
        raise ValueError(
            f"evidence.jsonl: it has {len(lines)} items, the manifest says {count}"
        )
    evidence = [
        read(f"evidence.jsonl line {number}", Evidence, line)
        for number, line in enumerate(lines, start=1)
    ]
    impact = check("impact.json", strict_json, files["impact.json"])
    # Only an impact that was not measured has a status.
    unmeasured = isinstance(impact, dict) and "status" in impact
    impact_kind, case_kind = (
        (NotMeasured, UnmeasuredCase) if unmeasured else (Impact, Case)
    )
    parts = {
        "manifest": manifest,
        "evidence": evidence,
        "impact": read("impact.json", impact_kind, files["impact.json"]),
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
