"""Helpers for tests that run the real shop: databases, processes and requests."""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import sql

from shop import database

SERVICES = {"orders": "orders_app", "payments": "payments_app"}


@contextmanager
def new_database():
    """A new, empty database. The normal one is never touched."""
    try:
        server = psycopg.connect(
            database.server(), user=database.ADMIN, autocommit=True
        )
    except psycopg.OperationalError as error:
        pytest.fail(f"start the database: docker compose up -d --wait ({error})")
    name = f"shop_test_{uuid.uuid4().hex}"
    quoted = sql.Identifier(name)
    with server:
        server.execute(sql.SQL("CREATE DATABASE {}").format(quoted))
        try:
            yield psycopg.conninfo.make_conninfo(database.server(), dbname=name)
        finally:
            server.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(quoted))


def run_as(address, role, statement):
    with psycopg.connect(address, user=role) as connection:
        cursor = connection.execute(statement)
        return cursor.fetchall() if cursor.description else cursor.rowcount


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def start(service, address):
    port = free_port()
    command = [sys.executable, "-m", "uvicorn", f"shop.{service}:app"]
    process = subprocess.Popen(
        [*command, "--port", str(port), "--log-level", "warning"],
        env=os.environ | {"SHOP_DATABASE": address},
    )
    return process, f"http://127.0.0.1:{port}/health"


def stop(processes):
    for process in processes:
        process.terminate()
    for process in processes:
        process.wait(timeout=10)


def health(process, url):
    """Return (status, body), waiting until the service listens."""
    for _ in range(100):
        assert process.poll() is None, "the service stopped"
        try:
            with urllib.request.urlopen(url, timeout=5) as answer:
                return answer.status, json.load(answer)
        except urllib.error.HTTPError as answer:
            return answer.code, json.load(answer)
        except urllib.error.URLError:
            time.sleep(0.1)
    raise AssertionError(f"{url} did not start")
