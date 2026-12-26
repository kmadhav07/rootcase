"""The twenty development cases of M2: plan them, make them, and write their labels.

uv run python -m evals.development plan
uv run python -m evals.development make labels/development/recipes/07.json

A recipe says what happens and when. The same seed gives the same recipes. Making one
again gives another case of the same kind, because every customer is a little different.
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
from evals.score import KNOWN
from rootcase.case import Case
from rootcase.replay import load_case
from rootcase.seal import Rejected, seal
from shop.capture import Lock, Spike, Step, capture, interrupt

SEED = 20261226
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
# Settings and their harmless values. Each fault hides among harmless changes of the same
# setting in other cases.
HARMLESS = {
    "orders": {
        "receipt.title": [
            "Thank you",
            "Thanks for your order",
            "Your order is on its way",
            "Thanks for shopping with us",
        ],
        "receipt.footer": ["help-centre", "help-centre-and-returns", "chat-and-phone"],
        "receipt.send": ["after_answer", "in_batches"],
        "receipt.greeting": ["same_for_all", "by_time_of_day"],
        "checkout.rules": ["rules-4", "rules-6"],
    },
    "payments": {
        "fraud.review": ["after_answer", "next_morning"],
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
        self.number = {name: dice.randint(10, 30) for name in HARMLESS}
        self.table = {name: {} for name in HARMLESS}
        for service, settings in HARMLESS.items():
            first = {name: dice.choice(values) for name, values in settings.items()}
            first["code.build"] = f"{service}-{dice.randint(100, 180)}"
            first["docs.runbook"] = f"{service}-{dice.randint(1, 9)}"
            if broken and FAULTS[broken][0] == service:
                _, name, value = FAULTS[broken]
                first[name] = value
            self.table[service][self.name(service)] = first

    def name(self, service: str) -> str:
        return f"{PREFIX[service]}{self.number[service]}"

    def release(self, service: str, fault: str | None = None) -> str:
        """Add a revision with two or three harmless changes, and maybe a fault."""
        settings = dict(self.table[service][self.name(service)])
        own = FAULTS[fault][1] if fault else None
        # A fault that is active stays, or a later release would repair it.
        faults = {(name, value) for _, name, value in FAULTS.values()}
        free = [
            name
            for name in HARMLESS[service]
            if name != own and (name, settings[name]) not in faults
        ]
        for name in self.dice.sample(free, self.dice.randint(2, 3)):
            others = [v for v in HARMLESS[service][name] if v != settings[name]]
            settings[name] = self.dice.choice(others)
        build, number = settings["code.build"].split("-")
        settings["code.build"] = f"{build}-{int(number) + self.dice.randint(1, 4)}"
        if fault:
            settings[own] = FAULTS[fault][2]
        self.number[service] += self.dice.randint(1, 3)
        self.table[service][self.name(service)] = settings
        return self.name(service)


WHY = {
    "provider_timeout": "Payments reviews before it charges, longer than Orders waits.",
    "pool_starvation": "Receipts are sent while a database connection is held.",
    "slow_query": "The greeting needs a statement that takes one to two seconds.",
    "validation_regression": "The new rules refuse a currency that was accepted.",
    "release": "Nothing is wrong. Both services get a harmless release.",
    "quiet": "Nothing is wrong. One harmless release comes early.",
    "spike": "Nothing is wrong. More customers come for a while.",
    "spike and release": "Nothing is wrong. A release and more customers coincide.",
    "before": "The fault was there when the recording began, so no change is recorded.",
    "orders.orders": "Something outside the shop blocks the orders again and again. "
    "The records show that saving is slow, but not why.",
    "payments.ledger": "Something outside the shop blocks the ledger again and again, "
    "just after a harmless release of Payments. The records do not show why.",
}


def plan_one(dice: random.Random, what: str, broken: str | None) -> dict:
    """Everything about a case except its number."""
    happens_at = dice.randint(45, 75)
    seconds = happens_at + dice.randint(60, 150)
    fleet, steps = Fleet(dice, broken), []

    def deploy(after: float, service: str, fault: str | None = None) -> str:
        revision = fleet.release(service, fault)
        steps.append(PlannedStep(after=after, service=service, revision=revision))
        return revision

    kind, trigger, spike, lock = what, None, None, None
    early = sorted(dice.sample(range(6, happens_at - 12), 2))
    deploy(early[0], dice.choice(["orders", "payments"]))
    if what in FAULTS:
        service = FAULTS[what][0]
        other = {"orders": "payments", "payments": "orders"}[service]
        deploy(early[1], dice.choice(["orders", "payments"]))
        near = dice.choice(
            [-1, 0, 1]
        )  # A harmless release just before, never, or after.
        if near < 0:
            deploy(happens_at - dice.randint(3, 8), other)
        trigger = deploy(happens_at, service, what)
        if near > 0:
            deploy(happens_at + dice.randint(3, 8), other)
    elif what in ("release", "spike and release"):
        deploy(happens_at, "orders")
        deploy(happens_at + dice.randint(2, 6), "payments")
    elif what == "payments.ledger":
        deploy(happens_at - 2, "payments")
    if "spike" in what:
        spike = PlannedSpike(
            after=happens_at, seconds=dice.randint(25, 45), rate=dice.randint(15, 25)
        )
    if "." in what:
        kind = "insufficient_evidence"
        lock = PlannedLock(after=happens_at, table=what, held_s=2.6, pause_s=1.4)
    elif what == "before":
        kind = "insufficient_evidence"
    elif what not in FAULTS:
        kind = "healthy"
    return {
        "kind": kind,
        "why": WHY[what],
        "happens_at": happens_at,
        "seconds": seconds,
        "trigger": trigger,
        "revisions": fleet.table,
        "steps": steps,
        "spike": spike,
        "lock": lock,
    }


def recipes(seed: int) -> list[Recipe]:
    dice = random.Random(seed)
    wanted = [(fault, None) for fault in FAULTS for _ in range(3)]
    wanted += [(name, None) for name in ("quiet", "release")]
    wanted += [(name, None) for name in ("spike", "spike and release")]
    wanted += [("orders.orders", None), ("payments.ledger", None)]
    wanted += [("before", fault) for fault in dice.sample(sorted(FAULTS), 2)]
    dice.shuffle(wanted)
    planned, used = [], set()
    for number, (what, broken) in enumerate(wanted, start=1):
        one = plan_one(dice, what, broken)
        while (
            one["trigger"],
            what,
        ) in used:  # A name may not mean the same fault twice.
            one = plan_one(dice, what, broken)
        if one["trigger"]:
            used.add((one["trigger"], what))
        planned.append(Recipe(number=number, **one))
    return planned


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
        folder = LABELS / "recipes"
        folder.mkdir(parents=True, exist_ok=True)
        for recipe in recipes(SEED):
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
