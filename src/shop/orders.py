"""Orders takes checkouts. It saves the order before it asks Payments for the money.

uv run uvicorn shop.orders:app --port 8001
"""

import hashlib
import json
import os
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID, uuid4

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field

from shop import database
from shop.money import Payment

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
STATES = {"charged": "confirmed", "declined": "declined"}


class Checkout(Payment):
    customer_id: Name
    checkout_key: Name  # Made by the customer's side, once for each press of "Pay".

    def payment(self) -> dict:
        return self.model_dump(exclude={"customer_id", "checkout_key"})

    def fingerprint(self) -> str:
        text = json.dumps(self.payment(), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()


@asynccontextmanager
async def life(app: FastAPI):
    address = os.environ.get("SHOP_PAYMENTS", "http://127.0.0.1:8002")
    with (
        database.pool("orders", role="orders_app") as app.state.database,
        httpx.Client(base_url=address, timeout=2) as app.state.payments,
    ):
        yield


app = FastAPI(lifespan=life)


@app.middleware("http")
async def log_first(request: Request, call_next):
    """Runs before anything can fail, so the request is visible whatever happens next.

    The customer and the checkout key are private and are never logged.
    """
    record = {
        "event": "started",
        "request_id": str(uuid4()),
        "method": request.method,
        "path": request.url.path,
    }
    print(json.dumps(record), flush=True)
    return await call_next(request)


@app.exception_handler(psycopg.OperationalError)
def database_unavailable(request: Request, error: psycopg.OperationalError):
    """The card may already be charged, so this never says that the payment failed."""
    detail = "not confirmed: the database is unavailable. Send the same request again"
    return JSONResponse({"detail": detail}, status_code=503)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    available = database.is_available(app.state.database, "orders.orders")
    if not available:
        response.status_code = 503
    return {"service": "orders", "database": "ok" if available else "unavailable"}


def save_order(checkout: Checkout) -> tuple[bool, tuple]:
    """Save the order, or find the one that already has this customer and key.

    The first value is True if the order is new.
    """
    with app.state.database.connection() as connection:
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


def ask_payments(method: str, path: str, body: dict | None = None) -> str:
    """Return the status that Payments gives, or "unknown" without a usable answer."""
    try:
        answer = app.state.payments.request(method, path, json=body)
    except httpx.RequestError:  # Too late, cut off or not reachable.
        return "unknown"
    if answer.is_server_error:
        return "unknown"
    if answer.status_code != 404:  # A lookup answers 404 with the status "not_found".
        answer.raise_for_status()
    return answer.json()["status"]


def pay(operation_id: UUID, payment: dict, is_new: bool) -> str:
    """Return the order's new state. It stays "pending" while the outcome is unknown.

    Every attempt sends the same operation ID, so Payments charges at most once.
    """
    lookup = f"/charges/{operation_id}"
    if not is_new:
        # An earlier attempt may have charged already, so ask before sending again.
        status = ask_payments("GET", lookup)
        if status == "unknown" or status in STATES:
            return STATES.get(status, "pending")

    charge = {"operation_id": str(operation_id), **payment}
    status = ask_payments("POST", "/charges", charge)
    if status == "unknown":
        status = ask_payments("GET", lookup)
    return STATES.get(status, "pending")


@app.post("/checkout", status_code=201)
def create_checkout(checkout: Checkout, response: Response) -> dict:
    is_new, (order_id, fingerprint, operation_id, state) = save_order(checkout)
    if fingerprint != checkout.fingerprint():
        raise HTTPException(409, "this checkout key has a different payload")

    if state == "pending":
        # No database connection is held here, because Payments may be slow.
        state = pay(operation_id, checkout.payment(), is_new)
        if state != "pending":
            with app.state.database.connection() as connection:
                connection.execute(
                    """
                    UPDATE orders.orders SET state = %s
                    WHERE id = %s AND state = 'pending'
                    """,
                    (state, order_id),
                )

    if state == "pending":
        response.status_code = 504
    if state == "declined":
        response.status_code = 402
    return {
        "order_id": str(order_id),
        "status": state,
        "amount_minor": checkout.amount_minor,
        "currency": checkout.currency,
    }
