"""Orders takes checkouts. It saves the order before it asks Payments for the money.

uv run uvicorn shop.orders:app --port 8001
"""

import hashlib
import json
import os
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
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


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    available = database.is_available(app.state.database, "orders.orders")
    if not available:
        response.status_code = 503
    return {"service": "orders", "database": "ok" if available else "unavailable"}


def save_order(checkout: Checkout) -> tuple:
    """Save the order, or find the one that already has this customer and key."""
    with app.state.database.connection() as connection:
        connection.execute(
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
        return connection.execute(
            """
            SELECT id, fingerprint, payment_operation_id, state FROM orders.orders
            WHERE customer_id = %s AND checkout_key = %s
            """,
            (checkout.customer_id, checkout.checkout_key),
        ).fetchone()


@app.post("/checkout", status_code=201)
def create_checkout(checkout: Checkout, response: Response) -> dict:
    order_id, fingerprint, operation_id, state = save_order(checkout)
    if fingerprint != checkout.fingerprint():
        raise HTTPException(409, "this checkout key has a different payload")

    if state == "pending":
        # No database connection is held here, because Payments may be slow. Repeats
        # send the same operation ID, so Payments charges once however many arrive.
        charge = {"operation_id": str(operation_id), **checkout.payment()}
        answer = app.state.payments.post("/charges", json=charge).raise_for_status()
        state = STATES[answer.json()["status"]]
        with app.state.database.connection() as connection:
            connection.execute(
                "UPDATE orders.orders SET state = %s WHERE id = %s AND state = 'pending'",
                (state, order_id),
            )

    if state == "declined":
        response.status_code = 402
    return {
        "order_id": str(order_id),
        "status": state,
        "amount_minor": checkout.amount_minor,
        "currency": checkout.currency,
    }
