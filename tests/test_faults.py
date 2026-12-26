"""M2-06: three more ways to break, each switched like any other deployment."""

import json
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import pytest
from shop_tools import call, new_database, run_as, running_collector, running_shop

from rootcase.seal import to_evidence
from rootcase.telemetry import find_gaps, read_records
from shop import capture, database
from shop.revisions import REVISIONS, diff

RATE = 10
NORMAL = "ord-r2"
HOLDS_CONNECTIONS, SLOW_STATEMENT, NEW_RULES = "ord-r3", "ord-r4", "ord-r5"


class Run:
    """What one shop left behind, after it had several revisions of Orders."""

    def __init__(self, raw, charged, cutoff, load):
        self.load = load
        self.records = read_records(raw)
        self.charged = charged
        begin = min(record.time_ns for record in self.records)
        self.evidence = to_evidence(self.records, begin, round(cutoff * 1e9))

    def named(self, name, revision):
        return [r for r in self.records if (r.name, r.revision) == (name, revision)]

    def statuses(self, revision):
        requests = self.named("POST /checkout", revision)
        return Counter(record.fields["status"] for record in requests)


def run_shop(folder, *phases):
    """Real customers who try again. Each phase is a revision and its seconds."""
    folder.mkdir()
    with new_database() as address, running_collector(folder) as collector:
        database.apply_schema(address)
        with running_shop(address, collector) as (orders, _):
            assert deploy(orders, NORMAL) == 200
            seconds = sum(length for _, length in phases)
            cutoff = time.time() + 1 + seconds
            summary = folder / "k6.json"
            command = capture.load_command(orders, RATE, seconds, cutoff, summary)
            k6 = subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            for revision, length in phases:
                if revision != NORMAL:
                    assert deploy(orders, revision) == 200
                time.sleep(length)
            assert k6.wait(timeout=60) == 0
        collector.stop()
        rows = run_as(
            address, database.ADMIN, "SELECT order_id::text FROM payments.ledger"
        )
    raw, load = collector.file.read_bytes(), json.loads(summary.read_text())
    return Run(raw, [row[0] for row in rows], cutoff, load)


def deploy(orders, revision):
    return call(f"{orders}/revision", {"revision": revision})[0]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    folder = tmp_path_factory.mktemp("faults")
    with ThreadPoolExecutor(2) as threads:
        first = threads.submit(
            run_shop,
            folder / "a",
            (NORMAL, 10),
            (NEW_RULES, 14),
            (HOLDS_CONNECTIONS, 18),
        )
        second = threads.submit(
            run_shop, folder / "b", (NORMAL, 10), (SLOW_STATEMENT, 22)
        )
        return {
            NEW_RULES: first.result(),
            HOLDS_CONNECTIONS: first.result(),
            SLOW_STATEMENT: second.result(),
        }


FAULTS = [HOLDS_CONNECTIONS, SLOW_STATEMENT, NEW_RULES]


def length_ms(span):
    return (span.end_ns - span.time_ns) / 1e6


def statement_ms(span):
    """Time with the connection, so without the wait for one."""
    return length_ms(span) - span.fields["waited_ms"]


# --- The revisions


@pytest.mark.parametrize("revision", FAULTS)
def test_harmless_changes_come_with_it(revision):
    revisions = REVISIONS["orders"]

    assert len(diff(revisions[NORMAL], revisions[revision])) >= 3


def test_every_revision_has_the_same_settings():
    for revisions in REVISIONS.values():
        assert len({frozenset(settings) for settings in revisions.values()}) == 1


@pytest.mark.parametrize("revision", FAULTS)
def test_the_revision_before_it_was_fine(runs, revision):
    run = runs[revision]

    assert set(run.statuses(NORMAL)) <= {201, 402}
    assert run.statuses(NORMAL).total() > 50
    for name in ("database unavailable", "checkout refused", "send receipt"):
        assert run.named(name, NORMAL) == []
    assert run.named("db: count earlier orders", NORMAL) == []


# --- Each fault works in the way it is meant to


def test_receipts_hold_all_connections_while_the_database_is_fast(runs):
    run = runs[HOLDS_CONNECTIONS]
    unavailable = run.named("database unavailable", HOLDS_CONNECTIONS)
    receipts = run.named("send receipt", HOLDS_CONNECTIONS)
    holding = {span.span_id: span for span in run.records if span.kind == "span"}

    assert len(unavailable) > 10
    assert {log.fields["error"] for log in unavailable} == {"PoolTimeout"}
    assert {log.fields["pool_size"] for log in unavailable} == {10}
    free = Counter(log.fields["pool_available"] for log in unavailable)
    assert free[0] > 0.8 * len(unavailable)
    # The receipt is sent inside the span that has the connection, and fills it.
    assert len(receipts) > 10
    for receipt in receipts:
        parent = holding[receipt.parent_id]
        assert parent.name == "db: save outcome"
        assert length_ms(receipt) >= 1000
        assert statement_ms(parent) - length_ms(receipt) < 500
    saving = run.named("db: save order and operation", HOLDS_CONNECTIONS)
    assert all(statement_ms(s) < 500 for s in saving if "error" not in s.fields)


def test_one_statement_is_slow_itself(runs):
    run = runs[SLOW_STATEMENT]
    counting = [
        span
        for span in run.named("db: count earlier orders", SLOW_STATEMENT)
        if "error" not in span.fields
    ]
    others = [
        span
        for name in ("db: save order and operation", "db: save outcome")
        for span in run.named(name, SLOW_STATEMENT)
        if "error" not in span.fields
    ]

    assert len(counting) > 50
    assert all(statement_ms(span) >= 1000 for span in counting)
    assert others
    assert all(statement_ms(span) < 500 for span in others)
    assert run.named("send receipt", SLOW_STATEMENT) == []
    assert run.statuses(SLOW_STATEMENT)[503] > 10


def test_the_new_rules_refuse_what_was_accepted_before(runs):
    run = runs[NEW_RULES]
    refused = run.named("checkout refused", NEW_RULES)
    statuses = run.statuses(NEW_RULES)

    assert {(r.fields["rule"], r.fields["currency"]) for r in refused} == {
        ("currency", "USD")
    }
    # load.js pays every seventh checkout in dollars.
    assert len(refused) == pytest.approx(statuses.total() / 7, abs=2)
    assert statuses[422] == len(refused)
    assert set(statuses) <= {201, 402, 422}


def test_nobody_is_charged_twice(runs):
    for run in runs.values():
        assert len(run.charged) > 50
        assert set(Counter(run.charged).values()) == {1}


# --- What the investigator gets


def payloads(run, source, revision):
    return [
        item["payload"]
        for item in run.evidence
        if item["source"] == source and item["revision"] == revision
    ]


def spans_of(run, revision):
    spans = defaultdict(list)
    for trace in payloads(run, "trace", revision):
        for span in trace["spans"]:
            spans[span["name"]].append(span)
    return spans


def test_the_evidence_shows_each_mechanism_itself(runs):
    logs = payloads(runs[HOLDS_CONNECTIONS], "log", HOLDS_CONNECTIONS)
    empty = [log for log in logs if log.get("pool_available") == 0]
    assert empty
    assert all(log["pool_size"] == 10 for log in empty)
    receipts = spans_of(runs[HOLDS_CONNECTIONS], HOLDS_CONNECTIONS)["send receipt"]
    assert max(span["duration_ms"] for span in receipts) >= 1000

    counting = spans_of(runs[SLOW_STATEMENT], SLOW_STATEMENT)[
        "db: count earlier orders"
    ]
    assert any(
        span["duration_ms"] - span["waited_ms"] >= 1000
        for span in counting
        if "error" not in span
    )

    logs = payloads(runs[NEW_RULES], "log", NEW_RULES)
    assert any(log["message"] == "checkout refused" for log in logs)


def test_nothing_names_a_fault(runs):
    hints = ("starv", "slow", "regression", "fault", "bug", "leak", "exhaust", "broken")
    for run in runs.values():
        text = json.dumps(run.evidence).lower()
        assert [hint for hint in hints if hint in text] == []


def test_the_telemetry_is_complete_and_has_every_press(runs):
    for run in runs.values():
        assert find_gaps(run.records, {"orders", "payments"}) == []
        received = [r for r in run.records if r.name == "checkout received"]
        assert len(received) == run.load["finished"] + run.load["open_at_cutoff"]


def test_no_request_waits_where_nobody_can_see_it(runs):
    """Orders once had too few threads: requests queued for seconds before any record."""
    for run in runs.values():
        began = {
            r.trace_id: r.time_ns for r in run.records if r.name == "request started"
        }
        hidden = [
            (r.time_ns - began[r.trace_id]) / 1e6
            for r in run.records
            if r.name == "checkout received"
        ]
        assert max(hidden) < 1000
