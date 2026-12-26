"""M1-06: one Payments revision answers later than Orders will wait."""

import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import count, pairwise

import pytest
from shop_tools import (
    call,
    health,
    new_database,
    run_as,
    running_collector,
    start,
    stop,
)

from rootcase.telemetry import find_gaps, read_records
from shop import database
from shop.revisions import REVISIONS, diff

RATE, SECONDS = 10, 60  # Checkouts a second, and for how long.


@contextmanager
def running_shop(database_address, collector):
    """Return the addresses of Orders and Payments."""
    payments, payments_health = start(
        "payments", database_address, collector=collector.address
    )
    payments_address = payments_health.removesuffix("/health")
    orders, orders_health = start(
        "orders", database_address, payments_address, collector=collector.address
    )
    try:
        health(payments, payments_health)
        health(orders, orders_health)
        yield orders_health.removesuffix("/health"), payments_address
    finally:
        stop([orders, payments])


def deploy(address, revision):
    return call(f"{address}/revision", {"revision": revision})


# --- What a revision is


def test_a_diff_lists_exactly_what_changed():
    old = {"same": "a", "changed": "a", "removed": "a"}
    new = {"same": "a", "changed": "b", "added": "c"}

    assert diff(old, new) == ["added: added c", "changed: a -> b", "removed: removed"]


def test_every_new_revision_changes_something_harmless_too():
    for revisions in REVISIONS.values():
        settings = list(revisions.values())
        for old, new in pairwise(settings):
            assert len(diff(old, new)) >= 2


def test_a_switch_is_recorded_and_old_work_keeps_its_revision(tmp_path):
    with new_database() as address, running_collector(tmp_path) as collector:
        database.apply_schema(address)
        with running_shop(address, collector) as (_, payments):
            assert deploy(payments, "pay-r3")[0] == 200
            charge = {
                "operation_id": str(uuid.uuid4()),
                "amount_minor": 100,
                "currency": "INR",
                "card": "test_ok",
            }
            with ThreadPoolExecutor(1) as thread:
                waiting = thread.submit(call, f"{payments}/charges", charge)
                time.sleep(0.5)
                assert deploy(payments, "pay-r1")[0] == 200
                assert waiting.result()[1]["status"] == "charged"
            assert deploy(payments, "pay-r99")[0] == 404
        collector.stop()
        records = read_records(collector.file.read_bytes())

    switches = [r for r in records if r.name == "deployment finished"]
    assert [(r.fields["previous"], r.revision) for r in switches] == [
        ("pay-r1", "pay-r3"),
        ("pay-r3", "pay-r1"),
    ]
    revisions = REVISIONS["payments"]
    assert switches[0].fields["diff"] == diff(revisions["pay-r1"], revisions["pay-r3"])
    [charged] = [r for r in records if r.name == "charge charged"]
    assert charged.revision == "pay-r3"


# --- 60 seconds of normal and of late answers


def send_steadily(url, amounts):
    """Start RATE checkouts a second, however long the earlier ones take."""

    def send(number):
        time.sleep(max(0.0, began + number / RATE - time.monotonic()))
        body = {
            "customer_id": "customer",
            "checkout_key": uuid.uuid4().hex,
            "amount_minor": next(amounts),
            "currency": "INR",
            "card": "test_ok",
        }
        return call(url, body)[0]

    began = time.monotonic()
    with ThreadPoolExecutor(RATE * 6) as threads:
        return list(threads.map(send, range(RATE * SECONDS)))


def run_shop(folder, late):
    """One shop of its own. Return the statuses, the ledger and the captured file."""
    folder.mkdir()
    with new_database() as address, running_collector(folder) as collector:
        database.apply_schema(address)
        with running_shop(address, collector) as (orders, payments):
            deploy(orders, "ord-r2")
            deploy(payments, "pay-r2")
            if late:
                deploy(payments, "pay-r3")
            statuses = send_steadily(f"{orders}/checkout", count(1000))
        collector.stop()
        ledger = run_as(
            address,
            "payments_app",
            "SELECT operation_id::text, amount_minor FROM payments.ledger",
        )
        return Counter(statuses), ledger, collector.file.read_bytes()


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """Both shops at the same time, so that this takes one minute and not two."""
    folder = tmp_path_factory.mktemp("runs")
    with ThreadPoolExecutor(2) as threads:
        normal = threads.submit(run_shop, folder / "a", late=False)
        late = threads.submit(run_shop, folder / "b", late=True)
        return {"normal": normal.result(), "late": late.result()}


def test_the_normal_revision_gives_no_504(runs):
    assert runs["normal"][0] == {201: RATE * SECONDS}


def test_the_late_revision_gives_many_504(runs):
    statuses = runs["late"][0]

    assert set(statuses) <= {201, 504}
    assert statuses.total() == RATE * SECONDS
    assert statuses[504] >= 0.2 * RATE * SECONDS


@pytest.mark.parametrize("run", ["normal", "late"])
def test_no_operation_is_charged_twice(runs, run):
    # Every checkout has its own amount, so this does not rely on the operation ID.
    ledger = runs[run][1]

    assert len(ledger) == RATE * SECONDS
    assert set(Counter(amount for _, amount in ledger).values()) == {1}
    assert set(Counter(operation for operation, _ in ledger).values()) == {1}


@pytest.mark.parametrize("run", ["normal", "late"])
def test_the_evidence_is_complete_and_does_not_name_the_fault(runs, run):
    raw = runs[run][2]

    assert find_gaps(read_records(raw), {"orders", "payments"}) == []
    text = raw.decode().lower()
    for name in ("provider_timeout", "provider-timeout", "provider timeout"):
        assert name not in text
