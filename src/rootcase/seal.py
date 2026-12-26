"""Turn a capture into a sealed case, or refuse it.

uv run python -m rootcase.seal captures/capture-...

The capture noted how long the telemetry file was at the cutoff, then let the collector
finish. So there are two views of one file: what was known at the cutoff, which becomes
evidence, and everything, which only serves to check that nothing got lost.
"""

import argparse
import fcntl
import hashlib
import json
import math
import os
import shutil
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, NonNegativeInt

from rootcase import sample
from rootcase.impact import count_impact
from rootcase.replay import load_case, printable
from rootcase.snapshot import orders_at
from rootcase.telemetry import Record, find_gaps, read_records

WINDOW = 30  # Seconds that one metric covers.
# The span that stands for one whole request, and the name of its metric.
REQUESTS = {
    "orders": ("POST /checkout", "checkout_requests"),
    "payments": ("POST /charges", "charge_requests"),
}


class Rejected(Exception):
    """The capture cannot be trusted. Each argument is one reason."""

    def __str__(self) -> str:
        return "; ".join(self.args)


class Load(BaseModel):
    finished: NonNegativeInt
    open_at_cutoff: NonNegativeInt
    dropped: NonNegativeInt
    not_sent: NonNegativeInt


class Run(BaseModel):
    service: str
    run: str


class Capture(BaseModel):
    """What the sealer needs from capture.json. The rest says what was done."""

    environment: str
    start: AwareDatetime
    cutoff: AwareDatetime
    bytes_at_cutoff: NonNegativeInt
    runs: list[Run]  # Every start of a service.
    load: Load


def is_checkout_start(record: Record) -> bool:
    return (
        record.name == "request started"
        and record.service == "orders"
        and record.fields["path"] == "/checkout"
    )


def check_complete(raw: bytes, capture: Capture) -> list[Record]:
    """Return every record of the whole file, or raise Rejected."""
    if len(raw) < capture.bytes_at_cutoff:
        raise Rejected("the telemetry file is shorter than it was at the cutoff")
    try:
        records = read_records(raw)
    except ValueError as error:
        raise Rejected(f"telemetry.jsonl {error}") from error

    started = {(run.service, run.run) for run in capture.runs}
    seen_runs = {(record.service, record.run) for record in records}
    reasons = [
        f"{service}, run {run}: no records at all"
        for service, run in sorted(started - seen_runs)
    ]
    reasons += [
        f"{service}, run {run}: not started by this capture"
        for service, run in sorted(seen_runs - started)
    ]
    reasons += find_gaps(records, set())  # Every service has a run in the list above.
    sent = capture.load.finished + capture.load.open_at_cutoff
    seen = sum(is_checkout_start(record) for record in records)
    if seen != sent:
        reasons.append(f"k6 sent {sent} checkouts, but the telemetry has {seen}")
    if reasons:
        raise Rejected(*reasons)
    return records


def iso(time_ns: int) -> str:
    moment = datetime.fromtimestamp(time_ns / 1e9, UTC)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def ms(nanoseconds: int) -> int:
    return round(nanoseconds / 1e6)


def evidence_item(
    source: str, time_ns: int, service: str, revision: str | None, payload: dict
) -> dict:
    return {
        "source": source,
        "event_time": iso(time_ns),
        "service": service,
        "revision": revision,
        "payload": payload,
    }


def from_log(record: Record) -> dict:
    if record.name == "deployment finished":
        payload = {
            "previous": record.fields["previous"],
            "status": "finished",
            "diff": record.fields["diff"],
        }
        source = "deployment"
    else:
        payload = {"level": record.level, "message": record.name, **record.fields}
        if record.trace_id:
            payload["trace_id"] = record.trace_id
        source = "log"
    return evidence_item(
        source, record.time_ns, record.service, record.revision, payload
    )


def from_trace(spans: list[Record]) -> dict:
    """One item for all spans of a request that had ended by the cutoff."""
    spans = sorted(spans, key=lambda span: (span.time_ns, -span.end_ns))
    first = spans[0]
    payload = {
        "trace_id": first.trace_id,
        "spans": [
            {
                "service": span.service,
                "name": span.name,
                "revision": span.revision,
                "start_ms": ms(span.time_ns - first.time_ns),
                "duration_ms": ms(span.end_ns - span.time_ns),
                **span.fields,
            }
            for span in spans
        ],
    }
    return evidence_item("trace", first.time_ns, first.service, first.revision, payload)


def percentile(values: list[int], share: float) -> int | None:
    """The smallest value that at least this share of all values does not exceed."""
    return sorted(values)[math.ceil(share * len(values)) - 1] if values else None


def metrics(records: list[Record], start_ns: int, cutoff_ns: int) -> list[dict]:
    """The services send no metrics, so work them out from the known requests."""
    items = []
    for begin in range(start_ns, cutoff_ns, WINDOW * 10**9):
        end = min(begin + WINDOW * 10**9, cutoff_ns)
        seconds = (end - begin) / 1e9
        for service, (span_name, metric_name) in REQUESTS.items():
            own = [record for record in records if record.service == service]
            path = span_name.split()[1]
            started = sum(
                begin <= record.time_ns < end
                for record in own
                if record.name == "request started" and record.fields["path"] == path
            )
            ended = [
                record
                for record in own
                if record.name == span_name and begin <= record.end_ns < end
            ]
            statuses = Counter(record.fields["status"] for record in ended)
            durations = [ms(record.end_ns - record.time_ns) for record in ended]
            earlier = [record for record in own if record.time_ns < end]
            latest = max(earlier, key=lambda record: record.sequence, default=None)
            payload = {
                "name": metric_name,
                "window_s": round(seconds, 3),
                "started": started,
                "per_second": round(started / seconds, 2),
                "finished": len(ended),
                "errors": sum(n for status, n in statuses.items() if status >= 500),
                **{f"status_{status}": n for status, n in sorted(statuses.items())},
                "p50_ms": percentile(durations, 0.5),
                "p95_ms": percentile(durations, 0.95),
            }
            revision = latest.revision if latest else None
            items.append(evidence_item("metric", end, service, revision, payload))
    return items


def to_evidence(records: list[Record], start_ns: int, cutoff_ns: int) -> list[dict]:
    """Logs and traces in the order they arrived, then the metrics."""
    traces = defaultdict(list)
    for record in records:
        if record.kind == "span":
            traces[record.trace_id].append(record)

    items = []
    for record in records:
        if record.kind == "log":
            items.append(from_log(record))
        elif record.trace_id in traces:  # Its first span to arrive gives the place.
            items.append(from_trace(traces.pop(record.trace_id)))
    items += metrics(records, start_ns, cutoff_ns)
    return [{"id": f"ev-{n:05}", **item} for n, item in enumerate(items, start=1)]


def known_gaps(
    everything: list[Record], known: list[Record], half_line: bool, capture: Capture
) -> list[str]:
    gaps = []
    late = everything[len(known) :]
    cutoff_ns = round(capture.cutoff.timestamp() * 1e9)
    before = sum(record.end_ns < cutoff_ns for record in late)
    if late:
        gaps.append(
            f"{len(late)} records arrived too late and were left out. {before} of them "
            "are about something that happened before the cutoff."
        )
    if half_line:
        gaps.append(
            "The last line was only half written at the cutoff. It is left out."
        )
    ended = {record.trace_id for record in known if record.name == "POST /checkout"}
    unfinished = sum(
        is_checkout_start(record) and record.trace_id not in ended for record in known
    )
    if unfinished:
        noun = "request" if unfinished == 1 else "requests"
        gaps.append(f"{unfinished} checkout {noun} had no end yet at the cutoff.")
    if never := capture.load.dropped + capture.load.not_sent:
        gaps.append(f"{never} planned checkouts were never sent by the load generator.")
    return gaps


def left_out(everything: list[dict], kept: list[dict]) -> list[str]:
    before, after = (
        Counter(item["source"] for item in items) for items in (everything, kept)
    )
    if before == after:
        return []
    logs, traces = (
        f"{before[source] - after[source]} of {before[source]} {source}s"
        for source in ("log", "trace")
    )
    text = (
        f"{logs} and {traces} were left out to keep the case small. "
        "The metrics and the impact cover all of them. What is left is a mix of every "
        "kind of answer, so rare ones look common: read shares from the metrics only."
    )
    return [text]


def as_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def write(path: Path, data: bytes) -> None:
    with path.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


@contextmanager
def only_one_sealer(cases: Path) -> Iterator[None]:
    """Wait for any other sealer. The system frees the lock when a process dies."""
    cases.mkdir(parents=True, exist_ok=True)
    lock = os.open(cases, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
    finally:
        os.close(lock)


def reject(folder: Path, rejected: Rejected) -> Rejected:
    """Write the reasons beside the capture."""
    line = {"capture": folder.name, "reasons": rejected.args}
    with (folder.parent / "rejected.jsonl").open("a") as log:
        log.write(json.dumps(line) + "\n")
    return rejected


def seal(folder: Path, cases: Path) -> Path:
    """Write the case of this capture into `cases` and return its folder.

    A capture that is not complete raises Rejected, and the reasons are logged beside it.
    """
    capture = Capture.model_validate_json((folder / "capture.json").read_bytes())
    case_id = folder.name.replace("capture-", "case-")
    raw = (folder / "telemetry.jsonl").read_bytes()
    try:
        everything = check_complete(raw, capture)
    except Rejected as rejected:
        raise reject(folder, rejected) from None

    arrived = raw[: capture.bytes_at_cutoff]
    whole_lines = arrived[: arrived.rfind(b"\n") + 1]
    known = read_records(whole_lines)
    all_evidence = to_evidence(
        known,
        round(capture.start.timestamp() * 1e9),
        round(capture.cutoff.timestamp() * 1e9),
    )
    evidence = sample.sample(all_evidence)
    if sample.size(evidence) > sample.LIMIT:
        too_long = Rejected("it is too long: its metrics alone are over the limit")
        raise reject(folder, too_long)
    try:
        orders = orders_at(folder, capture.cutoff)
    except (OSError, ValueError) as error:
        raise reject(folder, Rejected(f"the orders cannot be read: {error}")) from error
    impact = count_impact(orders, everything, capture.cutoff)
    files = {
        "evidence.jsonl": b"".join(sample.as_line(item) for item in evidence),
        "impact.json": as_json(impact.model_dump(mode="json")).encode(),
    }
    manifest = {
        "schema_version": 2,
        "case_id": case_id,
        "environment": capture.environment,
        "start": iso(round(capture.start.timestamp() * 1e9)),
        "cutoff": iso(round(capture.cutoff.timestamp() * 1e9)),
        "checksums": {
            name: hashlib.sha256(data).hexdigest() for name, data in files.items()
        },
        "item_counts": {"evidence.jsonl": len(evidence)},
        "known_gaps": [
            *known_gaps(everything, known, arrived != whole_lines, capture),
            *left_out(all_evidence, evidence),
        ],
    }
    files["manifest.json"] = as_json(manifest).encode()

    final, partial = cases / case_id, cases / f".partial-{case_id}"
    with only_one_sealer(cases):
        if final.exists():
            raise FileExistsError(f"{final} exists. A sealed case is never replaced")
        if partial.exists():
            shutil.rmtree(partial)  # Left behind by a sealer that was killed.
        partial.mkdir()
        for name, data in files.items():
            write(partial / name, data)
        load_case(partial)
        # Nobody sees the case before it is complete: the rename is a single step.
        return partial.rename(final)


def main() -> int:
    parser = argparse.ArgumentParser(prog="rootcase.seal")
    parser.add_argument("capture", type=Path, help="a folder that shop.capture made")
    parser.add_argument("--to", type=Path, default=Path("cases"), metavar="FOLDER")
    options = parser.parse_args()
    try:
        folder = seal(options.capture, options.to)
    except Rejected as rejected:
        print(f"rejected: {printable(str(rejected))}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"error: {printable(str(error))}", file=sys.stderr)
        return 1
    print(f"sealed {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
