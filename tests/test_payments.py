"""M1-02: a charge happens once, and the database makes sure of it."""

import json
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import psycopg
import pytest
from shop_tools import health, run_as, start, stop

from shop import database

LEDGER = "SELECT operation_id::text, amount_minor, currency FROM payments.ledger"


def call(url, body=None):
    """GET, or POST when there is a body. Return (status, answer)."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as answer:
        text = answer.read()
        return answer.code, json.loads(text) if text[:1] in b"{[" else text


@pytest.fixture(scope="module")
def charges(test_database):
    """The address of the real Payments service."""
    process, url = start("payments", test_database)
    try:
        assert health(process, url)[0] == 200
        yield url.replace("/health", "/charges")
    finally:
        stop([process])


def payload(**changes):
    good = {
        "operation_id": str(uuid.uuid4()),
        "amount_minor": 49900,
        "currency": "INR",
        "card": "test_ok",
    }
    return good | changes


def ledger(address, operation_id):
    rows = run_as(address, database.ADMIN, LEDGER)
    return [row for row in rows if row[0] == operation_id]


def events(address, operation_id):
    query = "SELECT operation_id::text, kind FROM payments.events ORDER BY id"
    rows = run_as(address, database.ADMIN, query)
    return [kind for operation, kind in rows if operation == operation_id]


# --- One charge


def test_a_charge_is_answered_and_written_to_the_ledger(charges, test_database):
    body = payload(amount_minor=1999, currency="USD")

    assert call(charges, body) == (
        200,
        {
            "operation_id": body["operation_id"],
            "status": "charged",
            "amount_minor": 1999,
            "currency": "USD",
        },
    )
    assert ledger(test_database, body["operation_id"]) == [
        (body["operation_id"], 1999, "USD")
    ]


def test_a_charge_needs_an_operation_id(charges, test_database):
    before = run_as(test_database, database.ADMIN, LEDGER)
    body = payload()
    del body["operation_id"]

    assert call(charges, body)[0] == 422
    assert call(charges, payload(operation_id="not an ID"))[0] == 422
    assert run_as(test_database, database.ADMIN, LEDGER) == before


def test_a_declined_card_is_answered_but_not_charged(charges, test_database):
    body = payload(card="test_declined")

    first = call(charges, body)

    assert (first[0], first[1]["status"]) == (200, "declined")
    assert call(charges, body) == first
    assert ledger(test_database, body["operation_id"]) == []
    assert events(test_database, body["operation_id"]) == ["requested", "declined"]


def test_charge_and_ledger_row_are_saved_together_or_not_at_all(charges, test_database):
    body = payload()
    run_as(
        test_database,
        database.ADMIN,
        """
        CREATE FUNCTION payments.fail() RETURNS trigger LANGUAGE plpgsql
        AS $$ BEGIN RAISE EXCEPTION 'planned failure'; END $$;
        CREATE TRIGGER planned_failure BEFORE INSERT ON payments.ledger
        FOR EACH ROW EXECUTE FUNCTION payments.fail();
        """,
    )
    try:
        assert call(charges, body)[0] == 500
    finally:
        run_as(test_database, database.ADMIN, "DROP FUNCTION payments.fail() CASCADE")

    # No ledger row, so nothing may claim that the card was charged.
    assert events(test_database, body["operation_id"]) == ["requested"]
    assert call(f"{charges}/{body['operation_id']}")[1]["status"] == "pending"

    # Asking again finishes the same operation, once.
    assert call(charges, body)[1]["status"] == "charged"
    assert len(ledger(test_database, body["operation_id"])) == 1


# --- The same operation again


def test_the_same_request_gets_the_first_result(charges, test_database):
    body = payload()

    first = call(charges, body)

    assert first[0] == 200
    assert call(charges, body) == first
    assert len(ledger(test_database, body["operation_id"])) == 1


@pytest.mark.parametrize(
    "change", [{"amount_minor": 1}, {"currency": "USD"}, {"card": "test_declined"}]
)
def test_a_different_payload_is_a_conflict(charges, test_database, change):
    body = payload()
    first = call(charges, body)

    assert call(charges, body | change)[0] == 409

    assert ledger(test_database, body["operation_id"]) == [
        (body["operation_id"], 49900, "INR")
    ]
    assert call(charges, body) == first


def together(url, bodies):
    """Send all requests at the same moment, each from its own thread."""
    barrier = Barrier(len(bodies))

    def send(body):
        barrier.wait()
        return call(url, body)

    with ThreadPoolExecutor(len(bodies)) as threads:
        return list(threads.map(send, bodies))


@pytest.mark.parametrize("attempt", range(5))
def test_20_simultaneous_requests_charge_once(charges, test_database, attempt):
    body = payload()

    answers = together(charges, [body] * 20)

    assert answers[0][0] == 200
    assert answers[0][1]["status"] == "charged"
    assert answers == [answers[0]] * 20
    assert len(ledger(test_database, body["operation_id"])) == 1
    assert events(test_database, body["operation_id"]) == ["requested", "charged"]


@pytest.mark.parametrize("attempt", range(5))
def test_simultaneous_different_payloads_charge_one_of_them(
    charges, test_database, attempt
):
    body = payload(amount_minor=100)
    other = body | {"amount_minor": 200}

    answers = together(charges, [body, other] * 10)

    rows = ledger(test_database, body["operation_id"])
    assert len(rows) == 1
    for sent, (status, _) in zip([body, other] * 10, answers, strict=True):
        assert status == (200 if sent["amount_minor"] == rows[0][1] else 409)


# --- Looking an operation up


@pytest.mark.parametrize(
    ("card", "status"), [("test_ok", "charged"), ("test_declined", "declined")]
)
def test_a_finished_operation_can_be_looked_up(charges, card, status):
    body = payload(card=card)
    answer = call(charges, body)

    assert answer[1]["status"] == status
    assert call(f"{charges}/{body['operation_id']}") == answer


def test_an_unknown_operation_is_not_found(charges):
    unknown = str(uuid.uuid4())

    assert call(f"{charges}/{unknown}") == (
        404,
        {"operation_id": unknown, "status": "not_found"},
    )


# --- The database refuses, whatever the code does


def test_a_second_ledger_row_for_one_operation_is_refused(charges, test_database):
    body = payload()
    assert call(charges, body)[0] == 200

    with pytest.raises(psycopg.errors.UniqueViolation):
        run_as(
            test_database,
            "payments_app",
            f"""
            INSERT INTO payments.ledger (operation_id, amount_minor, currency)
            VALUES ('{body["operation_id"]}', 49900, 'INR')
            """,
        )


@pytest.mark.parametrize("kind", ["requested", "charged", "declined"])
def test_a_second_request_or_outcome_is_refused(charges, test_database, kind):
    body = payload()
    assert call(charges, body)[0] == 200

    with pytest.raises(psycopg.errors.UniqueViolation):
        run_as(
            test_database,
            "payments_app",
            f"""
            INSERT INTO payments.events
                (operation_id, kind, amount_minor, currency, card)
            VALUES ('{body["operation_id"]}', '{kind}', 49900, 'INR', 'test_ok')
            """,
        )


@pytest.mark.parametrize("table", ["events", "ledger"])
@pytest.mark.parametrize(
    "statement",
    ["UPDATE payments.{} SET amount_minor = 1", "DELETE FROM payments.{}"],
    ids=["update", "delete"],
)
def test_history_cannot_be_changed(charges, test_database, table, statement):
    assert call(charges, payload())[0] == 200
    statement = statement.format(table)

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        run_as(test_database, "payments_app", statement)
    # The administrator may do anything, but must not do this by mistake.
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        run_as(test_database, database.ADMIN, statement)


@pytest.mark.parametrize("table", ["events", "ledger"])
def test_history_cannot_be_emptied(test_database, table):
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        run_as(test_database, database.ADMIN, f"TRUNCATE payments.{table}")


# --- Money


@pytest.mark.parametrize(
    "change",
    [
        {"amount_minor": 0},
        {"amount_minor": -1},
        {"amount_minor": 1.5},
        {"amount_minor": 100.0},
        {"amount_minor": "100"},
        {"amount_minor": True},
        {"amount_minor": None},
        {"amount_minor": 2**63},
        {"currency": "EUR"},
        {"currency": "inr"},
        {"card": "4111111111111111"},
        {"note": "an unknown field"},
    ],
    ids=str,
)
def test_a_wrong_payload_is_refused_and_leaves_no_trace(charges, test_database, change):
    body = payload(**change)

    assert call(charges, body)[0] == 422
    assert events(test_database, body["operation_id"]) == []
    assert ledger(test_database, body["operation_id"]) == []


def test_the_largest_amount_the_database_can_hold_works(charges):
    assert call(charges, payload(amount_minor=2**63 - 1))[0] == 200


@pytest.mark.parametrize("values", ["0, 'INR'", "-1, 'INR'", "100, 'EUR'"])
def test_the_database_refuses_wrong_money_too(test_database, values):
    with pytest.raises(psycopg.errors.CheckViolation):
        run_as(
            test_database,
            "payments_app",
            f"""
            INSERT INTO payments.ledger (operation_id, amount_minor, currency)
            VALUES (gen_random_uuid(), {values})
            """,
        )
