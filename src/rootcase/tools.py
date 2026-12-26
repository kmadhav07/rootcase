"""What an investigator may ask about a case: seven read-only tools with small outputs.

Every way in uses this module, the MCP server and the loop with a model alike. It knows
no AI provider. The cutoff view and the cleaning of recorded text are applied here, so no
caller can forget them.
"""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC
from typing import Any, Literal, NamedTuple

from pydantic import Field, ValidationError

from rootcase.case import Case, Evidence, StrictModel
from rootcase.known import as_known_at_cutoff
from rootcase.runbooks import RUNBOOKS
from rootcase.untrusted import FLAG, safe

MAX_BYTES = 4000  # Of one output. All text is ASCII, so a character is a byte.
MAX_LINE = 1000
MAX_VALUE = 160  # Of one value in a summary. The record itself shows more.
MAX_ROWS = 12
QUIET = ("DEBUG", "INFO")
RANDOM_ID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class Output(StrictModel):
    text: str
    evidence_ids: list[str]  # Exactly the records that the text shows.
    refused: bool = False

    @property
    def flagged(self) -> list[str]:
        """The lines with recorded text that looks like an instruction."""
        return [line for line in self.text.splitlines() if FLAG in line]


class Line(NamedTuple):
    text: str
    ids: tuple[str, ...] = ()


class NoArguments(StrictModel):
    pass


class ByService(StrictModel):
    service: Literal["all", "orders", "payments", "shop-db"] = "all"


class ByTopic(StrictModel):
    topic: Literal["list", *RUNBOOKS] = "list"


class ById(StrictModel):
    id: str = Field(description="An evidence ID, such as ev-00042.")


# --- Text that somebody else wrote stays on its line


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}[{len(text) - limit} more characters]"


def quoted(value: object, limit: int = MAX_VALUE) -> str:
    """As JSON, and without "<", so that it cannot imitate a mark around the text."""
    text = json.dumps(value, ensure_ascii=True).replace("<", "\\u003c")
    return shorten(text, limit)


def word(value: object) -> str:
    """A plain word as it is. Anything else in quotes."""
    if value is None:
        return "-"
    plain = isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", value)
    return value if plain else quoted(value)


def clock(item: Evidence) -> str:
    return item.event_time.strftime("%H:%M:%S.%f")[:-3]


def random_id(value: object) -> bool:
    return isinstance(value, str) and RANDOM_ID.fullmatch(value) is not None


def number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def limited(lines: list[Line]) -> Output:
    """Keep whole lines up to the limit, and say how many are missing."""
    kept, ids, size = [], [], 0
    for n, line in enumerate(lines):
        text = shorten(line.text, MAX_LINE)
        size += len(text) + 1
        if size > MAX_BYTES - 100:
            kept.append(f"[cut: {len(lines) - n} more lines]")
            break
        kept.append(text)
        ids += line.ids
    return Output(text="\n".join(kept), evidence_ids=list(dict.fromkeys(ids)))


# --- The tools


def select(case: Case, source: str, service: str) -> list[Evidence]:
    found = [
        item
        for item in case.evidence
        if item.source == source and service in ("all", item.service)
    ]
    return sorted(found, key=lambda item: (item.event_time, item.id))


def grouped[T](items: Iterable[T], key: Callable[[T], tuple]) -> dict[tuple, list[T]]:
    groups = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return groups


def metrics(case: Case, asked: ByService) -> list[Line]:
    items = select(case, "metric", asked.service)
    lines = []
    for (service, name), rows in grouped(
        items, lambda i: (i.service, word(i.payload.get("name")))
    ).items():
        fields = dict.fromkeys(k for i in rows for k in i.payload if k != "name")
        shown = rows
        if len(rows) > MAX_ROWS:  # The first, the last and an even spread between.
            step = (len(rows) - 1) / (MAX_ROWS - 1)
            shown = [rows[round(n * step)] for n in range(MAX_ROWS)]
        left_out = f", {len(rows) - len(shown)} rows left out" if shown != rows else ""
        lines.append(
            Line(f"{word(service)} {name}: time is the end of a row{left_out}")
        )
        lines.append(Line(f"id time revision {' '.join(word(f) for f in fields)}"))
        for item in shown:
            values = " ".join(word(item.payload.get(field)) for field in fields)
            start = f"{word(item.id)} {clock(item)} {word(item.revision)}"
            lines.append(Line(f"{start} {values}", (item.id,)))
    return lines


def kind_of_log(item: Evidence) -> tuple[bool, str, str, str]:
    level, message = item.payload.get("level"), item.payload.get("message")
    same = re.sub(r"\d+", "#", message) if isinstance(message, str) else message
    return level in QUIET, word(item.service), word(level), quoted(same)


def summary_of_fields(items: list[Evidence]) -> list[Line]:
    """Numbers as a range, and texts that take few values. No random IDs."""
    lines = []
    names = dict.fromkeys(k for i in items for k in i.payload)
    for name in names:
        if name in ("level", "message"):
            continue
        having = [i for i in items if name in i.payload]
        values = [i.payload[name] for i in having]
        if any(random_id(value) for value in values):
            continue
        if all(number(value) for value in values):
            low, high = min(values), max(values)
            if low == high:
                lines.append(Line(f"{word(name)} {word(low)}"))
                continue
            top = having[values.index(high)]
            lines.append(
                Line(
                    f"{word(name)} {low} to {high} (highest {word(top.id)})", (top.id,)
                )
            )
        elif len(different := dict.fromkeys(word(value) for value in values)) <= 3:
            lines.append(Line(f"{word(name)} {', '.join(different)}"))
    return lines


def logs(case: Case, asked: ByService) -> list[Line]:
    groups = grouped(select(case, "log", asked.service), kind_of_log)
    lines = []
    for key, items in sorted(groups.items(), key=lambda group: group[0][0]):
        _, service, level, message = key
        first, last = items[0], items[-1]
        exact = {quoted(item.payload.get("message")) for item in items}
        if len(exact) == 1:
            message = exact.pop()
        revisions = ",".join(dict.fromkeys(word(item.revision) for item in items))
        text = f"{len(items)}x {service} {level} {message} from {revisions}: "
        text += f"first {word(first.id)} {clock(first)}"
        if last is not first:
            text += f", last {word(last.id)} {clock(last)}"
        lines.append(Line(text, (first.id, last.id)))
        if fields := summary_of_fields(items):
            text = "; ".join(line.text for line in fields)
            lines.append(Line(f"  {text}", tuple(i for f in fields for i in f.ids)))
    return lines


def spans_of(item: Evidence) -> list[dict[str, Any]]:
    spans = item.payload.get("spans")
    return [s for s in spans if isinstance(s, dict)] if isinstance(spans, list) else []


def length(item: Evidence) -> float:
    """From the start of a trace to the end of its last step."""
    steps = [(s.get("start_ms"), s.get("duration_ms")) for s in spans_of(item)]
    return max((a + b for a, b in steps if number(a) and number(b)), default=0)


def step_text(span: dict[str, Any], revision: str | None, ids: bool = False) -> str:
    known = ("service", "name", "start_ms", "duration_ms", "status")
    service, name, start, ms, status = (span.get(key) for key in known)
    text = f"{word(service)} {quoted(name)} {word(start)}+{word(ms)}"
    text += f" {word(status)}" if status is not None else ""
    for key, value in span.items():
        if key in known or (key, value) == ("revision", revision):
            continue
        if ids or not random_id(value):
            text += f" {word(key)}={word(value)}"
    return text


def traces(case: Case, asked: ByService) -> list[Line]:
    def kind(item: Evidence) -> tuple[str, str, str]:
        first = next(iter(spans_of(item)), {})
        return word(item.service), word(item.revision), quoted(first.get("name"))

    def status(item: Evidence) -> tuple[str]:
        return (word(next(iter(spans_of(item)), {}).get("status")),)

    lines = []
    for key, items in grouped(select(case, "trace", asked.service), kind).items():
        service, revision, name = key
        slowest = max(items, key=length)
        parts = [
            f"{len(same)}x {'no status' if code == '-' else f'status {code}'}, first {word(same[0].id)} {clock(same[0])}"
            for (code,), same in grouped(items, status).items()
        ]
        ids = [same[0].id for same in grouped(items, status).values()]
        text = f"{service} {revision} {name}: {'; '.join(parts)}; "
        text += f"{length(min(items, key=length)):g} to {length(slowest):g} ms, "
        text += f"slowest {word(slowest.id)}, step start+length in ms:"
        lines.append(Line(text, (*ids, slowest.id)))
        lines += [
            Line(f"  {step_text(s, slowest.revision)}") for s in spans_of(slowest)
        ]
    return lines


def deployments(case: Case, asked: ByService) -> list[Line]:
    return [
        Line(
            f"{word(item.id)} {clock(item)} {word(item.service)} {word(item.revision)} "
            f"{quoted(item.payload, MAX_LINE)}",
            (item.id,),
        )
        for item in select(case, "deployment", asked.service)
    ]


def runbooks(case: Case, asked: ByTopic) -> list[Line]:
    if asked.topic != "list":
        return [Line(line) for line in RUNBOOKS[asked.topic].strip().splitlines()]
    return [
        Line(f"{topic}: {text.strip().splitlines()[0]}")
        for topic, text in RUNBOOKS.items()
    ]


def impact(case: Case, asked: NoArguments) -> list[Line]:
    counts = quoted(case.impact.model_dump(mode="json"), MAX_LINE)
    return [Line(f"Orders at the cutoff, not customers: {counts}")]


def record(case: Case, asked: ById) -> list[Line]:
    found = next((item for item in case.evidence if item.id == asked.id), None)
    if found is None:
        raise LookupError
    about = f"{word(found.id)} {clock(found)} {found.source} {word(found.service)}"
    lines = [Line(f"{about} {word(found.revision)}", (found.id,))]
    for name, value in found.payload.items():
        if name == "spans" and (spans := spans_of(found)):
            lines.append(Line("spans, start+length in ms:"))
            lines += [
                Line(f"  {step_text(s, found.revision, ids=True)}") for s in spans
            ]
        else:
            lines.append(Line(f"{word(name)}: {quoted(value, MAX_LINE - 100)}"))
    return lines


@dataclass(frozen=True)
class Tool:
    description: str
    arguments: type[StrictModel]
    run: Callable[[Case, Any], list[Line]]

    @property
    def schema(self) -> dict[str, Any]:
        """The arguments as JSON Schema, which every provider and MCP understand."""

        def plain(part: object) -> object:
            if isinstance(part, dict):
                return {k: plain(v) for k, v in part.items() if k != "title"}
            return part

        return {"properties": {}, **plain(self.arguments.model_json_schema())}


TOOLS = {
    "metrics": Tool(
        "Requests, errors and latency in windows of time. They cover every request.",
        ByService,
        metrics,
    ),
    "logs": Tool(
        "Kinds of log messages with first and last time. Often a sample of all logs.",
        ByService,
        logs,
    ),
    "traces": Tool(
        "Kinds of requests and the steps of the slowest one. Often a sample.",
        ByService,
        traces,
    ),
    "deployments": Tool("Releases and what each changed.", ByService, deployments),
    "runbooks": Tool("General advice, no evidence. Lists topics.", ByTopic, runbooks),
    "impact": Tool("Affected orders, if known at the cutoff.", NoArguments, impact),
    "record": Tool("One record with all its fields.", ById, record),
}


# --- The only way in


class EvidenceTools:
    """The tools over one case, as it was known at the cutoff. Times are in UTC.

    `case` is what is left of it. No tool sees more.
    """

    def __init__(self, case: Case) -> None:
        known = as_known_at_cutoff(case)
        manifest = known.manifest
        evidence = [
            Evidence.model_validate(safe(item.model_dump()))
            for item in known.evidence
            if item.event_time <= manifest.cutoff
        ]
        gaps = {"known_gaps": safe(manifest.known_gaps)}
        self.case = known.model_copy(
            update={"evidence": evidence, "manifest": manifest.model_copy(update=gaps)}
        )

    def about(self) -> Output:
        """Which case this is, how many records it has, and what it does not know."""
        manifest = self.case.manifest
        start, cutoff = (t.astimezone(UTC) for t in (manifest.start, manifest.cutoff))
        counts = Counter(item.source for item in self.case.evidence)
        held = ", ".join(
            f"{counts[source]} {source}"
            for source in ("metric", "log", "trace", "deployment")
        )
        window = f"{start:%Y-%m-%d %H:%M:%S} to {cutoff:%H:%M:%S} UTC"
        lines = [f"Case {word(manifest.case_id)}, {window}.", f"Records: {held}."]
        if manifest.known_gaps:
            lines.append("Not known at the cutoff, or left out:")
            lines += [f"  {quoted(gap, MAX_LINE - 100)}" for gap in manifest.known_gaps]
        return limited([Line(line) for line in lines])

    def call(self, name: object, arguments: object) -> Output:
        """Run one tool. A bad request is refused in words and never raises."""
        if not isinstance(name, str) or name not in TOOLS:
            return refusal(f"Unknown tool. Use one of: {', '.join(TOOLS)}.")
        tool = TOOLS[name]
        try:
            asked = tool.arguments.model_validate(arguments)
            lines = tool.run(self.case, asked)
        except ValidationError as error:
            return refusal(explain(tool, error))
        except LookupError:
            return refusal("No record has this ID. Use an ID from another tool.")
        return limited(lines or [Line("Nothing recorded.")])


def refusal(text: str) -> Output:
    return Output(text=text, evidence_ids=[], refused=True)


def explain(tool: Tool, error: ValidationError) -> str:
    """Say what is allowed. Never repeat what was sent."""
    first = error.errors(include_input=False, include_url=False)[0]
    allowed = ", ".join(tool.arguments.model_fields) or "none"
    if first["type"] == "extra_forbidden":
        return f"Not allowed. Arguments of this tool: {allowed}."
    if not first["loc"]:
        return f"Arguments must be one JSON object. Allowed: {allowed}."
    return f"{first['loc'][0]}: {first['msg']}."
