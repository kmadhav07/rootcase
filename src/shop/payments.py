"""Payments simulates the card provider.

uv run uvicorn shop.payments:app --port 8002
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Response

from shop import database


@asynccontextmanager
async def life(app: FastAPI):
    with database.pool("payments", role="payments_app") as app.state.database:
        yield


app = FastAPI(lifespan=life)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    available = database.is_available(app.state.database, "payments.ledger")
    if not available:
        response.status_code = 503
    return {"service": "payments", "database": "ok" if available else "unavailable"}
