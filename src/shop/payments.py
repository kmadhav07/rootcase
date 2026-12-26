"""Payments simulates the card provider. It charges each operation at most once.

uv run uvicorn shop.payments:app --port 8002
"""

import random
import time
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import FastAPI, HTTPException, Response
from psycopg import Connection
from pydantic import Field

from shop import database
from shop.money import Payment
from shop.revisions import REVISIONS, allow_switching, first
from shop.telemetry import Telemetry, observe
from shop.threads import allow_many

telemetry = Telemetry("payments", first("payments"))


class Charge(Payment):
    # JSON can only send an ID as text.
    operation_id: UUID = Field(strict=False)
    order_id: UUID = Field(strict=False)


@asynccontextmanager
async def life(app: FastAPI):
    await allow_many()
    with (
        database.pool("payments", role="payments_app") as app.state.database,
        telemetry.sending(),
    ):
        yield


app = FastAPI(lifespan=life)
observe(app, telemetry, trusts_caller=True)  # Only Orders calls it.
allow_switching(app, telemetry)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    available = database.is_available(app.state.database, "payments.ledger")
    if not available:
        response.status_code = 503
    return {"service": "payments", "database": "ok" if available else "unavailable"}


def review() -> None:
    """A simulated fraud review of one charge. It takes one to three seconds."""
    with telemetry.span("wait: fraud review"):
        time.sleep(random.uniform(1, 3))


def add_event(connection: Connection, charge: Charge, kind: str) -> bool:
    """Return False if the operation already has such an event.

    If another caller is adding it right now, PostgreSQL waits for that caller first.
    """
    added = connection.execute(
        """
        INSERT INTO payments.events
            (operation_id, order_id, kind, amount_minor, currency, card)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (
            charge.operation_id,
            charge.order_id,
            kind,
            charge.amount_minor,
            charge.currency,
            charge.card,
        ),
    )
    return added.rowcount == 1


def find(connection: Connection, operation_id: UUID) -> tuple[Charge, dict] | None:
    """Return what was asked and the answer so far."""
    rows = connection.execute(
        """
        SELECT kind, order_id, amount_minor, currency, card FROM payments.events
        WHERE operation_id = %s ORDER BY id
        """,
        (operation_id,),
    ).fetchall()
    if not rows:
        return None
    _, order_id, amount_minor, currency, card = rows[0]
    asked = Charge(
        operation_id=operation_id,
        order_id=order_id,
        amount_minor=amount_minor,
        currency=currency,
        card=card,
    )
    answer = {
        "operation_id": str(operation_id),
        "status": rows[1][0] if len(rows) > 1 else "pending",
        "amount_minor": amount_minor,
        "currency": currency,
    }
    return asked, answer


@app.post("/charges")
def create_charge(charge: Charge) -> dict:
    started = time.monotonic()
    with app.state.database.connection() as connection:
        # Saved before anything else, so a crash leaves a pending operation behind.
        add_event(connection, charge, "requested")
        asked, answer = find(connection, charge.operation_id)
        if asked != charge:
            raise HTTPException(409, "this operation ID has a different payload")

    settings = REVISIONS["payments"][telemetry.revision_now()]
    if answer["status"] == "pending" and settings["fraud.review"] == "before_charge":
        review()  # No database connection is held while it waits.

    with app.state.database.connection() as connection:
        outcome = "charged" if charge.card == "test_ok" else "declined"
        with connection.transaction():
            if add_event(connection, charge, outcome) and outcome == "charged":
                connection.execute(
                    """
                    INSERT INTO payments.ledger
                        (operation_id, order_id, amount_minor, currency)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        charge.operation_id,
                        charge.order_id,
                        charge.amount_minor,
                        charge.currency,
                    ),
                )
        _, answer = find(connection, charge.operation_id)
    telemetry.log(
        f"charge {answer['status']}",
        operation=str(charge.operation_id),
        order=str(charge.order_id),
        duration_ms=round((time.monotonic() - started) * 1000),
    )
    return answer


@app.get("/charges/{operation_id}")
def get_charge(operation_id: UUID, response: Response) -> dict:
    with app.state.database.connection() as connection:
        found = find(connection, operation_id)
    if found is None:
        response.status_code = 404
        return {"operation_id": str(operation_id), "status": "not_found"}
    return found[1]
