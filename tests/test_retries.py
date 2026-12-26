"""M2-02: a customer who gets an error presses "Pay" again, and is charged once."""

import json
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import pairwise
from threading import Thread

import pytest
from shop_tools import call, new_database, run_as, running_collector, running_shop

from rootcase.telemetry import read_records
from shop import capture, database

RATE = 10
ATTEMPTS = 3  # How often one customer presses "Pay" at most.
PAUSE = (2, 5)  # Seconds between an answer and the next press.


def send_load(address, seconds, folder):
    """Run the real load script. Return what it counted, and when it had to stop."""
    summary = folder / "k6.json"
    cutoff = time.time() + seconds
    command = capture.load_command(address, RATE, seconds, cutoff, summary)
    subprocess.run(command, check=True, capture_output=True, timeout=seconds + 40)
    return json.loads(summary.read_text()), cutoff


class Press:
    """One request that arrived at the stand-in for Orders."""

    def __init__(self, body):
        self.body = body
        self.began = time.time()
        self.ended = None


def customers_at_a_stand_in(folder, seconds, answer):
    """`answer` gets the customer's number and how often they pressed before.

    It returns a status, or None to close the connection without an answer.
    """
    presses = defaultdict(list)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            press = Press(self.rfile.read(int(self.headers["Content-Length"])))
            number = int(json.loads(press.body)["customer_id"].split("-")[1])
            earlier = len(presses[number])
            presses[number].append(press)
            status = answer(number, earlier)
            press.ended = time.time()
            if status is None:
                return
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    class Server(ThreadingHTTPServer):
        request_queue_size = 128

    folder.mkdir()
    with Server(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        load, cutoff = send_load(
            f"http://127.0.0.1:{server.server_port}", seconds, folder
        )
        server.shutdown()
    return presses, load, cutoff


# What the stand-in answers to the first, second and later presses of a customer.
ANSWERS = [
    [201],
    [402],
    [409],
    [422],
    [504, 201],
    [None, 201],
    [503, 500, 201],
    [502, 502, 402],
    [504, 504, 504, 504],
    [None, None, None, None],
]


def mixed(number, earlier):
    return ANSWERS[number % len(ANSWERS)][earlier]


def always_as_slow_as_possible(number, earlier):
    time.sleep(12)  # Longer than any customer waits.
    return 504


def charges_of_a_late_provider(folder):
    """The real shop, whose Payments answers later than Orders waits."""
    folder.mkdir()
    with new_database() as address, running_collector(folder) as collector:
        database.apply_schema(address)
        with running_shop(address, collector) as (orders, payments):
            assert call(f"{payments}/revision", {"revision": "pay-r3"})[0] == 200
            load, _ = send_load(orders, 28, folder)
        collector.stop()
        rows = run_as(
            address, database.ADMIN, "SELECT order_id::text FROM payments.ledger"
        )
        orders = run_as(address, database.ADMIN, "SELECT id::text FROM orders.orders")
    records = read_records(collector.file.read_bytes())
    return load, [row[0] for row in rows], [row[0] for row in orders], records


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """Three loads at the same time, so that this takes less than a minute."""
    folder = tmp_path_factory.mktemp("retries")
    with ThreadPoolExecutor(3) as threads:
        waiting = {
            "mixed": threads.submit(customers_at_a_stand_in, folder / "a", 20, mixed),
            "slow": threads.submit(
                customers_at_a_stand_in, folder / "b", 46, always_as_slow_as_possible
            ),
            "late": threads.submit(charges_of_a_late_provider, folder / "c"),
        }
        return {name: run.result() for name, run in waiting.items()}


# --- Who presses again


def test_only_an_error_or_no_answer_makes_a_customer_try_again(runs):
    presses, _, cutoff = runs["mixed"]
    # The longest customer: two pauses. The answers themselves take no time here.
    finished = {n: p for n, p in presses.items() if p[0].began < cutoff - 11}
    assert len(finished) > 5 * len(ANSWERS)

    for number, own in finished.items():
        answers = ANSWERS[number % len(ANSWERS)]
        assert len(own) == min(len(answers), ATTEMPTS), answers


def test_a_customer_sends_exactly_the_same_checkout_again(runs):
    presses, _, _ = runs["mixed"]

    assert all(len({press.body for press in own}) == 1 for own in presses.values())


def test_a_customer_waits_before_pressing_again(runs):
    pauses = [
        later.began - earlier.ended
        for own in runs["mixed"][0].values()
        for earlier, later in pairwise(own)
    ]

    assert min(pauses) >= PAUSE[0]
    assert max(pauses) < PAUSE[1] + 1  # A busy computer may be a little late.
    # Not all at the same moment after an outage, or they would arrive as one wave.
    assert len({round(pause) for pause in pauses}) >= 3


def test_a_customer_gives_up_after_ten_seconds_without_an_answer(runs):
    _, load, _ = runs["slow"]

    assert set(load["statuses"]) == {"0"}


def test_nobody_presses_after_the_cutoff(runs):
    for name in ("mixed", "slow"):
        presses, _, cutoff = runs[name]
        began = [press.began for own in presses.values() for press in own]
        assert max(began) < cutoff + 0.2


# --- What is counted


@pytest.mark.parametrize("name", ["mixed", "slow"])
def test_customers_and_attempts_are_counted_separately(runs, name):
    presses, load, _ = runs[name]

    attempts = sum(len(own) for own in presses.values())
    assert load["customers"] == len(presses)
    assert load["finished"] + load["open_at_cutoff"] == attempts
    assert sum(load["statuses"].values()) == attempts
    assert attempts > load["customers"]


# --- New customers keep coming


def test_new_customers_arrive_at_a_constant_rate_however_many_try_again(runs):
    presses, load, _ = runs["slow"]
    first = sorted(own[0].began for own in presses.values())

    assert load["dropped"] == 0
    each_second = Counter(int(began - first[0]) for began in first)
    # The last second may be cut off by the cutoff.
    counts = [each_second[second] for second in range(max(each_second))]
    assert len(counts) >= 42  # Longer than the longest visit, which is 40 seconds.
    assert all(abs(count - RATE) <= 2 for count in counts), counts


# --- The real shop


def test_with_a_late_provider_each_order_is_charged_at_most_once(runs):
    load, charged, orders, _ = runs["late"]

    assert load["statuses"]["504"] > 20  # Many customers did see an error,
    assert load["finished"] + load["open_at_cutoff"] > load["customers"] + 10
    assert set(Counter(charged).values()) == {1}  # and none of them paid twice.
    assert set(charged) <= set(orders)
    assert len(orders) == load["customers"]


def test_the_telemetry_has_the_same_customers_and_attempts(runs):
    load, _, _, records = runs["late"]
    names = Counter(record.name for record in records if record.service == "orders")
    attempts = load["finished"] + load["open_at_cutoff"]

    assert names["order saved"] == load["customers"]
    assert names["order saved"] + names["order found"] == attempts
