"""M1-07: one command captures a shop under load, and leaves nothing behind."""

import json
import signal
import subprocess
import sys
from collections import Counter
from datetime import datetime

import pytest
from shop_tools import ROOT

from rootcase.telemetry import find_gaps, read_records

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
    assert facts["services"] == ["orders", "payments"]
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
    # k6 may start late on a busy computer. What it did not send must be recorded.
    planned = len(started) + load["not_sent"]
    assert planned == pytest.approx(SECONDS * RATE, abs=1)


def test_the_statuses_agree_too(facts, records):
    spans = Counter(
        str(record.fields["status"])
        for record in records
        if record.name == "POST /checkout"
    )

    assert spans == Counter(facts["load"]["statuses"])


def test_the_cutoff_falls_inside_the_file(folder, facts, records):
    size = (folder / "telemetry.jsonl").stat().st_size

    assert 0 < facts["bytes_at_cutoff"] < size
    assert find_gaps(records, {"orders", "payments"}) == []


def test_the_ledger_is_kept_for_an_independent_check(folder, facts):
    lines = (folder / "ledger.jsonl").read_text().splitlines()
    amounts = [json.loads(line)["amount_minor"] for line in lines]

    sent = facts["load"]["finished"] + facts["load"]["open_at_cutoff"]
    # Each checkout has its own amount, and load.js gives every 25th a card that is
    # declined. So the ledger must hold exactly these amounts, each of them once.
    assert sorted(amounts) == [1000 + n for n in range(sent) if n % 25 != 12]


def test_nothing_is_left_behind(folder, facts):
    assert left_behind(facts["environment"]) == []
    assert running(facts["environment"]) == []
    assert sorted(path.name for path in folder.iterdir()) == [
        "capture.json",
        "k6.log",
        "ledger.jsonl",
        "orders.log",
        "payments.log",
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
