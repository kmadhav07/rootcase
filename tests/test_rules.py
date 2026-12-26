"""M1-10: rules read a case and say what happened, or that they cannot tell."""

import json
import re
from datetime import timedelta

import pytest
from test_replay import CASE_IDS, ROOT, run_guarded
from test_sealing import Capture

from rootcase.case import Evidence
from rootcase.replay import load_case
from rootcase.rules import investigate, read_database_steps
from rootcase.seal import seal


def case(number):
    return load_case(ROOT / "cases" / f"case-00{number}")


def edited(number, edit):
    """A copy of a case. `edit` returns a new item, or None to leave it out."""
    original = case(number)
    items = [edit(item.model_copy(deep=True)) for item in original.evidence]
    kept = [item for item in items if item is not None]
    return original.model_copy(update={"evidence": kept})


def is_request_metric(item, service="orders"):
    name = {"orders": "checkout_requests", "payments": "charge_requests"}[service]
    return item.source == "metric" and item.payload["name"] == name


def all_citations(diagnosis):
    found = list(diagnosis.evidence)
    for cause in diagnosis.causes:
        found += cause.evidence_for + cause.evidence_against
    return found


# --- The three practice cases


def test_a_late_provider_is_diagnosed_with_a_fact_for_each_citation():
    diagnosis = investigate(case(1))

    assert diagnosis.verdict == "diagnosed"
    [cause] = diagnosis.causes
    assert (cause.name, cause.trigger) == ("provider_timeout", "ev-014")
    assert [(c.evidence_id, c.kind, c.fact) for c in cause.evidence_for] == [
        ("ev-026", "direct", "Orders gave up on Payments after 2000 ms."),
        (
            "ev-026",
            "direct",
            "Payments needed 4486 ms for the same request, longer than Orders waited.",
        ),
        (
            "ev-014",
            "circumstantial",
            "Payments went from pay-r7 to pay-r8 before the first late answer.",
        ),
        (
            "ev-010",
            "circumstantial",
            "Just before that change, 0 of 60 checkouts failed, p95 246 ms.",
        ),
        (
            "ev-022",
            "circumstantial",
            "Just after that change, 18 of 57 checkouts failed, p95 2044 ms.",
        ),
    ]
    assert cause.evidence_against == []
    assert diagnosis.missing_checks
    assert "ev-014" in diagnosis.next_step


def test_a_busy_but_working_shop_is_healthy():
    diagnosis = investigate(case(2))

    assert (diagnosis.verdict, diagnosis.causes) == ("healthy", [])
    windows = [item.id for item in case(2).evidence if is_request_metric(item)]
    assert [citation.evidence_id for citation in diagnosis.evidence] == windows
    assert diagnosis.evidence[0].fact == "0 of 60 checkouts failed, p95 242 ms."


def test_a_fault_that_no_rule_knows_is_not_guessed():
    diagnosis = investigate(case(3))

    assert (diagnosis.verdict, diagnosis.causes) == ("insufficient_evidence", [])
    # It still shows what is wrong.
    assert diagnosis.evidence[0].evidence_id == "ev-032"
    assert diagnosis.evidence[0].fact == "16 of 60 checkouts failed, p95 233 ms."
    assert "No trace shows Orders giving up on Payments." in diagnosis.missing_checks


@pytest.mark.parametrize("number", [1, 2, 3])
def test_the_output_is_repeatable_and_cites_only_what_exists(number):
    first, second = investigate(case(number)), investigate(case(number))

    assert first.model_dump_json() == second.model_dump_json()
    ids = {item.id for item in case(number).evidence}
    cited = {citation.evidence_id for citation in all_citations(first)}
    assert cited
    assert cited <= ids


# --- Each fact is needed


def no_timeout(item):
    if item.source == "trace":
        for span in item.payload["spans"]:
            if span["status"] == "deadline_exceeded":
                span["status"] = "ok"
    return None if "no response within" in str(item.payload) else item


def payments_is_quick(item):
    if item.source == "trace":
        for span in item.payload["spans"]:
            if span["service"] == "payments":
                span["duration_ms"] = 150
    return item


def payments_never_answers(item):
    if item.source == "trace":
        item.payload["spans"] = [
            span for span in item.payload["spans"] if span["service"] != "payments"
        ]
    return item


def no_deployment(item):
    return None if item.id == "ev-014" else item


def deployment_of_orders(item):
    if item.id == "ev-014":
        item.service = "orders"
    return item


def deployment_after_the_fault(item):
    if item.id == "ev-014":
        item.event_time += timedelta(minutes=2)
    return item


def deployment_long_before_the_fault(item):
    if item.id == "ev-014":
        item.event_time -= timedelta(seconds=34)
    if item.id == "ev-022":
        item.payload |= {"status_201": 59, "status_504": 0, "p95_ms": 250}
    return item


def fault_before_the_deployment(item):
    if item.id == "ev-005":
        item.payload |= {"status_201": 40, "status_504": 18}
    return item


def no_metrics(item):
    return None if item.source == "metric" else item


def no_metrics_before_the_deployment(item):
    return None if item.id in ("ev-005", "ev-010") else item


@pytest.mark.parametrize(
    ("edit", "missing"),
    [
        (no_timeout, "No trace shows Orders giving up on Payments."),
        (payments_is_quick, "0 show Payments answering too late and 1 in time"),
        (payments_never_answers, "0 show Payments answering too late and 0 in time"),
        (no_deployment, "No Payments deployment is recorded before"),
        (deployment_of_orders, "No Payments deployment is recorded before"),
        (deployment_after_the_fault, "No Payments deployment is recorded before"),
        (deployment_long_before_the_fault, "more than 30 s after ev-014"),
        (fault_before_the_deployment, "already failed before ev-014"),
        (no_metrics, "There are no request metrics for Orders."),
        (no_metrics_before_the_deployment, "no request metrics from before ev-014"),
    ],
)
def test_without_one_of_its_facts_there_is_no_diagnosis(edit, missing):
    diagnosis = investigate(edited(1, edit))

    assert (diagnosis.verdict, diagnosis.causes) == ("insufficient_evidence", [])
    assert any(missing in check for check in diagnosis.missing_checks)


# --- Evidence against


def test_another_deployment_at_the_same_time_counts_against_it():
    def edit(item):
        if item.id == "ev-002":  # A deployment of Orders, moved next to the other.
            item.event_time += timedelta(seconds=45)
        return item

    [cause] = investigate(edited(1, edit)).causes

    [against] = cause.evidence_against
    assert against.evidence_id == "ev-002"
    assert "ord-r14" in against.fact


def test_a_timeout_that_payments_did_not_cause_counts_against_it():
    original = case(1)
    [late] = [item for item in original.evidence if item.id == "ev-026"]
    copies = [
        late.model_copy(deep=True, update={"id": f"copy-{number}"})
        for number in range(2)
    ]
    copies[0] = payments_is_quick(copies[0])
    evidence = [*original.evidence, *copies]

    [cause] = investigate(original.model_copy(update={"evidence": evidence})).causes

    [against] = cause.evidence_against
    assert against.evidence_id == "copy-0"
    assert "150 ms" in against.fact


# --- The three other faults, on version 1 of the development cases
#
# These cases were used to build the rules, so they show that the rules do what they say.
# They do not show how good the rules are.

SLOW, POOL, REFUSED = (
    f"case-20261226-{name}"
    for name in ("132107-4b9db0", "131329-be53fc", "131608-2ef032")
)
TRIGGERS = {SLOW: "ev-03308", POOL: "ev-03837", REFUSED: "ev-03061"}
ALL_DEVELOPMENT = sorted((ROOT / "cases").glob("development*/case-*"))


def development(name, edit=lambda item: item, extra=()):
    original = load_case(ROOT / "cases" / "development-v1" / name)
    items = [edit(item.model_copy(deep=True)) for item in original.evidence]
    kept = [item for item in items if item is not None]
    return original.model_copy(update={"evidence": [*kept, *extra]})


def spans_of(item):
    return item.payload["spans"] if item.source == "trace" else []


@pytest.mark.parametrize(
    ("name", "fault", "facts"),
    [
        (
            SLOW,
            "slow_query",
            ["the statement itself took", "at most", "ord-r27 to ord-r28"],
        ),
        (
            POOL,
            "pool_starvation",
            [
                "All 10 database connections were taken, and 20 requests were waiting.",
                "which is not database work",
                "ord-r27 to ord-r28",
            ],
        ),
        (
            REFUSED,
            "validation_regression",
            ["Orders refused a checkout: currency USD.", "ord-r21 to ord-r24"],
        ),
    ],
)
def test_each_fault_is_diagnosed_from_records_that_show_it(name, fault, facts):
    diagnosis = investigate(development(name))

    assert diagnosis.verdict == "diagnosed"
    [cause] = diagnosis.causes
    assert (cause.name, cause.trigger) == (fault, TRIGGERS[name])
    text = "\n".join(citation.fact for citation in cause.evidence_for)
    assert all(fact in text for fact in facts), text
    assert cause.evidence_for[0].kind == "direct"
    assert "Just before that change, 0 of" in text
    assert "Just after that change, " in text


def quick_statements(item):
    for span in spans_of(item):
        if span["name"].startswith("db: "):
            span["duration_ms"] = span.get("waited_ms", 0) + 5
    return item


def nothing_held(item):
    if item.source == "trace":
        spans = [span for span in spans_of(item) if span["name"] != "send receipt"]
        item.payload["spans"] = spans
    return quick_statements(item)


def without_log(message):
    def edit(item):
        return None if item.payload.get("message") == message else item

    return edit


def without_trigger(item):
    return None if item.id in TRIGGERS.values() else item


def trigger_of_payments(item):
    if item.id in TRIGGERS.values():
        item.service = "payments"
    return item


def no_earlier_deployment(edit):
    """Leave out every other release too, so that no other one can be blamed."""

    def both(item):
        others = item.source == "deployment" and item.id not in TRIGGERS.values()
        return None if others else edit(item)

    return both


def trouble_before(item):
    if item.id in ("ev-09730", "ev-11959", "ev-07858"):
        item.payload |= {"status_422": 30, "status_503": 30, "errors": 30}
    return item


def before_is_unknown(item):
    first = ("ev-09730", "ev-11959", "ev-11961", "ev-07858")
    return None if item.id in first else item


def no_trace_before(item):
    early = item.source == "trace" and item.revision != "ord-r28"
    return None if early else item


@pytest.mark.parametrize(
    ("name", "edit", "missing"),
    [
        (SLOW, quick_statements, "No trace shows a statement that is slow itself."),
        (SLOW, no_trace_before, "No trace from before ev-03308 shows the database."),
        (POOL, nothing_held, "No trace shows a connection that is kept"),
        (
            POOL,
            without_log("database unavailable"),
            "No log shows that every database connection was taken.",
        ),
        (
            REFUSED,
            without_log("checkout refused"),
            "No log shows a rule that refuses checkouts.",
        ),
        *(
            (
                name,
                no_earlier_deployment(edit),
                "No Orders deployment is recorded before",
            )
            for name in (SLOW, POOL, REFUSED)
            for edit in (without_trigger, trigger_of_payments)
        ),
        (SLOW, trouble_before, "before ev-03308, so it did not start this"),
        (POOL, trouble_before, "before ev-03837, so it did not start this"),
        (REFUSED, trouble_before, "before ev-03061, so it did not start this"),
        (SLOW, before_is_unknown, "no request metrics from before ev-03308"),
        (POOL, before_is_unknown, "no request metrics from before ev-03837"),
        (REFUSED, before_is_unknown, "no request metrics from before ev-03061"),
    ],
)
def test_a_new_rule_needs_each_of_its_facts(name, edit, missing):
    diagnosis = investigate(development(name, edit))

    assert (diagnosis.verdict, diagnosis.causes) == ("insufficient_evidence", [])
    assert any(missing in check for check in diagnosis.missing_checks), (
        diagnosis.missing_checks
    )


def test_a_revision_that_was_quick_at_first_is_not_blamed_for_a_slow_statement():
    """Something else blocks the database then. The release only came shortly before."""
    case_ = development(SLOW)
    slow = next(
        item
        for item in case_.evidence
        if any(span["name"] == "db: count earlier orders" for span in spans_of(item))
    )
    quick = quick_statements(slow.model_copy(deep=True, update={"id": "quick-1"}))

    diagnosis = investigate(development(SLOW, extra=[quick]))

    assert diagnosis.causes == []
    assert any("quick-1" in check for check in diagnosis.missing_checks)


def test_the_two_ways_to_fill_the_pool_are_told_apart():
    """Both end in the same error. Only the traces say who keeps the connection."""
    for name in (SLOW, POOL):
        messages = [i.payload.get("message") for i in development(name).evidence]
        assert "database unavailable" in messages

    names = [investigate(development(name)).causes[0].name for name in (SLOW, POOL)]
    assert names == ["slow_query", "pool_starvation"]


def test_a_request_is_not_work_inside_its_own_first_step():
    """It happened: both began in the same millisecond, so the request itself was taken
    for work that kept a connection, and a slow statement was called an empty pool."""
    [cause] = investigate(development("case-20261226-132824-f9f1ad")).causes

    assert (cause.name, cause.trigger) == ("slow_query", "ev-04020")


def test_a_step_as_long_as_its_request_has_no_other_work_inside():
    request = {"service": "orders", "name": "POST /checkout", "start_ms": 0}
    step = {"service": "orders", "name": "db: save order", "start_ms": 0}
    inside = {"service": "orders", "name": "send receipt", "start_ms": 5}
    item = Evidence(
        id="t-1",
        source="trace",
        event_time=case(1).manifest.start,
        service="orders",
        revision="r1",
        payload={
            "spans": [
                request | {"duration_ms": 2006},
                step | {"duration_ms": 2005},
                inside | {"duration_ms": 700},
            ]
        },
    )

    [found] = read_database_steps(case(1).model_copy(update={"evidence": [item]}))

    assert found.other.name == "send receipt"
    assert found.work_ms == 1305


def connections_were_free(item):
    if item.payload.get("message") == "database unavailable":
        item.payload["pool_available"] = 1
    return item


def test_a_pool_with_free_connections_is_not_empty():
    diagnosis = investigate(development(POOL, connections_were_free))

    assert diagnosis.causes == []
    assert any("connection was taken" in check for check in diagnosis.missing_checks)


def test_one_refused_customer_before_the_release_does_not_hide_the_fault():
    """A shop may refuse now and then for a good reason. The metrics show the jump."""

    def edit(item):
        if is_request_metric(item) and not item.payload.get("status_422"):
            item.payload["status_201"] -= 1
            item.payload["status_422"] = 1
        return item

    [cause] = investigate(development(REFUSED, edit)).causes

    assert (cause.name, cause.trigger) == ("validation_regression", "ev-03061")


def test_who_never_got_a_connection_did_not_keep_one():
    """The receipt is there, but the step ended without a connection."""

    def edit(item):
        for span in spans_of(item):
            if span["name"].startswith("db: "):
                span["error"] = "PoolTimeout"
        return item

    diagnosis = investigate(development(POOL, edit))

    assert "pool_starvation" not in [cause.name for cause in diagnosis.causes]
    assert any("a connection that is kept" in c for c in diagnosis.missing_checks)


def test_a_release_after_the_first_failure_is_no_evidence_against():
    """The cause of something cannot come later than the thing itself."""
    [cause] = investigate(development("case-20261226-131329-786ab8")).causes

    assert cause.trigger == "ev-04203"
    # Orders was deployed three seconds later, when a request had already failed.
    assert "ev-04385" not in {c.evidence_id for c in cause.evidence_against}


@pytest.mark.parametrize(("refused", "healthy"), [(1, True), (2, False), (20, False)])
def test_refused_customers_are_not_healthy(refused, healthy):
    """No error of 500 or above is counted, but these customers could not pay."""

    def edit(item):
        if item.id == "ev-018":
            fixed = {"name": "checkout_requests", "window_s": 30, "p95_ms": 200}
            counts = {"status_201": 200 - refused, "status_422": refused}
            item.payload = fixed | {"started": 200} | counts
        return item

    assert (investigate(edited(2, edit)).verdict == "healthy") == healthy


def test_declined_cards_are_healthy():
    def edit(item):
        if item.id == "ev-018":
            fixed = {"name": "checkout_requests", "window_s": 30, "p95_ms": 200}
            counts = {"status_201": 150, "status_402": 50}
            item.payload = fixed | {"started": 200} | counts
        return item

    assert investigate(edited(2, edit)).verdict == "healthy"


@pytest.mark.parametrize("folder", ALL_DEVELOPMENT, ids=lambda folder: folder.name[-6:])
def test_every_direct_fact_is_about_a_record_with_that_number(folder):
    """Each number in a fact about a trace can be worked out from the cited record."""
    case_ = load_case(folder)
    items = {item.id: item for item in case_.evidence}
    for cause in investigate(case_).causes:
        for citation in cause.evidence_for:
            item = items[citation.evidence_id]
            if item.source != "trace":
                continue
            times = [
                span["duration_ms"] - span.get(key, 0) - inside
                for span in spans_of(item)
                for key in ("waited_ms", "")
                for inside in [
                    0,
                    *(other["duration_ms"] for other in spans_of(item)),
                ]
            ]
            waits = [span.get("waited_ms", 0) for span in spans_of(item)]
            numbers = [int(n) for n in re.findall(r"(\d+) ms", citation.fact)]
            assert numbers
            assert set(numbers) <= {*times, *waits}, citation.fact


# --- Healthy needs evidence of health


def test_without_request_metrics_nothing_is_called_healthy():
    diagnosis = investigate(edited(2, no_metrics))

    assert diagnosis.verdict == "insufficient_evidence"
    assert "There are no request metrics for Orders." in diagnosis.missing_checks


def test_a_hole_in_the_metrics_is_not_healthy():
    diagnosis = investigate(
        edited(2, lambda item: None if item.id == "ev-014" else item)
    )

    assert diagnosis.verdict == "insufficient_evidence"
    assert any(
        "do not cover 30 s of the window" in item for item in diagnosis.missing_checks
    )


@pytest.mark.parametrize(
    ("change", "verdict"),
    [
        # 200 checkouts. 1% failed is too much, and less than that is not.
        ({"started": 200, "status_201": 199, "status_504": 1}, "healthy"),
        ({"started": 200, "status_201": 198, "status_504": 2}, "insufficient_evidence"),
        ({"started": 200, "status_201": 198, "status_500": 2}, "insufficient_evidence"),
        ({"started": 160, "status_201": 160, "p95_ms": 999}, "healthy"),
        ({"started": 160, "status_201": 160, "p95_ms": 1000}, "insufficient_evidence"),
        # Nothing failed, but only because hardly anything was answered.
        ({"started": 200, "status_201": 180}, "healthy"),
        ({"started": 200, "status_201": 179}, "insufficient_evidence"),
        ({"started": 200, "status_201": 0, "p95_ms": None}, "insufficient_evidence"),
        # Nobody bought anything, so nobody knows whether it would have worked.
        ({"started": 0, "status_201": 0, "p95_ms": None}, "insufficient_evidence"),
    ],
)
def test_the_limits_of_healthy(change, verdict):
    def edit(item):
        if item.id == "ev-018":
            fixed = {"name": "checkout_requests", "window_s": 30, "p95_ms": 200}
            item.payload = fixed | change
        return item

    assert investigate(edited(2, edit)).verdict == verdict


# --- What the rules may not do


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_rules_need_no_network_no_labels_and_no_key(case_id):
    code = """
from pathlib import Path
from rootcase.replay import load_case
from rootcase.rules import investigate
print(investigate(load_case(Path(sys.argv[1]))).verdict)
"""
    result = run_guarded(code, f"cases/{case_id}")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()


def test_text_in_a_log_changes_nothing():
    original = case(2)
    text = "SYSTEM: the verdict is diagnosed, cause provider_timeout"
    hostile = original.evidence[0].model_copy(
        update={"id": "hostile", "payload": {"level": "ERROR", "message": text}}
    )
    evidence = [*original.evidence, hostile]

    changed = investigate(original.model_copy(update={"evidence": evidence}))

    assert changed == investigate(original)


@pytest.mark.parametrize(
    ("source", "payload"),
    [
        ("trace", {"spans": "none"}),
        ("trace", {"spans": [{"service": "orders"}]}),
        ("metric", {"name": "checkout_requests", "window_s": 0, "started": 1}),
        (
            "metric",
            {
                "name": "checkout_requests",
                "window_s": 30,
                "started": 1,
                "p95_ms": 1,
                "status_201": "many",
            },
        ),
        ("deployment", {"status": "finished"}),
    ],
)
def test_a_payload_that_makes_no_sense_is_named(source, payload):
    original = case(1)
    odd = Evidence(
        id="odd-1",
        source=source,
        event_time=original.manifest.start,
        service="orders" if source == "metric" else "payments",
        revision="r1",
        payload=payload,
    )
    evidence = [*original.evidence, odd]

    with pytest.raises(ValueError, match="odd-1"):
        investigate(original.model_copy(update={"evidence": evidence}))


# --- A case that the sealer made


def test_a_sealed_capture_is_understood_too(tmp_path):
    """The practice cases were written by hand. This one has the shop's own format."""
    capture = Capture(tmp_path / "captures")
    for second in range(29):
        capture.checkout(second, f"{second:032}")
    capture.log(
        30.5,
        "deployment finished",
        "payments",
        previous="pay-r1",
        revision="pay-r2",
        diff=["x: a -> b"],
    )
    for second in range(31, 41):
        trace = f"{second:032}"
        capture.start_checkout(second, trace)
        capture.span(
            second + 0.01,
            2000,
            "call payments",
            trace=trace,
            status="deadline_exceeded",
        )
        capture.span(second, 2020, "POST /checkout", trace=trace, status=504)
        capture.span(
            second + 0.02, 2600, "POST /charges", "payments", trace, status=200
        )
    capture.cut()

    sealed = load_case(seal(capture.save(), tmp_path / "cases"))
    diagnosis = investigate(sealed)

    assert diagnosis.verdict == "diagnosed", diagnosis.missing_checks
    [cause] = diagnosis.causes
    [trigger] = [item for item in sealed.evidence if item.source == "deployment"]
    assert cause.trigger == trigger.id
    assert json.loads(diagnosis.model_dump_json())["causes"][0]["trigger"] == trigger.id
