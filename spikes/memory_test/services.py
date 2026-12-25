"""Two placeholder services, about as busy as the real ones will be."""

import time
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from psycopg_pool import ConnectionPool

DATABASE = "postgresql://postgres@127.0.0.1:55432/postgres"


def tracer(service):
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    exporter = OTLPSpanExporter(endpoint="http://127.0.0.1:4318/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider.get_tracer(service)


@asynccontextmanager
async def orders_life(app):
    with (
        ConnectionPool(DATABASE, min_size=2, max_size=20) as pool,
        httpx.Client(base_url="http://127.0.0.1:8002", timeout=2) as payments_client,
    ):
        with pool.connection() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS orders (id uuid PRIMARY KEY, state text)"
            )
        app.state.pool, app.state.payments = pool, payments_client
        app.state.tracer = tracer("orders")
        yield


@asynccontextmanager
async def payments_life(app):
    app.state.tracer = tracer("payments")
    yield


orders = FastAPI(lifespan=orders_life)
payments = FastAPI(lifespan=payments_life)


@orders.get("/health")
@payments.get("/health")
def health():
    return "ok"


@orders.post("/checkout", status_code=201)
def checkout():
    state, order = orders.state, uuid.uuid4()
    with state.tracer.start_as_current_span("POST /checkout"):
        with (
            state.tracer.start_as_current_span("save order"),
            state.pool.connection() as db,
        ):
            db.execute("INSERT INTO orders VALUES (%s, 'started')", (order,))
        with state.tracer.start_as_current_span("call payments"):
            state.payments.post("/charges").raise_for_status()
        with state.pool.connection() as db:
            db.execute("UPDATE orders SET state = 'confirmed' WHERE id = %s", (order,))
    return {"order": str(order)}


@payments.post("/charges", status_code=201)
def charge():
    with payments.state.tracer.start_as_current_span("POST /charges"):
        time.sleep(0.12)  # The provider's normal answer time in the practice cases.
    return {"status": "charged"}
