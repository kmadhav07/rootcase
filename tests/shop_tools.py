"""Helpers for tests that run the real shop: databases, processes and requests."""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import Barrier

import psycopg
import pytest
from psycopg import sql

from shop import database
from shop.capture import free_port

ROOT = Path(__file__).parents[1]
NOWHERE = "http://127.0.0.1:1"  # Nothing listens there.
SERVICES = {"orders": "orders_app", "payments": "payments_app"}
ADD_ORDER = """
    INSERT INTO orders.orders (id, customer_id, checkout_key, fingerprint,
                               payment_operation_id, amount_minor, currency)
    VALUES (gen_random_uuid(), 'customer', gen_random_uuid()::text, 'fingerprint',
            gen_random_uuid(), 100, 'INR')
"""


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


def start(service, address, payments=NOWHERE, output=None, collector=NOWHERE):
    port = free_port()
    command = [sys.executable, "-m", "uvicorn", f"shop.{service}:app"]
    process = subprocess.Popen(
        [*command, "--port", str(port), "--log-level", "warning"],
        env=os.environ
        | {
            "SHOP_DATABASE": address,
            "SHOP_PAYMENTS": payments,
            "SHOP_COLLECTOR": collector,
        },
        stdout=output,
    )
    return process, f"http://127.0.0.1:{port}/health"


def stop(processes, timeout=10):
    """Stop them all, by force if needed. A service that got stuck is a failure."""
    processes = list(processes)
    for process in processes:
        process.terminate()
    stuck = []
    for process in processes:
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            stuck.append(process.args)
    assert not stuck, f"did not stop: {stuck}"


class Collector:
    """A real collector of its own, which writes to a folder that the test can read."""

    def __init__(self, folder):
        self.port = free_port()
        self.address = f"http://127.0.0.1:{self.port}"
        self.file = folder / "telemetry.jsonl"
        self.project = f"rootcase-test-{uuid.uuid4().hex[:12]}"
        self.settings = {
            "SHOP_COLLECTOR_PORT": str(self.port),
            "SHOP_TELEMETRY": str(folder),
            "SHOP_USER": f"{os.getuid()}:{os.getgid()}",
        }

    def compose(self, *command):
        done = subprocess.run(
            ["docker", "compose", "-p", self.project, *command],
            cwd=ROOT,
            env=os.environ | self.settings,
            check=False,
            capture_output=True,
            text=True,
        )
        assert done.returncode == 0, done.stderr

    def start(self):
        self.compose("up", "-d", "--wait", "collector")
        for _ in range(100):
            with suppress(OSError):
                if call(f"{self.address}/v1/logs", {"resourceLogs": []})[0] == 200:
                    return
            time.sleep(0.1)
        raise AssertionError("the collector did not start")

    def stop(self):
        """It writes what it still holds before it stops."""
        self.compose("stop", "collector")


@contextmanager
def running_collector(folder):
    collector = Collector(folder)
    try:
        collector.start()
        yield collector
    finally:
        collector.compose("down", "-v")


@contextmanager
def running_shop(database_address, collector):
    """Orders and Payments. They have stopped, and said so, when this ends."""
    payments, payments_health = start(
        "payments", database_address, collector=collector.address
    )
    payments_address = payments_health.removesuffix("/health")
    orders, orders_health = start(
        "orders", database_address, payments_address, collector=collector.address
    )
    try:
        health(payments, payments_health)
        health(orders, orders_health)
        yield orders_health.removesuffix("/health"), payments_address
    finally:
        stop([orders, payments])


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


def together(url, bodies):
    """Send all requests at the same moment, each from its own thread."""
    barrier = Barrier(len(bodies))

    def send(body):
        barrier.wait()
        return call(url, body)

    with ThreadPoolExecutor(len(bodies)) as threads:
        return list(threads.map(send, bodies))
