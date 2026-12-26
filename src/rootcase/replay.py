"""Replay a sealed case: show what was captured, without judging it."""

import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from rootcase.case import (
    Case,
    CaseV2,
    Evidence,
    Impact,
    ImpactV2,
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


def kinds_of(version: int, impact: Any) -> tuple[type[BaseModel], type[Case]]:
    """Choose how to read an impact. In version 1, only one not measured has a status."""
    status = impact.get("status") if isinstance(impact, dict) else None
    if status == "not_measured" or (version == 1 and status is not None):
        return NotMeasured, UnmeasuredCase
    return (Impact, Case) if version == 1 else (ImpactV2, CaseV2)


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
    impact_kind, case_kind = kinds_of(manifest.schema_version, impact)
    parts = {
        "manifest": manifest,
        "evidence": evidence,
        "impact": read("impact.json", impact_kind, files["impact.json"]),
    }
    return check("case", case_kind.model_validate, parts)


def render_harmed(impact: ImpactV2) -> list[str]:
    without = impact.requests_without_order
    missing = f"{without.not_confirmed_saved} not confirmed saved"
    lines = [
        "  Worked out from all records, also those that arrived after the cutoff.",
        "  The metrics and the evidence have only what had arrived by then.",
        f"  Requests without an order: {missing}, {without.rejected} rejected",
    ]
    if not impact.harmed:
        return [*lines, "  Harmed orders: none"]
    unit = "Amounts are in the smallest unit, so 49900 INR is 499 rupees"
    lines.append(f"  Harmed orders: {len(impact.harmed)}. {unit}")
    for order in impact.harmed:
        amount = f"{order.amount_minor} {order.currency}"
        lines.append(f"    {order.order_id}  {order.state:<24} {amount}")
    return lines


def render_impact(impact: Impact | ImpactV2 | NotMeasured) -> list[str]:
    if isinstance(impact, NotMeasured):
        return [f"Impact: not measured. {impact.reason}"]
    lines = [f"Impact as of {utc(impact.as_of)}", f"  Counted: {impact.cohort_rule}"]
    for state, currencies in impact.counts.items():
        amounts = ", ".join(f"{count} {name}" for name, count in currencies.items())
        lines.append(f"  {state:<24} {amounts}")
    if isinstance(impact, ImpactV2):
        return lines + render_harmed(impact)
    if not impact.counts:
        lines.append("  no orders counted")
    return lines


def utc(moment: datetime) -> str:
    text = moment.astimezone(UTC).isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")


def printable(line: str) -> str:
    """Captured text is data: it must not control the terminal or start a new line."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in line)


def render_window(manifest: Manifest) -> str:
    seconds = (manifest.cutoff - manifest.start).total_seconds()
    return f"Window: {utc(manifest.start)} to {utc(manifest.cutoff)} ({seconds:g} s)"


def render_item(item: Evidence, cutoff: datetime) -> str:
    late = "[after cutoff] " if item.event_time > cutoff else ""
    return (
        f"  {item.id:<8} {utc(item.event_time)}  {item.source:<10}  "
        f"{item.service:<8}  {item.revision or 'unknown':<8} "
        f"{late}{json.dumps(item.payload, ensure_ascii=False)}"
    )


def render_end(case: Case) -> list[str]:
    """Every output ends with who was affected and what the case does not know."""
    gaps = [f"  - {gap}" for gap in case.manifest.known_gaps] or ["  none recorded"]
    return ["", *render_impact(case.impact), "", "Known gaps", *gaps]


def render(case: Case) -> str:
    manifest = case.manifest
    lines = [
        f"Case {manifest.case_id}, environment {manifest.environment}",
        render_window(manifest),
        "",
        f"Evidence: {len(case.evidence)} items, in the order they were captured",
        *(render_item(item, manifest.cutoff) for item in case.evidence),
        *render_end(case),
    ]
    return "\n".join(printable(line) for line in lines)
