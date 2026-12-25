"""Read-only tools over one loaded case. They summarise; they open no files.

PLAN.md section 5 also lists runbooks. The practice cases have none, so that tool
is left out.
"""

import json
import re
from collections import defaultdict

MAX_CHARS = 6000
CUT = "\n[cut: output too long, ask for one service]"


def short(value):
    """One line, always: captured text cannot start a line of its own."""
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def clock(item):
    return item.event_time.strftime("%H:%M:%S.%f")[:-3]


def pick(rows, limit):
    """Keep the first and last rows and an even spread between them."""
    if len(rows) <= limit:
        return rows, ""
    kept = [rows[round(i * (len(rows) - 1) / (limit - 1))] for i in range(limit)]
    return kept, f" ({len(rows) - limit} of {len(rows)} left out)"


def select(case, source, service):
    return [
        item
        for item in case.evidence
        if item.source == source and service in (None, item.service)
    ]


def metrics(case, service=None):
    series = defaultdict(list)
    for item in select(case, "metric", service):
        series[item.service, item.payload.get("name"), item.revision].append(item)
    lines = []
    for (owner, name, revision), items in series.items():
        fields = dict.fromkeys(key for item in items for key in item.payload)
        columns = [key for key in fields if key != "name"]
        rows, left_out = pick(items, 8)
        lines.append(f"{owner} {short(name)} revision {revision}{left_out}")
        lines.append(f"  id time {' '.join(columns)}")
        for item in rows:
            values = " ".join(short(item.payload.get(key)) for key in columns)
            lines.append(f"  {item.id} {clock(item)} {values}")
    return lines


def logs(case, service=None):
    groups = defaultdict(list)
    for item in select(case, "log", service):
        # The same message with different numbers counts as one kind of message.
        kind = re.sub(r"\d+", "#", str(item.payload.get("message")))
        groups[item.service, item.payload.get("level"), kind].append(item)
    lines = []
    for (owner, level, _), items in groups.items():
        rows, left_out = pick(items, 5)
        message = short(items[0].payload.get("message"))
        lines.append(f"{len(items)}x {owner} {short(level)} {message}{left_out}")
        for item in rows:
            rest = {
                key: value
                for key, value in item.payload.items()
                if key != "level" and (key, value) != ("message", json.loads(message))
            }
            lines.append(f"  {item.id} {clock(item)} {item.revision} {short(rest)}")
    return lines


def traces(case, service=None):
    items = select(case, "trace", service)
    rows, left_out = pick(items, 8)
    lines = [
        f"{len(items)} traces{left_out}; spans are service name start_ms+ms status"
    ]
    for item in rows:
        lines.append(f"  {item.id} {clock(item)} {item.revision}")
        for span in item.payload.get("spans", []):
            known = ("service", "name", "start_ms", "duration_ms", "status")
            owner, name, start, length, status = (short(span.get(k)) for k in known)
            extra = {key: value for key, value in span.items() if key not in known}
            tail = f" {short(extra)}" if extra else ""
            lines.append(f"    {owner} {name} {start}+{length} {status}{tail}")
    return lines


def deployments(case, service=None):
    return [
        f"{item.id} {clock(item)} {item.service} {item.revision} {short(item.payload)}"
        for item in select(case, "deployment", service)
    ]


def impact(case):
    counts = case.impact.model_dump(mode="json")
    return [f"orders at cutoff, not customers: {short(counts)}"]


TOOLS = {
    "metrics": (metrics, "Metric rows by service: requests, latency, database, CPU."),
    "logs": (logs, "Log messages, grouped by kind, with counts and examples."),
    "traces": (traces, "Sampled request traces with the timing of each span."),
    "deployments": (deployments, "Finished deployments with their diffs."),
    "impact": (impact, "Affected orders by state and currency at cutoff."),
}


def definitions():
    """The tool list in the shape the API expects."""
    service = {"type": "string", "enum": ["orders", "payments", "shop-db"]}
    result = []
    for name, (_, description) in TOOLS.items():
        properties = {} if name == "impact" else {"service": service}
        parameters = {
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
        }
        function = {
            "name": name,
            "description": description,
            "parameters": parameters,
        }
        result.append({"type": "function", "function": function})
    return result


def call(case, name, arguments):
    """Run one tool. A bad request gets an error message, never an exception."""
    if name not in TOOLS:
        return f"error: unknown tool, use one of {', '.join(TOOLS)}"
    try:
        options = json.loads(arguments or "{}")
    except ValueError:
        return "error: arguments must be JSON"
    allowed = set() if name == "impact" else {"service"}
    if not isinstance(options, dict) or set(options) - allowed:
        return f"error: allowed arguments are {sorted(allowed)}"
    service = options.get("service")
    if service not in (None, "orders", "payments", "shop-db"):
        return "error: service must be orders, payments or shop-db"
    text = "\n".join(TOOLS[name][0](case, **options)) or "nothing recorded"
    if len(text) > MAX_CHARS:
        text = text[: MAX_CHARS - len(CUT)] + CUT
    return text


def everything(case):
    """All tool outputs at once, for the single call: the same evidence and format."""
    return "\n\n".join(f"## {name}\n{call(case, name, '{}')}" for name in TOOLS)
