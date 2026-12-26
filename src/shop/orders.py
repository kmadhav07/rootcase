"""Orders takes checkouts. It saves the order before it asks Payments for the money.

uv run uvicorn shop.orders:app --port 8001
"""

import hashlib
import json
import os
import random
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Annotated
from uuid import UUID, uuid4

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field

from shop import database
from shop.money import Payment
from shop.revisions import REVISIONS, allow_switching, first
from shop.telemetry import Telemetry, observe, trace_header
from shop.threads import allow_many

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
STATES = {"charged": "confirmed", "declined": "declined", "refused": "failed"}
ANSWERS = {"confirmed": 201, "declined": 402, "failed": 502, "pending": 504}
PATIENCE = 2  # Seconds to wait for Payments.
POOL_USAGE = ("pool_size", "pool_available", "requests_waiting")
CURRENCIES = {
    "rules-4": {"INR", "USD"},
    "rules-5": {"INR"},
    "rules-6": {"INR", "USD"},
}

telemetry = Telemetry("orders", first("orders"))


class Checkout(Payment):
    customer_id: Name
    checkout_key: Name  # Made by the customer's side, once for each press of "Pay".

    def payment(self) -> dict:
        return self.model_dump(exclude={"customer_id", "checkout_key"})

    def fingerprint(self) -> str:
        text = json.dumps(self.payment(), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()

    def reference(self) -> str:
        """The same for each attempt of one checkout. It does not say whose it is."""
        text = f"{self.customer_id}\n{self.checkout_key}"
        return hashlib.sha256(text.encode()).hexdigest()[:16]


@asynccontextmanager
async def life(app: FastAPI):
    await allow_many()
    address = os.environ.get("SHOP_PAYMENTS", "http://127.0.0.1:8002")
    with (
        database.pool("orders", role="orders_app") as app.state.database,
        # Payments closes a connection that was idle for five seconds. Stop using it well
        # before that, or a request can get lost at that very moment.
        httpx.Client(
            base_url=address,
            timeout=PATIENCE,
            limits=httpx.Limits(keepalive_expiry=2),
        ) as app.state.payments,
        telemetry.sending(),
    ):
        yield


app = FastAPI(lifespan=life)
observe(app, telemetry)
allow_switching(app, telemetry)


@app.exception_handler(psycopg.OperationalError)
def database_unavailable(request: Request, error: psycopg.OperationalError):
    """The card may already be charged, so this never says that the payment failed."""
    usage = app.state.database.get_stats()
    telemetry.log(
        "database unavailable",
        "ERROR",
        error=type(error).__name__,
        **{name: usage[name] for name in POOL_USAGE},
    )
    detail = "not confirmed: the database is unavailable. Send the same request again"
    return JSONResponse({"detail": detail}, status_code=503)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    available = database.is_available(app.state.database, "orders.orders")
    if not available:
        response.status_code = 503
    return {"service": "orders", "database": "ok" if available else "unavailable"}


def setting(name: str) -> str:
    return REVISIONS["orders"][telemetry.revision_now()][name]


@contextmanager
def database_work(name: str) -> Iterator[psycopg.Connection]:
    """Time some work with a connection. The wait to get one is written down apart."""
    with telemetry.span(name) as fields:
        started = time.monotonic()
        with app.state.database.connection() as connection:
            fields["waited_ms"] = round((time.monotonic() - started) * 1000)
            yield connection


def check_rules(checkout: Checkout) -> None:
    if checkout.currency not in CURRENCIES[setting("checkout.rules")]:
        telemetry.log(
            "checkout refused", "WARN", rule="currency", currency=checkout.currency
        )
        raise HTTPException(422, "this currency is not accepted")


def count_earlier_orders(checkout: Checkout) -> None:
    """For the greeting of a returning customer. The database takes one to two seconds.

    Simulated: a real search through millions of orders would only heat the computer.
    """
    with database_work("db: count earlier orders") as connection:
        connection.execute(
            """
            SELECT pg_sleep(%s),
                   (SELECT count(*) FROM orders.orders WHERE customer_id = %s)
            """,
            (random.uniform(1, 2), checkout.customer_id),
        )


def send_receipt() -> None:
    """A simulated mail server. It takes one to two seconds."""
    with telemetry.span("send receipt"):
        time.sleep(random.uniform(1, 2))


def save_outcome(order_id: UUID, state: str) -> None:
    with database_work("db: save outcome") as connection:
        connection.execute(
            """
            UPDATE orders.orders SET state = %s
            WHERE id = %s AND state = 'pending'
            """,
            (state, order_id),
        )
        # Receipts that are sent after the answer are not simulated.
        if state == "confirmed" and setting("receipt.send") == "with_confirmation":
            send_receipt()


def save_order(checkout: Checkout) -> tuple[bool, tuple]:
    """Save the order, or find the one that already has this customer and key.

    The first value is True if the order is new.
    """
    with database_work("db: save order and operation") as connection:
        added = connection.execute(
            """
            INSERT INTO orders.orders (id, customer_id, checkout_key, fingerprint,
                                       payment_operation_id, amount_minor, currency)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (customer_id, checkout_key) DO NOTHING
            """,
            (
                uuid4(),
                checkout.customer_id,
                checkout.checkout_key,
                checkout.fingerprint(),
                uuid4(),
                checkout.amount_minor,
                checkout.currency,
            ),
        )
        order = connection.execute(
            """
            SELECT id, fingerprint, payment_operation_id, state FROM orders.orders
            WHERE customer_id = %s AND checkout_key = %s
            """,
            (checkout.customer_id, checkout.checkout_key),
        ).fetchone()
        return added.rowcount == 1, order


def ask_payments(
    name: str, operation_id: UUID, method: str, path: str, body: dict | None = None
) -> str:
    """Return the status that Payments gives, or "unknown" without a usable answer."""
    operation = str(operation_id)
    with telemetry.span(name, operation=operation) as fields:
        try:
            answer = app.state.payments.request(
                method, path, json=body, headers=trace_header()
            )
        except httpx.RequestError as error:  # Too late, cut off or not reachable.
            if isinstance(error, httpx.TimeoutException):
                fields["status"] = "deadline_exceeded"
                problem = f"no response within {PATIENCE * 1000} ms"
            else:
                fields["status"] = "no_response"
                problem = "connection failed"
        else:
            fields["status"] = str(answer.status_code)
            if not answer.is_server_error:
                # A lookup answers 404 with the status "not_found".
                if answer.status_code != 404:
                    answer.raise_for_status()
                return answer.json()["status"]
            problem = f"answered {answer.status_code}"
        telemetry.log(f"{name}: {problem}", "ERROR", operation=operation)
        return "unknown"


def pay(operation_id: UUID, payment: dict, is_new: bool) -> str:
    """Return the order's new state. It stays "pending" while the outcome is unknown.

    Every attempt sends the same operation ID, so Payments charges at most once.
    """

    def look_up() -> str:
        path = f"/charges/{operation_id}"
        status = ask_payments("look up payment", operation_id, "GET", path)
        message = f"operation lookup: {status}"
        telemetry.log(message, operation=str(operation_id))
        return status

    if not is_new:
        # An earlier attempt may have charged already, so ask before sending again.
        status = look_up()
        if status == "unknown" or status in STATES:
            return STATES.get(status, "pending")

    charge = {"operation_id": str(operation_id), **payment}
    status = ask_payments("call payments", operation_id, "POST", "/charges", charge)
    if status == "unknown":
        status = look_up()
    return STATES.get(status, "pending")


@app.post("/checkout", status_code=201)
def create_checkout(checkout: Checkout, response: Response) -> dict:
    # Before the database is needed, so that a request which fails there can be linked to
    # the same customer's next attempt.
    telemetry.log("checkout received", checkout=checkout.reference())
    check_rules(checkout)
    if setting("receipt.greeting") == "by_earlier_orders":
        count_earlier_orders(checkout)
    is_new, (order_id, fingerprint, operation_id, state) = save_order(checkout)
    telemetry.log(f"order {'saved' if is_new else 'found'}", order=str(order_id))
    if fingerprint != checkout.fingerprint():
        raise HTTPException(409, "this checkout key has a different payload")

    if state == "pending":
        # No database connection is held here, because Payments may be slow.
        payment = {"order_id": str(order_id), **checkout.payment()}
        state = pay(operation_id, payment, is_new)
        if state != "pending":
            save_outcome(order_id, state)

    response.status_code = ANSWERS[state]
    return {
        "order_id": str(order_id),
        "status": state,
        "amount_minor": checkout.amount_minor,
        "currency": checkout.currency,
    }
