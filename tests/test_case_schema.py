import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from evals.label import Label
from rootcase.case import Case

VALID_CASE = {
    "manifest": {
        "schema_version": 1,
        "case_id": "case-000",
        "environment": "shop-test-1",
        "start": "2026-01-05T10:00:00Z",
        "cutoff": "2026-01-05T10:02:00Z",
        "checksums": {"evidence.jsonl": "a" * 64},
        "item_counts": {"evidence.jsonl": 2},
        "known_gaps": [],
    },
    "evidence": [
        {
            "id": "log-1",
            "source": "log",
            "event_time": "2026-01-05T10:00:05Z",
            "service": "orders",
            "revision": "r1",
            "payload": {"message": "request started"},
        },
        {
            "id": "metric-1",
            "source": "metric",
            "event_time": "2026-01-05T10:00:10Z",
            "service": "orders",
            "revision": None,
            "payload": {"name": "requests", "value": 40},
        },
    ],
    "impact": {
        "cohort_rule": "checkouts started between start and cutoff",
        "as_of": "2026-01-05T10:02:00Z",
        "counts": {"completed": {"INR": 38, "USD": 1}, "stuck": {"INR": 1}},
    },
}

VALID_LABEL = {
    "case_id": "case-000",
    "mechanism": "example_mechanism",
    "trigger": "example trigger",
    "expected_verdict": "diagnosed",
    "reference_evidence": ["log-1"],
}

MISSING = object()


def changed(data, path, value):
    """Copy the data, then replace (or remove) the one field at path."""
    data = deepcopy(data)
    *parents, last = path
    target = data
    for key in parents:
        target = target[key]
    if value is MISSING:
        del target[last]
    else:
        target[last] = value
    return data


def error_for(model, data):
    """Return the first problem as 'where: message'."""
    with pytest.raises(ValidationError) as caught:
        model.model_validate_json(json.dumps(data))
    error = caught.value.errors()[0]
    return f"{'.'.join(map(str, error['loc']))}: {error['msg']}"


def test_valid_case_is_accepted():
    case = Case.model_validate_json(json.dumps(VALID_CASE))

    assert case.manifest.case_id == "case-000"
    assert case.evidence[1].id == "metric-1"
    assert case.impact.counts["completed"]["INR"] == 38


@pytest.mark.parametrize(
    "path",
    [("manifest",), ("evidence",), ("impact",)]
    + [("manifest", field) for field in VALID_CASE["manifest"]]
    + [("evidence", 0, field) for field in VALID_CASE["evidence"][0]]
    + [("impact", field) for field in VALID_CASE["impact"]],
    ids=lambda path: ".".join(map(str, path)),
)
def test_every_field_is_required(path):
    where = ".".join(map(str, path))

    error = error_for(Case, changed(VALID_CASE, path, MISSING))

    assert error == f"{where}: Field required"


@pytest.mark.parametrize(
    ("path", "bad_value", "message"),
    [
        (("manifest", "schema_version"), 2, "Input should be 1"),
        (("manifest", "case_id"), 7, "valid string"),
        (("manifest", "start"), "yesterday", "valid datetime"),
        (("manifest", "start"), "2026-01-05T10:00:00", "timezone"),
        (("manifest", "checksums", "evidence.jsonl"), "abc", "match pattern"),
        (("manifest", "item_counts", "evidence.jsonl"), "2", "valid integer"),
        (("manifest", "item_counts", "evidence.jsonl"), -1, "greater than or equal"),
        (("evidence", 0, "source"), "rumour", "Input should be 'metric'"),
        (("evidence", 0, "id"), "", "at least 1 character"),
        (("impact", "counts", "stuck", "INR"), "1", "valid integer"),
    ],
)
def test_bad_value_is_rejected(path, bad_value, message):
    where = ".".join(map(str, path))

    error = error_for(Case, changed(VALID_CASE, path, bad_value))

    assert error.startswith(f"{where}: ")
    assert message in error


@pytest.mark.parametrize(
    "counts",
    [{"lost": {"INR": 1}}, {"stuck": {"rupees": 1}}],
    ids=["state", "currency"],
)
def test_unknown_state_or_currency_is_rejected(counts):
    error = error_for(Case, changed(VALID_CASE, ("impact", "counts"), counts))

    assert error.startswith("impact.counts.")


@pytest.mark.parametrize(
    "path",
    [
        ("manifest", "case_id"),
        ("manifest", "environment"),
        ("evidence", 0, "id"),
        ("evidence", 0, "service"),
        ("evidence", 0, "revision"),
        ("impact", "cohort_rule"),
    ],
    ids=lambda path: ".".join(map(str, path)),
)
def test_blank_text_is_rejected(path):
    where = ".".join(map(str, path))

    error = error_for(Case, changed(VALID_CASE, path, " \t"))

    assert error.startswith(f"{where}: ")


@pytest.mark.parametrize("gap", ["", " \t"], ids=["empty", "spaces"])
def test_known_gap_needs_a_description(gap):
    error = error_for(Case, changed(VALID_CASE, ("manifest", "known_gaps"), [gap]))

    assert error.startswith("manifest.known_gaps.0: ")


def test_event_time_after_cutoff_is_allowed():
    # Position in the capture file decides what was observed, not the event's clock.
    data = changed(VALID_CASE, ("evidence", 0, "event_time"), "2026-01-05T10:09:00Z")

    case = Case.model_validate_json(json.dumps(data))

    assert case.evidence[0].event_time > case.manifest.cutoff


def test_duplicate_evidence_id_is_rejected():
    error = error_for(Case, changed(VALID_CASE, ("evidence", 1, "id"), "log-1"))

    assert "duplicate evidence IDs: log-1" in error


def test_cutoff_must_be_after_start():
    data = changed(VALID_CASE, ("manifest", "cutoff"), "2026-01-05T09:00:00Z")

    assert "cutoff must be after start" in error_for(Case, data)


def test_answer_cannot_be_added_to_a_case():
    data = changed(VALID_CASE, ("label",), VALID_LABEL)

    assert error_for(Case, data) == "label: Extra inputs are not permitted"


def test_valid_label_is_accepted():
    label = Label.model_validate_json(json.dumps(VALID_LABEL))

    assert label.reference_evidence == ["log-1"]


@pytest.mark.parametrize("field", VALID_LABEL)
def test_every_label_field_is_required(field):
    error = error_for(Label, changed(VALID_LABEL, (field,), MISSING))

    assert error == f"{field}: Field required"


def test_unknown_verdict_is_rejected():
    error = error_for(Label, changed(VALID_LABEL, ("expected_verdict",), "maybe"))

    assert error.startswith("expected_verdict: Input should be 'diagnosed'")


@pytest.mark.parametrize(
    ("field", "empty"),
    [("mechanism", None), ("trigger", None), ("reference_evidence", [])],
)
def test_diagnosed_label_must_be_complete(field, empty):
    error = error_for(Label, changed(VALID_LABEL, (field,), empty))

    assert "a diagnosed case needs" in error


def test_healthy_label_has_no_mechanism():
    healthy = VALID_LABEL | {
        "expected_verdict": "healthy",
        "mechanism": None,
        "trigger": None,
    }

    assert Label.model_validate_json(json.dumps(healthy)).mechanism is None


@pytest.mark.parametrize(
    ("field", "blank"),
    [
        ("case_id", " "),
        ("mechanism", " "),
        ("trigger", " "),
        ("reference_evidence", [" "]),
    ],
)
def test_blank_label_text_is_rejected(field, blank):
    error = error_for(Label, changed(VALID_LABEL, (field,), blank))

    assert error.startswith(field)
