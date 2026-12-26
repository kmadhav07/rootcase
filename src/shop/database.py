"""How the shop reaches PostgreSQL.

Create the roles and tables that are missing: uv run python -m shop.database
A table that already exists is never changed. compose.yaml says how to start again.
"""

import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg_pool import ConnectionPool

ADMIN = "postgres"  # Only applies the schema. The services never use it.
SCHEMA = Path(__file__).with_name("schema.sql")


def server() -> str:
    """The address without a user: each caller must say who it is."""
    return os.environ.get("SHOP_DATABASE", "host=127.0.0.1 port=55432 dbname=shop")


def apply_schema(address: str) -> None:
    with psycopg.connect(address, user=ADMIN) as connection:
        # Repeating "IF NOT EXISTS" is the plan, so its notices are not news.
        connection.execute("SET client_min_messages = warning")
        connection.execute(SCHEMA.read_bytes())


def pool(service: str, role: str) -> ConnectionPool:
    """Connections for one service. They open when the pool is entered.

    Each statement is saved at once. Use connection.transaction() to save several together.
    """
    options = {
        "user": role,
        "application_name": service,
        "connect_timeout": 2,
        "autocommit": True,
    }
    return ConnectionPool(
        server(),
        kwargs=options,
        min_size=1,
        max_size=10,
        timeout=2,  # Seconds to wait for a connection, then PoolTimeout.
        open=False,
        check=ConnectionPool.check_connection,
    )


def is_available(connections: ConnectionPool, table: str) -> bool:
    """True if the service can reach the database and its own table exists."""
    query = sql.SQL("SELECT FROM {} LIMIT 1").format(sql.Identifier(*table.split(".")))
    try:
        with connections.connection() as connection:
            connection.execute(query)
    except (psycopg.OperationalError, psycopg.errors.UndefinedTable):
        return False
    return True


if __name__ == "__main__":
    apply_schema(server())
