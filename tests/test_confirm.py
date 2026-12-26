"""M3-06: a cited record exists. Whether it supports the cause is another question."""

import json
from datetime import timedelta

import pytest
from test_guardrails import HARM, QUIET, answer, healthy
from test_investigator import LOOK, SAVED, ask, says
from test_known_at_cutoff import two_futures
from test_replay import ROOT

from rootcase import rules
from rootcase.confirm import HEALTHY_AFTER, confirm
from rootcase.guardrails import ClaimedCause
from rootcase.investigator import Investigation, save_to
from rootcase.replay import load_case
from rootcase.report import render_investigation

TICK = timedelta(milliseconds=1)
NAMES = ("provider_timeout", "pool_starvation", "slow_query", "validation_regression")
FOLDERS = ("development-v1", "development")
CASES = {
    path.name: load_case(path)
    for folder in FOLDERS
    for path in sorted((ROOT / "cases" / folder).glob("case-*"))
}
# Tests may read the labels of the development cases. The check itself never does.
LABELS = {
    path.stem: json.loads(path.read_text())
    for folder in FOLDERS
    for path in sorted((ROOT / "labels" / folder).glob("case-*.json"))
}
FOUND = {name: rules.investigate(case).causes for name, case in CASES.items()}
DIAGNOSED = [name for name, causes in FOUND.items() if causes]
HEALTHY = [n for n, label in LABELS.items() if label["expected_verdict"] == "healthy"]
DATABASE = [
    name
    for name in DIAGNOSED
    if FOUND[name][0].name in ("slow_query", "pool_starvation")
]


def claim(name, trigger, *cited):
    references = [{"evidence_id": item, "kind": "direct"} for item in cited]
    return ClaimedCause(
        name=name,
        description="What the model says.",
        trigger=trigger,
        evidence_for=references,
        evidence_against=[],
    )


def everything(case):
    """The most that anybody could cite."""
    return [item.id for item in case.evidence]


def changes(case):
    return [item for item in case.evidence if item.source == "deployment"]


def without(case, *sources):
    left = [item for item in case.evidence if item.source not in sources]
    return case.model_copy(update={"evidence": left})


def ids(result):
    return {citation.evidence_id for citation in result.cited + result.added}


# --- The saved answers of M2


def saved_cause(file):
    """The words of the model as they are saved."""
    saved = json.loads((SAVED / f"{file}.json").read_text())
    [cause] = json.loads(saved["raw_answer"])["causes"]
    return saved["case_id"], ClaimedCause.model_validate(cause)


@pytest.mark.parametrize(
    ("file", "records"),
    [
        # R5: the shop was in trouble before that release.
        ("runs/case-20261226-131831-181688-single", {"ev-03672", "ev-21330"}),
        ("runs/case-20261226-131831-181688-tools", {"ev-03672", "ev-21330"}),
        # R6: the right release, but the statement itself is slow.
        ("runs/case-20261226-132107-4b9db0-single", {"ev-03341"}),
        # R6: also another release, after which all was well for 16 seconds.
        ("runs/case-20261226-132107-4b9db0-tools", {"ev-03341", "ev-09730"}),
    ],
)
def test_the_wrong_answers_of_m2_are_not_confirmed(file, records):
    case_id, cause = saved_cause(file)

    result = confirm(CASES[case_id], cause)

    assert result.mark == "not confirmed"
    assert records - {cause.trigger} <= ids(result)
    assert result.reason


@pytest.mark.parametrize(
    "file",
    [
        "loop-1/case-20261226-131329-be53fc-tools",
        "runs/case-20261226-131329-786ab8-single",
        "runs/case-20261226-131329-be53fc-single",
        "runs/case-20261226-131329-be53fc-tools",
        "runs/case-20261226-131608-2ef032-single",
        "runs/case-20261226-131608-2ef032-tools",
    ],
)
def test_the_right_answers_of_m2_stay_supported(file):
    case_id, cause = saved_cause(file)

    result = confirm(CASES[case_id], cause)

    assert result.mark == "supported"
    # At least one of the records that show it was cited by the model itself.
    assert ids(result) & {r.evidence_id for r in cause.evidence_for}


def test_the_same_kind_of_record_supports_one_answer_and_not_the_other():
    """Both cite logs that say "all connections are taken". Only the traces differ."""
    right_case, right = saved_cause("loop-1/case-20261226-131329-be53fc-tools")
    wrong_case, wrong = saved_cause("runs/case-20261226-132107-4b9db0-single")

    for case_id, cause in ((right_case, right), (wrong_case, wrong)):
        cited = {r.evidence_id for r in cause.evidence_for}
        said = [i.payload for i in CASES[case_id].evidence if i.id in cited]
        assert any(p.get("message") == "database unavailable" for p in said)
    assert confirm(CASES[right_case], right).mark == "supported"
    assert confirm(CASES[wrong_case], wrong).mark == "not confirmed"


def test_it_says_which_decisive_record_was_not_cited():
    case_id, cause = saved_cause("loop-1/case-20261226-131329-be53fc-tools")
    case = CASES[case_id]
    kept = min(rules.kept_connections(case), key=lambda step: step.time)

    result = confirm(case, cause)

    assert f"The answer does not cite {kept.id}" in result.reason
    assert kept.id in ids(result)
    whole = confirm(case, claim(cause.name, cause.trigger, *everything(case)))
    assert "does not cite" not in whole.reason


# --- Who brought a record, and whether the answer cites all that it needs


@pytest.mark.parametrize("name", CASES)
def test_evidence_of_the_model_and_of_the_check_are_never_mixed(name):
    case = CASES[name]
    for cause in NAMES:
        for change in changes(case):
            for few in (everything(case)[::2], [change.id]):
                result = confirm(case, claim(cause, change.id, *few))
                own = {*few, change.id}
                assert all(c.evidence_id in own for c in result.cited)
                assert not any(c.evidence_id in own for c in result.added)


@pytest.mark.parametrize(
    ("file", "citations"),
    [
        ("loop-1/case-20261226-131329-be53fc-tools", "partial"),
        ("runs/case-20261226-131329-be53fc-single", "partial"),
        ("runs/case-20261226-131329-be53fc-tools", "partial"),
        ("runs/case-20261226-131329-786ab8-single", "complete"),
        ("runs/case-20261226-131608-2ef032-single", "complete"),
        ("runs/case-20261226-131608-2ef032-tools", "complete"),
        ("runs/case-20261226-131831-181688-single", None),
        ("runs/case-20261226-132107-4b9db0-tools", None),
    ],
)
def test_support_and_complete_citations_are_two_results(file, citations):
    """Pool starvation needs two facts. These answers cite one, the check adds one."""
    case_id, cause = saved_cause(file)
    result = confirm(CASES[case_id], cause)

    assert result.citations == citations
    if citations == "partial":
        assert result.mark == "supported"
        assert any(c.kind == "direct" for c in result.cited)
        assert any(c.kind == "direct" for c in result.added)


@pytest.mark.parametrize("name", DIAGNOSED)
def test_citations_are_complete_only_if_the_answer_brings_each_fact(name):
    case, [cause, *_] = CASES[name], FOUND[name]

    whole = confirm(case, claim(cause.name, cause.trigger, *everything(case)))
    bare = confirm(case, claim(cause.name, cause.trigger, cause.trigger))

    assert (whole.mark, whole.citations, whole.added) == ("supported", "complete", [])
    assert (bare.mark, bare.citations) == ("not checked", "none")


def test_the_model_can_cite_the_record_that_contradicts_it():
    case_id, cause = saved_cause("runs/case-20261226-131831-181688-single")
    result = confirm(CASES[case_id], cause)

    assert result.mark == "not confirmed"
    assert [c.evidence_id for c in result.cited] == ["ev-00019"]
    assert [c.evidence_id for c in result.added] == ["ev-21330"]


def test_not_supported_and_contradicted_are_never_the_same():
    """A claim without support has no record against it, and says what is missing."""
    seen = set()
    for name, case in CASES.items():
        for cause in (*NAMES, "other"):
            for change in changes(case):
                result = confirm(case, claim(cause, change.id, change.id))
                seen.add(result.mark)
                if result.mark == "not confirmed":
                    assert result.citations is None, name
                    assert result.cited + result.added
                else:
                    assert result.reason
    assert seen == {"not confirmed", "not checked"}


# --- An existing ID alone is never support


@pytest.mark.parametrize("name", DIAGNOSED)
def test_a_record_that_exists_and_shows_nothing_is_no_support(name):
    """The cause is right and all cited records are real. They only do not show it."""
    case, [cause, *_] = CASES[name], FOUND[name]
    direct = {c.evidence_id for c in cause.evidence_for if c.kind == "direct"}
    metrics = [item.id for item in case.evidence if item.source == "metric"]

    for cited in ([cause.trigger], metrics, [*metrics, cause.trigger]):
        result = confirm(case, claim(cause.name, cause.trigger, *cited))
        assert result.mark == "not checked"
        assert "None of the cited records shows" in result.reason
        assert direct <= ids(result)  # The reader is told where to look.


@pytest.mark.parametrize("name", CASES)
def test_only_what_the_rules_find_themselves_is_supported(name):
    """Each known cause with each release, and every record cited."""
    case = CASES[name]
    right = {(cause.name, cause.trigger) for cause in FOUND[name]}
    for cause in NAMES:
        for change in changes(case):
            result = confirm(case, claim(cause, change.id, *everything(case)))
            supported = result.mark == "supported"
            assert supported == ((cause, change.id) in right)


@pytest.mark.parametrize("name", DIAGNOSED)
def test_what_the_label_says_is_supported(name):
    label, case = LABELS[name], CASES[name]
    assert label["expected_verdict"] == "diagnosed"
    cause = claim(label["mechanism"], label["trigger_evidence"], *everything(case))
    assert confirm(case, cause).mark == "supported"


# --- R5 and R6: the beginning


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("cause", [*NAMES, "other"])
def test_r5_a_change_after_the_first_trouble_did_not_begin_it(name, cause):
    case = CASES[name]
    bad = [w for w in rules.read_windows(case) if w.hurting]
    late = [c for c in changes(case) if bad and c.event_time >= bad[0].end]
    for change in late:
        result = confirm(case, claim(cause, change.id, *everything(case)))
        assert result.mark == "not confirmed"
        assert bad[0].id in ids(result)
        assert "before" in result.reason


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("cause", [*NAMES, "other"])
def test_r6_a_change_followed_by_healthy_checkouts_did_not_begin_it(name, cause):
    case = CASES[name]
    for change in changes(case):
        after = [
            window
            for window in rules.read_windows(case)
            if window.healthy and window.end - change.event_time >= HEALTHY_AFTER
        ]
        if after:
            result = confirm(case, claim(cause, change.id, *everything(case)))
            assert result.mark == "not confirmed"
            assert ids(result) & {window.id for window in after}


def test_r5_one_late_answer_before_the_release_is_enough():
    """The metrics are coarse. A single record can show that the fault is older."""
    name = next(n for n in DIAGNOSED if FOUND[n][0].name == "provider_timeout")
    case, trigger = CASES[name], FOUND[name][0].trigger
    late, _ = rules.late_answers(case)
    first = min(late, key=lambda timeout: timeout.reached_payments)
    items = [
        item.model_copy(update={"event_time": first.reached_payments + TICK})
        if item.id == trigger
        else item
        for item in case.evidence
    ]
    moved = case.model_copy(update={"evidence": items})

    result = confirm(moved, claim("provider_timeout", trigger, *everything(case)))

    assert result.mark == "not confirmed"
    assert first.id in ids(result)


@pytest.mark.parametrize("name", DATABASE)
def test_r6_slow_statements_and_kept_connections_are_told_apart(name):
    case, [cause, *_] = CASES[name], FOUND[name]
    other = {"slow_query": "pool_starvation", "pool_starvation": "slow_query"}
    wrong = claim(other[cause.name], cause.trigger, *everything(case))
    result = confirm(case, wrong)

    assert result.mark == "not confirmed"
    says = "itself took" if cause.name == "slow_query" else "kept its connection"
    assert says in result.reason


def test_r6_both_can_happen_and_then_neither_excludes_the_other():
    """No recorded case has both. A slow statement is added to one with a kept one."""
    kept, slow = (
        next(n for n in DIAGNOSED if FOUND[n][0].name == cause)
        for cause in ("pool_starvation", "slow_query")
    )
    step = rules.slow_statements(CASES[slow])[0]
    [trace] = [item for item in CASES[slow].evidence if item.id == step.id]
    last = CASES[kept].evidence[-1].event_time
    trace = trace.model_copy(update={"id": "ev-99990", "event_time": last})
    case = CASES[kept].model_copy(update={"evidence": [*CASES[kept].evidence, trace]})
    trigger = FOUND[kept][0].trigger

    first = confirm(case, claim("pool_starvation", trigger, *everything(case)))
    second = confirm(case, claim("slow_query", trigger, *everything(case)))

    assert first.mark == "supported"
    assert second.mark != "not confirmed"


def test_r6_a_connection_is_not_kept_if_the_statement_takes_longer_than_the_rest():
    """No recorded case has this. 600 ms of other work go into a slow statement."""
    name = next(n for n in DIAGNOSED if FOUND[n][0].name == "slow_query")
    case, trigger = CASES[name], FOUND[name][0].trigger
    step = max(rules.slow_statements(case), key=lambda step: step.work_ms)
    assert step.work_ms > 1300
    items = []
    for item in case.evidence:
        payload = json.loads(json.dumps(item.payload))
        if item.id == step.id:
            [span] = [s for s in payload["spans"] if s["name"] == step.name]
            rest = {"service": "orders", "name": "send receipt", "duration_ms": 600.0}
            payload["spans"].append(rest | {"start_ms": span["start_ms"]})
        items.append(item.model_copy(update={"payload": payload}))
    mixed = case.model_copy(update={"evidence": items})
    [changed] = [s for s in rules.slow_statements(mixed) if s.id == step.id]
    assert changed.other.duration_ms == 600

    result = confirm(mixed, claim("pool_starvation", trigger, *everything(case)))

    assert result.mark == "not confirmed"


def test_a_payment_that_was_answered_in_time_is_no_late_answer():
    """No recorded case has this. The time that Payments needed is changed."""
    name = next(n for n in DIAGNOSED if FOUND[n][0].name == "provider_timeout")
    case, trigger = CASES[name], FOUND[name][0].trigger
    items = []
    for item in case.evidence:
        payload = json.loads(json.dumps(item.payload))
        for span in payload.get("spans", []):
            if span["name"] == "POST /charges":
                span["duration_ms"] = 40.0
        items.append(item.model_copy(update={"payload": payload}))
    quick = case.model_copy(update={"evidence": items})

    result = confirm(quick, claim("provider_timeout", trigger, *everything(case)))

    assert result.mark == "not confirmed"
    assert "Payments needed only 40 ms" in result.reason


def test_something_that_is_no_change_began_nothing():
    case = load_case(HARM)
    metric = next(item.id for item in case.evidence if item.source == "metric")
    for trigger in (metric, "ev-99999"):
        result = confirm(case, claim("validation_regression", trigger, "ev-03388"))
        assert result.mark == "not confirmed"
        assert f"{trigger} is no recorded change" in result.reason


@pytest.mark.parametrize("name", HEALTHY)
def test_a_cause_in_a_healthy_case_is_not_confirmed(name):
    case = CASES[name]
    for cause in (*NAMES, "other"):
        for change in changes(case):
            result = confirm(case, claim(cause, change.id, *everything(case)))
            assert result.mark == "not confirmed"
            assert "no trouble" in result.reason


@pytest.mark.parametrize(
    ("truth", "claimed", "words"),
    [
        ("provider_timeout", "validation_regression", "none was refused"),
        ("validation_regression", "provider_timeout", "none failed"),
    ],
)
def test_the_metrics_cover_every_checkout_so_they_can_exclude_a_cause(
    truth, claimed, words
):
    for name in DIAGNOSED:
        if FOUND[name][0].name == truth:
            case, trigger = CASES[name], FOUND[name][0].trigger
            wrong = claim(claimed, trigger, *everything(case))
            windows = rules.read_windows(case)
            if any(window.hanging for window in windows):
                # Three checkouts of the last three seconds had no answer yet.
                assert confirm(case, wrong).mark == "not checked"
                continue
            assert confirm(case, wrong).mark == "not confirmed"
            assert words in confirm(case, wrong).reason
            # With a hole in the metrics nobody knows.
            last = windows[-1].id
            left = [item for item in case.evidence if item.id != last]
            unsure = case.model_copy(update={"evidence": left})
            assert confirm(unsure, wrong).mark == "not checked"


# --- Uncertainty is kept


@pytest.mark.parametrize("name", DIAGNOSED)
@pytest.mark.parametrize("missing", ["trace", "log", "metric"])
def test_what_is_not_recorded_is_not_a_contradiction(name, missing):
    """Without a kind of record the right cause may lose its support, and no more."""
    [cause, *_] = FOUND[name]
    case = without(CASES[name], missing)
    result = confirm(case, claim(cause.name, cause.trigger, *everything(case)))

    needed = {
        "provider_timeout": ("trace", "metric"),
        "slow_query": ("trace", "metric"),
        "pool_starvation": ("trace", "log", "metric"),
        "validation_regression": ("log", "metric"),
    }[cause.name]
    assert result.mark == ("not checked" if missing in needed else "supported")
    assert result.reason


def test_a_window_that_says_nothing_does_not_say_that_all_was_well():
    case = CASES[HEALTHY[0]]
    last = rules.read_windows(case)[-1].id
    nothing = {"name": "checkout_requests", "window_s": 30, "started": 0}
    items = [
        item.model_copy(update={"payload": nothing | {"p95_ms": None}})
        if item.id == last
        else item
        for item in case.evidence
    ]
    silent = case.model_copy(update={"evidence": items})
    cause = claim("other", changes(case)[0].id, *everything(case))

    assert confirm(case, cause).mark == "not confirmed"
    assert confirm(silent, cause).mark == "not checked"


def test_no_rule_knows_the_cause_other():
    for name in DIAGNOSED:
        [cause, *_] = FOUND[name]
        result = confirm(
            CASES[name], claim("other", cause.trigger, *everything(CASES[name]))
        )
        assert result.mark == "not checked"
        assert "No rule knows" in result.reason


def test_two_changes_at_about_the_same_time_are_not_decided_by_guessing():
    """Neither was followed by healthy checkouts, so nothing contradicts either."""
    unsure = 0
    for name in DIAGNOSED:
        case, [cause, *_] = CASES[name], FOUND[name]
        for change in changes(case):
            wrong = claim(cause.name, change.id, *everything(case))
            result = confirm(case, wrong)
            if change.id != cause.trigger and result.mark == "not checked":
                assert cause.trigger in result.reason
                unsure += 1
    assert unsure


def test_a_change_that_also_fits_is_named_beside_the_support():
    rivals = 0
    for name in DIAGNOSED:
        case, [cause, *_] = CASES[name], FOUND[name]
        result = confirm(case, claim(cause.name, cause.trigger, *everything(case)))
        # The change, and the windows just before and just after it.
        around = {c.evidence_id for c in cause.evidence_for if c.kind != "direct"}
        assert cause.trigger in around
        assert len(around) >= 3
        assert around <= ids(result)
        for other in cause.evidence_against:
            assert other.evidence_id in ids(result)
            rivals += 1
    assert rivals


def test_a_record_that_cannot_be_read_decides_nothing():
    case = load_case(HARM)
    broken = [
        item.model_copy(update={"payload": {"spans": "?"}})
        if item.source == "trace"
        else item
        for item in case.evidence
    ]
    broken = case.model_copy(update={"evidence": broken})
    result = confirm(broken, claim("slow_query", "ev-03357", "ev-03388"))

    assert result.mark == "not checked"
    assert "cannot be read" in result.reason


# --- In a run and in the report


def test_the_words_of_the_model_stay_as_they_are():
    said = json.loads(answer())
    said["causes"][0]["name"] = "slow_query"
    said = json.dumps(said)

    found, _ = ask(LOOK, says(said))

    assert found.outcome == "answered"
    assert found.raw_answer == said
    assert found.checked.answer.causes[0].name == "slow_query"
    assert found.fallback is None
    assert [result.mark for result in found.support] == ["not checked"]


def test_every_cause_has_its_own_mark(tmp_path):
    said = json.loads(answer())
    [right] = said["causes"]
    said["causes"] = [right | {"name": "provider_timeout"}, right]
    path = tmp_path / "run.json"

    found, _ = ask(LOOK, says(json.dumps(said)), save=save_to(path))

    assert [r.mark for r in found.support] == ["not confirmed", "supported"]
    assert Investigation.model_validate_json(path.read_text()) == found

    text = render_investigation(load_case(HARM), found)
    first, second = text.split("\nCause: ")[1:]
    assert first.splitlines()[1].startswith("  NOT CONFIRMED by plain code: ")
    assert second.splitlines()[1].startswith("  SUPPORTED by plain code: ")
    assert first.splitlines()[0].endswith(right["description"])
    records = text.partition("\nCited records")[2]
    [against] = found.support[0].added
    # The reader sees who brought a record: the model, or the check.
    assert f"  Added by plain code\n    {against.evidence_id} direct" in first
    assert "Cited by the model" not in first
    assert "  Cited by the model\n    ev-03388 direct" in second
    assert "  Added by plain code\n    ev-08334 circumstantial" in second
    assert "Citations: complete" in second
    assert "Citations:" not in first
    assert against.evidence_id in records  # Also if the model did not cite it.
    assert "Nobody may act on a cause that is not confirmed" in text


def test_a_supported_answer_has_no_warning():
    found, _ = ask(LOOK, says(answer()))
    text = render_investigation(load_case(HARM), found)

    assert [result.mark for result in found.support] == ["supported"]
    # The reader can look at every record that decided it, also at those not cited.
    records = text.partition("\nCited records")[2]
    [cause] = found.checked.answer.causes
    decided = ids(found.support[0])
    assert decided - {r.evidence_id for r in cause.evidence_for}
    assert all(item in records for item in decided)
    assert "Nobody may act" not in text
    assert "its name and its beginning" in text


def test_a_verdict_without_a_cause_has_no_mark():
    """Whether the records support "healthy" is not what this step checks."""
    quiet = load_case(QUIET)
    metric = next(item.id for item in quiet.evidence if item.source == "metric")
    found, _ = ask(LOOK, says(healthy(metric)), case=quiet)
    text = render_investigation(quiet, found)

    assert found.outcome == "answered"
    assert found.support == []
    assert "NOT checked: whether these records support it" in text
    assert "its name and its beginning" not in text


def test_without_an_answer_there_is_nothing_to_mark():
    found, _ = ask(says("no"))
    assert found.fallback
    assert found.support == []


def test_what_came_after_the_cutoff_changes_no_mark(tmp_path):
    quiet, failed = two_futures(tmp_path)
    for name in (*NAMES, "other"):
        for change in changes(quiet):
            cause = claim(name, change.id, *everything(quiet))
            assert confirm(quiet, cause) == confirm(failed, cause)


def test_the_kind_that_the_model_gives_changes_nothing():
    """It may call anything direct."""
    case = load_case(HARM)
    for kind in ("direct", "circumstantial"):
        cause = claim("validation_regression", "ev-03357", "ev-08336")
        cause.evidence_for[0].kind = kind
        assert confirm(case, cause).mark == "not checked"
