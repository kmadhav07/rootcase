"""M2-01: every charge names its order, and every order remembers when it changed."""

import json
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import psycopg
import pytest
from shop_tools import (
    ADD_ORDER,
    call,
    health,
    run_as,
    running_collector,
    running_shop,
    start,
    stop,
)

from rootcase.telemetry import read_records
from shop import database


@pytest.fixture(scope="module")
def shop(test_database, tmp_path_factory):
    """The addresses of the real Orders and the real Payments, and their telemetry."""
    with (
        running_collector(tmp_path_factory.mktemp("telemetry")) as collector,
        running_shop(test_database, collector) as addresses,
    ):
        yield *addresses, collector


def new_checkout(**changes):
    return {
        "customer_id": f"customer-{uuid.uuid4().hex}",
        "checkout_key": uuid.uuid4().hex,
        "amount_minor": 49900,
        "currency": "INR",
        "card": "test_ok",
    } | changes


def new_charge(**changes):
    return {
        "operation_id": str(uuid.uuid4()),
        "order_id": str(uuid.uuid4()),
        "amount_minor": 49900,
        "currency": "INR",
        "card": "test_ok",
    } | changes


def ask(address, query):
    return run_as(address, database.ADMIN, query)


def history(address, order_id):
    return ask(
        address,
        f"SELECT state, since FROM orders.history WHERE order_id = '{order_id}'"
        " ORDER BY id",
    )


def ledger(address, order_id):
    return ask(
        address,
        "SELECT operation_id::text, amount_minor FROM payments.ledger"
        f" WHERE order_id = '{order_id}' ORDER BY id",
    )


# --- A charge names its order


def test_a_charge_can_be_found_by_its_order(shop, test_database):
    status, answer = call(f"{shop[0]}/checkout", new_checkout(amount_minor=1234))

    assert status == 201
    order_id = answer["order_id"]
    [(_, amount)] = ledger(test_database, order_id)
    assert amount == 1234
    kinds = ask(
        test_database,
        f"SELECT kind FROM payments.events WHERE order_id = '{order_id}' ORDER BY id",
    )
    assert kinds == [("requested",), ("charged",)]


def test_two_charges_for_one_order_can_be_found(shop, test_database):
    """The shop never does this. The bug of the demo incident will."""
    first = new_charge()
    second = new_charge(order_id=first["order_id"])

    for charge in (first, second):
        assert call(f"{shop[1]}/charges", charge)[1]["status"] == "charged"

    operations = [row[0] for row in ledger(test_database, first["order_id"])]
    assert operations == [first["operation_id"], second["operation_id"]]


def test_a_charge_without_an_order_is_refused(shop, test_database):
    charge = new_charge()
    del charge["order_id"]

    assert call(f"{shop[1]}/charges", charge)[0] == 422

    operation = f"operation_id = '{charge['operation_id']}'"
    assert ask(test_database, f"SELECT 1 FROM payments.events WHERE {operation}") == []


def test_one_operation_cannot_pay_for_two_orders(shop, test_database):
    charge = new_charge()
    other = charge | {"order_id": str(uuid.uuid4())}

    assert call(f"{shop[1]}/charges", charge)[0] == 200
    assert call(f"{shop[1]}/charges", other)[0] == 409

    assert ledger(test_database, other["order_id"]) == []


# --- The history of an order


@pytest.mark.parametrize(
    ("card", "end"), [("test_ok", "confirmed"), ("test_declined", "declined")]
)
def test_the_history_says_when_an_order_changed(shop, test_database, card, end):
    before = datetime.now(UTC)
    order_id = call(f"{shop[0]}/checkout", new_checkout(card=card))[1]["order_id"]
    after = datetime.now(UTC)

    (first, saved), (last, finished) = history(test_database, order_id)

    assert (first, last) == ("pending", end)
    # Docker's clock and the Mac's can differ a little.
    assert (before - saved).total_seconds() < 1
    assert saved < finished
    assert (finished - after).total_seconds() < 1


def test_sending_a_finished_checkout_again_adds_nothing(shop, test_database):
    body = new_checkout()
    order_id = call(f"{shop[0]}/checkout", body)[1]["order_id"]
    once = history(test_database, order_id)

    call(f"{shop[0]}/checkout", body)

    assert history(test_database, order_id) == once


def test_no_code_can_change_a_state_without_the_history(test_database):
    """The database writes it, so a bug in Orders cannot forget it."""
    order_id = uuid.uuid4()
    with psycopg.connect(test_database, user="orders_app") as connection:
        connection.execute(ADD_ORDER.replace("gen_random_uuid(),", f"'{order_id}',", 1))
        connection.execute("SELECT pg_sleep(0.3)")
        connection.execute(
            f"UPDATE orders.orders SET state = 'confirmed' WHERE id = '{order_id}'"
        )

    (_, saved), (state, changed) = history(test_database, order_id)

    assert state == "confirmed"
    # Two moments, although it was one transaction.
    assert (changed - saved).total_seconds() >= 0.3


@pytest.mark.parametrize("table", ["events", "ledger"])
def test_a_payment_has_the_time_it_happened_not_of_the_transaction(
    test_database, table
):
    kind = "kind, card, " if table == "events" else ""
    values = "'requested', 'test_ok', " if table == "events" else ""
    with psycopg.connect(test_database, user="payments_app") as connection:
        connection.execute("SELECT pg_sleep(0.3)")
        [waited] = connection.execute(
            f"""
            INSERT INTO payments.{table}
                (operation_id, order_id, {kind} amount_minor, currency)
            VALUES (gen_random_uuid(), gen_random_uuid(), {values} 100, 'INR')
            RETURNING extract(epoch FROM created_at - now())::float8
            """
        ).fetchone()

    assert waited >= 0.3


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE orders.history SET state = 'declined'",
        "DELETE FROM orders.history",
        "TRUNCATE orders.history",
    ],
)
def test_the_history_cannot_be_rewritten(shop, test_database, statement):
    call(f"{shop[0]}/checkout", new_checkout())

    with pytest.raises(psycopg.errors.RaiseException, match="orders.history is append"):
        run_as(test_database, database.ADMIN, statement)


def test_orders_cannot_write_into_the_history_itself(test_database):
    order_id = uuid.uuid4()
    run_as(
        test_database,
        "orders_app",
        ADD_ORDER.replace("gen_random_uuid(),", f"'{order_id}',", 1),
    )

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        run_as(
            test_database,
            "orders_app",
            f"INSERT INTO orders.history (order_id, state) VALUES ('{order_id}', 'failed')",
        )


# --- Failed, or not known yet?


@contextmanager
def orders_with(test_database, status, answer):
    """The real Orders, with a stand-in Payments that always gives the same answer."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            asked.append(self.command)
            text = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(text)))
            self.end_headers()
            self.wfile.write(text)

        do_GET = do_POST = reply

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        process, url = start(
            "orders", test_database, f"http://127.0.0.1:{server.server_port}"
        )
        try:
            assert health(process, url)[0] == 200
            yield url.replace("/health", "/checkout"), asked
        finally:
            stop([process])
            server.shutdown()


def test_a_definite_refusal_is_a_failed_order(test_database):
    body = new_checkout()
    with orders_with(test_database, 200, {"status": "refused"}) as (checkout, asked):
        status, answer = call(checkout, body)
        assert (status, answer["status"]) == (502, "failed")
        # The answer is final, so a repeat does not ask Payments again.
        assert call(checkout, body) == (status, answer)
        assert asked == ["POST"]

    states = [state for state, _ in history(test_database, answer["order_id"])]
    assert states == ["pending", "failed"]


@pytest.mark.parametrize("status", [400, 409, 422, 500, 503])
def test_an_error_without_a_definite_answer_is_not_a_failed_order(
    test_database, status
):
    """Nobody knows if the money moved, so nobody may say that it did not."""
    body = new_checkout()
    with orders_with(test_database, status, {"detail": "no"}) as (checkout, _):
        assert call(checkout, body)[0] >= 500

    [(state,)] = ask(
        test_database,
        "SELECT state FROM orders.orders"
        f" WHERE checkout_key = '{body['checkout_key']}'",
    )
    assert state == "pending"


def test_payments_never_charges_after_a_refusal(shop, test_database):
    """An operation has one outcome. The database makes sure of it."""
    charge = new_charge()
    run_as(
        test_database,
        "payments_app",
        f"""
        INSERT INTO payments.events
            (operation_id, order_id, kind, amount_minor, currency, card)
        SELECT '{charge["operation_id"]}', '{charge["order_id"]}', kind,
               49900, 'INR', 'test_ok'
        FROM unnest(ARRAY['requested', 'refused']) AS kind
        """,
    )

    lookup = call(f"{shop[1]}/charges/{charge['operation_id']}")
    assert (lookup[0], lookup[1]["status"]) == (200, "refused")
    assert call(f"{shop[1]}/charges", charge)[1]["status"] == "refused"
    assert ledger(test_database, charge["order_id"]) == []


# --- The telemetry names the order


def test_each_request_logs_its_order_as_soon_as_it_is_known(shop):
    orders, _, collector = shop
    body = new_checkout()
    order_id = call(f"{orders}/checkout", body)[1]["order_id"]
    call(f"{orders}/checkout", body)

    deadline = time.monotonic() + 5
    while True:
        text = collector.file.read_bytes()
        records = read_records(text[: text.rfind(b"\n") + 1])
        own = [r for r in records if r.fields.get("order") == order_id]
        # Spans travel apart from logs. The span of a whole request is its last one.
        traces = {r.trace_id for r in own if r.service == "orders"}
        ended = [
            r for r in records if r.name == "POST /checkout" and r.trace_id in traces
        ]
        if len(own) >= 3 and len(ended) == 2 or time.monotonic() > deadline:
            break
        time.sleep(0.1)

    assert sorted((r.service, r.name) for r in own) == [
        ("orders", "order found"),  # The second request has the same order.
        ("orders", "order saved"),
        ("payments", "charge charged"),
    ]
    [saved] = [r for r in own if r.name == "order saved"]
    request = [r for r in records if r.trace_id == saved.trace_id and r.kind == "log"]
    request = [r.name for r in request if r.service == "orders"]
    # The start comes first, because the order is only known after the database answers.
    assert request == ["request started", "checkout received", "order saved"]
    # Known before the money is asked for, so an order without an answer has a name too.
    [call_payments] = [
        r for r in records if r.trace_id == saved.trace_id and r.name == "call payments"
    ]
    assert saved.time_ns <= call_payments.time_ns
    received = [
        r.fields["checkout"]
        for r in records
        if r.trace_id in traces and r.name == "checkout received"
    ]
    # Both requests have the same reference, and it does not say whose it is.
    assert len(received) == 2
    assert len(set(received)) == 1
    for private in (body["customer_id"], body["checkout_key"]):
        assert private.encode() not in text
