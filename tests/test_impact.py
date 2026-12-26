"""M2-05: who was harmed, and how each of those orders stood at the cutoff."""

import ast
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest
from shop_tools import ROOT

from evals.check_impact import compare
from rootcase.case import HarmedOrder
from rootcase.impact import count_impact
from rootcase.replay import load_case
from rootcase.snapshot import Order, Payment
from rootcase.telemetry import Record

CUTOFF = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def at(seconds):
    return CUTOFF + timedelta(seconds=seconds)


def ns(seconds):
    return round(CUTOFF.timestamp() * 1000 + seconds * 1000) * 1_000_000


class World:
    """Orders and telemetry, written by hand. Seconds count from the cutoff."""

    def __init__(self):
        self.orders, self.records, self.numbers = [], [], count(1)

    def order(self, first, state="pending", since=None, paid=(), order_id="order"):
        """`paid` holds (operation, kind, second)."""
        payments = tuple(
            Payment(operation_id=name, order_id=order_id, kind=kind, at=at(second))
            for name, kind, second in paid
        )
        changed = at(first if since is None else since)
        self.orders.append(
            Order(order_id, 49900, "INR", at(first), state, changed, payments)
        )

    def record(self, kind, name, begin, end, trace, **fields):
        self.records.append(
            Record(
                kind=kind,
                service="orders",
                run="run",
                sequence=next(self.numbers),
                revision="ord-r1",
                name=name,
                time_ns=ns(begin),
                end_ns=ns(end),
                level=None,
                trace_id=trace,
                span_id=None,
                parent_id=None,
                fields=fields,
            )
        )

    def press(
        self, begin, end=None, status=None, order_id="order", error=None, checkout=None
    ):
        """One request. Without an end it is still open."""
        trace = f"trace-{len(self.records)}"
        started = {"method": "POST", "path": "/checkout"}
        self.record("log", "request started", begin, begin, trace, **started)
        if checkout:
            name = "checkout received"
            self.record("log", name, begin, begin, trace, checkout=checkout)
        if error:
            name = "db: save order and operation"
            self.record("span", name, begin, end, trace, error=error)
        if order_id:
            self.record("log", "order saved", begin, begin, trace, order=order_id)
        if end is not None:
            self.record("span", "POST /checkout", begin, end, trace, status=status)

    def impact(self):
        return count_impact(self.orders, self.records, CUTOFF)

    def state(self):
        """The state of the only order, or None if it was not harmed."""
        harmed = self.impact().harmed
        assert len(harmed) <= 1
        return harmed[0].state if harmed else None


@pytest.fixture
def world():
    return World()


REQUESTED = ("op-1", "requested", -39)
CHARGED = ("op-1", "charged", -38)

# --- Fact 1: was it harmed?


def test_a_normal_order_is_not_harmed(world):
    world.order(-40, "confirmed", since=-39, paid=[REQUESTED, CHARGED])
    world.press(-40, -39, 201)

    assert world.state() is None


def test_a_declined_card_is_not_harm(world):
    world.order(-40, "declined", since=-39, paid=[("op-1", "declined", -39)])
    world.press(-40, -39, 402)

    assert world.state() is None


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_one_error_is_harm_even_if_it_went_well_later(world, status):
    world.order(-40, "confirmed", since=-30, paid=[REQUESTED, CHARGED])
    world.press(-40, -38, status)
    world.press(-31, -30, 201)

    assert world.state() == "completed"


def test_an_error_after_the_cutoff_is_not_known_yet(world):
    world.order(-1)
    world.press(-1, 1, 504)

    assert world.state() is None


def test_an_order_confirmed_too_late_was_harmed(world):
    world.order(-60, "confirmed", since=-29, paid=[REQUESTED, CHARGED])
    world.press(-60, -29, 201)

    assert world.state() == "completed"


def test_an_order_confirmed_just_in_time_was_not_harmed(world):
    world.order(-60, "confirmed", since=-30, paid=[REQUESTED, CHARGED])
    world.press(-60, -30, 201)

    assert world.state() is None


def test_a_double_charge_is_harm_even_without_an_error(world):
    paid = [CHARGED, ("op-2", "charged", -30)]
    world.order(-40, "confirmed", since=-29, paid=paid)
    world.press(-40, -29, 201)

    assert world.state() == "needs_reconciliation"


# --- Fact 2: the table in PLAN.md section 4, one test for each row


def failed_once(world, first, *args, **more):
    world.order(first, *args, **more)
    world.press(first, first + 1, 504)


def test_row_1_charged_twice(world):
    paid = [CHARGED, ("op-2", "charged", -30)]
    failed_once(world, -40, "confirmed", since=-29, paid=paid)

    assert world.state() == "needs_reconciliation"


def test_row_1_confirmed_without_a_charge_past_the_deadline(world):
    failed_once(world, -40, "confirmed", since=-39, paid=[REQUESTED])

    assert world.state() == "needs_reconciliation"


def test_row_2_charged_but_unconfirmed_past_the_deadline(world):
    failed_once(world, -40, paid=[REQUESTED, CHARGED])

    assert world.state() == "charged_but_unconfirmed"


def test_row_3_charged_and_confirmed(world):
    failed_once(world, -5, "confirmed", since=-1, paid=[("op-1", "charged", -2)])

    assert world.state() == "completed"


@pytest.mark.parametrize("state", ["declined", "pending"])
def test_row_4_declined(world, state):
    # Orders may not know it yet, but Payments does.
    failed_once(world, -40, state, paid=[REQUESTED, ("op-1", "declined", -38)])

    assert world.state() == "declined"


@pytest.mark.parametrize("state", ["failed", "pending"])
def test_row_5_a_definite_failure(world, state):
    failed_once(world, -40, state, paid=[REQUESTED, ("op-1", "refused", -38)])

    assert world.state() == "failed"


def test_row_6_no_outcome_past_the_deadline(world):
    failed_once(world, -40, paid=[REQUESTED])

    assert world.state() == "stuck"


@pytest.mark.parametrize("paid", [[], [("op-1", "charged", -2)]])
def test_row_7_within_the_deadline(world, paid):
    failed_once(world, -5, paid=paid)

    assert world.state() == "in_progress"


# --- The deadline


@pytest.mark.parametrize(
    ("first", "paid", "state"),
    [
        (-30, [], "in_progress"),
        (-30.001, [], "stuck"),
        (-30, [("op-1", "charged", -1)], "in_progress"),
        (-30.001, [("op-1", "charged", -1)], "charged_but_unconfirmed"),
    ],
)
def test_the_deadline_is_exactly_30_seconds(world, first, paid, state):
    failed_once(world, first, paid=paid)

    assert world.state() == state


def test_no_answer_at_all_is_harm_only_past_the_deadline(world):
    world.order(-30.001, order_id="late")
    world.press(-30.001, order_id="late")
    world.order(-30, order_id="on time")
    world.press(-30, order_id="on time")

    assert [order.order_id for order in world.impact().harmed] == ["late"]


def test_a_retry_does_not_start_the_deadline_again(world):
    world.order(-40)
    world.press(-40, -38, 504)
    world.press(-5, -3, 504)

    assert world.state() == "stuck"


def test_the_deadline_runs_from_the_request_not_from_the_saved_order(world):
    # The request waited a second for the database before the order was saved.
    world.order(-29.5)
    world.press(-30.5)

    assert world.state() == "stuck"


# --- Requests without an order


def test_a_request_without_an_order_is_not_confirmed_saved(world):
    world.press(-40, -38, 503, order_id=None, error="OperationalError")
    world.press(-1, order_id=None)

    impact = world.impact()

    assert impact.harmed == []
    assert impact.requests_without_order.not_confirmed_saved == 2
    assert impact.requests_without_order.rejected == 0


def test_it_was_rejected_only_if_a_failure_proves_that_nothing_was_saved(world):
    # Without a connection from the pool, nothing was ever sent to the database.
    world.press(-40, -38, 503, order_id=None, error="PoolTimeout")

    without = world.impact().requests_without_order

    assert (without.rejected, without.not_confirmed_saved) == (1, 0)


def test_a_request_that_ended_before_anything_was_saved_was_rejected(world):
    # The save is timed even when it fails, so without that span it was never tried.
    world.press(-40, -38, 503, order_id=None)

    without = world.impact().requests_without_order

    assert (without.rejected, without.not_confirmed_saved) == (1, 0)


def test_a_checkout_that_a_rule_refused_was_rejected(world):
    world.press(-40, -39, 422, order_id=None)
    trace = world.records[-1].trace_id
    world.record("log", "checkout refused", -39, -39, trace, rule="currency")

    without = world.impact().requests_without_order

    assert (without.rejected, without.not_confirmed_saved) == (1, 0)


def test_a_malformed_request_is_not_harm(world):
    world.press(-40, -39, 422, order_id=None)

    impact = world.impact()

    assert impact.harmed == []
    assert impact.requests_without_order.not_confirmed_saved == 0
    assert impact.requests_without_order.rejected == 0


def test_other_requests_than_checkouts_are_not_counted(world):
    started = {"method": "GET", "path": "/health"}
    world.record("log", "request started", -9, -9, "trace", **started)

    assert world.impact().requests_without_order.not_confirmed_saved == 0


# --- An error before the order was saved, and the same customer again


def test_an_earlier_error_belongs_to_the_order_of_the_same_checkout(world):
    world.press(-20, -18, 503, order_id=None, error="PoolTimeout", checkout="c1")
    world.order(-15, "confirmed", since=-14, paid=[("op-1", "charged", -14)])
    world.press(-15, -14, 201, checkout="c1")

    impact = world.impact()

    assert [order.state for order in impact.harmed] == ["completed"]
    assert impact.requests_without_order.rejected == 0


def test_the_deadline_runs_from_an_attempt_that_saved_nothing(world):
    world.press(-31, -29, 503, order_id=None, error="PoolTimeout", checkout="c1")
    world.order(-15)
    world.press(-15, checkout="c1")

    assert world.state() == "stuck"


def test_another_checkout_is_not_mixed_in(world):
    world.press(-20, -18, 503, order_id=None, error="PoolTimeout", checkout="c1")
    world.order(-15, "confirmed", since=-14, paid=[("op-1", "charged", -14)])
    world.press(-15, -14, 201, checkout="c2")

    impact = world.impact()

    assert impact.harmed == []
    assert impact.requests_without_order.rejected == 1


# --- The list


def test_every_harmed_order_is_listed_and_counted(world):
    for name, first in (("a", -50), ("c", -20), ("b", -5)):
        world.order(first, order_id=name)
        world.press(first, first + 1, 504, order_id=name)
    world.order(-9, "confirmed", since=-8, order_id="fine")

    impact = world.impact()

    assert [order.order_id for order in impact.harmed] == ["a", "c", "b"]
    assert impact.counts == {"stuck": {"INR": 1}, "in_progress": {"INR": 2}}
    assert impact.as_of == CUTOFF


# --- The independent check, on a real capture


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    """A capture with the late provider and customers who try again, and its case."""
    parent = tmp_path_factory.mktemp("impact")
    captures, cases = parent / "captures", parent / "cases"
    options = ["--seconds", "36", "--rate", "10", "--revision", "pay-r3", "--at", "3"]
    subprocess.run(
        [sys.executable, "-m", "shop.capture", *options, "--folder", str(captures)],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    [capture] = captures.iterdir()
    ledger = capture / "ledger.jsonl"
    text = ledger.read_text()
    ledger.unlink()  # The counter has to work without it.
    subprocess.run(
        [sys.executable, "-m", "rootcase.seal", str(capture), "--to", str(cases)],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    ledger.write_text(text)
    [case] = cases.iterdir()
    return capture, case


def test_the_list_agrees_with_the_ledger_and_with_k6(real):
    capture, folder = real
    impact = load_case(folder).impact

    result = compare(capture, impact)

    assert result.differences == []
    assert len(impact.harmed) > 30
    assert result.compared > 300
    # Ten customers a second: in the one second around the cutoff about ten save an order,
    # ten are charged and ten get an answer. Ten more are right at the deadline.
    assert len(result.too_close) <= 40


def test_the_command_says_so_too(real):
    capture, folder = real
    done = subprocess.run(
        [sys.executable, "-m", "evals.check_impact", str(capture), str(folder)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert done.returncode == 0, done.stdout
    assert "0 differences" in done.stdout


def settled(real):
    """A harmed order that was charged once and confirmed, well before the cutoff."""
    capture, folder = real
    impact = load_case(folder).impact
    [order, *_] = [order for order in impact.harmed if order.state == "completed"]
    return capture, impact, order


def test_the_check_names_an_order_that_is_missing_from_the_list(real):
    capture, impact, order = settled(real)
    harmed = [other for other in impact.harmed if other != order]

    [difference] = compare(
        capture, impact.model_copy(update={"harmed": harmed})
    ).differences

    assert order.order_id in difference
    assert "not in the list" in difference


def test_the_check_names_an_order_that_was_never_harmed(real):
    capture, impact, _ = settled(real)
    listed = {other.order_id for other in impact.harmed}
    lines = (capture / "orders.jsonl").read_text().splitlines()
    fine = next(row for row in map(json.loads, lines) if row["order_id"] not in listed)
    extra = HarmedOrder(state="completed", **fine)

    [difference] = compare(
        capture, impact.model_copy(update={"harmed": [*impact.harmed, extra]})
    ).differences

    assert fine["order_id"] in difference
    assert "nothing shows" in difference


@pytest.mark.parametrize(
    "change",
    [
        {"state": "stuck"},
        {"state": "needs_reconciliation"},
        {"state": "failed"},
        {"amount_minor": 1},
        {"currency": "EUR"},
        {"order_id": "nobody"},
    ],
    ids=str,
)
def test_the_check_names_an_order_with_a_wrong_value(real, change):
    capture, impact, order = settled(real)
    wrong = order.model_copy(update=change)
    harmed = [wrong if other == order else other for other in impact.harmed]

    differences = compare(
        capture, impact.model_copy(update={"harmed": harmed})
    ).differences

    assert differences
    assert all(order.order_id in line or "nobody" in line for line in differences), (
        differences
    )


def test_a_second_charge_in_the_ledger_is_noticed(real, tmp_path):
    capture, impact, order = settled(real)
    copy = tmp_path / "copy"
    copy.mkdir()
    for file in capture.iterdir():
        (copy / file.name).write_bytes(file.read_bytes())
    with (copy / "ledger.jsonl").open("r+") as ledger:
        [row] = [r for r in ledger if order.order_id in r]
        ledger.write(json.dumps(json.loads(row) | {"operation_id": "op-2"}) + "\n")

    [difference] = compare(copy, impact).differences

    assert order.order_id in difference
    assert "2 charges" in difference


class SmallCapture:
    """The files that the check reads, for a few customers. Seconds from the cutoff."""

    def __init__(self, folder):
        self.folder = folder
        self.files = {
            name: [] for name in ("presses", "ledger", "orders", "history", "payments")
        }

    def customer(self, amount, *presses, saved=None, charged=()):
        for began, ended, status in presses:
            press = {"amount_minor": amount, "status": status}
            now = CUTOFF.timestamp()
            press |= {"began": now + began, "ended": now + ended}
            self.files["presses"].append(press)
        if saved is not None:
            order = {"order_id": f"order-{amount}"}
            money = {"amount_minor": amount, "currency": "INR"}
            self.files["orders"].append(order | money)
            state = {"state": "pending", "since": at(saved).isoformat()}
            self.files["history"].append(order | state)
        for moment in charged:
            self.charge(f"order-{amount}", amount, moment)

    def charge(self, order_id, amount, moment, currency="INR"):
        row = {"order_id": order_id, "amount_minor": amount, "currency": currency}
        self.files["ledger"].append(row | {"at": at(moment).isoformat()})

    def outcome(self, amount, kind, moment):
        row = {
            "order_id": f"order-{amount}",
            "kind": kind,
            "at": at(moment).isoformat(),
        }
        self.files["payments"].append(row)

    def compare(
        self, *harmed, rejected=0, unsure=0, state="in_progress", currency="INR"
    ):
        for name, rows in self.files.items():
            lines = "".join(json.dumps(row) + "\n" for row in rows)
            (self.folder / f"{name}.jsonl").write_text(lines)
        facts = json.dumps({"cutoff": CUTOFF.isoformat()})
        (self.folder / "capture.json").write_text(facts)
        impact = World().impact()
        without = impact.requests_without_order.model_copy(
            update={"rejected": rejected, "not_confirmed_saved": unsure}
        )
        orders = [
            HarmedOrder(
                order_id=f"order-{amount}",
                state=state,
                amount_minor=amount,
                currency=currency,
            )
            for amount in harmed
        ]
        changes = {"harmed": orders, "requests_without_order": without}
        return compare(self.folder, impact.model_copy(update=changes))


def test_an_order_saved_after_the_cutoff_was_no_order_at_the_cutoff(tmp_path):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-9, -7, 503), (-3, -1, 503), (2, 3, 201), saved=2)

    assert small.compare(rejected=2).differences == []


def test_an_error_before_the_order_was_saved_counts(tmp_path):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-9, -7, 503), (-3, 1, 201), saved=-2.5)

    assert small.compare(1000).compared == 1
    assert small.compare(1000).differences == []
    [difference] = small.compare().differences
    assert "order-1000: k6 saw 1 errors" in difference


@pytest.mark.parametrize("counted", [1, 4])
def test_the_requests_without_an_order_are_compared_too(tmp_path, counted):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-9, -7, 503), (-3, -1, 503), (-0.2, 1, 0))

    assert small.compare(rejected=2).differences == []
    # The third one was still open, so nobody can know that it was rejected.
    assert small.compare(rejected=2, unsure=1).differences == []
    [difference] = small.compare(rejected=counted).differences
    assert f"the case has {counted} requests without an order" in difference


# The review of M2 found that the check did not notice any of these.


@pytest.mark.parametrize("began", [-40, -10])
def test_completed_needs_a_confirmation_that_the_customer_saw(tmp_path, began):
    small = SmallCapture(tmp_path)
    small.customer(1000, (began, began + 2, 504), saved=began + 0.1, charged=[-5])
    right = "charged_but_unconfirmed" if began == -40 else "in_progress"

    assert small.compare(1000, state=right).differences == []
    [difference] = small.compare(1000, state="completed").differences
    assert "order-1000: completed, but k6 saw no confirmation" in difference


def test_a_confirmation_may_reach_the_customer_just_after_the_cutoff(tmp_path):
    """Orders had completed it, and its answer was on the way. 19 real orders did this."""
    small = SmallCapture(tmp_path)
    presses = (-10, -8, 503), (-3, 1.2, 201)
    small.customer(1000, *presses, saved=-2.9, charged=[-2])

    assert small.compare(1000, state="completed").differences == []


def test_a_confirmation_without_a_charge_is_harm_after_the_deadline(tmp_path):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-40, -39, 201), saved=-39.5)
    small.customer(2000, (-10, -9, 201), saved=-9.5)  # A charge may still come.

    assert small.compare(1000, state="needs_reconciliation").differences == []
    [difference] = small.compare().differences
    assert "order-1000: k6 saw a confirmation, but the ledger has no" in difference


@pytest.mark.parametrize("harmed", [[], [1000]], ids=["not listed", "listed"])
def test_a_declined_card_that_was_charged_is_noticed(tmp_path, harmed):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-10, -9, 503), (-6, -5, 402), saved=-9.5, charged=[-5.5])

    differences = small.compare(*harmed, state="declined").differences

    assert any("declined, but the ledger has a charge" in d for d in differences)


@pytest.mark.parametrize("money", [(999999, "INR"), (1000, "USD")], ids=str)
def test_another_amount_in_the_ledger_is_noticed(tmp_path, money):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-6, -5, 201), saved=-5.5)
    small.charge("order-1000", money[0], -5.2, money[1])

    [difference] = small.compare().differences
    assert "order-1000: the ledger charged another amount or currency" in difference


def test_a_charge_for_an_order_that_does_not_exist_is_noticed(tmp_path):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-6, -5, 201), saved=-5.5, charged=[-5.2])
    small.charge("order-nobody", 1000, -5)

    [difference] = small.compare().differences
    assert "order-nobody: the ledger has a charge, but there is no such" in difference


# The second review found that orders near a limit were not looked at at all.


def near_the_cutoff(tmp_path):
    """Charged 0.2 s before the cutoff, so it may count as charged or not."""
    small = SmallCapture(tmp_path)
    small.customer(1000, (-40, -38, 504), saved=-39.9, charged=[-0.2])
    return small


@pytest.mark.parametrize("state", ["charged_but_unconfirmed", "stuck"])
def test_near_a_limit_both_sides_are_accepted(tmp_path, state):
    result = near_the_cutoff(tmp_path).compare(1000, state=state)

    assert result.differences == []
    assert result.too_close == ["order-1000"]


@pytest.mark.parametrize(
    "state", ["needs_reconciliation", "completed", "in_progress", "declined", "failed"]
)
def test_near_a_limit_a_state_that_fits_neither_side_is_noticed(tmp_path, state):
    [difference] = near_the_cutoff(tmp_path).compare(1000, state=state).differences

    assert f"order-1000: {state}" in difference


def test_near_a_limit_the_amount_and_the_currency_still_count(tmp_path):
    small = near_the_cutoff(tmp_path)

    [difference] = small.compare(
        1000, state="charged_but_unconfirmed", currency="USD"
    ).differences
    assert "another amount or currency" in difference


def test_near_a_limit_a_harmed_order_may_not_be_left_out(tmp_path):
    """The error came long before the cutoff. Only the charge is near it."""
    [difference] = near_the_cutoff(tmp_path).compare().differences

    assert "order-1000: k6 saw 1 errors, but it is not in the list" in difference


def test_an_order_saved_just_after_the_cutoff_is_looked_at_too(tmp_path):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-9, -7, 503), (0.1, 0.4, 201), saved=0.2, charged=[0.3])

    assert small.compare(rejected=1).differences == []
    assert small.compare(1000, state="in_progress", rejected=1).differences == []
    [difference] = small.compare(1000, state="stuck", rejected=1).differences
    assert "order-1000" in difference


@pytest.mark.parametrize(
    ("kind", "right"),
    [("declined", "declined"), ("refused", "failed"), ("requested", "stuck")],
)
def test_without_an_answer_the_events_of_payments_decide(tmp_path, kind, right):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-40, -38, 504), saved=-39.9)
    small.outcome(1000, kind, -36)

    for state in ("declined", "failed", "stuck", "needs_reconciliation"):
        differences = small.compare(1000, state=state).differences
        assert (differences == []) == (state == right), (state, differences)


def test_more_rejected_requests_than_k6_got_answers_is_noticed(tmp_path):
    small = SmallCapture(tmp_path)
    small.customer(1000, (-9, -7, 503), (-3, 4, 0))  # The second one got no answer.

    assert small.compare(rejected=1).differences == []
    [difference] = small.compare(rejected=2).differences
    assert "2 rejected requests, but k6 saw at most 1" in difference


def test_the_check_does_not_use_the_code_that_it_checks():
    tree = ast.parse(Path(ROOT / "src/evals/check_impact.py").read_text())
    imported = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }

    assert not imported & {"rootcase.impact", "rootcase.snapshot"}


def test_the_counter_never_mentions_the_ledger_file():
    for name in ("impact", "snapshot", "seal"):
        assert "ledger" not in (ROOT / f"src/rootcase/{name}.py").read_text(), name
