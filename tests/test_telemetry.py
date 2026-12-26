"""M1-05: the captured file can prove that nothing is missing from it."""

import json
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress

import pytest
from shop_tools import (
    call,
    free_port,
    running_collector,
    running_shop,
)

from rootcase.telemetry import find_gaps, read_records
from shop import telemetry


def new_checkout():
    return {
        "customer_id": f"customer-{uuid.uuid4().hex}",
        "checkout_key": uuid.uuid4().hex,
        "amount_minor": 49900,
        "currency": "INR",
        "card": "test_ok",
    }


# --- One ordinary run


@pytest.fixture(scope="module")
def body():
    return new_checkout()


@pytest.fixture(scope="module")
def raw(test_database, tmp_path_factory, body):
    """The whole file after one checkout and a clean stop."""
    with running_collector(tmp_path_factory.mktemp("telemetry")) as collector:
        with running_shop(test_database, collector) as (orders, _):
            assert call(f"{orders}/checkout", body)[0] == 201
        collector.stop()
        return collector.file.read_bytes()


@pytest.fixture(scope="module")
def records(raw):
    return read_records(raw)


def test_both_services_send_logs_and_spans_into_one_file(records):
    assert {(record.service, record.kind) for record in records} == {
        ("orders", "log"),
        ("orders", "span"),
        ("payments", "log"),
        ("payments", "span"),
    }


def test_every_record_is_numbered_and_none_is_missing(records):
    for service in ("orders", "payments"):
        own = [record for record in records if record.service == service]
        assert sorted(r.sequence for r in own) == list(range(1, len(own) + 1))
        assert len({record.run for record in own}) == 1
        assert all(record.revision for record in own)
    assert find_gaps(records, {"orders", "payments"}) == []


def test_any_removed_record_is_noticed(records):
    # Also the first and the last one, which leave no hole in the middle.
    for index, removed in enumerate(records):
        rest = records[:index] + records[index + 1 :]
        [gap] = find_gaps(rest, {"orders", "payments"})
        assert removed.service in gap


def test_a_repeated_record_is_noticed(records):
    assert find_gaps([*records, records[0]], {"orders", "payments"})


def test_a_silent_service_is_noticed(records):
    only_orders = [record for record in records if record.service == "orders"]

    [gap] = find_gaps(only_orders, {"orders", "payments"})

    assert "payments" in gap


def test_one_checkout_is_followed_across_both_services(records):
    [root] = [
        record
        for record in records
        if record.kind == "span" and record.name == "POST /checkout"
    ]
    trace = [record for record in records if record.trace_id == root.trace_id]
    spans = {record.name: record for record in trace if record.kind == "span"}

    assert root.parent_id is None
    assert root.fields["status"] == 201
    assert spans["call payments"].parent_id == root.span_id
    assert spans["POST /charges"].parent_id == spans["call payments"].span_id
    assert spans["POST /charges"].service == "payments"
    assert {record.service for record in trace} == {"orders", "payments"}


def test_every_request_is_logged_before_any_work(records):
    requests = {
        (record.trace_id, record.service) for record in records if record.trace_id
    }
    assert requests
    for trace_id, service in requests:
        own = [r for r in records if (r.trace_id, r.service) == (trace_id, service)]
        first = min(own, key=lambda record: record.sequence)
        assert (first.kind, first.name) == ("log", "request started")


# --- What must never be written


def send_anything(url, method="GET", headers=None):
    request = urllib.request.Request(url, method=method, headers=headers or {})
    with suppress(urllib.error.HTTPError), urllib.request.urlopen(request, timeout=5):
        pass


def test_no_private_value_is_written(test_database, tmp_path):
    body, refused = new_checkout(), new_checkout() | {"amount_minor": 0}
    plants = [
        value
        for sent in (body, refused)
        for value in (sent["customer_id"], sent["checkout_key"])
    ]
    trace = uuid.uuid4().hex
    with running_collector(tmp_path) as collector:
        with running_shop(test_database, collector) as (orders, _):
            assert call(f"{orders}/checkout", body)[0] == 201
            assert call(f"{orders}/checkout", body | {"amount_minor": 1})[0] == 409
            assert call(f"{orders}/checkout", refused)[0] == 422
            customer, key = body["customer_id"], body["checkout_key"]
            send_anything(f"{orders}/checkout/{customer}?key={key}")
            send_anything(f"{orders}/health?customer={customer}")
            send_anything(f"{orders}/health", method=f"X{key}")
            # A caller could hide a value in the trace ID, so Orders makes its own.
            send_anything(
                f"{orders}/health",
                headers={"traceparent": f"00-{trace}-{trace[:16]}-01"},
            )
        collector.stop()
        text = collector.file.read_text()

    # All of these requests are really in the file.
    started = [r for r in read_records(text.encode()) if r.name == "request started"]
    assert len([r for r in started if r.service == "orders"]) == 3 + 4 + 1
    for plant in [*plants, trace]:
        assert plant.lower() not in text.lower()


def test_no_database_address_is_written(tmp_path):
    port = free_port()
    nowhere = f"host=127.0.0.1 port={port} dbname=the_secret_database"
    with running_collector(tmp_path) as collector:
        with running_shop(nowhere, collector) as (orders, _):
            assert call(f"{orders}/checkout", new_checkout())[0] == 503
        collector.stop()
        text = collector.file.read_text()

    statuses = [
        record.fields.get("status")
        for record in read_records(text.encode())
        if record.name == "POST /checkout"
    ]
    assert statuses == [503]
    for plant in ("the_secret_database", "127.0.0.1", f"port {port}", f"port={port}"):
        assert plant not in text


# --- The collector is down


def test_checkouts_do_not_need_the_collector(test_database, tmp_path):
    with running_collector(tmp_path) as collector:
        with running_shop(test_database, collector) as (orders, _):
            assert call(f"{orders}/checkout", new_checkout())[0] == 201
            collector.stop()
            with ThreadPoolExecutor(10) as threads:
                bodies = [new_checkout() for _ in range(100)]
                answers = list(
                    threads.map(lambda body: call(f"{orders}/checkout", body), bodies)
                )
            collector.start()
            assert call(f"{orders}/checkout", new_checkout())[0] == 201
        collector.stop()
        records = read_records(collector.file.read_bytes())

    assert [status for status, _ in answers] == [201] * 100
    gaps = find_gaps(records, {"orders", "payments"})
    assert len(gaps) == 2
    assert all("missing" in gap for gap in gaps)


def test_a_full_queue_loses_records_but_not_their_numbers(monkeypatch):
    monkeypatch.setattr(telemetry, "WAITING", 2)
    service = telemetry.Telemetry("orders", "ord-r1")
    for _ in range(4):
        service.log("something happened")

    kept = [service.waiting.get() for _ in range(2)]
    service.log("something happened")
    kept.append(service.waiting.get())

    # Numbers 3 and 4 are lost, and the hole shows it.
    numbers = [telemetry.attributes({"sequence": number})[0] for number in (1, 2, 5)]
    assert [record["attributes"][0] for _, record in kept] == numbers


# --- Reading the file


def test_a_broken_line_is_an_error_that_names_the_line(raw):
    lines = raw.splitlines(keepends=True)

    with pytest.raises(ValueError, match="line 2"):
        read_records(lines[0] + b'{"half": \n')


def test_a_record_without_a_number_is_an_error(raw):
    line = json.loads(raw.splitlines()[0])
    [group] = line.get("resourceLogs") or line["resourceSpans"]
    [scope] = group.get("scopeLogs") or group["scopeSpans"]
    record = (scope.get("logRecords") or scope["spans"])[0]
    record["attributes"] = [
        item for item in record["attributes"] if item["key"] != "sequence"
    ]

    with pytest.raises(ValueError, match="sequence"):
        read_records(json.dumps(line).encode() + b"\n")
