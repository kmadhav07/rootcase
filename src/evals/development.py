"""The twenty development cases of M2: plan them, make them, and write their labels.

uv run python -m evals.development plan
uv run python -m evals.development make labels/development/recipes/07.json

A recipe says what happens and when. The same seed gives the same recipes. Making one
again gives another case of the same kind, because every customer is a little different.

The releases are drawn before anybody knows what the case will be: how many there are, when
they come and how much each one changes. Only then does one of them get the fault, or not.
Version 1 of these cases did it the other way round, and the size of a release gave the
answer away. See labels/development-v1/README.md.
"""

import argparse
import json
import random
import signal
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from evals.check_impact import PAID, compare, rows, seconds
from evals.label import Label
from evals.leaks import Finding, Release, Shape, find_leaks, number_of
from evals.score import KNOWN
from rootcase.case import Case
from rootcase.replay import load_case
from rootcase.seal import Rejected, seal
from shop.capture import Lock, Spike, Step, capture, interrupt
from shop.revisions import diff

# Version 1 had 20261226. Counted up from 2: the first whose twenty plans give nothing away.
SEED = 3
LABELS = Path("labels/development")
CASES = Path("cases/development")
CAPTURES = Path("captures/development")
RATE = 10

# What each fault changes. Everything else that a revision changes is harmless.
FAULTS = {
    "provider_timeout": ("payments", "fraud.review", "before_charge"),
    "pool_starvation": ("orders", "receipt.send", "with_confirmation"),
    "slow_query": ("orders", "receipt.greeting", "by_earlier_orders"),
    "validation_regression": ("orders", "checkout.rules", "rules-5"),
}
# The settings that can bring a fault, with values that do not. Every release changes
# exactly one of them, whether it brings a fault or not.
SUSPICIOUS = {
    "fraud.review": ["after_answer", "next_morning", "before_payout"],
    "receipt.send": ["after_answer", "in_batches", "with_statement"],
    "receipt.greeting": ["same_for_all", "by_time_of_day", "by_language"],
    "checkout.rules": ["rules-4", "rules-6"],
}
SERVICE_OF = {name: service for service, name, _ in FAULTS.values()}
# Settings that can never hurt. A release also changes one or two of these.
DULL = {
    "orders": {
        "receipt.title": [
            "Thank you",
            "Thanks for your order",
            "Your order is on its way",
            "Thanks for shopping with us",
        ],
        "receipt.footer": ["help-centre", "help-centre-and-returns", "chat-and-phone"],
        "page.banner": ["none", "free-returns", "season-sale"],
    },
    "payments": {
        "statement.text": ["SHOP", "SHOP ONLINE", "SHOP ONLINE STORE"],
        "statement.language": ["en", "en-and-hi"],
        "report.time": ["02:00", "03:30", "05:00"],
    },
}
PREFIX = {"orders": "ord-r", "payments": "pay-r"}


class PlannedStep(BaseModel):
    after: float
    service: Literal["orders", "payments"]
    revision: str


class PlannedSpike(BaseModel):
    after: float
    seconds: int
    rate: int


class PlannedLock(BaseModel):
    after: float
    table: str
    held_s: float
    pause_s: float


class Recipe(BaseModel):
    number: int
    kind: str  # One of the four faults, "healthy" or "insufficient_evidence".
    why: str
    happens_at: int  # Seconds from the start to the fault, or to what looks like one.
    seconds: int  # From the start to the cutoff.
    trigger: str | None  # The revision that brings the fault.
    revisions: dict[str, dict[str, dict[str, str]]]
    steps: list[PlannedStep]
    spike: PlannedSpike | None = None
    lock: PlannedLock | None = None


# --- Planning


class Fleet:
    """The revisions of one case, each a small change of the one before."""

    def __init__(self, dice: random.Random, broken: str | None = None):
        """`broken` is a fault that is there from the start."""
        self.dice = dice
        self.number = {service: dice.randint(10, 30) for service in DULL}
        self.table = {service: {} for service in DULL}
        for service, dull in DULL.items():
            first = {name: dice.choice(values) for name, values in dull.items()}
            for name, values in SUSPICIOUS.items():
                if SERVICE_OF[name] == service:
                    first[name] = dice.choice(values)
            first["code.build"] = f"{service}-{dice.randint(100, 180)}"
            first["docs.runbook"] = f"{service}-{dice.randint(1, 9)}"
            if broken and FAULTS[broken][0] == service:
                _, name, value = FAULTS[broken]
                first[name] = value
            self.table[service][self.name(service)] = first

    def name(self, service: str) -> str:
        return f"{PREFIX[service]}{self.number[service]}"

    def release(self, suspicious: str, fault: str | None = None) -> str:
        """Add a revision that changes this setting, harmlessly or not, and dull ones."""
        service = SERVICE_OF[suspicious]
        settings = dict(self.table[service][self.name(service)])
        dull = DULL[service]
        changed = self.dice.sample(sorted(dull), self.dice.randint(1, 2))
        for name, values in [
            (suspicious, SUSPICIOUS[suspicious]),
            *((name, dull[name]) for name in changed),
        ]:
            others = [value for value in values if value != settings[name]]
            settings[name] = self.dice.choice(others)
        if fault:
            settings[suspicious] = FAULTS[fault][2]
        build, number = settings["code.build"].split("-")
        settings["code.build"] = f"{build}-{int(number) + self.dice.randint(1, 4)}"
        self.number[service] += self.dice.randint(1, 3)
        self.table[service][self.name(service)] = settings
        return self.name(service)


WHY = {
    "provider_timeout": "Payments reviews before it charges, longer than Orders waits.",
    "pool_starvation": "Receipts are sent while a database connection is held.",
    "slow_query": "The greeting needs a statement that takes one to two seconds.",
    "validation_regression": "The new rules refuse a currency that was accepted.",
    "quiet": "Nothing is wrong. All releases are harmless.",
    "spike": "Nothing is wrong. More customers come just after a harmless release.",
    "before": "The fault was there when the recording began, so no change is recorded.",
    "orders.orders": "Something outside the shop blocks the orders again and again. "
    "just after a harmless release. The records show that saving is slow, but not why.",
    "payments.ledger": "Something outside the shop blocks the ledger again and again, "
    "just after a harmless release. The records do not show why.",
}


# How many releases a case has, and which of them is the one that matters. Each number and
# then each place comes equally often.
TWO, THREE = [(2, 0), (2, 1)] * 3, [(3, 0), (3, 1), (3, 2)] * 2
LOCK_WAITS = 2  # Seconds from the release to the first lock.


def plan_one(
    dice: random.Random, what: str, broken: str | None, place: tuple[int, int]
) -> dict:
    """Everything about a case except its number."""
    # First what is the same for every kind of case.
    many, chosen = place
    times = [dice.randint(45, 60)]
    for _ in range(many - 1):
        times.append(times[-1] + dice.randint(4, 20))
    # Each release leaves 60 to 150 seconds until the cutoff, so each could be the one.
    seconds = dice.randint(times[-1] + 60, times[0] + 150)

    # Then what this one is about.
    touched = [name for name in SUSPICIOUS if not broken or name != FAULTS[broken][1]]
    subjects = dice.sample(touched, many)
    if what in FAULTS:
        own = FAULTS[what][1]
        if own in subjects:
            subjects.remove(own)
        subjects = subjects[: many - 1]
        subjects.insert(chosen, own)
    fleet = Fleet(dice, broken)
    steps = [
        PlannedStep(
            after=after,
            service=SERVICE_OF[subject],
            revision=fleet.release(
                subject, what if what in FAULTS and index == chosen else None
            ),
        )
        for index, (after, subject) in enumerate(zip(times, subjects, strict=True))
    ]
    happens_at, kind, spike, lock = times[chosen], what, None, None
    if what == "spike":
        spike = PlannedSpike(
            after=happens_at, seconds=dice.randint(25, 45), rate=dice.randint(15, 25)
        )
    if "." in what:
        lock = PlannedLock(
            after=happens_at + LOCK_WAITS, table=what, held_s=2.6, pause_s=1.4
        )
    if what not in FAULTS:
        hurts = lock or what == "before"
        kind = "insufficient_evidence" if hurts else "healthy"
    return {
        "kind": kind,
        "why": WHY[what],
        "happens_at": happens_at,
        "seconds": seconds,
        "trigger": steps[chosen].revision if what in FAULTS else None,
        "revisions": fleet.table,
        "steps": steps,
        "spike": spike,
        "lock": lock,
    }


def recipes(seed: int) -> list[Recipe]:
    dice = random.Random(seed)
    known = [(fault, None) for fault in FAULTS for _ in range(3)]
    others = [("quiet", None), ("quiet", None), ("spike", None), ("spike", None)]
    others += [("orders.orders", None), ("payments.ledger", None)]
    others += [("before", fault) for fault in dice.sample(sorted(FAULTS), 2)]
    # In each verdict, half of the cases have two releases and half have three.
    places = dice.sample(TWO + THREE, len(known))
    for _ in ("healthy", "insufficient_evidence"):
        places += dice.sample(dice.sample(TWO, 2) + dice.sample(THREE, 2), 4)
    wanted = list(zip(known + others, places, strict=True))
    dice.shuffle(wanted)
    planned, used = [], set()
    for number, ((what, broken), place) in enumerate(wanted, start=1):
        one = plan_one(dice, what, broken, place)
        # A name may not mean the same fault twice.
        while (one["trigger"], what) in used:
            one = plan_one(dice, what, broken, place)
        if one["trigger"]:
            used.add((one["trigger"], what))
        planned.append(Recipe(number=number, **one))
    return planned


def shape_of_recipe(recipe: Recipe) -> Shape:
    """What a reader of the finished case will see around the evidence."""
    releases = []
    for step in recipe.steps:
        table = recipe.revisions[step.service]
        names = list(table)
        previous = names[names.index(step.revision) - 1]
        releases.append(
            Release(
                id=step.revision,
                service=step.service,
                after=step.after,
                changes=tuple(diff(table[previous], table[step.revision])),
                number=number_of(step.revision),
                previous=number_of(previous),
            )
        )
    return Shape(recipe.number, recipe.seconds, tuple(releases))


def leaks_of(planned: list[Recipe], **options) -> list[Finding]:
    return find_leaks(
        [shape_of_recipe(recipe) for recipe in planned],
        ["diagnosed" if r.kind in KNOWN else r.kind for r in planned],
        [recipe.trigger for recipe in planned],
        [recipe.kind if recipe.kind in KNOWN else None for recipe in planned],
        **options,
    )


# --- Making


class NotAsPlanned(Exception):
    """The case does not show what the recipe says. It is not used, and that is logged."""


def spans(item) -> dict[str, dict]:
    return {span["name"]: span for span in item.payload.get("spans", [])}


def shows(fault: str, item) -> bool:
    """True if this record alone shows the fault at work."""
    found, message = spans(item), item.payload.get("message")
    if fault == "provider_timeout":
        call, charge = found.get("call payments"), found.get("POST /charges")
        return bool(
            call
            and charge
            and call.get("status") == "deadline_exceeded"
            and charge["duration_ms"] > call["duration_ms"]
        )
    if fault == "pool_starvation":
        return message == "database unavailable" or "send receipt" in found
    if fault == "slow_query":
        counted = found.get("db: count earlier orders", {})
        return counted.get("duration_ms", 0) - counted.get("waited_ms", 0) >= 1000
    return message == "checkout refused"


def write_label(recipe: Recipe, case: Case, harmed: list[str], unclear: list[str]):
    windows = [i for i in case.evidence if i.payload.get("name") == "checkout_requests"]
    begins = case.manifest.start.timestamp() + recipe.happens_at
    before = [item for item in windows if item.event_time.timestamp() <= begins]
    after = [item for item in windows if item.event_time.timestamp() > begins]
    label = {
        "case_id": case.manifest.case_id,
        "mechanism": None,
        "trigger": None,
        "expected_verdict": recipe.kind,
        "reference_evidence": [item.id for item in windows],
        "harmed": harmed,
        "harmed_unclear": unclear,
    }
    if recipe.kind in KNOWN:
        [change] = [
            item
            for item in case.evidence
            if item.source == "deployment" and item.revision == recipe.trigger
        ]
        proof = [item.id for item in case.evidence if shows(recipe.kind, item)][:6]
        if not proof:
            raise NotAsPlanned("no record of the case shows the fault at work")
        label |= {
            "mechanism": recipe.kind,
            "trigger": f"{change.service} deployment {change.payload['previous']} to "
            f"{change.revision}",
            "expected_verdict": "diagnosed",
            "reference_evidence": [change.id, *proof, before[-1].id, after[0].id],
            "trigger_evidence": change.id,
        }
    return Label(**label)


def check_customers(recipe: Recipe, folder: Path) -> None:
    """k6 must have seen what the recipe says: no trouble at all, or some."""
    facts = json.loads((folder / "capture.json").read_text())
    moment = seconds(facts["start"]) + recipe.happens_at
    presses = rows(folder / "presses.jsonl")
    hurt = [press for press in presses if press["status"] not in (PAID, 402)]
    slow = [press for press in presses if press["ended"] - press["began"] > 1]
    if recipe.kind == "healthy" and (hurt or slow):
        raise NotAsPlanned(f"{len(hurt)} errors and {len(slow)} slow answers")
    if recipe.kind != "healthy" and not hurt + slow:
        raise NotAsPlanned("no customer noticed anything")
    early = [press for press in hurt + slow if press["ended"] < moment]
    if early and (recipe.kind in KNOWN or recipe.lock):
        raise NotAsPlanned(f"{len(early)} customers had trouble before the fault")


def make(recipe: Recipe, captures: Path, cases: Path, labels: Path) -> str | None:
    """Capture, seal, check and label. Return the case ID, or None if it was rejected."""
    labels.mkdir(parents=True, exist_ok=True)
    folder = capture(
        captures,
        recipe.seconds,
        RATE,
        [Step(**step.model_dump()) for step in recipe.steps],
        recipe.revisions,
        Spike(**recipe.spike.model_dump()) if recipe.spike else None,
        Lock(**recipe.lock.model_dump()) if recipe.lock else None,
    )
    attempt = {"recipe": recipe.number, "capture": folder.name}
    try:
        check_customers(recipe, folder)
        # Sealed beside the captures first: only a case that is right becomes public.
        checked = seal(folder, captures / "sealed")
        case = load_case(checked)
        truth = compare(folder, case.impact)
        if truth.differences:
            raise NotAsPlanned(*truth.differences)
        label = write_label(recipe, case, truth.harmed, truth.too_close)
    except (Rejected, NotAsPlanned) as error:
        attempt |= {"result": "rejected", "reasons": list(error.args)}
    else:
        cases.mkdir(parents=True, exist_ok=True)
        checked.rename(cases / checked.name)
        text = label.model_dump_json(indent=2) + "\n"
        (labels / f"{label.case_id}.json").write_text(text)
        attempt |= {"result": "sealed", "case": label.case_id, "reasons": []}
    with (labels / "attempts.jsonl").open("a") as log:
        log.write(json.dumps(attempt) + "\n")
    return attempt.get("case")


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.development")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="write the twenty recipes")
    making = commands.add_parser("make", help="capture, seal and label recipes")
    making.add_argument("recipe", type=Path)
    making.add_argument("--captures", type=Path, default=CAPTURES)
    making.add_argument("--cases", type=Path, default=CASES)
    making.add_argument("--labels", type=Path, default=LABELS)
    options = parser.parse_args()
    if options.command == "plan":
        planned = recipes(SEED)
        if leaks := [found for found in leaks_of(planned) if found.is_leak]:
            print(f"not written, the plan gives answers away: {leaks}", file=sys.stderr)
            return 1
        folder = LABELS / "recipes"
        folder.mkdir(parents=True, exist_ok=True)
        for recipe in planned:
            text = recipe.model_dump_json(indent=2) + "\n"
            (folder / f"{recipe.number:02}.json").write_text(text)
        return 0

    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, interrupt)
    try:
        recipe = Recipe.model_validate_json(options.recipe.read_text())
        case_id = make(recipe, options.captures, options.cases, options.labels)
    except KeyboardInterrupt:
        print("interrupted: everything was cleaned up", file=sys.stderr)
        return 130
    except (RuntimeError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"recipe {recipe.number}: {case_id or 'rejected, see attempts.jsonl'}")
    return 0 if case_id else 1


if __name__ == "__main__":
    sys.exit(main())
