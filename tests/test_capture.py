"""M1-07: one command captures a shop under load, and leaves nothing behind."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from shop_tools import ROOT

from rootcase.snapshot import orders_at
from rootcase.telemetry import find_gaps, read_records
from shop import capture
from shop.capture import Step

SECONDS, RATE = 12, 10
COMMAND = [sys.executable, "-m", "shop.capture"]


def docker(*command):
    done = subprocess.run(
        ["docker", *command], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def left_behind(environment):
    """Every container, volume and network that belongs to one capture."""
    label = f"label=com.docker.compose.project={environment}"
    return (
        docker("ps", "-aq", "--filter", label)
        + docker("volume", "ls", "-q", "--filter", label)
        + docker("network", "ls", "-q", "--filter", label)
    )


def running(environment):
    """Processes that belong to one capture. Its name is in their commands."""
    name = environment.removeprefix("shop-")
    done = subprocess.run(
        ["pgrep", "-f", name], capture_output=True, text=True, check=False
    )
    return done.stdout.split()


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """A real capture that switches Payments after three seconds."""
    parent = tmp_path_factory.mktemp("captures")
    options = f"--seconds {SECONDS} --rate {RATE} --revision pay-r3 --at 3"
    done = subprocess.run(
        [*COMMAND, *options.split(), "--folder", str(parent)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    [folder] = parent.iterdir()
    assert str(folder) in done.stdout
    return folder


@pytest.fixture(scope="module")
def facts(folder):
    return json.loads((folder / "capture.json").read_text())


@pytest.fixture(scope="module")
def records(folder):
    return read_records((folder / "telemetry.jsonl").read_bytes())


def test_everything_about_the_capture_is_recorded(facts):
    start, cutoff = (datetime.fromisoformat(facts[key]) for key in ("start", "cutoff"))
    assert (cutoff - start).total_seconds() == SECONDS
    assert facts["environment"].startswith("shop-")
    # Docker's clock sets the times of the orders, and the Mac's clock sets the cutoff.
    assert abs(facts["database_clock_ahead_s"]) <= 0.5
    assert [
        (item["service"], item["previous"], item["revision"])
        for item in facts["deployments"]
    ] == [
        ("orders", "ord-r1", "ord-r2"),
        ("payments", "pay-r1", "pay-r2"),
        ("payments", "pay-r2", "pay-r3"),
    ]
    assert facts["load"]["rate"] == RATE
    assert set(facts["highest_memory_mb"]) == {
        "orders",
        "payments",
        "k6",
        "postgres",
        "collector",
    }
    assert all(value > 0 for value in facts["highest_memory_mb"].values())


def test_the_name_does_not_tell_what_happened(folder):
    assert folder.name.startswith("capture-")
    for hint in ("pay-r3", "late", "timeout", "healthy", "fault"):
        assert hint not in folder.name


def test_telemetry_and_k6_count_the_same_requests(facts, records):
    load = facts["load"]
    started = [
        record
        for record in records
        if record.name == "request started" and record.fields["path"] == "/checkout"
    ]

    assert len(started) == load["finished"] + load["open_at_cutoff"]
    assert load["open_at_cutoff"] > 0  # Some were waiting for the late revision.
    assert load["dropped"] == 0
    # Each customer has one order, however often they press "Pay".
    names = Counter(record.name for record in records)
    assert names["order saved"] == load["customers"]
    assert names["order found"] == len(started) - load["customers"] > 0
    # k6 may start late on a busy computer. What it did not send must be recorded.
    planned = load["customers"] + load["not_sent"]
    assert planned == pytest.approx(SECONDS * RATE, abs=1)


def test_the_statuses_agree_too(facts, records):
    spans = Counter(
        str(record.fields["status"])
        for record in records
        if record.name == "POST /checkout"
    )

    # Status 0 would be a request that k6 counted but Orders never saw.
    assert spans == Counter(facts["load"]["statuses"])


def test_the_cutoff_falls_inside_the_file(folder, facts, records):
    size = (folder / "telemetry.jsonl").stat().st_size

    assert 0 < facts["bytes_at_cutoff"] < size
    assert find_gaps(records, {"orders", "payments"}) == []


def test_every_run_of_every_service_is_listed(facts, records):
    listed = [(item["service"], item["run"]) for item in facts["runs"]]

    assert sorted(service for service, _ in listed) == ["orders", "payments"]
    assert set(listed) == {(record.service, record.run) for record in records}


def rows_of(folder, name):
    return [json.loads(line) for line in (folder / name).read_text().splitlines()]


def test_the_orders_are_saved_with_the_times_of_the_database(folder, facts):
    orders, history, payments, ledger = (
        rows_of(folder, f"{name}.jsonl")
        for name in ("orders", "history", "payments", "ledger")
    )

    ids = {order["order_id"] for order in orders}
    assert len(ids) == len(orders) == facts["load"]["customers"]
    assert {row["order_id"] for row in history} == ids
    assert {row["order_id"] for row in payments + ledger} <= ids
    charged = [row["operation_id"] for row in payments if row["kind"] == "charged"]
    assert sorted(charged) == sorted(row["operation_id"] for row in ledger)
    start, saved = datetime.fromisoformat(facts["start"]), datetime.now().astimezone()
    times = [row["since"] for row in history]
    times += [row["at"] for row in payments + ledger]
    assert all(start < datetime.fromisoformat(time) < saved for time in times)
    # The final state would tempt somebody to use it instead of the one at the cutoff.
    assert all("state" not in order for order in orders)


def test_some_orders_changed_after_the_cutoff_and_are_seen_as_before(folder, facts):
    cutoff = datetime.fromisoformat(facts["cutoff"])
    late = {
        row["order_id"]
        for row in rows_of(folder, "history.jsonl")
        if row["state"] != "pending" and datetime.fromisoformat(row["since"]) > cutoff
    }
    states = {order.order_id: order.state for order in orders_at(folder, cutoff)}

    assert late  # The late revision made some customers wait across the cutoff.
    assert {states[order] for order in late if order in states} == {"pending"}


def test_what_each_customer_saw_is_written_down(folder, facts):
    presses = rows_of(folder, "presses.jsonl")

    load = facts["load"]
    assert len(presses) == load["finished"] + load["open_at_cutoff"]
    assert Counter(str(press["status"]) for press in presses) == load["statuses"]
    assert len({press["amount_minor"] for press in presses}) == load["customers"]
    assert all(press["began"] < press["ended"] for press in presses)


def test_card_data_and_customers_are_not_saved_with_the_orders(folder):
    for name in ("orders", "history", "payments", "ledger"):
        text = (folder / f"{name}.jsonl").read_text()
        for private in ("customer", "checkout-", "test_ok", "test_declined", "card"):
            assert private not in text, name


def test_the_ledger_is_kept_for_an_independent_check(folder, facts):
    lines = (folder / "ledger.jsonl").read_text().splitlines()
    amounts = [json.loads(line)["amount_minor"] for line in lines]

    customers = facts["load"]["customers"]
    # Each customer has their own amount, and load.js gives every 25th a card that is
    # declined. So the ledger must hold exactly these amounts, each of them once.
    assert sorted(amounts) == [1000 + n for n in range(customers) if n % 25 != 12]


def test_nothing_is_left_behind(folder, facts):
    assert left_behind(facts["environment"]) == []
    assert running(facts["environment"]) == []
    assert sorted(path.name for path in folder.iterdir()) == [
        "capture.json",
        "history.jsonl",
        "k6.log",
        "ledger.jsonl",
        "orders.jsonl",
        "orders.log",
        "payments.jsonl",
        "payments.log",
        "presses.jsonl",
        "telemetry.jsonl",
    ]


@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM])
@pytest.mark.parametrize("moment", ["starting", "sending"])
def test_an_interrupted_capture_cleans_up(tmp_path, moment, sent):
    # A shell starts background programs like this: they ignore Ctrl-C at first.
    ignoring = ["sh", "-c", "trap '' INT; exec \"$@\"", "sh"]
    process = subprocess.Popen(
        [*ignoring, *COMMAND, "--seconds", "90", "--folder", str(tmp_path)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    with process:
        environment = None
        for line in process.stdout:
            word, _, rest = line.partition(" ")
            if word == "starting":
                environment = rest.strip()
            if word == moment:
                break
        if moment == "sending":
            assert left_behind(environment)  # It really was running.
            assert len(running(environment)) == 3  # Orders, Payments and k6.
        process.send_signal(sent)
        _, errors = process.communicate(timeout=60)

    assert process.returncode == 130, errors
    assert "interrupted" in errors
    assert left_behind(environment) == []
    assert running(environment) == []
    assert list(tmp_path.iterdir()) == []


def capture_with(folder, **programs):
    """Run a capture for which some programs are replaced by a shell script."""
    tools = folder / "tools"
    tools.mkdir()
    for name, script in programs.items():
        (tools / name).write_text(f"#!/bin/sh\n{script}\n")
        (tools / name).chmod(0o755)
    captures = folder / "captures"
    done = subprocess.run(
        [*COMMAND, "--seconds", "8", "--at", "3", "--folder", str(captures)],
        cwd=ROOT,
        env=os.environ | {"PATH": f"{tools}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=100,
        check=False,
    )
    return done, list(captures.iterdir())


def test_without_docker_the_first_error_is_shown_and_nothing_is_left(tmp_path):
    done, left = capture_with(tmp_path, docker='echo "docker is off" >&2; exit 1')

    assert done.returncode == 1
    assert "error: docker compose up: docker is off" in done.stderr
    assert left == []


def test_a_capture_without_memory_figures_is_refused(tmp_path):
    real = shutil.which("docker")
    script = f'[ "$1" = stats ] && exit 1; exec {real} "$@"'

    done, left = capture_with(tmp_path, docker=script)

    assert done.returncode == 1
    assert "memory was not measured: collector, postgres" in done.stderr
    assert left == []


def test_a_length_that_was_read_too_late_is_refused(tmp_path):
    # Otherwise evidence that arrived after the cutoff would count as known.
    file = tmp_path / "telemetry.jsonl"
    file.write_bytes(b"12345")

    assert capture.length_at(time.time() + 0.1, file) == 5
    with pytest.raises(RuntimeError, match="after the cutoff"):
        capture.length_at(time.time() - 2, file)


def test_a_database_with_another_time_is_refused():
    # Its times would put a change on the wrong side of the cutoff.
    assert capture.same_clock(100.4, 100.0) == pytest.approx(0.4)
    for database_time in (100.6, 99.4):
        with pytest.raises(RuntimeError, match="clock"):
            capture.same_clock(database_time, 100.0)


def test_a_service_that_crashes_says_why(tmp_path):
    shop = capture.Shop("shop-test", tmp_path)
    shop.run("orders", [sys.executable, "-c", "raise SystemExit('the real reason')"])

    with pytest.raises(RuntimeError, match="the real reason"):
        shop.wait_until_healthy("orders")


def test_a_program_that_hangs_is_an_error_and_not_a_traceback(monkeypatch, capsys):
    def hang(*_):
        raise subprocess.TimeoutExpired("k6", 60)

    monkeypatch.setattr(capture, "capture", hang)
    monkeypatch.setattr(sys, "argv", ["shop.capture"])

    assert capture.main() == 1
    assert capsys.readouterr().err.startswith("error: ")


def test_checkouts_that_k6_cannot_send_are_counted(tmp_path):
    """Nobody answers, so k6 soon has no free user left."""

    class Silent(BaseHTTPRequestHandler):
        def do_POST(self):
            time.sleep(13)

        def log_message(self, *_):
            pass

    rate, seconds = 5, 13
    with ThreadingHTTPServer(("127.0.0.1", 0), Silent) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        summary = tmp_path / "k6.json"
        address = f"http://127.0.0.1:{server.server_port}"
        cutoff = time.time() + seconds
        command = capture.load_command(address, rate, seconds, cutoff, summary)
        # Fewer users than normal, or this test would need 35 seconds.
        command[-1:-1] = ["-e", "USERS=50"]
        subprocess.run(command, check=True, capture_output=True)
        server.shutdown()

    load = json.loads(summary.read_text())
    assert load["dropped"] > 5
    planned = load["customers"] + load["dropped"] + load["not_sent"]
    assert planned == pytest.approx(rate * seconds, abs=1)


def test_a_revision_of_either_service_can_be_captured():
    harmless = [Step(20, "orders", "ord-r2"), Step(40, "payments", "pay-r2")]

    assert capture.plan(None, 60) == harmless
    assert capture.plan("pay-r3", 60) == [*harmless, Step(60, "payments", "pay-r3")]
    assert capture.plan("ord-r4", 60) == [*harmless, Step(60, "orders", "ord-r4")]


def test_an_unknown_revision_is_refused_before_anything_starts(tmp_path):
    done = subprocess.run(
        [*COMMAND, "--revision", "pay-r99", "--folder", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 2
    assert "pay-r99" in done.stderr
    assert "starting" not in done.stdout


def test_a_capture_in_a_thread_fails_before_anything_starts(tmp_path):
    """Its cleaning needs signals, which only the main thread may change."""
    with ThreadPoolExecutor(1) as threads:
        failed = threads.submit(capture.capture, tmp_path, 1, 1, [])
        with pytest.raises(RuntimeError, match="a program of its own"):
            failed.result()

    assert list(tmp_path.iterdir()) == []


def test_an_interruption_also_stops_the_helper_of_docker(tmp_path, monkeypatch):
    """`docker compose` works in a child process, which once went on after Ctrl-C."""
    docker = tmp_path / "docker"
    docker.write_text(f"#!/bin/sh\nsleep 5 &\necho $! > {tmp_path}/helper\nwait\n")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    shop = capture.Shop("shop-test", tmp_path)
    before = signal.signal(signal.SIGALRM, capture.interrupt)
    signal.setitimer(signal.ITIMER_REAL, 1)
    try:
        with pytest.raises(KeyboardInterrupt):
            shop.compose("up")
    finally:
        signal.signal(signal.SIGALRM, before)

    helper = int((tmp_path / "helper").read_text())
    time.sleep(0.5)  # The system needs a moment to forget a process.
    with pytest.raises(ProcessLookupError):
        os.kill(helper, 0)
