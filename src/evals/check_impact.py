"""Check the list of harmed orders against the provider's ledger and against k6.

uv run python -m evals.check_impact CAPTURE CASE

It shares no counting code with rootcase: k6 wrote down what every customer saw, and the
ledger says what was really charged. Each customer pays an amount that nobody else pays,
so the amount links the two to an order. Why there was no charge is something that only
the events of Payments say.

Each of them has its own clock. When something happened right at a limit, both sides of it
are accepted, but nothing else is. `too_close` names these orders.
"""

import argparse
import copy
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from rootcase.case import HarmedOrder, ImpactV2
from rootcase.replay import load_case

DEADLINE = 30  # Seconds from the first press, as in PLAN.md section 4.
# k6, the services and the database each write down their own time. An event this close to
# a limit may be on either side of it.
MARGIN = 0.5
PAID, DECLINED, REFUSED = 201, 402, 422
# How many charges an order in this state may have in the ledger.
CHARGES = {
    "needs_reconciliation": lambda n: n != 1,
    "charged_but_unconfirmed": lambda n: n == 1,
    "completed": lambda n: n == 1,
    "declined": lambda n: n == 0,
    "failed": lambda n: n == 0,
    "stuck": lambda n: n == 0,
    "in_progress": lambda n: n <= 1,
}


@dataclass
class Result:
    compared: int = 0
    too_close: list[str] = field(default_factory=list)
    harmed: list[str] = field(default_factory=list)  # By the ledger and k6 alone.
    differences: list[str] = field(default_factory=list)


def rows(file: Path) -> list[dict]:
    return [json.loads(line) for line in file.read_text().splitlines()]


def seconds(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def is_error(press: dict) -> bool:
    return press["status"] == 0 or press["status"] >= 500


class Customer:
    """What one customer saw, and what the ledger says about their order."""

    def __init__(self, order, presses, charges, outcomes, saved, cutoff):
        self.order = order
        presses = sorted(presses, key=lambda press: press["began"])
        self.saved = saved
        self.cutoff = cutoff
        self.deadline = presses[0]["began"] + DEADLINE
        self.errors = [press["ended"] for press in presses if is_error(press)]
        self.answers = [press for press in presses if not is_error(press)]
        self.charges = [seconds(charge["at"]) for charge in charges]
        self.charged = {(row["amount_minor"], row["currency"]) for row in charges}
        self.outcomes = [(event["kind"], seconds(event["at"])) for event in outcomes]

    @property
    def contradictions(self) -> list[str]:
        """What k6 and the ledger do not agree on, whatever the list says."""
        found = []
        if self.charged - {(self.order["amount_minor"], self.order["currency"])}:
            found.append("the ledger charged another amount or currency")
        if self.charges and any(press["status"] == DECLINED for press in self.answers):
            found.append("k6 saw it declined, but the ledger has a charge")
        return found

    @property
    def is_confirmed(self) -> bool:
        """Orders said so. The answer may still have been on its way at the cutoff."""
        return any(
            press["status"] == PAID and press["began"] <= self.cutoff
            for press in self.answers
        )

    def before(self, times: list[float]) -> int:
        return sum(time <= self.cutoff for time in times)

    @property
    def is_too_close(self) -> bool:
        """The answer depends on something that happened right at a limit."""
        if abs(self.saved - self.cutoff) < MARGIN:
            return True
        answered = [press["ended"] for press in self.answers]
        at_cutoff = [*answered, *self.charges]
        if not any(time < self.cutoff - MARGIN for time in self.errors):
            at_cutoff += self.errors  # An earlier error decides it anyway.
        if not any(time < self.deadline - MARGIN for time in answered):
            at_cutoff.append(self.deadline)  # An answer in time makes it irrelevant.
        return any(abs(time - self.cutoff) < MARGIN for time in at_cutoff) or any(
            abs(time - self.deadline) < MARGIN for time in answered
        )

    @property
    def is_past_deadline(self) -> bool:
        return self.cutoff > self.deadline

    @property
    def harm(self) -> str | None:
        """Why this customer was harmed, or None."""
        if errors := self.before(self.errors):
            return f"k6 saw {errors} errors"
        if (charges := self.before(self.charges)) > 1:
            return f"the ledger has {charges} charges"
        confirmed = [p for p in self.answers if p["status"] == PAID]
        if (
            self.is_past_deadline
            and not charges
            and self.before([press["ended"] for press in confirmed])
        ):
            return "k6 saw a confirmation, but the ledger has no charge"
        in_time = [press for press in self.answers if press["ended"] <= self.deadline]
        if self.is_past_deadline and not in_time:
            return "k6 saw no answer in time"
        return None

    def problem(self, listed: HarmedOrder | None) -> str | None:
        """What is wrong with the list about this order, or None."""
        if not self.is_too_close:
            return self.problem_now(listed)
        times = [self.saved, *self.charges, *self.errors, self.deadline]
        times += [press["ended"] for press in self.answers]
        times += [time for _, time in self.outcomes]
        near = [time for time in times if abs(time - self.cutoff) < MARGIN]
        found = []
        for cutoff in [self.cutoff, self.cutoff - MARGIN, self.cutoff + MARGIN, *near]:
            for shift in (0, -MARGIN, MARGIN):
                other = copy.copy(self)
                other.cutoff, other.deadline = cutoff, self.deadline + shift
                found.append(other.problem_now(listed))
        return None if None in found else found[0]

    def problem_now(self, listed: HarmedOrder | None) -> str | None:
        harm = self.harm if self.saved <= self.cutoff else None
        if listed is None:
            return f"{harm}, but it is not in the list" if harm else None
        if not harm:
            return "in the list, but nothing shows harm"
        return self.problem_with(listed)

    def problem_with(self, listed: HarmedOrder) -> str | None:
        charges = self.before(self.charges)
        kinds = {kind for kind, time in self.outcomes if time <= self.cutoff}
        if (listed.amount_minor, listed.currency) != (
            self.order["amount_minor"],
            self.order["currency"],
        ):
            return "another amount or currency than the order and k6"
        if not CHARGES[listed.state](charges):
            return f"{listed.state}, but the ledger has {charges} charges"
        if listed.state in ("stuck", "charged_but_unconfirmed", "in_progress") and (
            self.is_past_deadline == (listed.state == "in_progress")
        ):
            return f"{listed.state}, but k6 says otherwise about the deadline"
        if listed.state == "completed" and not self.is_confirmed:
            return "completed, but k6 saw no confirmation"
        if (
            listed.state == "needs_reconciliation"
            and not charges
            and not self.is_confirmed
        ):
            return "needs_reconciliation, but it was neither charged nor confirmed"
        if listed.state == "failed" and "refused" not in kinds:
            return "failed, but Payments never refused it"
        if listed.state in ("stuck", "in_progress") and kinds & {"declined", "refused"}:
            return f"{listed.state}, but Payments had already answered"
        for press in self.answers:
            if press["ended"] > self.cutoff:
                continue
            if press["status"] == PAID and listed.state not in (
                "completed",
                "needs_reconciliation",
            ):
                return f"{listed.state}, but k6 saw a confirmation"
            if press["status"] == DECLINED and listed.state != "declined":
                return f"{listed.state}, but k6 saw a declined card"
            if press["status"] == DECLINED:
                kinds.add("declined")
        if listed.state == "declined" and "declined" not in kinds:
            return "declined, but neither k6 nor Payments says so"
        return None


def compare(capture: Path, impact: ImpactV2) -> Result:
    """Look at every order, harmed or not."""
    cutoff = seconds(json.loads((capture / "capture.json").read_text())["cutoff"])
    presses, charges, outcomes = (defaultdict(list) for _ in range(3))
    for press in rows(capture / "presses.jsonl"):
        presses[press["amount_minor"]].append(press)
    for charge in rows(capture / "ledger.jsonl"):
        charges[charge["order_id"]].append(charge)
    for event in rows(capture / "payments.jsonl"):
        outcomes[event["order_id"]].append(event)
    first_saved = {}
    for change in rows(capture / "history.jsonl"):
        first_saved.setdefault(change["order_id"], seconds(change["since"]))
    listed = {order.order_id: order for order in impact.harmed}

    result, orders, close = Result(), rows(capture / "orders.jsonl"), []
    result.differences += [
        f"{order_id}: the ledger has a charge, but there is no such order"
        for order_id in charges.keys() - first_saved.keys()
    ]
    for order in orders:
        order_id, amount = order["order_id"], order["amount_minor"]
        saved = first_saved[order_id]
        if saved >= cutoff + MARGIN:
            continue  # At the cutoff, this customer had no order yet.
        own = presses.pop(amount, [])
        if abs(saved - cutoff) < MARGIN:
            close += own
        if not own:
            result.differences.append(f"{order_id}: k6 has no customer for this order")
            continue
        customer = Customer(
            order, own, charges[order_id], outcomes[order_id], saved, cutoff
        )
        result.differences += [f"{order_id}: {c}" for c in customer.contradictions]
        if problem := customer.problem(listed.pop(order_id, None)):
            result.differences.append(f"{order_id}: {problem}")
        if customer.is_too_close:
            result.too_close.append(order_id)
            continue
        result.compared += 1
        if customer.harm:
            result.harmed.append(order_id)
    result.differences += [f"{order_id}: there is no such order" for order_id in listed]

    # Who is left pressed "Pay", but had no order at the cutoff. k6 sends only valid
    # checkouts, so whatever the answer was, it was not the customer's mistake.
    left = [press for own in presses.values() for press in own]
    fewest = sum(press["ended"] < cutoff - MARGIN for press in left)
    most = sum(press["began"] < cutoff for press in left + close)
    without = impact.requests_without_order
    counted = without.not_confirmed_saved + without.rejected
    if not fewest <= counted <= most:
        result.differences.append(
            f"the case has {counted} requests without an order, but k6 sent "
            f"{fewest} to {most} for customers who had none"
        )
    answered = sum(press["ended"] < cutoff + MARGIN for press in left + close)
    refused = sum(p["status"] == REFUSED and p["ended"] < cutoff - MARGIN for p in left)
    if counted <= most and not refused <= without.rejected <= answered:
        result.differences.append(
            f"the case has {without.rejected} rejected requests, but k6 saw at "
            + (
                f"most {answered}"
                if without.rejected > answered
                else f"least {refused}"
            )
        )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.check_impact")
    parser.add_argument("capture", type=Path)
    parser.add_argument("case", type=Path)
    options = parser.parse_args()
    result = compare(options.capture, load_case(options.case).impact)
    for difference in result.differences:
        print(difference)
    print(
        f"{result.compared} orders compared, {len(result.differences)} differences, "
        f"{len(result.too_close)} near a limit, where both sides of it are accepted"
    )
    return 1 if result.differences else 0


if __name__ == "__main__":
    sys.exit(main())
