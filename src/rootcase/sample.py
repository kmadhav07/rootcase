"""Leave out logs and traces until a case is small enough to read.

docs/m2/case-size.md has the reason for the limit. The choice looks only at how requests
ended and how long they took, never at a revision, a setting or a message.
"""

import json
from collections import defaultdict
from itertools import zip_longest

LIMIT = 60_000  # Bytes of evidence.jsonl.
SLOW_MS = 1000


def as_line(item: dict) -> bytes:
    return (json.dumps(item, ensure_ascii=False) + "\n").encode()


def size(items: list[dict]) -> int:
    return sum(len(as_line(item)) for item in items)


def spread(length: int) -> list[int]:
    """The first, the last, the middle, and then the middles of what is left."""
    order = list(dict.fromkeys([0, length - 1])) if length else []
    gaps = [(0, length - 1)]
    for begin, end in gaps:  # It grows while we read it: the widest gaps come first.
        if end - begin > 1:
            middle = (begin + end) // 2
            order.append(middle)
            gaps += [(begin, middle), (middle, end)]
    return order


def by_customer(items: list[dict]) -> list[list[dict]]:
    """Put all attempts of one checkout together. A log outside a request stays alone."""
    customers = {
        item["payload"]["trace_id"]: item["payload"]["checkout"]
        for item in items
        if "checkout" in item["payload"] and "trace_id" in item["payload"]
    }
    units = defaultdict(list)
    for item in items:
        trace = item["payload"].get("trace_id", item["id"])
        units[customers.get(trace, trace)].append(item)
    return list(units.values())


def outcome(unit: list[dict]) -> tuple[int, bool]:
    """The highest status this customer got, or 0, and whether an answer was slow."""
    answers = [
        span
        for item in unit
        for span in item["payload"].get("spans", [])
        if (span["service"], span["name"]) == ("orders", "POST /checkout")
    ]
    status = max((answer["status"] for answer in answers), default=0)
    return status, any(answer["duration_ms"] >= SLOW_MS for answer in answers)


def sample(items: list[dict]) -> list[dict]:
    """Keep all metrics and deployments, and as many whole customers as fit."""
    optional = [item for item in items if item["source"] in ("log", "trace")]
    kept = {item["id"] for item in items} - {item["id"] for item in optional}
    room = LIMIT - size([item for item in items if item["id"] in kept])

    groups = defaultdict(list)
    for unit in by_customer(optional):
        groups[outcome(unit)].append(unit)
    queues = [
        [groups[key][place] for place in spread(len(groups[key]))]
        for key in sorted(groups)
    ]
    for turn in zip_longest(*queues):
        for unit in turn:
            if unit and (needed := size(unit)) <= room:
                kept |= {item["id"] for item in unit}
                room -= needed
    return [item for item in items if item["id"] in kept]
