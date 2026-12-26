"""M2-08: a case is small enough to read, and what is left out does not depend on the fault."""

import json
from collections import Counter
from pathlib import Path

import pytest
from shop_tools import ROOT
from test_sealing import Capture

from rootcase.replay import load_case
from rootcase.rules import investigate
from rootcase.sample import LIMIT, sample, size
from rootcase.seal import Rejected, seal


class Shop:
    """Evidence as the sealer makes it, before anything is left out."""

    def __init__(self):
        self.items = []

    def add(self, source, second, **payload):
        self.items.append(
            {
                "id": f"ev-{len(self.items) + 1:05}",
                "source": source,
                "event_time": f"2026-01-01T00:{second // 60:02}:{second % 60:02}.000Z",
                "service": "orders",
                "revision": "ord-r1",
                "payload": payload,
            }
        )

    def request(self, second, status, ms=50, customer=None, filler=300):
        """One attempt: two logs, and a trace if it has ended."""
        trace = f"trace-{len(self.items)}"
        self.add("log", second, message="request started", trace_id=trace)
        self.add(
            "log",
            second,
            message="checkout received",
            checkout=customer or trace,
            trace_id=trace,
            filler="x" * filler,
        )
        if status:
            span = {"service": "orders", "name": "POST /checkout", "status": status}
            spans = [span | {"start_ms": 0, "duration_ms": ms}]
            self.add("trace", second, trace_id=trace, spans=spans)
        return trace


def traces(items):
    return {item["payload"]["trace_id"] for item in items if item["source"] != "metric"}


def answers(items):
    return Counter(
        (span["status"], span["duration_ms"] >= 1000)
        for item in items
        if item["source"] == "trace"
        for span in item["payload"]["spans"]
    )


@pytest.fixture
def busy():
    """600 requests: mostly normal, some slow, some failed, a few of everything else."""
    shop = Shop()
    for second in range(600):
        if second % 100 == 7:
            shop.request(second, 422)
        elif second % 100 == 9:
            shop.request(second, None)
        elif second % 10 == 3:
            shop.request(second, 504, ms=2100)
        elif second % 10 == 5:
            shop.request(second, 201, ms=1500)
        else:
            shop.request(second, 201)
    return shop


def test_a_small_case_is_kept_whole():
    shop = Shop()
    for second in range(10):
        shop.request(second, 201)

    assert sample(shop.items) == shop.items


def test_a_large_case_is_cut_to_the_limit_and_uses_it(busy):
    kept = sample(busy.items)

    assert size(busy.items) > 3 * LIMIT
    assert 0.9 * LIMIT < size(kept) <= LIMIT


def test_every_metric_and_deployment_is_kept(busy):
    for minute in range(10):
        busy.add("metric", minute * 60, name="checkout_requests", started=60)
    busy.add("deployment", 30, previous="ord-r1", diff=[])

    kept = sample(busy.items)

    assert sum(item["source"] == "metric" for item in kept) == 10
    assert sum(item["source"] == "deployment" for item in kept) == 1
    assert size(kept) <= LIMIT


def test_failed_slow_and_normal_requests_are_all_in_it(busy):
    found = answers(sample(busy.items))

    assert set(found) == {(201, False), (201, True), (422, False), (504, True)}
    assert min(found[key] for key in [(201, False), (201, True), (504, True)]) >= 5


def test_a_request_without_an_answer_is_in_it_too(busy):
    kept = sample(busy.items)

    ended = traces([item for item in kept if item["source"] == "trace"])
    assert traces(kept) - ended


def test_one_rare_failure_among_many_is_not_lost():
    shop = Shop()
    for second in range(500):
        shop.request(second, 500 if second == 317 else 201)

    assert answers(sample(shop.items))[500, False] == 1


def test_the_sample_covers_the_whole_time(busy):
    normal = [
        item["event_time"]
        for item in sample(busy.items)
        if item["source"] == "trace" and answers([item])[201, False]
    ]

    assert normal[0] < "2026-01-01T00:01"
    assert normal[-1] > "2026-01-01T00:09"
    assert any("2026-01-01T00:04" < time < "2026-01-01T00:06" for time in normal)


def test_a_request_is_kept_with_all_its_records_or_not_at_all(busy):
    kept = {item["id"] for item in sample(busy.items)}

    whole = {}
    for item in busy.items:
        trace = item["payload"]["trace_id"]
        whole.setdefault(trace, set()).add(item["id"] in kept)
    assert all(len(answer) == 1 for answer in whole.values())


def test_all_attempts_of_a_customer_stay_together(busy):
    """Two charges for one order are only visible with both attempts."""
    pairs = []
    for second in range(300, 340):
        first = busy.request(second, 504, ms=2100, customer=f"customer-{second}")
        again = busy.request(second + 9, 201, customer=f"customer-{second}")
        pairs.append({first, again})

    kept = traces(sample(busy.items))

    assert any(pair <= kept for pair in pairs)
    assert all(pair <= kept or not pair & kept for pair in pairs)


def test_a_log_outside_any_request_can_be_kept(busy):
    busy.add("log", 599, message="a note", level="WARN")

    assert busy.items[-1] in sample(busy.items)


def test_the_order_and_the_numbers_stay(busy):
    ids = [item["id"] for item in sample(busy.items)]

    assert ids == sorted(ids)
    assert ids[-1] > f"ev-{len(ids):05}"


def test_the_same_items_give_the_same_sample(busy):
    copy = json.loads(json.dumps(busy.items))

    assert sample(busy.items) == sample(copy)


def test_the_choice_does_not_know_the_fault(busy):
    """Another revision or message on some requests, of the same length, changes nothing."""
    before = [item["id"] for item in sample(busy.items)]
    changed = json.loads(json.dumps(busy.items))
    for number, item in enumerate(changed):
        if number > len(changed) / 2:
            item["revision"] = "ord-r9"
        if "message" in item["payload"] and number % 7 < 3:
            item["payload"]["message"] = "!" * len(item["payload"]["message"])

    assert [item["id"] for item in sample(changed)] == before


# --- In a sealed case


def many_checkouts(folder, count):
    capture = Capture(folder / "captures")
    for number in range(count):
        capture.checkout(1 + number * 0.05, f"{number:032x}")
    capture.cut()
    return capture.save()


def test_a_sealed_case_says_what_was_left_out(tmp_path):
    folder = many_checkouts(tmp_path, 400)

    case = load_case(seal(folder, tmp_path / "cases"))

    file = tmp_path / "cases" / case.manifest.case_id / "evidence.jsonl"
    assert file.stat().st_size <= LIMIT
    kept = Counter(item.source for item in case.evidence)
    [gap] = [gap for gap in case.manifest.known_gaps if "keep the case small" in gap]
    assert gap == (
        f"{400 - kept['log']} of 400 logs and {400 - kept['trace']} of 400 traces were "
        "left out to keep the case small. The metrics and the impact cover all of them. "
        "What is left is a mix of every kind of answer, so rare ones look common: read "
        "shares from the metrics only."
    )
    requests = [
        i for i in case.evidence if i.payload.get("name") == "checkout_requests"
    ]
    assert sum(item.payload["started"] for item in requests) == 400


def test_a_small_case_has_no_such_gap(tmp_path):
    case = load_case(seal(many_checkouts(tmp_path, 3), tmp_path / "cases"))

    assert not any("keep the case small" in gap for gap in case.manifest.known_gaps)


def test_a_capture_too_long_for_its_own_metrics_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr("rootcase.sample.LIMIT", 500)

    with pytest.raises(Rejected, match="too long"):
        seal(many_checkouts(tmp_path, 3), tmp_path / "cases")


# --- The two captures of M1, which are only on the user's Mac

M1 = ROOT / "captures" / "sealed"


@pytest.mark.parametrize(
    ("name", "report"),
    [
        ("case-20261226-101642-b5e27d", "healthy.txt"),
        ("case-20261226-101919-19bdd9", "slow-revision.txt"),
    ],
)
def test_the_reports_of_m1_keep_their_verdict_and_cause(name, report):
    if not (M1 / name).exists():
        pytest.skip("the captures of M1 are not in the repository")
    case = load_case(M1 / name)
    items = [item.model_dump(mode="json") for item in case.evidence]
    ids = {item["id"] for item in sample(items)}
    small = case.model_copy(
        update={"evidence": [item for item in case.evidence if item.id in ids]}
    )
    assert len(small.evidence) < 0.05 * len(case.evidence)

    before, after = investigate(case), investigate(small)

    text = (Path(ROOT) / "docs/m1/reports" / report).read_text()
    assert f"Verdict: {after.verdict}\n" in text
    assert after.verdict == before.verdict
    assert after.evidence == before.evidence  # The numbers of all requests.
    assert [(c.name, c.trigger) for c in after.causes] == [
        (c.name, c.trigger) for c in before.causes
    ]
    for cause in after.causes:
        assert f"Cause: {cause.name}." in text
        assert f"Started by {cause.trigger}\n" in text
