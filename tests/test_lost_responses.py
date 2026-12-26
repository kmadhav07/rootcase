"""M1-04: whatever gets lost or killed, the customer is charged once."""

import json
import socket
import socketserver
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from threading import Event, Thread

import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from shop_tools import call, free_port, health, run_as, start, stop, together

from shop import database

amounts = count(1000)


def new_checkout(card="test_ok"):
    """Every checkout has its own amount, so the ledger alone shows who was charged."""
    return {
        "customer_id": f"customer-{uuid.uuid4().hex}",
        "checkout_key": uuid.uuid4().hex,
        "amount_minor": next(amounts),
        "currency": "INR",
        "card": card,
    }


def ledger(address):
    """Every charge, oldest first. This role cannot read anything that Orders wrote."""
    query = "SELECT amount_minor FROM payments.ledger ORDER BY id"
    return [amount for (amount,) in run_as(address, "payments_app", query)]


def states(address, *bodies):
    """The saved state of each order. Two orders for one checkout give two states."""
    rows = run_as(
        address, database.ADMIN, "SELECT checkout_key, state FROM orders.orders"
    )
    keys = {body["checkout_key"] for body in bodies}
    return [state for key, state in rows if key in keys]


# --- Two wires that can break: Orders to Payments, and Orders to PostgreSQL


class PaymentsWire:
    """Stands between Orders and the real Payments, and remembers what was sent.

    The test sets `behave`. It gets the method, the body and a function that passes
    the request on. It returns the reply, or None if the reply gets lost.
    """

    def __init__(self):
        self.sent = []
        self.address = None
        self.repair()

    def repair(self):
        self.behave = lambda method, body, forward: forward()


def lose_the_reply(method, body, forward):
    forward()


def lose_the_request(method, body, forward):
    pass


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # 20 connections arrive at the same moment.


@contextmanager
def payments_wire(payments):
    wire = PaymentsWire()

    class Handler(BaseHTTPRequestHandler):
        def pass_on(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))

            def forward():
                request = urllib.request.Request(
                    payments + self.path,
                    body or None,
                    {"Content-Type": "application/json"},
                    method=self.command,
                )
                try:
                    with urllib.request.urlopen(request, timeout=10) as answer:
                        return answer.status, answer.read()
                except urllib.error.HTTPError as answer:
                    return answer.code, answer.read()

            wire.sent.append(self.command)
            reply = wire.behave(self.command, body, forward)
            if reply is None:
                return  # The connection closes without an answer.
            with suppress(OSError):  # Orders may have stopped waiting.
                self.send_response(reply[0])
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply[1])))
                self.end_headers()
                self.wfile.write(reply[1])

        do_GET = do_POST = pass_on

        def log_message(self, *_):
            pass

    with Server(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        wire.address = f"http://127.0.0.1:{server.server_port}"
        try:
            yield wire
        finally:
            server.shutdown()


class DatabaseWire(socketserver.ThreadingTCPServer):
    """Stands between Orders and the real PostgreSQL."""

    daemon_threads = True

    def __init__(self, address):
        super().__init__(("127.0.0.1", 0), None)
        parts = conninfo_to_dict(address)
        self.target = parts["host"], int(parts["port"])
        self.address = make_conninfo(
            address, port=self.server_address[1], sslmode="disable"
        )
        self.is_cut = False
        self.open = []
        self.before_answer = lambda data: None

    def finish_request(self, request, client_address):
        if self.is_cut:
            return
        with socket.create_connection(self.target) as real:
            self.open += [request, real]
            Thread(target=self.copy, args=(request, real), daemon=True).start()
            self.copy(real, request, self.before_answer_now)

    def before_answer_now(self, data):
        self.before_answer(data)

    def copy(self, source, sink, before=lambda data: None):
        with suppress(OSError):
            while data := source.recv(65536):
                before(data)
                sink.sendall(data)
        self.hang_up([source, sink])

    @staticmethod
    def hang_up(connections):
        for connection in connections:
            with suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

    def cut(self):
        self.is_cut = True
        self.hang_up(self.open)

    def repair(self):
        self.is_cut = False


@contextmanager
def database_wire(address):
    with DatabaseWire(address) as wire:
        Thread(target=wire.serve_forever, daemon=True).start()
        try:
            yield wire
        finally:
            wire.cut()
            wire.shutdown()


# --- The real services


@contextmanager
def running(service, database_address, payments="http://127.0.0.1:1"):
    process, url = start(service, database_address, payments)
    try:
        health(process, url)
        yield process, url.removesuffix("/health")
    finally:
        stop([process])


@pytest.fixture(scope="module")
def payments(test_database):
    with running("payments", test_database) as (_, address):
        yield address


@pytest.fixture(scope="module")
def shop(test_database, payments):
    """The checkout address, and the wire from Orders to Payments."""
    with (
        payments_wire(payments) as wire,
        running("orders", test_database, wire.address) as (_, address),
    ):
        yield f"{address}/checkout", wire


@pytest.fixture
def checkout(shop):
    return shop[0]


@pytest.fixture
def wire(shop):
    """Working again for each test, with nothing sent yet."""
    wire = shop[1]
    wire.repair()
    wire.sent.clear()
    yield wire
    wire.repair()


# --- Asking before sending again


def test_orders_waits_two_seconds_and_then_looks_up(checkout, wire, test_database):
    body, before, late = new_checkout(), ledger(test_database), Event()

    def answer_too_late(method, body, forward):
        reply = forward()
        if method == "POST":
            late.wait(10)
        return reply

    wire.behave = answer_too_late
    began = time.monotonic()
    status, answer = call(checkout, body)
    took = time.monotonic() - began
    late.set()

    assert (status, answer["status"]) == (201, "confirmed")
    assert 2 <= took < 3
    assert wire.sent == ["POST", "GET"]
    assert states(test_database, body) == ["confirmed"]
    assert ledger(test_database)[len(before) :] == [body["amount_minor"]]


def test_a_lost_decline_is_still_a_decline(checkout, wire, test_database):
    body, before = new_checkout(card="test_declined"), ledger(test_database)
    wire.behave = lambda method, body, forward: (
        lose_the_reply(method, body, forward) if method == "POST" else forward()
    )

    status, answer = call(checkout, body)

    assert (status, answer["status"]) == (402, "declined")
    assert states(test_database, body) == ["declined"]
    assert ledger(test_database) == before


def test_an_error_after_the_charge_is_looked_up(checkout, wire, test_database):
    body, before = new_checkout(), ledger(test_database)

    def charge_then_break(method, body, forward):
        reply = forward()
        return (500, b"broken") if method == "POST" else reply

    wire.behave = charge_then_break

    assert call(checkout, body)[0] == 201
    assert wire.sent == ["POST", "GET"]
    assert ledger(test_database)[len(before) :] == [body["amount_minor"]]


def test_a_connection_that_was_idle_for_long_is_not_used_again(test_database):
    """A server closes idle connections after five seconds.

    If Orders used one at that very moment, the request would get lost in a healthy
    shop. This Payments loses every request on a connection that was idle for so long.
    """

    class ClosesIdleConnections(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        last = None

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            if self.last and time.monotonic() - self.last > 2.5:
                self.close_connection = True
                return
            self.last = time.monotonic()
            self.send_response(200)
            answer = b'{"status": "charged"}'
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *_):
            pass

    with Server(("127.0.0.1", 0), ClosesIdleConnections) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}"
        with running("orders", test_database, address) as (_, orders):
            assert call(f"{orders}/checkout", new_checkout())[0] == 201
            time.sleep(3)
            assert call(f"{orders}/checkout", new_checkout())[0] == 201
        server.shutdown()


# --- Retries after a lost response


def test_100_lost_responses_and_one_retry_each(checkout, wire, test_database):
    bodies, before = [new_checkout() for _ in range(100)], ledger(test_database)
    expected = sorted(body["amount_minor"] for body in bodies)

    wire.behave = lose_the_reply  # The lookup is lost too, so only a retry can help.
    with ThreadPoolExecutor(20) as threads:
        first = list(threads.map(lambda body: call(checkout, body), bodies))
    assert [(status, answer["status"]) for status, answer in first] == [
        (504, "pending")
    ] * 100
    assert states(test_database, *bodies) == ["pending"] * 100
    assert sorted(ledger(test_database)[len(before) :]) == expected

    wire.repair()
    wire.sent.clear()
    with ThreadPoolExecutor(20) as threads:
        second = list(threads.map(lambda body: call(checkout, body), bodies))

    assert [status for status, _ in second] == [201] * 100
    assert wire.sent == ["GET"] * 100  # Nobody was sent to be charged again.
    assert states(test_database, *bodies) == ["confirmed"] * 100
    assert sorted(ledger(test_database)[len(before) :]) == expected


@pytest.mark.parametrize("attempt", range(5))
def test_20_simultaneous_retries(checkout, wire, test_database, attempt):
    body, before = new_checkout(), ledger(test_database)
    wire.behave = lose_the_reply
    assert call(checkout, body)[0] == 504

    wire.repair()
    answers = together(checkout, [body] * 20)

    assert answers[0][0] == 201
    assert answers == [answers[0]] * 20
    assert states(test_database, body) == ["confirmed"]
    assert ledger(test_database)[len(before) :] == [body["amount_minor"]]


# --- Orders is killed


@pytest.mark.parametrize(
    ("moment", "left_behind", "charges"),
    [
        ("before the charge", "pending", 0),
        ("before confirming", "pending", 1),
        ("before replying", "confirmed", 1),
    ],
)
def test_a_retry_after_a_kill(payments, test_database, moment, left_behind, charges):
    body, before = new_checkout(), ledger(test_database)

    with (
        payments_wire(payments) as wire,
        database_wire(test_database) as to_database,
        running("orders", to_database.address, wire.address) as (process, address),
    ):

        def kill():
            process.kill()
            process.wait()

        def kill_around_the_charge(method, body, forward):
            if moment == "before the charge":
                return kill()
            reply = forward()
            return kill() if moment == "before confirming" else reply

        def kill_after_the_update(data):
            # PostgreSQL has saved it, but Orders has not heard so and cannot reply.
            if b"UPDATE 1" in data:
                kill()

        wire.behave = kill_around_the_charge
        to_database.before_answer = kill_after_the_update
        with pytest.raises(OSError):
            call(f"{address}/checkout", body)

    # These two show that it was killed at the right moment.
    assert states(test_database, body) == [left_behind]
    assert ledger(test_database)[len(before) :] == [body["amount_minor"]] * charges

    with running("orders", test_database, payments) as (_, address):
        status, answer = call(f"{address}/checkout", body)

    assert (status, answer["status"]) == (201, "confirmed")
    assert states(test_database, body) == ["confirmed"]
    assert ledger(test_database)[len(before) :] == [body["amount_minor"]]


# --- The outcome is not known


def test_payments_is_not_running(test_database):
    body, before = new_checkout(), ledger(test_database)
    nowhere = f"http://127.0.0.1:{free_port()}"

    with running("orders", test_database, nowhere) as (_, address):
        answers = [call(f"{address}/checkout", body) for _ in range(2)]

    for status, answer in answers:
        assert (status, answer["status"]) == (504, "pending")
    assert states(test_database, body) == ["pending"]
    assert ledger(test_database) == before


def test_nothing_is_sent_while_the_lookup_fails(checkout, wire, test_database):
    body = new_checkout()
    wire.behave = lose_the_request
    assert call(checkout, body)[0] == 504
    assert wire.sent == ["POST", "GET"]

    wire.sent.clear()
    status, answer = call(checkout, body)

    assert (status, answer["status"]) == (504, "pending")
    assert wire.sent == ["GET"]
    assert states(test_database, body) == ["pending"]


@pytest.mark.parametrize("lookup", ["not_found", "pending"])
def test_an_unfinished_charge_is_finished_by_a_retry(
    checkout, wire, test_database, lookup
):
    body, before = new_checkout(), ledger(test_database)

    def stop_halfway(method, sent, forward):
        if method == "GET":
            return forward()
        if lookup == "pending":  # What Payments leaves behind if it is killed.
            charge = json.loads(sent)
            run_as(
                test_database,
                "payments_app",
                f"""
                INSERT INTO payments.events
                    (operation_id, order_id, kind, amount_minor, currency, card)
                VALUES ('{charge["operation_id"]}', '{charge["order_id"]}', 'requested', {body["amount_minor"]}, 'INR',
                        'test_ok')
                """,
            )
        return None

    wire.behave = stop_halfway
    status, answer = call(checkout, body)

    assert (status, answer["status"]) == (504, "pending")
    assert states(test_database, body) == ["pending"]
    assert ledger(test_database) == before

    wire.repair()
    assert call(checkout, body)[0] == 201
    assert wire.sent == ["POST", "GET", "GET", "POST"]
    assert states(test_database, body) == ["confirmed"]
    assert ledger(test_database)[len(before) :] == [body["amount_minor"]]


# --- PostgreSQL is unavailable


@pytest.mark.parametrize("moment", ["before the order", "before confirming"])
def test_the_database_goes_away(payments, test_database, moment):
    body, before = new_checkout(), ledger(test_database)

    with (
        payments_wire(payments) as wire,
        database_wire(test_database) as to_database,
        running("orders", to_database.address, wire.address) as (_, address),
    ):

        def charge_then_cut(method, body, forward):
            reply = forward()
            to_database.cut()
            return reply

        if moment == "before the order":
            to_database.cut()
        else:
            wire.behave = charge_then_cut
        began = time.monotonic()
        status, answer = call(f"{address}/checkout", body)
        took = time.monotonic() - began

        charged = [] if moment == "before the order" else [body["amount_minor"]]
        assert status == 503
        assert "same request again" in answer["detail"]
        assert took < 3
        assert len(wire.sent) == len(charged)
        assert ledger(test_database)[len(before) :] == charged

        wire.repair()
        to_database.repair()
        deadline = time.monotonic() + 10
        while (status := call(f"{address}/checkout", body)[0]) == 503:
            assert time.monotonic() < deadline, "Orders did not recover"

    assert status == 201
    assert states(test_database, body) == ["confirmed"]
    assert ledger(test_database)[len(before) :] == [body["amount_minor"]]


def test_the_database_was_never_there(payments):
    nowhere = f"host=127.0.0.1 port={free_port()} dbname=shop"
    with (
        payments_wire(payments) as wire,
        running("orders", nowhere, wire.address) as (_, address),
    ):
        began = time.monotonic()
        status, _ = call(f"{address}/checkout", new_checkout())

        assert status == 503
        assert time.monotonic() - began < 3
        assert wire.sent == []
