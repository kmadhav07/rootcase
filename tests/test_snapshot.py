"""M2-03: the orders as they were at the cutoff, whatever happened later."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from rootcase.snapshot import orders_at

CUTOFF = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def at(seconds):
    """A time before or after the cutoff, as the capture writes it."""
    return (CUTOFF + timedelta(seconds=seconds)).isoformat()


class Tables:
    """Writes the files by hand, as shop.capture does."""

    def __init__(self, folder):
        self.folder = folder
        self.rows = {"orders": [], "history": [], "payments": []}

    def order(self, order_id, **states):
        """Each state with the second it began in."""
        self.rows["orders"].append(
            {"order_id": order_id, "amount_minor": 100, "currency": "INR"}
        )
        for state, seconds in states.items():
            self.rows["history"].append(
                {"order_id": order_id, "state": state, "since": at(seconds)}
            )

    def payment(self, order_id, operation_id, kind, seconds):
        self.rows["payments"].append(
            {
                "operation_id": operation_id,
                "order_id": order_id,
                "kind": kind,
                "at": at(seconds),
            }
        )

    def read(self):
        for name, rows in self.rows.items():
            lines = "".join(json.dumps(row) + "\n" for row in rows)
            (self.folder / f"{name}.jsonl").write_text(lines)
        return {order.order_id: order for order in orders_at(self.folder, CUTOFF)}


@pytest.fixture
def tables(tmp_path):
    return Tables(tmp_path)


def test_the_state_is_the_last_one_before_the_cutoff(tables):
    tables.order("done", pending=-9, confirmed=-8)
    tables.order("refused", pending=-9, declined=-1)
    tables.order("waiting", pending=-9)

    states = {name: order.state for name, order in tables.read().items()}

    assert states == {"done": "confirmed", "refused": "declined", "waiting": "pending"}


def test_a_change_after_the_cutoff_does_not_alter_the_state(tables):
    tables.order("late", pending=-9, confirmed=0.001)
    tables.payment("late", "op", "requested", -8)
    tables.payment("late", "op", "charged", 0.001)

    order = tables.read()["late"]

    assert order.state == "pending"
    assert [payment.kind for payment in order.payments] == ["requested"]


def test_a_change_exactly_at_the_cutoff_counts(tables):
    tables.order("exact", pending=-9, confirmed=0)

    assert tables.read()["exact"].state == "confirmed"


def test_an_order_that_did_not_exist_yet_is_left_out(tables):
    tables.order("before", pending=-1)
    tables.order("after", pending=1)

    assert set(tables.read()) == {"before"}


def test_the_order_of_the_lines_does_not_matter(tables):
    tables.order("one", confirmed=-2, pending=-3)
    tables.order("older", pending=-4)

    orders = tables.read()
    assert list(orders) == ["older", "one"]
    order = orders["one"]

    assert order.state == "confirmed"
    assert order.since == CUTOFF - timedelta(seconds=3)
    assert order.changed == CUTOFF - timedelta(seconds=2)


def test_both_charges_of_one_order_are_kept(tables):
    tables.order("twice", pending=-9, confirmed=-1)
    for operation, second in (("op-1", -8), ("op-2", -4)):
        tables.payment("twice", operation, "requested", second)
        tables.payment("twice", operation, "charged", second + 1)

    order = tables.read()["twice"]

    charged = [p.operation_id for p in order.payments if p.kind == "charged"]
    assert charged == ["op-1", "op-2"]


def test_a_payment_for_an_unknown_order_is_an_error_not_ignored(tables):
    tables.payment("nobody", "op", "charged", -1)

    with pytest.raises(ValueError, match="nobody"):
        tables.read()
