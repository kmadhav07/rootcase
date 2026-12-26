"""M1-08: a sealed case holds what was known at the cutoff, and says what is missing."""

import hashlib
import json
import signal
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from shop_tools import ROOT

from rootcase.replay import load_case
from rootcase.seal import Rejected, seal
from shop.telemetry import attributes

START = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
SECONDS = 45  # One full window of 30 seconds, and a shorter one.


def ns(second):
    return str(round((START + second) * 1000) * 1_000_000)


class Capture:
    """A small capture, written by hand. Every record gets the next number."""

    def __init__(self, folder):
        self.folder = folder / "capture-20260101-000000-abcdef"
        self.numbers = Counter()
        self.lines = []
        self.requests = 0
        self.cutoff_line = None
        self.tables = {"orders": [], "history": [], "payments": []}

    def add(self, service, kind, record, second, fields):
        self.numbers[service] += 1
        revision = {"orders": "ord-r1", "payments": "pay-r1"}[service]
        fields = {"sequence": self.numbers[service], "revision": revision} | fields
        about = {"service.name": service, "service.instance.id": f"{service}-run"}
        scope = {"logs": "logRecords", "spans": "spans"}[kind]
        group = {"logs": "scopeLogs", "spans": "scopeSpans"}[kind]
        top = {"logs": "resourceLogs", "spans": "resourceSpans"}[kind]
        record |= {"attributes": attributes(fields)}
        resource = {"attributes": attributes(about)}
        line = {top: [{"resource": resource, group: [{scope: [record]}]}]}
        self.lines.append(json.dumps(line).encode() + b"\n")

    def log(self, second, message, service="orders", trace=None, level="INFO", **more):
        record = {
            "timeUnixNano": ns(second),
            "severityText": level,
            "body": {"stringValue": message},
        }
        if trace:
            record |= {"traceId": trace, "spanId": "1" * 16}
        self.add(service, "logs", record, second, more)

    def span(self, second, ms, name, service="orders", trace="a", parent=None, **more):
        record = {
            "traceId": trace,
            "spanId": f"{len(self.lines):016}",
            "name": name,
            "startTimeUnixNano": ns(second),
            "endTimeUnixNano": ns(second + ms / 1000),
        }
        if parent:
            record["parentSpanId"] = parent
        self.add(service, "spans", record, second, more)

    def start_checkout(self, second, trace):
        self.requests += 1
        self.log(
            second, "request started", trace=trace, method="POST", path="/checkout"
        )

    def checkout(self, second, trace, ms=100, status=201):
        self.start_checkout(second, trace)
        self.span(
            second + 0.01,
            ms - 20,
            "POST /charges",
            "payments",
            trace,
            parent="2" * 16,
            status=200,
        )
        self.span(second, ms, "POST /checkout", trace=trace, status=status)

    def cut(self):
        self.cutoff_line = len(self.lines)

    def save(self, extra_bytes=0, **changes):
        """Stop both services, then write the folder as shop.capture does."""
        for service in ("orders", "payments"):
            self.log(SECONDS + 1, "service stopped", service)
        self.folder.mkdir(parents=True)
        (self.folder / "telemetry.jsonl").write_bytes(b"".join(self.lines))
        for name, rows in self.tables.items():
            lines = "".join(json.dumps(row) + "\n" for row in rows)
            (self.folder / f"{name}.jsonl").write_text(lines)
        facts = {
            "environment": "shop-test",
            "start": "2026-01-01T00:00:00.000Z",
            "cutoff": f"2026-01-01T00:00:{SECONDS}.000Z",
            "bytes_at_cutoff": len(b"".join(self.lines[: self.cutoff_line]))
            + extra_bytes,
            "runs": [
                {"service": "orders", "run": "orders-run"},
                {"service": "payments", "run": "payments-run"},
            ],
            "deployments": [],
            "load": {
                "finished": self.requests,
                "open_at_cutoff": 0,
                "dropped": 0,
                "not_sent": 0,
            },
        } | changes
        (self.folder / "capture.json").write_text(json.dumps(facts))
        return self.folder


@pytest.fixture
def capture(tmp_path):
    return Capture(tmp_path / "captures")


@pytest.fixture
def cases(tmp_path):
    return tmp_path / "cases"


def read(folder):
    return {path.name: path.read_bytes() for path in folder.iterdir()}


# --- What goes in


def test_only_what_had_arrived_at_the_cutoff_is_sealed(capture, cases):
    capture.checkout(1, "a")
    capture.log(50, "a clock that is ahead")  # Arrived in time, so it was known.
    capture.cut()
    capture.log(2, "arrived too late")  # Its own time says otherwise.
    capture.span(2, 10, "too late as well")

    folder = seal(capture.save(), cases)

    text = (folder / "evidence.jsonl").read_text()
    assert "a clock that is ahead" in text
    assert "too late" not in text
    [gap] = [gap for gap in load_case(folder).manifest.known_gaps if "too late" in gap]
    # Two late records, and the last one of each service.
    assert gap.startswith("4 records arrived too late")
    assert "2 of them are about something that happened before the cutoff" in gap


def test_a_half_written_last_line_is_left_out_and_noted(capture, cases):
    capture.checkout(1, "a")
    capture.cut()
    capture.log(2, "half of this line had arrived")

    folder = seal(capture.save(extra_bytes=40), cases)

    assert "half of this line" not in (folder / "evidence.jsonl").read_text()
    gaps = load_case(folder).manifest.known_gaps
    assert any("last line was only half written" in gap for gap in gaps)


def test_a_whole_last_line_is_not_called_half_written(capture, cases):
    """More came later. A note about it would tell what nobody knew at the cutoff."""
    capture.checkout(1, "a")
    capture.cut()
    capture.log(2, "this line arrived later")

    gaps = load_case(seal(capture.save(), cases)).manifest.known_gaps

    assert not any("half written" in gap for gap in gaps)


def test_requests_without_an_end_are_noted(capture, cases):
    capture.checkout(1, "a")
    capture.start_checkout(44, "b")
    capture.cut()
    capture.span(44, 2000, "POST /checkout", trace="b", status=504)

    gaps = load_case(seal(capture.save(), cases)).manifest.known_gaps

    assert any(gap.startswith("1 checkout request had no end yet") for gap in gaps)


def test_checkouts_that_were_never_sent_are_noted(capture, cases):
    capture.checkout(1, "a")
    load = {"finished": 1, "open_at_cutoff": 0, "dropped": 3, "not_sent": 2}

    gaps = load_case(seal(capture.save(load=load), cases)).manifest.known_gaps

    assert any(gap.startswith("5 planned checkouts were never sent") for gap in gaps)


def test_logs_deployments_and_traces_become_evidence(capture, cases):
    trace = "a" * 32
    capture.checkout(1, trace, ms=100)
    capture.log(3, "something broke", "payments", trace, "ERROR", operation="op-1")
    capture.log(5, "deployment finished", previous="ord-r0", diff=["title: a -> b"])
    capture.cut()

    evidence = load_case(seal(capture.save(), cases)).evidence

    assert len({item.id for item in evidence}) == len(evidence)
    [deployment] = [item for item in evidence if item.source == "deployment"]
    assert (deployment.service, deployment.revision) == ("orders", "ord-r1")
    assert deployment.payload == {
        "previous": "ord-r0",
        "status": "finished",
        "diff": ["title: a -> b"],
    }
    [broken] = [item for item in evidence if "broke" in str(item.payload)]
    assert (broken.source, broken.service) == ("log", "payments")
    assert broken.event_time.timestamp() == START + 3
    assert broken.payload == {
        "level": "ERROR",
        "message": "something broke",
        "operation": "op-1",
        "trace_id": trace,
    }
    [traced] = [item for item in evidence if item.source == "trace"]
    assert (traced.service, traced.event_time.timestamp()) == ("orders", START + 1)
    assert traced.payload == {
        "trace_id": trace,
        "spans": [
            {
                "service": "orders",
                "name": "POST /checkout",
                "revision": "ord-r1",
                "start_ms": 0,
                "duration_ms": 100,
                "status": 201,
            },
            {
                "service": "payments",
                "name": "POST /charges",
                "revision": "pay-r1",
                "start_ms": 10,
                "duration_ms": 80,
                "status": 200,
            },
        ],
    }


def test_metrics_are_worked_out_from_the_spans(capture, cases):
    for number in range(20):
        status = 504 if number >= 18 else 201
        capture.checkout(number, f"{number:032}", ms=100 + number * 10, status=status)
    capture.checkout(29.95, "b" * 32, ms=200)  # Ends in the second window.
    capture.checkout(35, "c" * 32, ms=300)
    capture.cut()
    # This one is late, so it must not change any metric.
    capture.span(3, 9000, "POST /checkout", trace="d" * 32, status=500)

    case = load_case(seal(capture.save(), cases))

    metrics = [item for item in case.evidence if item.source == "metric"]
    orders = [m for m in metrics if m.service == "orders"]
    assert [m.event_time.timestamp() - START for m in orders] == [30, 45]
    assert orders[0].payload == {
        "name": "checkout_requests",
        "window_s": 30,
        "started": 21,
        "per_second": 0.7,
        "finished": 20,
        "errors": 2,
        "status_201": 18,
        "status_504": 2,
        "p50_ms": 190,  # The 10th of 20, from 100 to 290 in steps of 10.
        "p95_ms": 280,  # The 19th.
    }
    assert orders[1].payload["window_s"] == 15
    assert orders[1].payload["finished"] == 2
    # 95% of two requests is 1.9, so it takes both of them.
    assert orders[1].payload["p95_ms"] == 300
    payments = [m for m in metrics if m.service == "payments"]
    assert payments[0].payload["name"] == "charge_requests"
    assert payments[0].payload["finished"] == 20
    assert payments[0].payload["errors"] == 0


def test_a_window_without_requests_has_no_latency(capture, cases):
    capture.checkout(1, "a")

    case = load_case(seal(capture.save(), cases))

    empty = [m for m in case.evidence if m.source == "metric"][-1]
    assert (empty.payload["finished"], empty.payload["p95_ms"]) == (0, None)


# --- What is refused


def assert_rejected(folder, cases, reason):
    with pytest.raises(Rejected, match=reason):
        seal(folder, cases)

    assert not cases.exists() or list(cases.iterdir()) == []
    [line] = (folder.parent / "rejected.jsonl").read_text().splitlines()
    logged = json.loads(line)
    assert logged["capture"] == folder.name
    assert any(reason in item for item in logged["reasons"])


def test_a_record_that_never_arrived_rejects_the_capture(capture, cases):
    capture.checkout(1, "a")
    capture.cut()
    capture.log(2, "lost on the way")
    del capture.lines[-1]

    assert_rejected(capture.save(), cases, "1 missing")


def test_a_missing_record_before_the_cutoff_rejects_it_too(capture, cases):
    capture.log(1, "lost on the way")
    del capture.lines[-1]
    capture.checkout(1, "a")

    assert_rejected(capture.save(), cases, "1 missing")


def test_a_different_count_than_k6_rejects_the_capture(capture, cases):
    capture.checkout(1, "a")
    load = {"finished": 2, "open_at_cutoff": 0, "dropped": 0, "not_sent": 0}

    assert_rejected(capture.save(load=load), cases, "k6 sent 2 checkouts")


def test_a_run_that_left_no_trace_at_all_rejects_the_capture(capture, cases):
    """The other run of the same service is complete, so its numbers cannot show it."""
    capture.checkout(1, "a")
    runs = [
        {"service": "orders", "run": "orders-run"},
        {"service": "orders", "run": "lost-run"},
        {"service": "payments", "run": "payments-run"},
    ]

    reason = "orders, run lost-run: no records at all"
    assert_rejected(capture.save(runs=runs), cases, reason)


def test_a_run_that_the_capture_did_not_start_rejects_it(capture, cases):
    capture.checkout(1, "a")
    runs = [{"service": "orders", "run": "orders-run"}]

    reason = "payments, run payments-run: not started by this capture"
    assert_rejected(capture.save(runs=runs), cases, reason)


def test_a_file_that_is_shorter_than_at_the_cutoff_is_rejected(capture, cases):
    capture.checkout(1, "a")

    assert_rejected(capture.save(extra_bytes=10_000), cases, "shorter")


def test_a_broken_file_is_rejected(capture, cases):
    capture.checkout(1, "a")
    capture.lines.append(b'{"half": \n')

    assert_rejected(capture.save(), cases, "cannot be read")


# --- The finished case


def test_the_harmed_orders_are_sealed_with_the_case(capture, cases):
    capture.checkout(1, "a", status=504)
    capture.log(1, "order saved", trace="a", order="order-1")
    order = {"order_id": "order-1", "amount_minor": 1999, "currency": "USD"}
    history = {"order_id": "order-1", "state": "pending"}
    capture.tables["orders"].append(order)
    capture.tables["history"].append(history | {"since": "2026-01-01T00:00:01Z"})

    case = load_case(seal(capture.save(), cases))

    assert case.manifest.schema_version == 2
    [harmed] = case.impact.harmed
    assert harmed.model_dump() == order | {"state": "stuck"}


def test_a_record_that_arrived_late_still_counts_as_harm(capture, cases):
    """Impact is what was true at the cutoff. Evidence is what was known by then."""
    capture.log(44, "order saved", trace="a", order="order-1")
    capture.cut()
    capture.span(43, 1000, "POST /checkout", trace="a", status=504)
    capture.start_checkout(43, "a")
    order = {"order_id": "order-1", "amount_minor": 1999, "currency": "USD"}
    history = {"order_id": "order-1", "state": "pending"}
    capture.tables["orders"].append(order)
    capture.tables["history"].append(history | {"since": "2026-01-01T00:00:43Z"})

    case = load_case(seal(capture.save(), cases))

    assert [item.state for item in case.impact.harmed] == ["in_progress"]


@pytest.mark.parametrize("name", ["orders", "history", "payments"])
def test_a_capture_without_its_orders_is_rejected(capture, cases, name):
    capture.checkout(1, "a")
    folder = capture.save()
    (folder / f"{name}.jsonl").unlink()

    assert_rejected(folder, cases, "the orders cannot be read")


def test_the_checksums_and_counts_are_right(capture, cases):
    capture.checkout(1, "a")

    folder = seal(capture.save(), cases)

    files = read(folder)
    manifest = json.loads(files.pop("manifest.json"))
    assert folder.name == manifest["case_id"] == "case-20260101-000000-abcdef"
    assert manifest["checksums"] == {
        name: hashlib.sha256(data).hexdigest() for name, data in files.items()
    }
    lines = files["evidence.jsonl"].count(b"\n")
    assert manifest["item_counts"] == {"evidence.jsonl": lines}


def test_sealing_twice_gives_the_same_bytes(capture, tmp_path):
    capture.checkout(1, "a")
    capture.cut()
    folder = capture.save()

    first, second = (seal(folder, tmp_path / name) for name in ("one", "two"))

    assert read(first) == read(second)


def test_a_sealed_case_is_never_replaced(capture, cases):
    capture.checkout(1, "a")
    capture_folder = capture.save()
    before = read(seal(capture_folder, cases))

    with pytest.raises(FileExistsError):
        seal(capture_folder, cases)

    assert read(cases / "case-20260101-000000-abcdef") == before


KILL = """
import os, signal, sys
from pathlib import Path
from rootcase import seal

capture, cases, left = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])

def before_each_step(event, details):
    global left
    if event in ("open", "os.mkdir", "os.rename", "shutil.rmtree"):
        if any(str(item).startswith(cases) for item in details):
            if left == 0:
                os.kill(os.getpid(), signal.SIGKILL)
            left -= 1

sys.addaudithook(before_each_step)
seal.seal(capture, Path(cases))
"""


def test_a_kill_at_any_step_leaves_a_complete_case_or_none(capture, tmp_path):
    capture.checkout(1, "a")
    folder = capture.save()
    whole = read(seal(folder, tmp_path / "whole"))
    kills = 0

    for step in range(100):
        cases = tmp_path / f"cases-{step}"
        command = [sys.executable, "-c", KILL, str(folder), str(cases), str(step)]
        code = subprocess.run(command, check=False).returncode
        found = list(cases.glob("case-*")) if cases.exists() else []
        if code == 0:
            break
        assert code == -signal.SIGKILL
        assert found == []
        kills += 1
        # What the kill left behind does not stop the next try.
        assert read(seal(folder, cases)) == whole
        assert [path.name for path in cases.iterdir()] == [f"case-{folder.name[8:]}"]

    assert kills >= 5  # The folder, three files and the rename.
    assert [read(case) for case in found] == [whole]


SLOW = """
import sys, time
from pathlib import Path
from rootcase import seal

def wait_in_the_middle(event, details):
    if event == "open" and str(details[0]).endswith("impact.json"):
        print("in the middle", flush=True)
        time.sleep(1)

sys.addaudithook(wait_in_the_middle)
seal.seal(Path(sys.argv[1]), Path(sys.argv[2]))
"""


def test_two_sealers_at_the_same_time_cannot_mix_their_files(capture, tmp_path):
    """Found by the M1 review: one published the half-written folder of the other."""
    capture.checkout(1, "a")
    folder = capture.save()
    whole = read(seal(folder, tmp_path / "whole"))
    cases = tmp_path / "cases"

    first = subprocess.Popen(
        [sys.executable, "-c", SLOW, str(folder), str(cases)],
        stdout=subprocess.PIPE,
        text=True,
    )
    with first:
        assert first.stdout.readline() == "in the middle\n"
        with pytest.raises(FileExistsError):
            seal(folder, cases)

    assert first.returncode == 0
    assert [read(case) for case in cases.iterdir()] == [whole]


# --- A real capture


def test_a_real_capture_can_be_sealed(tmp_path):
    options = "--seconds 14 --rate 10 --revision pay-r3 --at 3"
    captures, cases = tmp_path / "captures", tmp_path / "cases"
    subprocess.run(
        [sys.executable, "-m", "shop.capture", *options.split()]
        + ["--folder", str(captures)],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    [folder] = captures.iterdir()
    done = subprocess.run(
        [sys.executable, "-m", "rootcase.seal", str(folder), "--to", str(cases)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr

    [sealed] = cases.iterdir()
    case = load_case(sealed)
    load = json.loads((folder / "capture.json").read_text())["load"]
    sources = Counter(item.source for item in case.evidence)
    assert sources["deployment"] == 3
    [orders] = [
        m for m in case.evidence if m.source == "metric" and m.service == "orders"
    ]
    sent = load["finished"] + load["open_at_cutoff"]
    # The last moments before the cutoff had not all arrived yet.
    assert sent - 10 <= orders.payload["started"] <= sent
    assert 0 < orders.payload["status_504"] <= load["statuses"]["504"]
    assert any("arrived too late" in gap for gap in case.manifest.known_gaps)
    assert Path(sealed).name.startswith("case-")
    for file in sealed.iterdir():
        text = file.read_text()
        for private in ("customer-", "checkout-", "test_ok", "test_declined"):
            assert private not in text, file.name
