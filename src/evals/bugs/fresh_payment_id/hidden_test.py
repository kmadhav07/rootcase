"""The private test of this bug: every attempt of a checkout is one payment.

It fails on the patched shop and passes on the normal one. It is for the Fixer in M4 and
is never shown to an agent or put into a case.
"""

import json
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from shop_tools import call, health, new_database, start, stop

from shop import database


@pytest.fixture
def payments():
    """A stand-in that never gives a usable answer, and notes what it was asked for."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            asked.append(json.loads(body)["operation_id"])
            self.answer(503)

        def do_GET(self):
            self.answer(404 if asked else 503)

        def answer(self, status):
            text = b'{"status": "not_found"}'
            self.send_response(status)
            self.send_header("Content-Length", str(len(text)))
            self.end_headers()
            self.wfile.write(text)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}", asked
        server.shutdown()


def test_every_attempt_of_a_checkout_is_the_same_payment(payments):
    address, asked = payments
    body = {
        "customer_id": f"customer-{uuid.uuid4().hex}",
        "checkout_key": uuid.uuid4().hex,
        "amount_minor": 49900,
        "currency": "INR",
        "card": "test_ok",
    }
    with new_database() as shop:
        database.apply_schema(shop)
        process, url = start("orders", shop, address)
        try:
            assert health(process, url)[0] == 200
            for _ in range(3):
                assert call(url.replace("/health", "/checkout"), body)[0] == 504
        finally:
            stop([process])

    assert len(asked) == 3
    assert len(set(asked)) == 1, f"different payment IDs for one checkout: {asked}"
