"""M1-03: the order is saved before the money moves, and a repeat changes nothing."""

import json
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import psycopg
import pytest
from shop_tools import ADD_ORDER, call, free_port, health, run_as, start, stop, together

from shop import database


@pytest.fixture(scope="module")
def checkout(test_database):
    """The address of the real Orders service, connected to the real Payments."""
    payments, payments_health = start("payments", test_database)
    address = payments_health.removesuffix("/health")
    orders, orders_health = start("orders", test_database, address)
    try:
        assert health(payments, payments_health)[0] == 200
        assert health(orders, orders_health)[0] == 200
        yield orders_health.replace("/health", "/checkout")
    finally:
        stop([orders, payments])


def payload(**changes):
    good = {
        "customer_id": f"customer-{uuid.uuid4().hex}",
        "checkout_key": uuid.uuid4().hex,
        "amount_minor": 49900,
        "currency": "INR",
        "card": "test_ok",
    }
    return good | changes


def orders(address, body):
    return run_as(
        address,
        database.ADMIN,
        f"""
        SELECT id::text, state, amount_minor, currency, payment_operation_id::text
        FROM orders.orders WHERE customer_id = '{body["customer_id"]}'
        AND checkout_key = '{body["checkout_key"]}'
        """,
    )


def charged(address, body):
    """Amounts in the ledger for this checkout, matched by operation ID."""
    operations = {row[4] for row in orders(address, body)}
    rows = run_as(
        address,
        database.ADMIN,
        "SELECT operation_id::text, amount_minor FROM payments.ledger",
    )
    return [amount for operation, amount in rows if operation in operations]


# --- One checkout


def test_a_checkout_is_confirmed_and_charged_once(checkout, test_database):
    body = payload(amount_minor=1999, currency="USD")

    status, answer = call(checkout, body)

    [(order_id, state, amount, currency, _)] = orders(test_database, body)
    assert (status, answer) == (
        201,
        {
            "order_id": order_id,
            "status": "confirmed",
            "amount_minor": 1999,
            "currency": "USD",
        },
    )
    assert (state, amount, currency) == ("confirmed", 1999, "USD")
    assert charged(test_database, body) == [1999]


def test_a_declined_card_is_a_business_answer_not_a_failure(checkout, test_database):
    body = payload(card="test_declined")

    first = call(checkout, body)

    assert (first[0], first[1]["status"]) == (402, "declined")
    assert call(checkout, body) == first
    assert [row[1] for row in orders(test_database, body)] == ["declined"]
    assert charged(test_database, body) == []


@pytest.mark.parametrize(
    "change",
    [
        {"amount_minor": 0},
        {"amount_minor": 1.5},
        {"currency": "EUR"},
        {"card": "4111111111111111"},
        {"customer_id": ""},
        {"checkout_key": "has a space"},
        {"checkout_key": "zero\0byte"},
        {"checkout_key": "x" * 65},
        {"note": "an unknown field"},
    ],
    ids=str,
)
def test_a_wrong_request_is_refused_and_saves_nothing(checkout, test_database, change):
    count = "SELECT count(*) FROM orders.orders"
    before = run_as(test_database, database.ADMIN, count)

    assert call(checkout, payload(**change))[0] == 422
    assert run_as(test_database, database.ADMIN, count) == before


# --- The same checkout again


def test_the_same_checkout_returns_the_same_order(checkout, test_database):
    body = payload()

    first = call(checkout, body)

    assert first[0] == 201
    assert call(checkout, body) == first
    assert charged(test_database, body) == [49900]


@pytest.mark.parametrize(
    "change", [{"amount_minor": 1}, {"currency": "USD"}, {"card": "test_declined"}]
)
def test_a_different_payload_is_a_conflict(checkout, test_database, change):
    body = payload()
    first = call(checkout, body)
    before = orders(test_database, body)

    assert call(checkout, body | change)[0] == 409

    assert orders(test_database, body) == before
    assert charged(test_database, body) == [49900]
    assert call(checkout, body) == first


def test_two_customers_may_use_the_same_key(checkout):
    body = payload()
    other = body | {"customer_id": "somebody-else"}

    first, second = call(checkout, body), call(checkout, other)

    assert (first[0], second[0]) == (201, 201)
    assert first[1]["order_id"] != second[1]["order_id"]


@pytest.mark.parametrize("attempt", range(5))
def test_20_simultaneous_checkouts_leave_one_order_and_one_charge(
    checkout, test_database, attempt
):
    body = payload()

    answers = together(checkout, [body] * 20)

    assert answers[0][0] == 201
    assert answers == [answers[0]] * 20
    assert len(orders(test_database, body)) == 1
    assert charged(test_database, body) == [49900]


@pytest.mark.parametrize("attempt", range(5))
def test_20_simultaneous_checkouts_with_two_payloads(checkout, test_database, attempt):
    body = payload(amount_minor=100)
    other = body | {"amount_minor": 200}

    answers = together(checkout, [body, other] * 10)

    [order] = orders(test_database, body)
    assert charged(test_database, body) == [order[2]]
    for sent, (status, _) in zip([body, other] * 10, answers, strict=True):
        assert status == (201 if sent["amount_minor"] == order[2] else 409)


def test_the_database_refuses_a_second_order(checkout, test_database):
    again = ADD_ORDER.replace("gen_random_uuid()::text", "'the-same-key'")
    assert run_as(test_database, "orders_app", again) == 1

    with pytest.raises(psycopg.errors.UniqueViolation):
        run_as(test_database, "orders_app", again)


# --- What is true at the moment Payments is called


@contextmanager
def stand_in_payments(answer):
    """A Payments that calls answer(body) in the middle of the request."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text = json.dumps(answer(body)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(text)))
            self.end_headers()
            self.wfile.write(text)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_the_order_is_saved_and_no_transaction_is_open_during_the_call(test_database):
    body, seen = payload(), []

    def look(charge):
        # A separate connection sees only what is committed.
        transactions = run_as(
            test_database,
            database.ADMIN,
            """
            SELECT count(*) FROM pg_stat_activity
            WHERE datname = current_database() AND usename = 'orders_app'
            AND xact_start IS NOT NULL
            """,
        )
        seen.append((charge, orders(test_database, body), transactions))
        return {"status": "charged"}

    with stand_in_payments(look) as address:
        process, url = start("orders", test_database, address)
        try:
            assert health(process, url)[0] == 200
            assert call(url.replace("/health", "/checkout"), body)[0] == 201
        finally:
            stop([process])

    [(charge, [order], transactions)] = seen
    assert order[1] == "pending"
    assert charge == {
        "operation_id": order[4],
        "order_id": order[0],
        "amount_minor": 49900,
        "currency": "INR",
        "card": "test_ok",
    }
    assert transactions == [(0,)]


def test_a_finished_order_is_not_sent_to_payments_again(test_database):
    body, calls = payload(), []

    def count(charge):
        calls.append(charge)
        return {"status": "charged"}

    with stand_in_payments(count) as address:
        process, url = start("orders", test_database, address)
        try:
            assert health(process, url)[0] == 200
            checkout = url.replace("/health", "/checkout")
            assert call(checkout, body) == call(checkout, body)
        finally:
            stop([process])

    assert len(calls) == 1


# --- Logged first


def read_line(process):
    """The next line the service prints, or fail after five seconds."""
    with ThreadPoolExecutor(1) as thread:
        try:
            return thread.submit(process.stdout.readline).result(timeout=5)
        except TimeoutError:
            process.kill()  # Ends the read, so the test can finish.
            pytest.fail("nothing was logged")


def test_a_request_is_logged_even_when_the_database_is_down():
    nowhere = f"host=127.0.0.1 port={free_port()} dbname=shop"
    process, url = start("orders", nowhere, output=subprocess.PIPE)
    body = payload()
    try:
        assert health(process, url)[0] == 503
        assert json.loads(read_line(process))["path"] == "/health"

        with ThreadPoolExecutor(1) as thread:
            waiting = thread.submit(call, url.replace("/health", "/checkout"), body)
            line = read_line(process)
            # It is logged while the request still waits for the database.
            assert not waiting.done()
            process.kill()
            assert isinstance(waiting.exception(timeout=5), OSError)
    finally:
        process.kill()
        process.wait()
        process.stdout.close()

    record = json.loads(line)
    assert (record["event"], record["method"], record["path"]) == (
        "started",
        "POST",
        "/checkout",
    )
    assert uuid.UUID(record["request_id"])
    for secret in (body["customer_id"], body["checkout_key"]):
        assert secret.encode() not in line
