"""Does the shape of a set of cases give the answers away?

uv run python -m evals.leaks labels/development cases/development

It looks only at what surrounds the evidence: how many deployments there are, how many
settings each one changes, when it came, and the numbers in names. It reads no log, no
trace and no metric, because those are meant to show the answer. For every such feature it
tries every range of values and keeps the one that separates the cases best. Then it
shuffles the answers many times and asks how often chance does as well.

What a release does to one of the four suspicious settings is evidence too, and not looked
at. So is the service: a fault of Payments needs a release of Payments. It does not combine
two features, and it does not look at sizes of files. With three cases for each fault, only
many plans of the generator can show a sign for one fault.
"""

import argparse
import random
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from evals.label import Label
from rootcase.case import Case
from rootcase.replay import load_case

SHUFFLES = 1000
# Below this, chance is no longer a good explanation.
MIN_CHANCE = 0.05
MOST_VALUES = 40  # Of one feature. More would only make it slow.
SUSPICIOUS = {"fraud.review", "receipt.send", "receipt.greeting", "checkout.rules"}
# They follow from which service was released, and a fault needs a release of its own.
OF_THE_SERVICE = {
    "deployments of Orders",
    "deployments of Payments",
    "settings changed",
    "settings changed twice",
    "highest revision",  # Of one service or of two.
    "highest build",
}
ALWAYS_NEW = {"code.build"}  # Its value never comes back, so only its number can tell.


@dataclass(frozen=True)
class Release:
    id: str
    service: str
    after: float  # Seconds from the start of the case.
    changes: tuple[str, ...]  # Such as "receipt.title: Thank you -> Thanks".
    number: int  # In the name of the revision.
    previous: int

    @property
    def settings(self) -> set[str]:
        return {change.split(":")[0] for change in self.changes}

    @property
    def dull(self) -> set[str]:
        """The settings that cannot bring a fault, and the values they got."""
        dull = [c for c in self.changes if c.split(":")[0] not in SUSPICIOUS]
        names = {change.split(":")[0] for change in dull}
        values = {
            change.split(": ")[0] + ": " + change.split(" -> ")[1]
            for change in dull
            if change.split(":")[0] not in ALWAYS_NEW
        }
        return names | values

    @property
    def build(self) -> int:
        for change in self.changes:
            if change.startswith("code.build:"):
                return int(change.rsplit("-", 1)[1])
        return 0

    @property
    def build_step(self) -> int:
        """How far the build number went up."""
        for change in self.changes:
            if change.startswith("code.build:"):
                old, new = change.split(": ")[1].split(" -> ")
                return int(new.split("-")[1]) - int(old.split("-")[1])
        return 0


@dataclass(frozen=True)
class Shape:
    """All that this check may know about one case."""

    place: int  # Its place in the set, by time.
    seconds: float
    releases: tuple[Release, ...]


def number_of(revision: str) -> int:
    return int(revision.rsplit("r", 1)[1])


def shape_of(case: Case, place: int) -> Shape:
    start = case.manifest.start
    releases = [
        Release(
            id=item.id,
            service=item.service,
            after=(item.event_time - start).total_seconds(),
            changes=tuple(item.payload["diff"]),
            number=number_of(item.revision),
            previous=number_of(item.payload["previous"]),
        )
        for item in case.evidence
        if item.source == "deployment"
    ]
    return Shape(
        place=place,
        seconds=(case.manifest.cutoff - start).total_seconds(),
        releases=tuple(sorted(releases, key=lambda release: release.after)),
    )


def features_of_case(shape: Shape) -> dict[str, float]:
    releases = shape.releases
    sizes = [len(release.changes) for release in releases] or [0]
    times = [release.after for release in releases] or [0]
    gaps = [later - earlier for earlier, later in pairwise(times)] or [0]
    changed = [name for release in releases for name in release.settings]
    return {
        "place in the set": shape.place,
        "length": shape.seconds,
        "deployments": len(releases),
        "deployments of Orders": sum(r.service == "orders" for r in releases),
        "deployments of Payments": sum(r.service == "payments" for r in releases),
        "most changes in one": max(sizes),
        "fewest changes in one": min(sizes),
        "changes in all": sum(sizes),
        "first deployment": times[0],
        "last deployment": times[-1],
        "last deployment to the end": shape.seconds - times[-1],
        "shortest gap": min(gaps),
        "longest gap": max(gaps),
        "settings changed": len(set(changed)),
        "settings changed twice": len(changed) - len(set(changed)),
        "highest revision": max((release.number for release in releases), default=0),
        "odd revisions": sum(release.number % 2 for release in releases),
        "highest build": max((release.build for release in releases), default=0),
        "odd builds": sum(release.build % 2 for release in releases),
    }


def features_of_release(shape: Shape, index: int) -> dict[str, float]:
    releases, own = shape.releases, shape.releases[index]
    others = [len(r.changes) for r in releases if r is not own]
    return {
        "place": index,
        "place from the end": len(releases) - index,
        "changes": len(own.changes),
        "more changes than the others": len(own.changes) - max(others, default=0),
        "fewer changes than the others": len(own.changes) - min(others, default=0),
        "of Orders": own.service == "orders",
        "from the start": own.after,
        "to the end": shape.seconds - own.after,
        "since the one before": own.after - releases[index - 1].after if index else -1,
        "until the next": releases[index + 1].after - own.after
        if index + 1 < len(releases)
        else -1,
        "step of the revision": own.number - own.previous,
        "step of the build": own.build_step,
        "revision": own.number,
        "odd revision": own.number % 2,
        "build": own.build,
        "odd build": own.build % 2,
    }


def with_dull(table: list[dict[str, float]], dull: list[list[set[str]]]) -> None:
    """Add how often each dull setting was changed, and each value that it got."""
    names = sorted({name for row in dull for one in row for name in one})
    for features, row in zip(table, dull, strict=True):
        for name in names:
            features[f"changes {name}"] = sum(name in one for one in row)


# --- How well does one feature separate them, and would chance do as well?


@dataclass(frozen=True)
class Sign:
    """One range of one feature. `inside` has a bit for each row that is in the range."""

    text: str
    inside: int


def signs(table: list[dict[str, float]]) -> list[Sign]:
    found: dict[int, Sign] = {}
    for name in table[0]:
        values = sorted({row[name] for row in table})
        if len(values) > MOST_VALUES:
            step = (len(values) - 1) / (MOST_VALUES - 1)
            values = [values[round(step * number)] for number in range(MOST_VALUES)]
        for start, low in enumerate(values):
            for high in values[start:]:
                inside = sum(
                    1 << row
                    for row, own in enumerate(table)
                    if low <= own[name] <= high
                )
                found.setdefault(inside, Sign(f"{name}: {low:g} to {high:g}", inside))
    return list(found.values())


def separation(inside: int, wanted: int, rows: int) -> float:
    """0 is no use at all, 1 is always right. It counts both ways round."""
    many = wanted.bit_count()
    hits = (inside & wanted).bit_count()
    false = inside.bit_count() - hits
    return abs(hits / many - false / (rows - many))


@dataclass(frozen=True)
class Finding:
    question: str
    sign: str
    strength: float
    chance: float  # How often shuffled answers are separated at least as well.

    @property
    def is_leak(self) -> bool:
        return self.chance < MIN_CHANCE


def strongest(
    question: str,
    table: list[dict[str, float]],
    wanted: int,
    shuffled: Callable[[random.Random], int],
    shuffles: int = SHUFFLES,
) -> Finding:
    options, rows = signs(table), len(table)

    def best(answers: int) -> tuple[float, str]:
        return max((separation(o.inside, answers, rows), o.text) for o in options)

    strength, sign = best(wanted)
    dice = random.Random(0)
    as_good = sum(best(shuffled(dice))[0] >= strength for _ in range(shuffles))
    return Finding(question, sign, strength, (as_good + 1) / (shuffles + 1))


def bits(rows: Iterable[int]) -> int:
    return sum(1 << row for row in rows)


def find_leaks(
    shapes: list[Shape],
    verdicts: list[str],
    triggers: list[str | None],
    faults: list[str | None],
    shuffles: int = SHUFFLES,
) -> list[Finding]:
    """The best sign for each verdict, for each fault, and for the release to blame."""
    findings, table = [], [features_of_case(shape) for shape in shapes]
    no_service = [
        {name: value for name, value in row.items() if name not in OF_THE_SERVICE}
        for row in table
    ]
    with_dull(table, [[r.dull for r in shape.releases] for shape in shapes])
    questions = [(answer, verdicts, table) for answer in sorted(set(verdicts))]
    questions += [
        (answer, faults, no_service) for answer in sorted(set(faults) - {None})
    ]
    for answer, answers, features in questions:
        own = [row for row, other in enumerate(answers) if other == answer]
        findings.append(
            strongest(
                f"is it {answer}?",
                features,
                bits(own),
                lambda dice, own=own: bits(dice.sample(range(len(shapes)), len(own))),
                shuffles,
            )
        )

    table, blamed, groups, dull = [], [], [], []
    for shape, trigger in zip(shapes, triggers, strict=True):
        if trigger is None:
            continue
        groups.append(range(len(table), len(table) + len(shape.releases)))
        for index, release in enumerate(shape.releases):
            if release.id == trigger:
                blamed.append(len(table))
            table.append(features_of_release(shape, index))
            dull.append([release.dull])
    with_dull(table, dull)
    findings.append(
        strongest(
            "which release is to blame?",
            table,
            bits(blamed),
            lambda dice: bits(dice.choice(group) for group in groups),
            shuffles,
        )
    )
    return findings


def check(labels: Path, cases: Path) -> list[Finding]:
    files = sorted(labels.glob("case-*.json"))
    own = [Label.model_validate_json(file.read_text()) for file in files]
    shapes = [
        shape_of(load_case(cases / label.case_id), place)
        for place, label in enumerate(own)
    ]
    return find_leaks(
        shapes,
        [label.expected_verdict for label in own],
        [label.trigger_evidence for label in own],
        [label.mechanism for label in own],
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.leaks")
    parser.add_argument("labels", type=Path)
    parser.add_argument("cases", type=Path)
    options = parser.parse_args()
    findings = check(options.labels, options.cases)
    for found in findings:
        print(
            f"{'LEAK' if found.is_leak else 'ok  '} {found.question:28} "
            f"best sign: {found.sign}, separates {found.strength:.2f} of 1, "
            f"chance does as well in {found.chance:.1%}"
        )
    return 1 if any(found.is_leak for found in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
