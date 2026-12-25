"""Orders takes checkouts.

uv run uvicorn shop.orders:app --port 8001
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Response

from shop import database


@asynccontextmanager
async def life(app: FastAPI):
    with database.pool("orders", role="orders_app") as app.state.database:
        yield


app = FastAPI(lifespan=life)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    available = database.is_available(app.state.database, "orders.orders")
    if not available:
        response.status_code = 503
    return {"service": "orders", "database": "ok" if available else "unavailable"}
