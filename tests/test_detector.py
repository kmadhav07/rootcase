"""M3-01: is something wrong, and since when? No cause, no AI, no label."""

import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from test_replay import ROOT
from test_rules import case, edited, is_request_metric

from evals.check_detector import Case, measure, render
from rootcase.cli import main
from rootcase.detector import Detection, detect
from rootcase.known import as_known_at_cutoff
from rootcase.replay import load_case
from rootcase.rules import Window

SEALED = sorted((ROOT / "cases").glob("development*/case-*"))
SAVED = ROOT / "docs" / "m3" / "detector.txt"


def with_metrics(number, **changes):
    """A practice case whose request metrics all have these values."""

    def edit(item):
        if is_request_metric(item):
            item.payload |= changes
        return item

    return edited(number, edit)


# --- What it says


def test_harm_is_noticed_with_the_window_it_began_in():
    found = detect(case(1))

    assert found.status == "harm"
    assert found.noticed_at - found.began_after == timedelta(seconds=30)
    before, first = found.evidence  # The last good window, then the first bad one.
    assert "0 of" in before.fact
    assert "18 of 57 checkouts failed" in first.fact


def test_more_customers_alone_are_no_harm():
    found = detect(case(2))
    assert (found.status, found.began_after, found.noticed_at) == (
        "no_harm",
        None,
        None,
    )


def test_it_names_no_cause():
    assert set(Detection.model_fields) == {
        "status",
        "began_after",
        "noticed_at",
        "evidence",
        "missing_checks",
    }


def test_trouble_from_the_first_window_on_may_be_older():
    found = detect(with_metrics(1, p95_ms=5000))

    assert found.status == "harm"
    assert any("before the recording" in check for check in found.missing_checks)


def one_window(**changes):
    """Case 2 with a single window of 1,000 quick checkouts, changed as told."""
    without = edited(2, lambda i: None if is_request_metric(i) else i)
    metric = next(i for i in case(2).evidence if is_request_metric(i))
    start, cutoff = without.manifest.start, without.manifest.cutoff
    kept = {k: v for k, v in metric.payload.items() if not k.startswith("status_")}
    counts = {"started": 1000, "status_201": 1000, "p95_ms": 30} | changes
    payload = kept | counts | {"window_s": (cutoff - start).total_seconds()}
    item = metric.model_copy(update={"payload": payload, "event_time": cutoff})
    return without.model_copy(update={"evidence": [*without.evidence, item]})


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"status_201": 991, "status_503": 9}, "no_harm"),
        ({"status_201": 990, "status_503": 10}, "harm"),
        ({"status_201": 991, "status_422": 9}, "no_harm"),
        ({"status_201": 990, "status_422": 10}, "harm"),
        ({"status_201": 500, "status_402": 500}, "no_harm"),  # Declined cards.
        ({"p95_ms": 999}, "no_harm"),
        ({"p95_ms": 1000}, "harm"),
        ({"status_201": 900}, "no_harm"),
        ({"status_201": 899}, "harm"),  # The others got no answer at all.
        ({"status_201": 0, "p95_ms": None}, "harm"),
    ],
)
def test_each_sign_of_harm_alone_is_enough_from_its_limit_on(changes, status):
    assert detect(one_window(**changes)).status == status


# --- What it does not know


def test_without_metrics_it_does_not_say_that_all_is_well():
    found = detect(edited(2, lambda i: None if is_request_metric(i) else i))

    assert found.status == "unknown"
    assert found.missing_checks == ["There are no request metrics for Orders."]


def test_a_hole_in_the_metrics_is_not_called_healthy():
    first = next(i.id for i in case(2).evidence if is_request_metric(i))
    found = detect(edited(2, lambda i: None if i.id == first else i))

    assert found.status == "unknown"
    assert "do not cover" in found.missing_checks[0]


def test_a_window_without_customers_is_unknown_and_not_harm():
    nobody = {"started": 0, "p95_ms": None}

    def edit(item):
        if is_request_metric(item):
            kept = {k: v for k, v in item.payload.items() if k[:7] != "status_"}
            item.payload = kept | nobody
        return item

    found = detect(edited(2, edit))

    assert found.status == "unknown"
    assert "no answered checkout" in found.missing_checks[0]


@pytest.mark.parametrize("folder", SEALED, ids=lambda f: f"{f.parent.name}-{f.name}")
def test_it_uses_nothing_from_after_the_cutoff(folder):
    sealed = load_case(folder)
    assert detect(sealed) == detect(as_known_at_cutoff(sealed))


def test_the_command_shows_it(capsys):
    assert main(["detect", str(ROOT / "cases" / "case-001")]) == 0
    text = capsys.readouterr().out
    assert "Status: harm" in text
    assert "No cause is named" in text


# --- How good it is

START = datetime(2026, 1, 1, tzinfo=UTC)


def windows(marks):
    """One window of 30 seconds for each letter. x: customers are hurt."""
    return [
        Window(
            id=f"ev-{n}",
            begin=START + timedelta(seconds=30 * n),
            end=START + timedelta(seconds=30 * n + 30),
            started=100,
            answered=100,
            failed=50 if mark == "x" else 0,
            refused=0,
            p95_ms=20,
        )
        for n, mark in enumerate(marks)
    ]


def measured(marks, began):
    return measure([Case("case-a", began, START, windows(marks))])


def test_a_miss_a_false_alarm_and_a_delay_are_three_different_things():
    good = measured("..xx", 70)
    assert (good.missed.found, good.false_alarms.found, good.delays) == (0, 0, [20])

    missed = measured("....", 70)
    assert (missed.missed.found, missed.false_alarms.found, missed.delays) == (1, 0, [])

    false = measured("..x.", None)
    assert (false.missed.of, false.false_alarms.found, false.delays) == (0, 1, [])

    late = measured("...x", 70)
    assert (late.missed.found, late.delays, late.too_late) == (0, [50], 1)


def test_an_alarm_before_the_beginning_is_false_and_finds_nothing():
    early = measured("x...", 70)

    assert (early.missed.found, early.early_alarms.found) == (1, 1)
    assert early.windows_wrongly_bad.found == 1


def test_a_fault_from_before_the_recording_has_no_delay():
    assert measured("xxxx", 0).delays == []
    assert measured("xxxx", 0).missed.of == 1


def test_single_windows_are_counted_without_the_one_it_began_in():
    result = measured("..x.x", 70)

    assert (result.windows_missed.found, result.windows_missed.of) == (1, 2)
    assert (result.windows_wrongly_bad.found, result.windows_wrongly_bad.of) == (0, 2)
    assert "case-a" in render(result)


def test_the_saved_results_can_be_made_again():
    command = [sys.executable, "-m", "evals.check_detector"]
    command += ["labels/development", "cases/development"]
    done = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, text=True)
    assert done.stdout == SAVED.read_text()
