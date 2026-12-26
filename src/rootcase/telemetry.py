"""Read what the collector saved, and check that nothing is missing from it."""

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Literal

LAST = "service stopped"  # What every service writes last.


@dataclass(frozen=True)
class Record:
    kind: Literal["log", "span"]
    service: str
    run: str  # One start of the service. Numbers begin at 1 again in the next run.
    sequence: int
    revision: str
    name: str  # The message of a log, or the name of a span.
    time_ns: int  # When it was logged, or when the span started.
    end_ns: int
    level: str | None
    trace_id: str | None
    span_id: str | None
    parent_id: str | None
    fields: dict


def value_of(typed: dict) -> str | int | list:
    [(kind, value)] = typed.items()
    if kind == "arrayValue":
        return [value_of(item) for item in value.get("values", [])]
    return int(value) if kind == "intValue" else value


def fields_of(item: dict) -> dict:
    return {pair["key"]: value_of(pair["value"]) for pair in item["attributes"]}


def records_in(line: bytes) -> Iterator[Record]:
    batch = json.loads(line)
    for group in batch.get("resourceLogs", []) + batch.get("resourceSpans", []):
        resource = fields_of(group["resource"])
        scopes = group.get("scopeLogs", []) + group.get("scopeSpans", [])
        for item in (
            record
            for scope in scopes
            for record in scope.get("logRecords", []) + scope.get("spans", [])
        ):
            fields = fields_of(item)
            is_log = "body" in item
            started = item["timeUnixNano" if is_log else "startTimeUnixNano"]
            yield Record(
                kind="log" if is_log else "span",
                service=resource["service.name"],
                run=resource["service.instance.id"],
                sequence=fields.pop("sequence"),
                revision=fields.pop("revision"),
                name=item["body"]["stringValue"] if is_log else item["name"],
                time_ns=int(started),
                end_ns=int(started if is_log else item["endTimeUnixNano"]),
                level=item.get("severityText") if is_log else None,
                trace_id=item.get("traceId") or None,
                span_id=item.get("spanId") or None,
                parent_id=item.get("parentSpanId") or None,
                fields=fields,
            )


def read_records(data: bytes) -> list[Record]:
    """Return every record in the order it was saved."""
    records = []
    for number, line in enumerate(data.splitlines(), start=1):
        try:
            records.extend(records_in(line))
        except KeyError as error:
            raise ValueError(f"line {number}: {error} is missing") from error
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError(f"line {number} cannot be read: {error}") from error
    return records


def find_gaps(records: Iterable[Record], services: set[str]) -> list[str]:
    """Return one problem for each service run that is not complete.

    A complete run has every number from 1 up to its last record.
    """
    runs = defaultdict(list)
    for record in records:
        runs[record.service, record.run].append(record)

    problems = [
        f"{service}: no records at all"
        for service in sorted(services - {service for service, _ in runs})
    ]
    for (service, run), own in sorted(runs.items()):
        numbers = Counter(record.sequence for record in own)
        ends = [record.sequence for record in own if record.name == LAST]
        missing = max(numbers) - len(numbers)
        found = []
        if missing:
            found.append(f"{missing} missing between 1 and {max(numbers)}")
        if ends != [max(numbers)]:
            found.append("the end is missing")
        if numbers.total() > len(numbers):
            found.append("some records are repeated")
        if found:
            problems.append(f"{service}, run {run}: {', '.join(found)}")
    return problems
